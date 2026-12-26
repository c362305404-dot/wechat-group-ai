"""Safe WeChat Reply Copilot & Semi-Auto / Guarded Auto-Reply Radar.

Design principles:
- Human-in-the-loop by default (`confirm` mode): AI listens for trigger keywords or @mentions,
  drafts a crisp WeChat-formatted reply in background, notifies the user, and waits for a
  deliberate 1-click "填入微信框" (fill) or "确认发送" (send).
- Optional per-rule guarded auto-send (`auto` mode, OFF by default) enforces strict safety walls:
  1. Never triggers on self (`sender == "我"`) or system/time messages (zero self-reply loops);
  2. Strict per-rule cooldown (min 60s) and daily cap (default 10/day);
  3. 10-second cancelable countdown queue before sending;
  4. Global master pause switch (`auto_reply_paused`) to halt all auto-sends instantly;
  5. Strict WeChat target window title verification inside `wechat_sender.ps1`.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

import agent_engine
import app_logger
import llm_client
import scheduler

BOT_AVATARS = ["🤖", "🩺", "💼", "🛡️", "💬", "🎯", "⚡", "📚"]

REPLY_RULE_TEMPLATES = [
    {
        "id": "medical_faq",
        "avatar": "🩺",
        "name": "医疗 / 产品专业答疑助手",
        "bio": "基于上传的产品手册、参数表与标准问答精准答疑，自动适配私聊与群聊，查无依据绝不乱答",
        "trigger_kind": "smart_intent",
        "keywords": ["参数", "注册证", "质保", "型号", "售后", "怎么用", "多少钱"],
        "tone_style": "professional",
        "persona": "你是专业、严谨的医疗器械/产品顾问，负责解答对方关于产品型号、参数、注册资质、使用维护与售后的咨询。先给清晰结论，再补关键数据或操作建议；1对1私聊时直接称呼「您/你」，多人聊天时精准回应提问人。",
        "boundaries": "严禁编造注册证号、技术参数、临床适应症疗效、未公开底价或交期承诺；知识库和聊天记录中没有明确依据的，宁可不答也绝不瞎猜。",
        "use_ledgers": True,
        "strict_grounding": True,
        "fallback_policy": "silent",
        "send_mode": "confirm",
        "cooldown_sec": 60,
        "daily_cap": 20,
    },
    {
        "id": "sales_copilot",
        "avatar": "💼",
        "name": "销售报价与客户跟单助理",
        "bio": "结合价目表、活动政策与数据台账快速响应客户询价、货期与发货跟进（私聊/客户群通用）",
        "trigger_kind": "smart_intent",
        "keywords": ["多少钱", "报价", "有货", "库存", "什么时候发", "发票", "折扣"],
        "tone_style": "natural",
        "persona": "你是反应快、懂商务分寸的销售搭档，结合知识库价目表、台账与近期聊天记录，用自然利落的微信口吻回复客户询价、余量、物流与开票问题，并顺手推进下一步成交动作。",
        "boundaries": "不擅自承诺额外折扣、账期、免运费或未确认库存；涉及特殊商务条件时礼貌说明需核实后确认。",
        "use_ledgers": True,
        "strict_grounding": True,
        "fallback_policy": "silent",
        "send_mode": "confirm",
        "cooldown_sec": 60,
        "daily_cap": 15,
    },
    {
        "id": "personal_twin",
        "avatar": "💬",
        "name": "个人微信分身（私聊 / @我）",
        "bio": "模拟你本人真实语气回复 1 对 1 私聊或群里 @你的消息，不端着、不喊“各位”、像本人打字",
        "trigger_kind": "smart_intent",
        "keywords": ["@我", "请问", "帮忙看下", "确认一下", "在吗"],
        "tone_style": "natural",
        "persona": "你就是用户本人，直接以「我」的真实第一人称口吻与对方对话。结合近期聊天背景与台账，1~3 句自然说清结论和下一步，像平时自己拿手机随手回复一样，绝不端着机器人或群管家架子。",
        "boundaries": "不替我做未经确认的排期、预算或对外承诺；缺少信息时宁可标明待我核实。",
        "use_ledgers": True,
        "strict_grounding": False,
        "fallback_policy": "force_confirm",
        "send_mode": "confirm",
        "cooldown_sec": 30,
        "daily_cap": 30,
    },
    {
        "id": "community_mgr",
        "avatar": "🛡️",
        "name": "活动 / 团购 / 售后协助",
        "bio": "自动解答规则、时间地点、报名进度与常见售后，支持私聊咨询与多人群答疑",
        "trigger_kind": "smart_intent",
        "keywords": ["怎么买", "截单", "自提", "地址", "时间", "还有吗", "怎么退"],
        "tone_style": "warm",
        "persona": "你是一位热心靠谱的协助人，用亲切简短、像真人在手机打字的口吻解答关于活动规则、时间地点、进度和售后的问题，不端着也不刷屏。",
        "boundaries": "只依据已有资料、知识库问答和台账作答；在群聊中遇到纯闲聊或已有别人答过的不再插嘴。",
        "use_ledgers": True,
        "strict_grounding": True,
        "fallback_policy": "silent",
        "send_mode": "confirm",
        "cooldown_sec": 90,
        "daily_cap": 15,
    },
]

BOT_DECISION_SYSTEM_PROMPT = """你是一个运行在微信里的「智能回复 Agent」（可能运行在 **1 对 1 私聊**，也可能运行在 **多人微信群**）。你会收到：当前会话类型、机器人角色人设、禁答红线、从本地知识库与台账检索到的参考资料（带 [K1] [K2] 编号）、最近聊天记录，以及一条最新触发消息。

请完成自主判断并**仅输出一个严格 JSON 对象**（不要输出任何 JSON 以外的解释文字）：
```json
{
  "should_reply": true,
  "confidence": "high",
  "reason": "15~35字说明为什么回或不回（如：私聊直接咨询质保，命中[K1] / 群内闲聊无需打扰 / 查无该型号报价）",
  "cited_ids": ["K1"],
  "reply": "直接可发送到微信的纯文本回复（should_reply 为 false 时填空字符串）"
}
```

## 核心判断与回复铁律
1. **严格按「会话类型」切换视角（重中之重）**：
   - **当会话类型是 `1对1私聊` 时**：对话只有「我」和对方两个人！**严禁**以“群管家/群助手”口吻说话，**严禁**出现「各位」「大家」「群里」「群友」「群公告」等群聊词汇！直接用「你/您/我/咱们」像真人在微信私聊里自然对话；对方发来的有效消息都是直接跟你说的，不要因为“没 @我”就拒回。
   - **当会话类型是 `多人微信群` 时**：尊重群内多角色协作关系，精准称呼提问人，不插嘴无关闲聊，别人已经完整回答过的问题不再重复刷屏。
2. **何时 `should_reply = false`**：
   - 触发消息只是纯确认/表情/寒暄水话（如“好的/收到/谢谢/哈哈”），无需再接话；
   - 群聊中与本机器人人设无关、或已有他人完整答复；
   - 对方问的是具体事实/参数/价格/政策/交期，但知识库、台账和聊天记录里**完全找不到依据**——此时必须设 `confidence = "low"`。
3. **何时 `confidence = "high"` vs `"low"`**：
   - `"high"`：知识库 `[K*]`、台账或聊天记录里有明确依据，或属于人设允许的自然沟通/跟进。
   - `"low"`：关键事实（价格、参数、证号、库存、日期、规则）在资料与记录中缺失，无法确信答案准确。
