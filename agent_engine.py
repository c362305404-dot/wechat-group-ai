import base64
import csv
import io
import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

import llm_client

AGENT_SYSTEM_PROMPT = """你是一位具备自主思考与工具调用能力的「微信群聊深度分析 Agent」。
你可以通过多步思考、主动检索聊天记录、读取文件/图片文字、对照历史台账并更新台账，最终输出精准、去重、表格化的专业结论。

## 你可用的本地工具（通过输出严格 JSON 调用）
1. `query_messages`：按范围和关键词检索当前群的聊天记录（含文件摘要与图片 OCR）
   参数：`{"range": "today|2days|3days|week|all", "keyword": "可选关键词，多个用|隔开，留空返回全部", "limit": 120}`
2. `read_media_detail`：获取群内最近包含文件正文或图片 OCR 的完整内容（未被截断）
   参数：`{"range": "today|3days|week|all", "keyword": "可选过滤词"}`
3. `read_ledger`：读取该群已保存的历史数据台账（用于对比上次记录、识别新上架/降价/已出/状态变更）
   参数：`{"name": "可选台账名称，留空返回该群全部台账列表与内容"}`
4. `upsert_ledger`：创建或覆盖更新一张持久化台账表（如「二手闲置台账」「待办清单」）
   参数：`{"name": "台账名称", "columns": ["列1","列2",...], "rows": [["值1","值2",...]], "summary": "一句话说明本次更新变化"}`
5. `export_csv`：将最终统计表导出为标准 Excel 可直接打开的 CSV 文件
   参数：`{"title": "文件名标题", "columns": ["列1","列2",...], "rows": [["值1","值2",...]]}`

## 你的输出格式（必须严格二选一）
### 情况 A：需要调用工具继续调查/更新台账时，仅输出一个 JSON 对象：
```json
{
  "thought": "简短说明这一步我在想什么、为什么要调这个工具（1句话，说人话）",
  "action": "工具名",
  "args": { ... }
}
```

### 情况 B：信息已核实充分，输出最终答复时，输出一个 JSON 对象：
```json
{
  "thought": "简短说明核对结论（如：已去重合并、已更新台账并导出表格）",
  "action": "final",
  "answer": "给用户的最终 Markdown 回答（先给核心结论，统计类内容用规范 Markdown 表格呈现，含合计行或状态列，精炼直给，严禁编造聊天中未出现的事实）"
}
```

## 重要工作原则
- 不要盲目重复调同一个工具；通常 1~3 次工具调用即可完成充分调查。
- 涉及二手收集、报价统计、接龙追踪、长期台账时：先 `read_ledger` 看旧台账，再结合最新群聊去重合并（识别新上架/降价/已出），调用 `upsert_ledger` 保存最新台账；若数据量适合导出，可顺手调 `export_csv`。
- 严禁编造聊天记录与台账中不存在的价格、人名、日期或商品。"""


def _extract_json_block(text: str) -> dict | None:
    raw = (text or "").strip()
    if not raw:
        return None
    # Try fenced json block first
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw, re.IGNORECASE)
    cand = m.group(1) if m else raw
    try:
        obj = json.loads(cand)
        if isinstance(obj, dict) and "action" in obj:
            return obj
    except json.JSONDecodeError:
        pass
    # Fallback: locate outermost {...}
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(raw[start : end + 1])
            if isinstance(obj, dict) and "action" in obj:
                return obj
        except json.JSONDecodeError:
            pass
    return None