4. **`reply` 的微信真实人味标准**：
   - 严格遵守设定的「角色人设」「语气风格」与「禁答红线」；
   - **纯微信纯文本**：严禁在 `reply` 字段内出现 Markdown 符号（`**`、`###`、`|`、`` ` ``）、`字段：值｜字段：值` 报表腔或 AI 套话（禁用「综上所述 / 根据知识库显示 / 经查询」）；
   - 精准区分发送人（`我` 是用户本人，其他名字是对方真实名称），绝不张冠李戴；
   - 简洁易读，优先 1~4 句说清重点，手机一屏看完。"""

_NOISE_WORD = r"(?:收到|好的|好滴|好哒|好嘞|好呀|好哦|可以|行|嗯+|哦+|噢+|哈+|呵+|嘻+|谢谢|感谢|辛苦了?|明白|了解|知道了|没问题|ok|okay|roger|thanks|thx|666|\+1|1|赞|👍+|👌+|🙏+|🤝+|😂+|🤣+|\[(?:动画)?表情\]|\[图片\]|\[语音\])"
_SMART_NOISE_RE = re.compile(
    rf"^{_NOISE_WORD}(?:[,，、!！。.~～\s]+{_NOISE_WORD}){{0,3}}[!！。.~～?？\s]*$",
    re.IGNORECASE,
)
_SMART_QUESTION_RE = re.compile(r"[?？@]|(吗|呢|怎么|多少|几|哪|啥|什么|是否|能否|能不能|可以|有没有|请问|帮忙|推荐|报价|价格|参数|质保|售后|交期|库存|什么时候|怎么买|怎么用)")
_LOW_CONF_TEXT_RE = re.compile(r"(^\s*\[(?:待确认|待补充|请补充确认)\]|暂未查询到|知识库里?没有|资料中未提及|暂时查不到)")


def normalize_bot_rule(raw: dict) -> dict:
    """Hydrate legacy or partial reply_rules entries into the full Smart Bot schema."""
    gids = normalize_group_ids(raw)
    raw_kw = raw.get("keywords")
    if isinstance(raw_kw, str):
        keywords = [k.strip() for k in re.split(r"[,，\n]+", raw_kw) if k.strip()]
    elif isinstance(raw_kw, list):
        keywords = [str(k).strip() for k in raw_kw if str(k).strip()]
    else:
        keywords = []

    # Smoothly fold any legacy bot_aliases into unified keywords list (deduplicated)
    raw_alias = raw.get("bot_aliases")
    legacy_aliases = (
        [a.strip() for a in re.split(r"[,，\n]+", raw_alias) if a.strip()]
        if isinstance(raw_alias, str)
        else ([str(a).strip() for a in raw_alias if str(a).strip()] if isinstance(raw_alias, list) else [])
    )
    for al in legacy_aliases:
        if al not in keywords:
            keywords.append(al)

    trig = str(raw.get("trigger_kind") or "smart_intent").strip()
    if trig == "any":
        trig = "full_semantic"
    elif trig not in ("keywords", "smart_intent", "full_semantic"):
        trig = "smart_intent"

    send_mode = str(raw.get("send_mode") or "confirm").strip()
    if send_mode not in ("confirm", "auto"):
        send_mode = "confirm"

    tone = str(raw.get("tone_style") or "natural").strip()
    if tone not in ("natural", "professional", "warm", "concise"):
        tone = "natural"

    fallback = str(raw.get("fallback_policy") or "silent").strip()
    if fallback not in ("silent", "force_confirm"):
        fallback = "silent"

    persona = str(raw.get("persona") or raw.get("instruction") or "").strip()
    doc_ids = [str(x).strip() for x in (raw.get("kb_doc_ids") or []) if str(x).strip()]
    qa_ids = [str(x).strip() for x in (raw.get("kb_qa_ids") or []) if str(x).strip()]

    raw_cool = raw.get("cooldown_sec")
    try:
        cooldown_sec = 60 if raw_cool in (None, "") else int(float(raw_cool))
    except (TypeError, ValueError):
        cooldown_sec = 60
    raw_cap = raw.get("daily_cap")
    try:
        daily_cap = 15 if raw_cap in (None, "") else int(float(raw_cap))
    except (TypeError, ValueError):
        daily_cap = 15

    return {
        "id": str(raw.get("id") or "").strip(),
        "name": str(raw.get("name") or "智能机器人").strip(),
        "avatar": str(raw.get("avatar") or "🤖").strip() or "🤖",
        "bio": str(raw.get("bio") or "").strip(),
        "engine_mode": str(raw.get("engine_mode") or "local").strip() or "local",
        "group_id": gids[0] if gids else "",
        "group_ids": gids,
        "trigger_kind": trig,
        "keywords": keywords,
        "persona": persona,
        "instruction": persona,  # backward-compatible mirror
        "boundaries": str(raw.get("boundaries") or "").strip(),
        "tone_style": tone,
        "kb_doc_ids": doc_ids,
        "kb_qa_ids": qa_ids,
        "use_ledgers": bool(raw.get("use_ledgers", True)),
        "strict_grounding": bool(raw.get("strict_grounding", True)),
        "fallback_policy": fallback,
        "send_mode": send_mode,
        "cooldown_sec": max(0, min(86400, cooldown_sec)),
        "daily_cap": max(1, min(999, daily_cap)),
        "enabled": bool(raw.get("enabled", True)),
        "created_at": str(raw.get("created_at") or ""),
    }


def _parse_bot_decision_json(raw_text: str) -> dict:
    """Parse structured bot decision JSON reliably across domestic & custom OpenAI/Gemini models."""
    s = (raw_text or "").strip()
    m_fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", s, re.IGNORECASE)
    cand = m_fence.group(1).strip() if m_fence else s
    for sub in (cand, s):
        start = sub.find("{")
        end = sub.rfind("}")
        piece = sub[start : end + 1] if (start != -1 and end > start) else sub
        for strict in (True, False):
            try:
                obj = json.loads(piece, strict=strict)
                if isinstance(obj, dict) and ("should_reply" in obj or "reply" in obj):
                    return {
                        "should_reply": bool(obj.get("should_reply", bool(str(obj.get("reply") or "").strip()))),
                        "confidence": "low" if str(obj.get("confidence") or "").lower() == "low" else "high",
                        "reason": str(obj.get("reason") or "").strip()[:120],
                        "cited_ids": [str(x).strip() for x in (obj.get("cited_ids") or []) if str(x).strip()],
                        "reply": format_for_wechat(str(obj.get("reply") or "")),
                    }
            except json.JSONDecodeError:
                pass

    # Fallback: recover malformed JSON fields without ever leaking raw JSON
    m_sr = re.search(r'"should_reply"\s*:\s*(true|false)', s, re.IGNORECASE)
    should_reply = (m_sr.group(1).lower() == "true") if m_sr else True
    m_cf = re.search(r'"confidence"\s*:\s*"(high|low)"', s, re.IGNORECASE)
    conf = m_cf.group(1).lower() if m_cf else "high"
    m_rs = re.search(r'"reason"\s*:\s*"([^"]*)"', s)
    reason = m_rs.group(1).strip() if m_rs else ""
    cited = re.findall(r'"(K\d+)"', s)
    reply_clean = format_for_wechat(s) if should_reply else ""
    if reply_clean.lstrip().startswith("{"):
        reply_clean = ""
        should_reply = False
    return {
        "should_reply": should_reply and bool(reply_clean),
        "confidence": conf,
        "reason": reason[:120],
        "cited_ids": list(dict.fromkeys(cited)),
        "reply": reply_clean,
    }

REPLY_SYSTEM_PROMPT = """你正在替用户在微信里（可能是 1 对 1 私聊，也可能是多人微信群）起草一条可以直接发出去的消息。

请按这三步自然思考后再落笔（只输出最终消息本身，不要输出思考过程）：
1. **先理解会话类型与消息内容**：看清是 **1 对 1 私聊** 还是 **多人微信群**，以及聊天上下文、情绪与关键事实。**若是 1 对 1 私聊，严禁用“群管家”口吻，绝不喊「各位/大家/群里」**，直接用「你/您/我/咱们」自然对话。
2. **再理解用户意图**：结合用户给的要求，判断这条消息属于什么场景（私聊直接沟通、答疑、风险提醒、管理通知、活动/推广宣传、资讯播报等，开放理解，不设限）。
3. **用最贴合该场景的「真人微信风格」输出**：
   - 语气、节奏、长短完全随场景自然变化——该轻松就轻松，该利落严肃就利落严肃，不套固定模板、不强加生硬开场白或收尾。
   - 绝对禁止输出 JSON、花括号 `{}`、Markdown 语法（`**`、`###`、`|`、代码块）或“以下是建议回复：”等元说明。
   - 去掉 AI 腔和公文套话（别写「综上所述」「根据聊天记录显示」「经核实」「如下表所示」「特此通知」「感谢理解与支持」），也不用 `字段：值｜字段：值` 这种数据库格式。
   - 尊重真实事实，不编造没出现过的价格、日期、人名或硬承诺；若关键事实缺失无法回复，在开头标 `[待确认] ` 提醒用户人工补一下。"""

HUMANIZE_WECHAT_PROMPT = """你要把 Agent 已调研梳理好的背景、问题与建议，转化为一条**可以直接发到微信、像真人亲手写出来且有主见的高质量消息**。

请按这三步开放理解、自主决定怎么写（只输出最终微信正文，不要展示分析步骤）：
1. **先理解会话类型、背景、人物与问题**：
   - 看清是 **1 对 1 私聊** 还是 **多人微信群**！**如果是 1 对 1 私聊，严禁以「群管家」视角说话，绝不要出现「各位」「大家」「群里」「群友」**，请像两个熟人/同事/客户一对一直接交流那样用「你/您/我/咱们」。
   - 看清素材里的前因后果、核心问题/风险点，以及**每一条信息的准确发送人**（严格区分「我」即发消息的用户本人，和对方/其他成员——绝不张冠李戴，也绝不把「我」当成第三人称去称呼）。
2. **再理解用户的真实需求与受众**：结合「用户需求 / 任务意图」与「目标聊天对象」，开放判断这条消息要达成什么目的——它可能是**1对1沟通推进、总结与规划、风险提醒/预警、管理通知、每日新闻/行业早报、广告/产品推广**，或任何其他自定义表达，不要被单一模板框死。
3. **保留思考深度，用最贴合场景的真人微信方式输出**：
   - **保留 Agent 的判断与规划价值**：不要把有价值的洞察、风险提醒和下一步建议洗成空洞客套话！按场景自然融入你的意见、优先级和推进动作。
   - **严守输出底线**：
     - 只输出最终可发送的微信纯文本，**严禁**出现 JSON、花括号 `{}`、Markdown 标记（`**`、`###`、`|`、`---`、`` ` ``）以及“好的，为您改写如下：”等解释语。
     - 去掉机器味与 AI 套话（禁用「综上所述」「根据以上聊天记录」「以下是今日汇总」「经统计」「敬请知悉」等模板腔），也不用 `字段：值｜字段：值` 僵硬报表格式。
     - 忠于素材里的真实人名、数字、时间与事实，不凭空编造硬信息。"""


def normalize_group_ids(payload: dict) -> list[str]:
    """Extract deduplicated non-empty group IDs from either `group_ids` list or legacy `group_id` string."""
    raw = payload.get("group_ids")
    out: list[str] = []
    if isinstance(raw, list):
        for g in raw:
            s = str(g or "").strip()
            if s and s not in out:
                out.append(s)
    elif isinstance(raw, str) and raw.strip():
        for g in re.split(r"[,，\s]+", raw.strip()):
            if g and g not in out:
                out.append(g)
    if not out:
        single = str(payload.get("group_id") or "").strip()
        if single:
            out.append(single)
    return out


def get_item_group_ids(item: dict) -> list[str]:
    return normalize_group_ids(item)


def _bundle_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def _format_table_row_naturally(headers: list[str], cleaned: list[str]) -> str:
    """Turn a Markdown table row into natural human-readable phrasing instead of `｜列名：值｜` database dumps."""
    skip_vals = {"", "—", "-", "--", "/", "无", "暂无", "N/A", "（无）"}
    items: list[tuple[str, str]] = []
    for ci, val in enumerate(cleaned):
        if val in skip_vals:
            continue
        hdr = headers[ci].strip() if ci < len(headers) else ""
        items.append((hdr, val))
    if not items:
        return ""
    if len(items) == 1:
        return items[0][1]

    head_val = items[0][1]
    rest_parts: list[str] = []
    for hdr, val in items[1:]:
        # Avoid clunky "备注：xxx" / "留言原文：xxx" labels; keep short clarifying label only when value is bare number/short status
        if hdr and re.search(r"(备注|说明|留言|原文|详情)", hdr):
            rest_parts.append(f"（{val}）")
        elif hdr and re.match(r"^\d+(\.\d+)?$", val):
            rest_parts.append(f"{hdr}{val}")
        else:
            rest_parts.append(val)

    # Join naturally with Chinese comma while attaching parenthetical remarks cleanly
    tail = ""
    for p in rest_parts:
        if p.startswith("（") and p.endswith("）"):
            tail += p
        else:
            tail += ("，" if tail and not tail.endswith("）") else (" " if tail else "")) + p
    return f"{head_val}：{tail}" if tail else head_val


def format_for_wechat(markdown_text: str) -> str:
    """Convert AI output (including any accidental JSON wrapper or Markdown tables) into natural WeChat plain text."""
    unwrapped = agent_engine.unwrap_json_answer(markdown_text or "")
    text = unwrapped.replace("\r\n", "\n").strip()
    if not text:
        return ""
    # Strip any stray outer code fence
    m_fence = re.fullmatch(r"```[a-zA-Z0-9_-]*\s*([\s\S]*?)\s*```", text)
    if m_fence:
        text = m_fence.group(1).strip()

    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        # Convert Markdown table into clean, natural WeChat lines
        if (
            "|" in line
            and i + 1 < len(lines)
            and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]*$", lines[i + 1])
        ):
            headers = [re.sub(r"\*\*|__|~~|`", "", c).strip() for c in line.strip().strip("|").split("|")]
            i += 2
            row_idx = 0
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                cleaned = [re.sub(r"\*\*|__|~~|`", "", c).strip() for c in cells]
                if any(cleaned):
                    is_sum = bool(cleaned and re.match(r"^(合计|总计|汇总|小计)", cleaned[0]))
                    phrased = _format_table_row_naturally(headers, cleaned)
                    if phrased:
                        if is_sum:
                            out.append(phrased)
                        else:
                            row_idx += 1
                            out.append(f"{row_idx}. {phrased}")
                i += 1
            out.append("")
            continue

        # Headings -> clean standalone title line (no robotic brackets)
        m_h = re.match(r"^\s*#{1,4}\s+(.+?)\s*$", line)
        if m_h:
            title = re.sub(r"\*\*|__|`|~~", "", m_h.group(1)).strip()
            if out and out[-1] != "":
                out.append("")
            out.append(title)
            i += 1
            continue

        if re.match(r"^\s*[-*_]{3,}\s*$", line):
            i += 1
            continue

        # Bullets & inline markdown cleanup
        s = re.sub(r"^\s*[-*]\s+", "· ", line)
        s = re.sub(r"^\s*>\s*", "", s)
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
        s = re.sub(r"__(.+?)__", r"\1", s)
        s = re.sub(r"~~(.+?)~~", r"原\1", s)
        s = re.sub(r"`([^`]+)`", r"\1", s)
        out.append(s.rstrip())
        i += 1

    result = "\n".join(out)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    return result