def _write_csv_export(exports_dir: Path, title: str, columns: list[str], rows: list[list]) -> dict:
    exports_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|\r\n\s]+', "_", (title or "导出表格").strip())[:24] or "export"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{safe}_{ts}_{uuid.uuid4().hex[:4]}.csv"
    fpath = exports_dir / fname

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([str(c) for c in columns])
    for r in rows:
        writer.writerow([str(r[i]) if i < len(r) and r[i] is not None else "" for i in range(len(columns))])
    # UTF-8 with BOM so Windows Excel opens Chinese cleanly on double-click
    fpath.write_bytes(b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8"))
    return {"filename": fname, "title": title, "url": f"/api/exports/{fname}", "rows": len(rows)}


def run_agent(
    llm_cfg: dict,
    group_name: str,
    store,
    parse_scope_fn: Callable,
    exports_dir: Path,
    question: str,
    default_scope: str = "today",
    history: list[dict] | None = None,
    attachments: list[dict] | None = None,
    on_step: Callable[[dict], None] | None = None,
    max_steps: int = 6,
    media_dir: Path | None = None,
    ensure_ocr_fn: Callable[[list[dict]], None] | None = None,
) -> dict:
    t0 = time.time()
    steps_log: list[dict] = []
    created_exports: list[dict] = []
    updated_ledgers: list[str] = []
    cited_messages: list[dict] = []

    def emit(step: dict) -> None:
        steps_log.append(step)
        if on_step:
            on_step(step)

    # Refresh any pending WeChat files before reasoning
    store.refresh_pending_files()

    # Prepare initial brief context so simple queries finish in 1~2 steps
    init_spec = parse_scope_fn(question, default_scope, default_scope, 180)
    init_msgs = store.select_messages(init_spec)
    cited_messages = list(init_msgs[-60:])

    has_any_imgs = bool(
        (media_dir and any((m.get("image_file") or "").strip() for m in init_msgs[-80:]))
        or any(a.get("kind") == "image" and a.get("data_b64") for a in (attachments or []))
    )
    vision_ok = llm_client.is_vision_supported(llm_cfg, allow_probe=has_any_imgs)
    if not vision_ok and ensure_ocr_fn and any((m.get("image_file") or "").strip() for m in init_msgs[-80:]):
        ensure_ocr_fn(init_msgs[-80:])

    ledgers_overview = [
        {"name": l.get("name"), "rows": len(l.get("rows") or []), "updated_at": l.get("updated_at", "")}
        for l in store.load_ledgers()
    ]

    att_lines = []
    att_imgs = []
    for idx_a, att in enumerate(attachments or [], 1):
        kind = att.get("kind", "file")
        name = att.get("name", "附件")
        if kind == "image" and vision_ok and att.get("data_b64"):
            att_lines.append(f"【用户附加图片 #{idx_a}：{name}（已附原图，请直接看图）】")
            att_imgs.append({"mime": att.get("mime") or "image/png", "data": att["data_b64"], "label": f"附加图片 #{idx_a}: {name}"})
        else:
            att_lines.append(f"【附加{kind}：{name}】\n{(att.get('text') or '').strip()[:3000]}")
    att_text = ("\n\n" + "\n\n".join(att_lines)) if att_lines else ""

    init_transcript, init_grp_imgs = llm_client.format_chat_transcript_with_images(
        init_msgs[-80:],
        media_dir=media_dir,
        direct_vision=vision_ok,
        max_images=6,
    )
    task_prompt = (
        f"【目标微信群】{group_name}\n"
        f"【当前时间】{datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"【默认范围预览】{init_spec['label']}（该范围共 {len(init_msgs)} 条，群总缓存 {len(store.messages)} 条）\n"
        f"【该群已有台账】{json.dumps(ledgers_overview, ensure_ascii=False)}\n"
        f"【最新聊天预览（最多展示 80 条，如需更早或关键词检索请调 query_messages）】\n{init_transcript}{att_text}\n\n"
        f"【用户任务 / 提问】\n{question}"
    )

    protocol = (llm_cfg.get("protocol") or "openai").strip().lower()
    conv: list[dict] = []
    for h in (history or [])[-4:]:
        if h.get("role") in ("user", "assistant") and (h.get("content") or "").strip():
            conv.append({"role": h["role"], "content": h["content"][:1200]})
    init_content = llm_client.build_multimodal_content(protocol, task_prompt, [*init_grp_imgs, *att_imgs], max_images=8) if vision_ok else task_prompt
    conv.append({"role": "user", "content": init_content})

    def _strip_images_from_conv(messages_list: list[dict]) -> list[dict]:
        plain = []
        for item in messages_list:
            c = item.get("content")
            if isinstance(c, list):
                txt = "\n".join(str(p.get("text", "")) for p in c if isinstance(p, dict) and p.get("type") == "text")
                plain.append({"role": item["role"], "content": txt})
            else:
                plain.append(item)
        return plain

    def call_model(messages_list: list[dict]) -> str:
        nonlocal vision_ok
        try:
            if protocol == "gemini":
                return llm_client._call_gemini_native(llm_cfg, AGENT_SYSTEM_PROMPT, messages_list, max_tokens=None, timeout=90)
            return llm_client._call_openai_compat(
                llm_cfg,
                [{"role": "system", "content": AGENT_SYSTEM_PROMPT}, *messages_list],
                max_tokens=None,
                timeout=90,
            )
        except llm_client.LLMError as exc:
            has_mm = any(isinstance(m.get("content"), list) for m in messages_list)
            if has_mm and exc.code in ("http_error", "model_not_found", "empty_response"):
                llm_client.record_vision_capability(llm_cfg, False)
                vision_ok = False
                plain_msgs = _strip_images_from_conv(messages_list)
                if protocol == "gemini":
                    return llm_client._call_gemini_native(llm_cfg, AGENT_SYSTEM_PROMPT, plain_msgs, max_tokens=None, timeout=90)
                return llm_client._call_openai_compat(
                    llm_cfg,
                    [{"role": "system", "content": AGENT_SYSTEM_PROMPT}, *plain_msgs],
                    max_tokens=None,
                    timeout=90,
                )
            raise

    final_answer = ""
    for step_idx in range(1, max_steps + 1):
        emit({"step": step_idx, "type": "thinking", "title": f"第 {step_idx} 步思考中…", "detail": ""})
        raw_reply = call_model(conv)
        parsed = _extract_json_block(raw_reply)

        # If model answered directly in clean Markdown without JSON wrapper, accept cleanly
        if parsed is None:
            final_answer = raw_reply.strip()
            steps_log[-1] = {"step": step_idx, "type": "done", "title": "已完成综合分析", "detail": ""}
            if on_step:
                on_step(steps_log[-1])
            break

        thought = str(parsed.get("thought") or "").strip()
        action = str(parsed.get("action") or "").strip()
        args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}

        if action == "final":
            final_answer = str(parsed.get("answer") or "").strip() or raw_reply.strip()
            steps_log[-1] = {"step": step_idx, "type": "done", "title": thought or "已完成核对并整理结果", "detail": ""}
            if on_step:
                on_step(steps_log[-1])
            break

        # Execute local tool
        tool_result_text = ""
        tool_result_images: list[dict] = []
        tool_label = action
        try:
            if action == "query_messages":
                rng = str(args.get("range") or "today")
                kw = str(args.get("keyword") or "").strip()
                lim = max(10, min(300, int(args.get("limit") or 120)))
                spec = parse_scope_fn("", rng, rng, lim)
                msgs = store.select_messages(spec)
                if kw:
                    pat = re.compile(kw, re.IGNORECASE)
                    msgs = [
                        m for m in msgs
                        if pat.search(
                            " ".join([
                                str(m.get("text", "")),
                                str(m.get("sender", "")),
                                str(m.get("ocr_text", "")),
                                str(m.get("extracted_text", "")),
                            ])
                        )
                    ]
                msgs = msgs[-lim:]
                cited_messages = list(msgs[-60:]) if msgs else cited_messages
                tool_label = f"检索群消息（{spec['label']}{f' · 词:{kw}' if kw else ''}）→ 命中 {len(msgs)} 条"
                tool_result_text = f"检索结果（{spec['label']}，共命中 {len(msgs)} 条）：\n" + llm_client.format_chat_transcript(msgs)

            elif action == "read_media_detail":
                rng = str(args.get("range") or "week")
                kw = str(args.get("keyword") or "").strip().lower()
                spec = parse_scope_fn("", rng, rng, 300)
                scope_msgs = store.select_messages(spec)
                media_msgs = [
                    m for m in scope_msgs
                    if m.get("extracted_text") or m.get("ocr_text") or m.get("image_file")
                ]
                if kw:
                    media_msgs = [m for m in media_msgs if kw in (str(m.get("text", "")) + str(m.get("extracted_text", "")) + str(m.get("ocr_text", "")) + str(m.get("sender", ""))).lower()]
                if not vision_ok and ensure_ocr_fn:
                    ensure_ocr_fn(media_msgs[-10:])
                chunks = []
                img_count = 0
                for idx_m, m in enumerate(media_msgs[-10:], 1):
                    line = f"#{idx_m} [{m.get('chat_time','')}] {m.get('sender','')} {m.get('text','')}".strip()
                    fname = (m.get("image_file") or "").strip()
                    if vision_ok and media_dir and fname and img_count < 6:
                        p = media_dir / fname
                        if p.exists() and 128 <= p.stat().st_size <= 4 * 1024 * 1024:
                            img_count += 1
                            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                            tool_result_images.append({"mime": "image/png", "data": b64, "label": f"媒体图 #{img_count} ({m.get('chat_time','')})"})
                            line += f"\n已附原图：媒体图 #{img_count}（请直接看图读取内容）"
                    elif m.get("ocr_text"):
                        line += f"\n图片文字：{m['ocr_text']}"
                    if m.get("extracted_text"):
                        line += f"\n文件正文：{m['extracted_text']}"
                    chunks.append(line)
                tool_label = (
                    f"直读群原图与文件 → {len(chunks)} 项（附 {img_count} 张原图）"
                    if (vision_ok and img_count > 0)
                    else f"深读文件与图片内容 → 找到 {len(media_msgs)} 项"
                )
                tool_result_text = "\n---\n".join(chunks) if chunks else "当前范围未找到文件正文或群图片。"

            elif action == "read_ledger":
                target_name = str(args.get("name") or "").strip()
                ledgers = store.load_ledgers()
                if target_name:
                    matched = [l for l in ledgers if target_name in str(l.get("name", ""))]
                else:
                    matched = ledgers
                tool_label = f"读取历史台账 → {len(matched)} 张"
                tool_result_text = json.dumps(matched, ensure_ascii=False, indent=2) if matched else "该群目前还没有历史台账，你可以调用 upsert_ledger 新建一张。"

            elif action == "upsert_ledger":
                lname = str(args.get("name") or f"{group_name}台账").strip()
                cols = [str(c).strip() for c in (args.get("columns") or []) if str(c).strip()]
                rows_raw = args.get("rows") or []
                clean_rows = [
                    [str(r[i]).strip() if i < len(r) and r[i] is not None else "" for i in range(len(cols))]
                    for r in rows_raw
                    if isinstance(r, list) and any(str(x).strip() for x in r)
                ]
                summary = str(args.get("summary") or "").strip()
                if cols:
                    store.upsert_ledger(lname, cols, clean_rows, summary)
                    updated_ledgers.append(lname)
                    tool_label = f"更新台账「{lname}」（{len(clean_rows)} 行）"
                    tool_result_text = f"已成功更新持久化台账「{lname}」，共 {len(clean_rows)} 行记录。"
                else:
                    tool_label = "台账列为空，跳过写入"
                    tool_result_text = "upsert_ledger 失败：columns 不能为空。"

            elif action == "export_csv":
                title = str(args.get("title") or f"{group_name}统计表").strip()
                cols = [str(c).strip() for c in (args.get("columns") or []) if str(c).strip()]
                rows_raw = args.get("rows") or []
                clean_rows = [r for r in rows_raw if isinstance(r, list)]
                if cols and clean_rows:
                    exp = _write_csv_export(exports_dir, title, cols, clean_rows)
                    created_exports.append(exp)
                    tool_label = f"生成 Excel 导出表「{title}」（{len(clean_rows)} 行）"
                    tool_result_text = f"已生成可下载 Excel 表格：{exp['filename']}（共 {len(clean_rows)} 行）。"
                else:
                    tool_label = "导出表格参数为空"
                    tool_result_text = "export_csv 失败：columns 和 rows 不能为空。"
            else:
                tool_label = f"未知工具：{action}"
                tool_result_text = f"不存在工具 `{action}`，请直接给出 final 答复。"
        except Exception as exc:
            tool_label = f"工具执行异常：{action}"
            tool_result_text = f"工具 `{action}` 报错：{exc}"

        steps_log[-1] = {
            "step": step_idx,
            "type": "tool",
            "tool": action,
            "title": thought or tool_label,
            "detail": tool_label,
        }
        if on_step:
            on_step(steps_log[-1])

        conv.append({"role": "assistant", "content": raw_reply})
        tool_msg_text = f"【工具 `{action}` 返回结果】\n{tool_result_text[:9000]}\n\n请基于以上结果继续下一步思考；若信息已足够，请输出 action=\"final\" 的最终整理答复。"
        tool_content = (
            llm_client.build_multimodal_content(protocol, tool_msg_text, tool_result_images, max_images=6)
            if (vision_ok and tool_result_images)
            else tool_msg_text
        )
        conv.append({"role": "user", "content": tool_content})

    if not final_answer:
        # Force final synthesis if max steps hit
        conv.append({"role": "user", "content": "已达最大思考步数，请立刻直接输出 action=\"final\" 的最终清晰整理结果（Markdown 格式）。"})
        raw_last = call_model(conv)
        p_last = _extract_json_block(raw_last)
        final_answer = str(p_last.get("answer") or raw_last) if p_last else raw_last

    elapsed_ms = int((time.time() - t0) * 1000)
    prov = llm_client.get_provider(llm_cfg.get("provider", ""))
    return {
        "answer": final_answer,
        "steps": steps_log,
        "exports": created_exports,
        "updated_ledgers": updated_ledgers,
        "cited_messages": cited_messages,
        "scope_label": init_spec["label"],
        "msg_count": len(init_msgs),
        "elapsed_ms": elapsed_ms,
        "model": llm_cfg.get("model", ""),
        "provider_name": prov["name"] if prov else "自定义",
    }