def humanize_for_wechat(
    llm_cfg: dict,
    group_name: str,
    source_text: str,
    style: str = "human",
    task_hint: str = "",
    user_intent: str = "",
    chat_type: str = "group",
) -> str:
    """Transform AI output into an authentic, intent-aligned human WeChat message (adapts to 1-on-1 vs group chat)."""
    clean_fallback = format_for_wechat(source_text)
    if not clean_fallback:
        return ""
    if not llm_cfg or not str(llm_cfg.get("api_key") or "").strip():
        return clean_fallback

    is_direct = (chat_type == "direct")
    style_notes = {
        "human": (
            "这是 1 对 1 私聊，请直接用「你/您/我」像平时给这个人单独发微信一样自然表达，严禁说「各位/大家/群里」或端着群管家架子。"
            if is_direct
            else "由你先理解内容和用户真实目的（无论推广、资讯早报、风险提醒、管理通知还是日常总结），自主采用最贴合该场景的自然真人微信写法，不要生搬硬套固定套话。"
        ),
        "short": "在贴合用户意图与会话对象的前提下，精简成 2~4 句干净利落的微信短消息，只留最核心的要点、动作或数字。",
        "table_list": "把内容梳理成手机微信一屏易扫读的清爽要点清单，每条用自然流畅的话串起来，按需补一句简短收束或提醒。",
        "formal": "按正式同步 / 风险提醒 / 管理通知的稳重专业口吻来写：结论前置、条理清晰、有分寸感，不官僚不废话。",
        "friendly": "按轻松亲切的自然沟通口吻来写，有人情味、有可读性，但不浮夸不油腻。",
    }
    style_note = style_notes.get(style, style_notes["human"])
    chat_header = (
        f"【会话类型】1 对 1 私聊（对话对象：{group_name or '对方'}，仅你和对方两人，绝不要说“各位/大家/群里”）"
        if is_direct
        else f"【会话类型】多人微信群（群名：{group_name or '微信群'}）"
    )
    context_lines = [chat_header]
    if task_hint:
        context_lines.append(f"【任务名称】{task_hint}")
    if user_intent:
        context_lines.append(f"【用户的原始需求 / 意图】\n{user_intent.strip()[:1200]}")
    context_lines.append(f"【表达倾向】{style_note}")
    prompt = (
        "\n".join(context_lines)
        + f"\n\n【已整理出的原始素材 / 内容】\n{clean_fallback[:4500]}\n\n"
        "请综合理解以上素材、会话类型与用户需求，直接写出最终要发到微信的正文（纯文本，严禁 JSON 和 Markdown）："
    )
    run_cfg = dict(llm_cfg)
    run_cfg["temperature"] = 0.65 if style in ("human", "friendly") else 0.45
    protocol = (run_cfg.get("protocol") or "openai").strip().lower()
    try:
        if protocol == "gemini":
            raw = llm_client._call_gemini_native(
                run_cfg, HUMANIZE_WECHAT_PROMPT, [{"role": "user", "content": prompt}], max_tokens=700, timeout=35
            )
        else:
            raw = llm_client._call_openai_compat(
                run_cfg,
                [{"role": "system", "content": HUMANIZE_WECHAT_PROMPT}, {"role": "user", "content": prompt}],
                max_tokens=700,
                timeout=35,
            )
        polished = format_for_wechat(raw)
        return polished or clean_fallback
    except Exception as exc:
        app_logger.get_logger().warning("humanize_for_wechat fallback err=%s", str(exc)[:160])
        return clean_fallback


def deliver_to_wechat(
    group_name: str,
    text: str,
    mode: str = "fill",
    hwnd: int = 0,
    timeout: int = 12,
) -> dict:
    """Safely fill or send a message in a verified WeChat 4.x group window using UIA + Clipboard."""
    clean_text = agent_engine.unwrap_json_answer(text or "").strip()
    if not clean_text:
        return {"ok": False, "error": "消息内容不能为空"}
    if not (group_name or "").strip():
        return {"ok": False, "error": "未指定目标微信群"}
    if mode not in ("fill", "send"):
        mode = "fill"

    script = _bundle_dir() / "wechat_sender.ps1"
    if not script.exists():
        return {"ok": False, "error": "缺少发送组件 wechat_sender.ps1"}

    g_b64 = base64.b64encode(group_name.encode("utf-8")).decode("ascii")
    t_b64 = base64.b64encode(clean_text.encode("utf-8")).decode("ascii")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmd = [
        "powershell",
        "-STA",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-GroupNameB64",
        g_b64,
        "-TextB64",
        t_b64,
        "-Mode",
        mode,
        "-Hwnd",
        str(int(hwnd or 0)),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            err_msg = proc.stderr.strip() or f"执行失败（退出码 {proc.returncode}）"
            app_logger.get_logger().warning("wechat_sender failed rc=%s err=%s", proc.returncode, err_msg[:220])
            return {"ok": False, "error": err_msg[:200]}
        out = proc.stdout.strip()
        if not out:
            return {"ok": False, "error": "微信发送组件未返回结果"}
        res = json.loads(out.splitlines()[-1])
        if not res.get("ok"):
            err_map = {
                "wechat_closed": "电脑微信未打开，请先打开微信。",
                "window_not_open": f"未找到「{group_name}」已打开的微信窗口，请先点开该群或双击弹出小窗。",
                "focus_failed": "未能将微信群窗口切到前台，为防发错群已自动取消。",
                "focus_lost_before_paste": "粘贴前窗口焦点被切走，为防发错群已取消。",
                "focus_lost_before_send": "发送前窗口焦点被切走，文本已保留在输入框，请手动确认发送。",
                "chat_list_not_found": "未定位到微信 4.x 聊天区域，请确认微信版本为 4.0+。",
            }
            code = str(res.get("error") or "unknown")
            app_logger.get_logger().warning("wechat_sender aborted mode=%s code=%s", mode, code)
            return {"ok": False, "error": err_map.get(code, f"操作未完成：{code}"), "error_code": code}

        app_logger.get_logger().info(
            "wechat_sender success mode=%s hwnd=%s used_send_btn=%s chars=%d",
            mode, res.get("hwnd"), res.get("used_send_btn"), len(clean_text),
        )
        return res
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "操作微信窗口超时，请重试。"}
    except Exception as exc:
        app_logger.get_logger().exception("wechat_sender exception")
        return {"ok": False, "error": f"微信操作异常：{exc}"}


class ReplyManager:
    """Manages per-group reply rules, AI draft generation, guarded auto-send queue & audit history."""

    def __init__(
        self,
        data_root: Path,
        load_config_fn: Callable[[], dict],
        get_store_fn: Callable,
        cloak_mgr,
        stop_event: threading.Event,
        kb_mgr=None,
    ) -> None:
        self.data_root = data_root
        self.load_config = load_config_fn
        self.get_store = get_store_fn
        self.cloak = cloak_mgr
        self.stop_event = stop_event
        self.kb = kb_mgr

        self.rules_file = data_root / "reply_rules.json"
        self.drafts_file = data_root / "reply_drafts.json"
        self.lock = threading.RLock()
        self.auto_paused = False
        self._last_rule_fire: dict[str, float] = {}
        self._drafting_keys: set[str] = set()
        self._started_at = time.time()

    def _now_iso(self) -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def load_rules(self) -> list[dict]:
        if not self.rules_file.exists():
            return []
        try:
            data = json.loads(self.rules_file.read_text(encoding="utf-8-sig"))
            return [normalize_bot_rule(r) for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def save_rules(self, rules: list[dict]) -> None:
        self.data_root.mkdir(parents=True, exist_ok=True)
        tmp = self.rules_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.rules_file)

    def load_drafts(self) -> list[dict]:
        if not self.drafts_file.exists():
            return []
        try:
            data = json.loads(self.drafts_file.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def save_drafts(self, drafts: list[dict]) -> None:
        self.data_root.mkdir(parents=True, exist_ok=True)
        tmp = self.drafts_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(drafts[:80], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.drafts_file)

    def upsert_rule(self, payload: dict) -> dict:
        with self.lock:
            rules = self.load_rules()
            rid = str(payload.get("id") or "").strip() or ("bot_" + uuid.uuid4().hex[:8])
            existing = next((r for r in rules if r.get("id") == rid), None)
            merged = dict(payload)
            merged["id"] = rid
            merged["created_at"] = existing.get("created_at", self._now_iso()) if existing else self._now_iso()
            item = normalize_bot_rule(merged)

            if existing:
                rules = [item if r.get("id") == rid else r for r in rules]
            else:
                rules.insert(0, item)
            self.save_rules(rules)
            app_logger.get_logger().info(
                "reply bot saved id=%s groups=%d trig=%s docs=%d qas=%d mode=%s enabled=%s",
                rid, len(item["group_ids"]), item["trigger_kind"], len(item["kb_doc_ids"]),
                len(item["kb_qa_ids"]), item["send_mode"], item["enabled"],
            )
            return item

    def delete_rule(self, rid: str) -> None:
        with self.lock:
            self.save_rules([r for r in self.load_rules() if r.get("id") != rid])

    def toggle_rule(self, rid: str) -> dict | None:
        with self.lock:
            rules = self.load_rules()
            target = None
            for r in rules:
                if r.get("id") == rid:
                    r["enabled"] = not bool(r.get("enabled", True))
                    target = r
                    break
            if target:
                self.save_rules(rules)
            return target

    def set_auto_paused(self, paused: bool) -> bool:
        with self.lock:
            self.auto_paused = bool(paused)
            if self.auto_paused:
                # Immediately cancel any pending auto-send countdowns back to manual 'pending'
                drafts = self.load_drafts()
                changed = False
                for d in drafts:
                    if d.get("status") == "auto_countdown":
                        d["status"] = "pending"
                        d["auto_send_at"] = 0
                        changed = True
                if changed:
                    self.save_drafts(drafts)
            app_logger.get_logger().info("reply auto_paused=%s", self.auto_paused)
            return self.auto_paused

    def _today_sent_count_for_rule(self, rid: str) -> int:
        today_prefix = datetime.now().astimezone().strftime("%Y-%m-%d")
        return sum(
            1
            for d in self.load_drafts()
            if d.get("rule_id") == rid
            and d.get("status") in ("sent", "auto_sent")
            and str(d.get("sent_at") or "").startswith(today_prefix)
        )

    def _stage0_match(self, bot: dict, msg: dict, ignore_enabled: bool = False) -> tuple[bool, str, str]:
        """Fast 0-token local trigger gate. Returns (passed, match_label, skip_reason)."""
        if not ignore_enabled and not bot.get("enabled", True):
            return False, "", "机器人已停用"
        kind = msg.get("kind", "text")
        if kind in ("time", "system"):
            return False, "", "系统/时间消息自动跳过"
        sender = (msg.get("sender") or "").strip()
        if sender == "我":
            return False, "", "忽略我本人发言，防自问自答"
        text = (msg.get("text") or "").strip()
        if not text:
            return False, "", "空消息跳过"

        trig = bot.get("trigger_kind") or "smart_intent"
        low = text.lower()
        keywords = [str(k).strip() for k in (bot.get("keywords") or []) if str(k).strip()]

        def _hit_kw() -> str:
            for kw in keywords:
                kl = kw.lower()
                if kl in low or (not kl.startswith("@") and f"@{kl}" in low):
                    return kw
            return ""

        if trig == "full_semantic":
            return True, _hit_kw() or "全量 AI 语义判读", ""
        if trig == "keywords":
            hit = _hit_kw()
            if hit:
                return True, hit, ""
            return False, "", "未命中触发词或 @称呼"

        # smart_intent: filter out noise/filler locally (~80% token savings), forward meaningful queries to AI
        hit = _hit_kw()
        if hit:
            return True, f"命中「{hit}」", ""
        if _SMART_NOISE_RE.match(text):
            return False, "", "本地初筛过滤寒暄/确认水话（省 Token）"
        if len(text) < 4 and not _SMART_QUESTION_RE.search(text):
            return False, "", "短句非提问，本地初筛跳过"
        return True, "智能语义初筛", ""

    def _evaluate_bot_turn(
        self,
        bot: dict,
        group_name: str,
        trigger_msg: dict,
        match_label: str,
        recent_msgs: list[dict],
        ledgers: list[dict],
        llm_cfg: dict,
        chat_type: str = "group",
    ) -> dict:
        """Stage 1: Local 3-source KB retrieval -> 1 guarded structured LLM decision -> Grounding wall."""
        t0 = time.monotonic()
        trig_text = str(trigger_msg.get("text") or "").strip()
        is_direct = (chat_type == "direct")
        sender_lbl = str(trigger_msg.get("sender") or (group_name if is_direct else "对方")).strip()

        # Enrich KB query with last 1 preceding message for short follow-ups ("那质保多久？")
        prev_tail = " ".join(
            str(m.get("text") or "").strip()[:60]
            for m in recent_msgs[-3:]
            if m.get("text") and m.get("text") != trig_text
        )
        kb_query = f"{trig_text} {prev_tail}".strip() if len(trig_text) < 16 else trig_text

        kb_hits: list[dict] = []
        if self.kb:
            kb_hits = self.kb.retrieve(
                query=kb_query,
                doc_ids=bot.get("kb_doc_ids") or [],
                qa_ids=bot.get("kb_qa_ids") or [],
                ledgers=ledgers if bot.get("use_ledgers", True) else [],
                max_chars=2600,
                top_k=6,
            )

        kb_block = "（未检索到直接相关的知识库或台账条目）"
        if kb_hits:
            kb_block = "\n\n".join(
                f"[{h['id']}]（来源：{h['source']}）\n{h['text']}"
                for h in kb_hits
            )

        transcript = llm_client.format_chat_transcript(recent_msgs[-30:]) if recent_msgs else "（暂无更早聊天记录）"
        tone_map = {
            "natural": "自然真人微信口吻（像真人拿手机直接打字，简洁接地气，绝不端架子）",
            "professional": "专业严谨顾问口吻（数据准确、逻辑清晰、礼貌稳重）",
            "warm": "亲切热情口吻（友好有温度、清爽不油腻）",
            "concise": "极简干练口吻（1~2 句直给结论，零废话）",
        }
        tone_desc = tone_map.get(bot.get("tone_style") or "natural", tone_map["natural"])
        trig_desc_map = {
            "keywords": "关键词/@触发（重点回应对方提问，若属误触可不回）",
            "smart_intent": (
                "智能语义门控（当前是 1 对 1 私聊，对方发来的有效消息都是直接对你说的，非纯水话且在职责/依据内请自然回复）"
                if is_direct
                else "智能语义门控（当前是多人微信群，请自主判断是否属于本机器人职责且值得回复，闲聊/已答过的设 should_reply=false）"
            ),
            "full_semantic": (
                "全量 AI 语义判断（1 对 1 私聊场景，请结合上下文自然判断是否需要接话回复）"
                if is_direct
                else "全量 AI 语义判断（多人微信群场景，只有真正需要本机器人出场时才设 should_reply=true，其余静默）"
            ),
        }

        has_kb_configured = bool((bot.get("kb_doc_ids") or []) or (bot.get("kb_qa_ids") or []))
        strict_note = (
            "严格依据模式已开启：涉及产品参数、价格、证号、库存、政策或交期时，必须以【知识库/台账参考资料】或【最近聊天记录】为准；查无依据时将 confidence 设为 low，绝不编造。"
            if bot.get("strict_grounding", True)
            else "开放辅助模式：优先参考知识库与聊天记录，日常礼貌回应或通用沟通可自然发挥，但仍不编造具体价格与硬承诺。"
        )
        chat_ctx_line = (
            f"【当前会话类型】1 对 1 私聊（仅「我」与「{group_name or sender_lbl}」两人对话。请以「我」或顾问直接与对方 1 对 1 交流，严禁使用“群管家/各位/大家/群里/群友”等词！）"
            if is_direct
            else f"【当前会话类型】多人微信群（群名：{group_name or '微信群'}）"
        )

        user_prompt = (
            f"{chat_ctx_line}\n"
            f"【机器人身份】{bot.get('avatar', '🤖')} {bot.get('name', '智能助手')}"
            + (f"（{bot['bio']}）" if bot.get("bio") else "")
            + f"\n【角色设定 / 基础提示词】\n{bot.get('persona') or '结合知识库与聊天记录，自然准确地回复对方。'}\n"
            + (f"【禁答红线】\n{bot['boundaries']}\n" if bot.get("boundaries") else "")
            + f"【语气风格】{tone_desc}\n"
            + f"【触发模式】{trig_desc_map.get(bot.get('trigger_kind', 'smart_intent'), '')}（本次初筛：{match_label}）\n"
            + f"【事实依据约束】{strict_note}\n\n"
            + f"【知识库与台账检索结果（共命中 {len(kb_hits)} 条）】\n{kb_block}\n\n"
            + f"【最近聊天上下文】\n{transcript}\n\n"
            + f"【当前触发消息】\n{sender_lbl}：{trig_text}\n\n"
            + "请严格输出 JSON 决策对象："
        )

        run_cfg = dict(llm_cfg)
        run_cfg["temperature"] = 0.35
        protocol = (run_cfg.get("protocol") or "openai").strip().lower()
        if protocol == "gemini":
            raw = llm_client._call_gemini_native(
                run_cfg, BOT_DECISION_SYSTEM_PROMPT, [{"role": "user", "content": user_prompt}], max_tokens=480, timeout=40
            )
        else:
            raw = llm_client._call_openai_compat(
                run_cfg,
                [{"role": "system", "content": BOT_DECISION_SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}],
                max_tokens=480,
                timeout=40,
            )

        dec = _parse_bot_decision_json(raw)
        elapsed_ms = int((time.monotonic() - t0) * 1000)

        hit_by_id = {h["id"]: h for h in kb_hits}
        cited_kb = [
            {"id": h["id"], "kind": h["kind"], "source": h["source"], "snippet": h["snippet"]}
            for cid in dec["cited_ids"]
            if (h := hit_by_id.get(cid))
        ]
        # If model forgot cited_ids while replying with top Q&A/doc match, still surface top hit cleanly
        if dec["should_reply"] and not cited_kb and kb_hits and kb_hits[0]["score"] >= 1.2:
            h0 = kb_hits[0]
            cited_kb = [{"id": h0["id"], "kind": h0["kind"], "source": h0["source"], "snippet": h0["snippet"]}]

        # Hard Grounding & Fallback Safety Wall
        fallback_policy = bot.get("fallback_policy") or "silent"
        low_conf = (dec["confidence"] == "low") or bool(_LOW_CONF_TEXT_RE.search(dec["reply"] or ""))
        if bot.get("strict_grounding", True) and has_kb_configured and not kb_hits and low_conf:
            low_conf = True

        should_reply = dec["should_reply"] and bool(dec["reply"])
        force_confirm = False
        fallback_triggered = False
        fallback_action = ""

        if low_conf and (should_reply or dec["confidence"] == "low"):
            fallback_triggered = True
            if fallback_policy == "silent":
                should_reply = False
                fallback_action = "silent"
                if not dec["reason"]:
                    dec["reason"] = "知识库与群聊查无充分依据，已按兜底策略静默不回复"
            else:
                fallback_action = "force_confirm"
                force_confirm = True
                if not dec["reply"]:
                    should_reply = False

        return {
            "ok": True,
            "stage0_passed": True,
            "match_label": match_label,
            "should_reply": should_reply,
            "confidence": "low" if low_conf else dec["confidence"],
            "reason": dec["reason"] or ("命中知识与上下文" if should_reply else "无需回复"),
            "reply": dec["reply"] if should_reply else "",
            "cited_kb": cited_kb,
            "kb_hits": [{"id": h["id"], "kind": h["kind"], "source": h["source"], "snippet": h["snippet"], "score": h["score"]} for h in kb_hits],
            "force_confirm": force_confirm,
            "fallback_triggered": fallback_triggered,
            "fallback_action": fallback_action,
            "elapsed_ms": elapsed_ms,
        }

    def _detect_chat_type(self, store) -> str:
        if store is None:
            return "group"
        fn = getattr(store, "_is_direct_chat", None)
        if callable(fn) and fn():
            return "direct"
        # Heuristic fallback when window is closed: if cached messages only have <= 1 distinct non-self avatar/sender
        if not (getattr(store, "member_count", "") or "").strip():
            other_senders = {
                (m.get("sender") or "").strip()
                for m in (getattr(store, "messages", None) or [])[-50:]
                if m.get("kind") not in ("time", "system") and (m.get("sender") or "").strip() not in ("", "我")
            }
            if len(other_senders) <= 1 and (getattr(store, "messages", None) or []):
                wt = (getattr(store, "window_title", "") or "").strip()
                if not wt or (other_senders and wt in other_senders):
                    return "direct"
        return "group"

    def test_bot(self, bot_payload: dict, sim_sender: str, sim_text: str, group_id: str = "", chat_type: str = "auto") -> dict:
        """Stateless Sandbox Simulator: evaluate an unsaved or saved Bot config without touching WeChat or cooldowns."""
        bot = normalize_bot_rule(bot_payload or {})
        cfg = self.load_config()
        gid = group_id or (bot["group_ids"][0] if bot["group_ids"] else "")
        grp = next((g for g in (cfg.get("groups") or []) if g.get("id") == gid), None)
        store = self.get_store(gid) if gid else None

        eff_chat_type = chat_type if chat_type in ("direct", "group") else self._detect_chat_type(store)
        default_sender = (grp["name"] if (eff_chat_type == "direct" and grp) else ("对方" if eff_chat_type == "direct" else "群友小张"))
        msg = {"kind": "text", "sender": (sim_sender or default_sender).strip(), "text": (sim_text or "").strip()}
        passed, match_label, skip_reason = self._stage0_match(bot, msg, ignore_enabled=True)
        if not passed:
            return {
                "ok": True,
                "stage0_passed": False,
                "match_label": "",
                "chat_type": eff_chat_type,
                "should_reply": False,
                "confidence": "high",
                "reason": skip_reason,
                "reply": "",
                "cited_kb": [],
                "kb_hits": [],
                "fallback_triggered": False,
                "fallback_action": "",
                "elapsed_ms": 0,
            }

        llm_cfg = dict(cfg.get("llm") or {})
        if not (llm_cfg.get("api_key") or "").strip():
            return {"ok": False, "error": "尚未配置 AI 密钥，请先在左下角「设置」中完成配置。"}

        gname = grp["name"] if grp else ("测试联系人" if eff_chat_type == "direct" else "模拟测试群")
        recent_msgs = store.messages[-20:] if store else []
        ledgers = store.load_ledgers() if store else []

        try:
            out = self._evaluate_bot_turn(bot, gname, msg, match_label, recent_msgs, ledgers, llm_cfg, chat_type=eff_chat_type)
            out["chat_type"] = eff_chat_type
            return out
        except Exception as exc:
            return {"ok": False, "error": f"试聊调用失败：{exc}"}

    def on_new_messages(self, group_id: str, group_name: str, new_msgs: list[dict]) -> None:
        """Called by GroupStore.ingest when brand-new live messages arrive."""
        if not new_msgs:
            return
        # Ignore startup catch-up burst during first 5 seconds of app boot
        if time.time() - self._started_at < 5.0:
            return

        bots = [
            r for r in self.load_rules()
            if r.get("enabled", True) and group_id in get_item_group_ids(r)
        ]
        if not bots:
            return

        now = time.time()
        for msg in new_msgs[-3:]:
            for bot in bots:
                passed, match_label, _ = self._stage0_match(bot, msg)
                if not passed:
                    continue
                rid = bot["id"]
                cool_key = f"{rid}:{group_id}"
                last_t = self._last_rule_fire.get(cool_key, 0.0)
                raw_cd = bot.get("cooldown_sec")
                cooldown = max(0, int(60 if raw_cd is None else raw_cd))
                if cooldown > 0 and now - last_t < cooldown:
                    continue
                dedupe_key = f"{rid}|{group_id}|{msg.get('sender','')}|{msg.get('text','')[:40]}"
                with self.lock:
                    if dedupe_key in self._drafting_keys:
                        continue
                    self._drafting_keys.add(dedupe_key)

                threading.Thread(
                    target=self._generate_draft_bg,
                    args=(bot, group_id, group_name, dict(msg), match_label, dedupe_key),
                    daemon=True,
                ).start()
                break  # at most 1 bot per message

    def _generate_draft_bg(
        self,
        rule: dict,
        group_id: str,
        group_name: str,
        trigger_msg: dict,
        matched_kw: str,
        dedupe_key: str,
    ) -> None:
        try:
            cfg = self.load_config()
            llm_cfg = dict(cfg.get("llm") or {})
            if not (llm_cfg.get("api_key") or "").strip():
                return
            store = self.get_store(group_id)
            if not store:
                return
            bot = normalize_bot_rule(rule)
            recent_msgs = store.messages[-30:]
            ledgers = store.load_ledgers()
            chat_type = self._detect_chat_type(store)
            sender_lbl = trigger_msg.get("sender") or (group_name if chat_type == "direct" else "群成员")

            ev = self._evaluate_bot_turn(bot, group_name, trigger_msg, matched_kw, recent_msgs, ledgers, llm_cfg, chat_type=chat_type)
            if not ev.get("should_reply") or not ev.get("reply"):
                app_logger.get_logger().info(
                    "reply bot skipped bot=%s group_id=%s fallback=%s reason=%s",
                    bot["id"], group_id, ev.get("fallback_action") or "none", (ev.get("reason") or "")[:80],
                )
                return

            # Stamp cooldown ONLY when the bot actually produces a reply (silent skips never block the next real question)
            with self.lock:
                self._last_rule_fire[f"{bot['id']}:{group_id}"] = time.time()

            draft_text = ev["reply"]
            did = "drf_" + uuid.uuid4().hex[:8]
            want_auto = (
                bot.get("send_mode") == "auto"
                and not ev.get("force_confirm")
                and not self.auto_paused
                and self._today_sent_count_for_rule(bot["id"]) < int(bot.get("daily_cap") or 15)
            )
            auto_send_at = (time.time() + 10.0) if want_auto else 0.0
            entry = {
                "id": did,
                "rule_id": bot["id"],
                "rule_name": bot.get("name", "智能机器人"),
                "bot_avatar": bot.get("avatar", "🤖"),
                "group_id": group_id,
                "group_name": group_name,
                "trigger_sender": sender_lbl,
                "trigger_text": str(trigger_msg.get("text") or "")[:180],
                "matched_keyword": matched_kw,
                "confidence": ev.get("confidence", "high"),
                "reason": ev.get("reason", ""),
                "cited_kb": ev.get("cited_kb") or [],
                "fallback_action": ev.get("fallback_action", ""),
                "draft_text": draft_text,
                "status": "auto_countdown" if want_auto else "pending",
                "auto_send_at": auto_send_at,
                "created_at": self._now_iso(),
                "sent_at": "",
                "error": "",
                "elapsed_ms": int(ev.get("elapsed_ms") or 0),
            }
            with self.lock:
                drafts = self.load_drafts()
                drafts.insert(0, entry)
                self.save_drafts(drafts)

            app_logger.get_logger().info(
                "reply draft generated id=%s group_id=%s bot=%s conf=%s cited=%d auto=%s elapsed_ms=%d",
                did, group_id, bot["id"], entry["confidence"], len(entry["cited_kb"]), want_auto, entry["elapsed_ms"],
            )
            if bool((cfg.get("settings") or {}).get("notify_enabled", True)):
                title = f"{bot.get('avatar', '🤖')} {bot.get('name', '智能机器人')} · {group_name}"
                body = f"回 {sender_lbl}：{draft_text[:46]}"
                scheduler.send_desktop_toast(title, body)
        except Exception as exc:
            app_logger.get_logger().warning("reply draft generation failed rule=%s err=%s", rule.get("id"), str(exc)[:180])
        finally:
            with self.lock:
                self._drafting_keys.discard(dedupe_key)

    def create_manual_draft(
        self,
        group_id: str,
        group_name: str,
        source_text: str,
        tone: str = "human",
        user_intent: str = "",
        chat_type: str = "auto",
    ) -> dict:
        """Create or refine a natural WeChat-ready reply draft aligned with the user's intent and chat type."""
        if tone == "clean":
            return {"ok": True, "text": format_for_wechat(source_text)}

        cfg = self.load_config()
        llm_cfg = dict(cfg.get("llm") or {})
        if not (llm_cfg.get("api_key") or "").strip():
            return {"ok": True, "text": format_for_wechat(source_text)}

        store = self.get_store(group_id) if group_id else None
        eff_type = chat_type if chat_type in ("direct", "group") else self._detect_chat_type(store)
        style = tone if tone in ("human", "short", "table_list", "formal", "friendly") else "human"
        polished = humanize_for_wechat(
            llm_cfg,
            group_name,
            source_text,
            style=style,
            user_intent=user_intent,
            chat_type=eff_type,
        )
        return {"ok": True, "text": polished}

    def execute_send_or_fill_multi(
        self,
        targets: list[tuple[str, str]],
        text: str,
        mode: str = "fill",
        draft_id: str = "",
    ) -> dict:
        """Safely fill or send a message across one or multiple verified WeChat group windows."""
        if not targets:
            return {"ok": False, "error": "请至少选择一个目标微信群"}
        if len(targets) == 1:
            gid, gname = targets[0]
            return self.execute_send_or_fill(
                group_id=gid,
                group_name=gname,
                text=text,
                mode=mode,
                draft_id=draft_id,
                is_auto=False,
            )

        clean_text = format_for_wechat(text)
        if not clean_text:
            return {"ok": False, "error": "消息内容不能为空"}

        succeeded: list[str] = []
        failed: list[dict] = []
        for idx, (gid, gname) in enumerate(targets):
            if idx > 0:
                time.sleep(0.38)
            r = self.execute_send_or_fill(
                group_id=gid,
                group_name=gname,
                text=clean_text,
                mode=mode,
                draft_id=draft_id if idx == 0 else "",
                is_auto=False,
            )
            if r.get("ok"):
                succeeded.append(r.get("title") or gname)
            else:
                failed.append({"group_id": gid, "group_name": gname, "error": r.get("error") or "失败"})

        if not failed:
            return {
                "ok": True,
                "sent_count": len(succeeded),
                "total": len(targets),
                "succeeded": succeeded,
                "failed": [],
                "title": "、".join(succeeded),
            }
        fail_desc = "；".join(f"{f['group_name']}（{f['error']}）" for f in failed[:2])
        if len(failed) > 2:
            fail_desc += f" 等 {len(failed)} 个群"
        err_msg = (
            f"成功 {len(succeeded)}/{len(targets)} 个群，失败：{fail_desc}"
            if succeeded
            else f"发送失败：{fail_desc}"
        )
        return {
            "ok": False,
            "partial": len(succeeded) > 0,
            "sent_count": len(succeeded),
            "total": len(targets),
            "succeeded": succeeded,
            "failed": failed,
            "title": "、".join(succeeded),
            "error": err_msg,
        }

    def execute_send_or_fill(
        self,
        group_id: str,
        group_name: str,
        text: str,
        mode: str = "fill",
        draft_id: str = "",
        is_auto: bool = False,
    ) -> dict:
        """Summon group window if cloaked, verify title, fill or send message, and record status."""
        cfg = self.load_config()
        auto_recloak = bool((cfg.get("settings") or {}).get("auto_recloak_on_blur", True))
        hwnd = 0
        rec = self.cloak.records.get(group_id) if self.cloak else None
        if rec and rec.get("hwnd"):
            hwnd = int(rec["hwnd"])
            if rec.get("status") == "cloaked":
                self.cloak.summon_group(group_id, auto_recloak=auto_recloak)
                time.sleep(0.22)

        res = deliver_to_wechat(group_name=group_name, text=text, mode=mode, hwnd=hwnd)

        # If this was an auto-send from a cloaked window, immediately re-cloak so it never lingers on desktop
        if is_auto and res.get("ok") and rec and auto_recloak:
            time.sleep(0.18)
            self.cloak.cloak_group(group_id)

        if draft_id:
            with self.lock:
                drafts = self.load_drafts()
                for d in drafts:
                    if d.get("id") == draft_id:
                        d["draft_text"] = text
                        d["auto_send_at"] = 0
                        if res.get("ok"):
                            if mode == "send":
                                d["status"] = "auto_sent" if is_auto else "sent"
                                d["sent_at"] = self._now_iso()
                            else:
                                d["status"] = "filled"
                                d["sent_at"] = self._now_iso()
                            d["error"] = ""
                        else:
                            d["status"] = "pending"
                            d["error"] = str(res.get("error") or "发送失败")
                        break
                self.save_drafts(drafts)
        elif res.get("ok") and mode == "send":
            # Record direct sends from chat into reply audit history too
            with self.lock:
                drafts = self.load_drafts()
                drafts.insert(0, {
                    "id": "drf_" + uuid.uuid4().hex[:8],
                    "rule_id": "",
                    "rule_name": "对话直发",
                    "group_id": group_id,
                    "group_name": group_name,
                    "trigger_sender": "手动发送",
                    "trigger_text": "",
                    "matched_keyword": "",
                    "draft_text": text,
                    "status": "sent",
                    "auto_send_at": 0,
                    "created_at": self._now_iso(),
                    "sent_at": self._now_iso(),
                    "error": "",
                    "elapsed_ms": 0,
                })
                self.save_drafts(drafts)
        return res

    def update_draft_status(self, draft_id: str, action: str, edited_text: str = "") -> dict | None:
        with self.lock:
            drafts = self.load_drafts()
            target = None
            for d in drafts:
                if d.get("id") == draft_id:
                    if edited_text:
                        d["draft_text"] = edited_text
                    if action == "dismiss":
                        d["status"] = "dismissed"
                        d["auto_send_at"] = 0
                    elif action == "cancel_auto":
                        d["status"] = "pending"
                        d["auto_send_at"] = 0
                    target = d
                    break
            if target:
                self.save_drafts(drafts)
            return target

    def clear_history(self) -> None:
        with self.lock:
            pending = [d for d in self.load_drafts() if d.get("status") in ("pending", "auto_countdown")]
            self.save_drafts(pending)

    def enqueue_scheduled_message(
        self,
        group_id: str,
        group_name: str,
        task_name: str,
        text: str,
        delivery: str = "draft",
        delay_offset_sec: float = 0.0,
    ) -> dict | None:
        """Enqueue a scheduled daily message or AI summary broadcast into the guarded WeChat delivery queue."""
        clean = format_for_wechat(text)
        if not clean:
            return None
        want_auto = (delivery == "auto_send") and (not self.auto_paused)
        did = "drf_" + uuid.uuid4().hex[:8]
        entry = {
            "id": did,
            "rule_id": "",
            "rule_name": f"定时发消息 · {task_name}",
            "group_id": group_id,
            "group_name": group_name,
            "trigger_sender": "定时计划",
            "trigger_text": f"按计划触发「{task_name}」",
            "matched_keyword": "每日定时发",
            "draft_text": clean,
            "status": "auto_countdown" if want_auto else "pending",
            "auto_send_at": (time.time() + 10.0 + max(0.0, float(delay_offset_sec or 0.0))) if want_auto else 0.0,
            "created_at": self._now_iso(),
            "sent_at": "",
            "error": "",
            "elapsed_ms": 0,
        }
        with self.lock:
            drafts = self.load_drafts()
            drafts.insert(0, entry)
            self.save_drafts(drafts)
        app_logger.get_logger().info(
            "scheduled message enqueued id=%s group_id=%s delivery=%s auto=%s chars=%d",
            did, group_id, delivery, want_auto, len(clean),
        )
        return entry

    def start(self) -> None:
        threading.Thread(target=self._countdown_loop, daemon=True, name="ReplyAutoQueue").start()

    def _countdown_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                if not self.auto_paused:
                    now = time.time()
                    due: list[dict] = []
                    with self.lock:
                        for d in self.load_drafts():
                            if d.get("status") == "auto_countdown" and float(d.get("auto_send_at") or 0) <= now:
                                due.append(dict(d))
                    for d in due:
                        self.execute_send_or_fill(
                            group_id=d.get("group_id", ""),
                            group_name=d.get("group_name", ""),
                            text=d.get("draft_text", ""),
                            mode="send",
                            draft_id=d["id"],
                            is_auto=True,
                        )
            except Exception:
                pass
            self.stop_event.wait(1.0)
