import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

PROVIDERS = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "badge": "推荐",
        "is_custom": False,
        "overseas": False,
        "protocol": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "key_url": "https://platform.deepseek.com/api_keys",
        "billing_url": "https://platform.deepseek.com/top_up",
    },
    {
        "id": "zhipu",
        "name": "智谱清言",
        "badge": "免费额度",
        "is_custom": False,
        "overseas": False,
        "protocol": "openai",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-plus"],
        "key_url": "https://open.bigmodel.cn/usercenter/apikeys",
        "billing_url": "https://open.bigmodel.cn/finance/overview",
    },
    {
        "id": "qwen",
        "name": "通义千问",
        "badge": "阿里云",
        "is_custom": False,
        "overseas": False,
        "protocol": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "key_url": "https://bailian.console.aliyun.com/?apiKey=1",
        "billing_url": "https://bailian.console.aliyun.com/",
    },
    {
        "id": "moonshot",
        "name": "Kimi",
        "badge": "月之暗面",
        "is_custom": False,
        "overseas": False,
        "protocol": "openai",
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k"],
        "key_url": "https://platform.moonshot.cn/console/api-keys",
        "billing_url": "https://platform.moonshot.cn/console/pay",
    },
    {
        "id": "doubao",
        "name": "豆包",
        "badge": "火山方舟",
        "is_custom": False,
        "overseas": False,
        "protocol": "openai",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-1-5-pro-32k-250115",
        "models": ["doubao-1-5-pro-32k-250115", "doubao-1-5-lite-32k-250115"],
        "key_url": "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey",
        "billing_url": "https://console.volcengine.com/finance/overview",
    },
    {
        "id": "custom",
        "name": "自定义",
        "badge": "通用接口",
        "is_custom": True,
        "overseas": False,
        "protocol": "openai",
        "base_url": "",
        "default_model": "",
        "models": [],
        "key_url": "",
        "billing_url": "",
    },
]

SYSTEM_PROMPT = """你是一位精准、克制的微信群聊信息分析助手。用户会就某个微信群的聊天记录向你提问或要求整理。

请严格遵守以下分析与输出原则：
1. **自动识别上下文关系与背景**：不要逐条复述流水账。主动串联前后消息的指代关系、事件来龙去脉、人物角色与因果逻辑；遇到多人接龙、补充、改口或推翻前文时，以**最新共识**为准并简要说明变化。
2. **统计类场景自动用表格渲染**：凡涉及统计、汇总、对比、分工、排期、报价/费用/AA账目、人数/房间分配、采购清单、接龙投票等具有多维结构的信息，**直接输出标准 Markdown 表格**（若适合汇总，请在最后一行加「合计」或「总计」行）。纯简单问答或无多维对比的普通通知，则用精简段落/要点即可，不要硬凑空表。
3. **精炼直给、忠于事实**：先给核心结论，再给表格或关键要点；严禁编造聊天记录中未出现的数字、人名、日期或结论。若聊天里包含「[图片]」「[语音]」等媒体占位且无文字说明，如实标注即可。
4. **自然承接多轮追问**：结合之前的问答历史回答追问，保持口径一致。"""


class LLMError(RuntimeError):
    def __init__(self, code: str, user_message: str, detail: str = "", action: str = "", action_url: str = "") -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.detail = detail
        self.action = action
        self.action_url = action_url

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "error_code": self.code,
            "error": self.user_message,
            "detail": self.detail,
            "action": self.action,
            "action_url": self.action_url,
        }


def normalize_provider_id(provider_id: str) -> str:
    pid = (provider_id or "").strip().lower()
    if pid in ("openai", "gemini", "openai_custom", "custom"):
        return "custom"
    if any(p["id"] == pid for p in PROVIDERS):
        return pid
    return "custom"


def get_provider(provider_id: str) -> dict | None:
    norm = normalize_provider_id(provider_id)
    return next((p for p in PROVIDERS if p["id"] == norm), None)


def mask_api_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}****{k[-4:]}"


def _classify_http_error(err: urllib.error.HTTPError, cfg: dict) -> LLMError:
    raw = ""
    msg = ""
    try:
        raw = err.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if isinstance(data, dict):
            e = data.get("error")
            if isinstance(e, dict) and e.get("message"):
                msg = str(e["message"])
            elif isinstance(e, str) and e:
                msg = e
            elif data.get("message"):
                msg = str(data["message"])
    except Exception:
        pass

    detail = f"HTTP {err.code}: {msg or raw.strip()[:220] or err.reason}"
    low = detail.lower()
    prov = get_provider(cfg.get("provider", "")) or {}
    billing_url = prov.get("billing_url", "")

    if err.code == 401 or "invalid_api_key" in low or "incorrect api key" in low or "authentication" in low or "api_key_invalid" in low:
        return LLMError("invalid_key", "API 密钥填错了或已失效，请核对后重试。", detail, action="edit_key")
    if err.code == 402 or "insufficient" in low or "balance" in low or "quota" in low or "credit" in low:
        return LLMError("no_balance", "当前账号余额或免费额度不足。", detail, action="recharge_or_free", action_url=billing_url)
    if err.code == 404 or "model_not_found" in low or "does not exist" in low:
        return LLMError("model_not_found", f"模型（{cfg.get('model', '')}）暂不可用或名称有误。", detail, action="edit_key")
    if err.code == 429 or "rate_limit" in low or "too many requests" in low:
        return LLMError("rate_limit", "接口当前繁忙，请稍等几秒后重试。", detail, action="retry")
    if err.code == 403:
        return LLMError("forbidden", "当前密钥无访问权限或接口地址受限。", detail, action="edit_key")
    return LLMError("http_error", f"模型服务返回异常（状态码 {err.code}）。", detail, action="retry")


def _classify_network_error(err: Exception, cfg: dict) -> LLMError:
    base = (cfg.get("base_url") or "").lower()
    detail = str(err)
    if "openai.com" in base or "googleapis.com" in base:
        return LLMError(
            "network_overseas",
            "连不上海外接口（通常需要代理网络），建议改用国内直连平台。",
            detail,
            action="switch_domestic",
        )
    return LLMError("network_error", "网络连接失败或超时，请检查网络和接口地址。", detail, action="retry")


def _call_openai_compat(cfg: dict, messages: list[dict], max_tokens: int | None, timeout: int) -> str:
    base = (cfg.get("base_url") or "").strip().rstrip("/")
    model = (cfg.get("model") or "").strip()
    api_key = (cfg.get("api_key") or "").strip()
    if not api_key:
        raise LLMError("missing_key", "请先填写 API 密钥。", action="edit_key")
    if not base:
        raise LLMError("missing_config", "请先填写接口地址（Base URL）。", action="edit_key")
    if not model:
        raise LLMError("missing_config", "请先填写模型名称。", action="edit_key")

    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    payload: dict = {"model": model, "messages": messages}
    temp = cfg.get("temperature")
    if temp is not None and "reasoner" not in model.lower():
        payload["temperature"] = float(temp)
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raise _classify_http_error(err, cfg) from None
    except (urllib.error.URLError, socket.timeout, TimeoutError) as err:
        raise _classify_network_error(err, cfg) from None

    choices = data.get("choices") or []
    if not choices:
        raise LLMError("empty_response", "模型未返回有效内容，请重试。", json.dumps(data, ensure_ascii=False)[:200], action="retry")
    msg = choices[0].get("message") or {}
    content = (msg.get("content") or "").strip()
    if not content and msg.get("reasoning_content"):
        content = str(msg["reasoning_content"]).strip()
    if not content:
        raise LLMError("empty_response", "模型返回了空白内容，请重试。", action="retry")
    return content


def _call_gemini_native(cfg: dict, system_prompt: str, turns: list[dict], max_tokens: int | None, timeout: int) -> str:
    base = (cfg.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
    model = (cfg.get("model") or "").strip()
    api_key = (cfg.get("api_key") or "").strip()
    if not api_key:
        raise LLMError("missing_key", "请先填写 API 密钥。", action="edit_key")
    if not model:
        raise LLMError("missing_config", "请先填写 Gemini 模型名称。", action="edit_key")

    model_path = model if model.startswith("models/") else f"models/{model}"
    url = f"{base}/{model_path}:generateContent?key={urllib.parse.quote(api_key, safe='')}"

    contents = []
    for t in turns:
        role = "model" if t["role"] == "assistant" else "user"
        c = t["content"]
        if isinstance(c, list):
            parts = []
            for item in c:
                if item.get("type") == "text":
                    parts.append({"text": item.get("text", "")})
                elif item.get("type") == "image_inline":
                    parts.append({"inlineData": {"mimeType": item.get("mime", "image/png"), "data": item.get("data", "")}})
            contents.append({"role": role, "parts": parts})
        else:
            contents.append({"role": role, "parts": [{"text": str(c)}]})
    payload: dict = {"contents": contents}
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    gen_cfg: dict = {}
    if cfg.get("temperature") is not None:
        gen_cfg["temperature"] = float(cfg["temperature"])
    if max_tokens is not None:
        gen_cfg["maxOutputTokens"] = max_tokens
    if gen_cfg:
        payload["generationConfig"] = gen_cfg

    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raise _classify_http_error(err, cfg) from None
    except (urllib.error.URLError, socket.timeout, TimeoutError) as err:
        raise _classify_network_error(err, cfg) from None

    candidates = data.get("candidates") or []
    if not candidates:
        raise LLMError("empty_response", "Gemini 未返回有效回答，请重试。", json.dumps(data, ensure_ascii=False)[:200], action="retry")
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict)).strip()
    if not text:
        raise LLMError("empty_response", "Gemini 返回内容为空，请重试。", action="retry")
    return text


def format_chat_transcript(messages: list[dict]) -> str:
    if not messages:
        return "（无记录）"
    lines = []
    for m in messages:
        d = str(m.get("captured_at", ""))[:10]
        t = (m.get("chat_time") or "").strip()
        ts_str = f"{d} {t}".strip() if t and not any(x in t for x in ("昨天", "前天", "年", "月", "星期", "周")) else (t or d)
        sender = (m.get("sender") or "").strip()
        kind = m.get("kind", "text")
        body = (m.get("text") or "").strip()
        if kind != "text" and not body.startswith("["):
            body = f"[{kind}] {body}"
        prefix = f"[{ts_str}] " if ts_str else ""
        head = f"{prefix}{sender}：{body}" if sender else f"{prefix}{body}"
        ocr_text = (m.get("ocr_text") or "").strip()
        extracted_text = (m.get("extracted_text") or "").strip()
        if ocr_text:
            head += f"\n  ↳ [图片识别文字]\n{ocr_text}"
        elif kind == "image":
            head += "（图片缩略图未识别出可读文字）"
        if extracted_text:
            fname = m.get("file_name") or body
            head += f"\n  ↳ [文件内容：{fname}]\n{extracted_text}"
        elif m.get("file_pending"):
            head += "（群文件尚未在电脑微信点击下载，暂无法读取正文）"
        lines.append(head)
    return "\n".join(lines)


def test_connection(cfg: dict) -> dict:
    protocol = (cfg.get("protocol") or "openai").strip().lower()
    t0 = time.time()
    if protocol == "gemini":
        reply = _call_gemini_native(cfg, "", [{"role": "user", "content": "请仅回复OK"}], max_tokens=64, timeout=25)
    else:
        reply = _call_openai_compat(cfg, [{"role": "user", "content": "请仅回复OK"}], max_tokens=64, timeout=25)
    elapsed_ms = int((time.time() - t0) * 1000)
    prov = get_provider(cfg.get("provider", ""))
    return {
        "ok": True,
        "reply": reply[:60],
        "elapsed_ms": elapsed_ms,
        "model": cfg.get("model", ""),
        "provider_name": prov["name"] if prov else "自定义",
    }


def chat_analyze(
    cfg: dict,
    group_name: str,
    scope_label: str,
    context_messages: list[dict],
    history: list[dict],
    question: str,
    attachments: list[dict] | None = None,
) -> dict:
    protocol = (cfg.get("protocol") or "openai").strip().lower()
    transcript = format_chat_transcript(context_messages)

    att_sections = []
    vision_images = []
    for att in attachments or []:
        name = att.get("name") or "附件"
        kind = att.get("kind") or "file"
        txt = (att.get("text") or "").strip()
        if kind == "image":
            if txt:
                att_sections.append(f"【附加图片：{name}（OCR识别文字）】\n{txt}")
            else:
                att_sections.append(f"【附加图片：{name}】")
            if att.get("data_b64"):
                vision_images.append({"mime": att.get("mime") or "image/png", "data": att["data_b64"]})
        else:
            att_sections.append(f"【附加文件：{name}】\n{txt or '（未提取到文字）'}")

    att_block = ("\n\n" + "\n\n".join(att_sections)) if att_sections else ""
    user_text = (
        f"【目标微信群】{group_name}\n"
        f"【聊天记录范围】{scope_label}（共 {len(context_messages)} 条）\n"
        f"【群聊记录原文】\n{transcript}{att_block}\n\n"
        f"【用户当前问题 / 整理要求】\n{question}"
    )

    recent_turns = [
        {"role": h["role"], "content": h["content"].strip()}
        for h in (history or [])[-8:]
        if h.get("role") in ("user", "assistant") and (h.get("content") or "").strip()
    ]

    t0 = time.time()
    if protocol == "gemini":
        if vision_images:
            parts = [{"type": "text", "text": user_text}] + [
                {"type": "image_inline", "mime": im["mime"], "data": im["data"]} for im in vision_images[:4]
            ]
            turns_mm = [*recent_turns, {"role": "user", "content": parts}]
            try:
                answer = _call_gemini_native(cfg, SYSTEM_PROMPT, turns_mm, max_tokens=None, timeout=90)
            except LLMError:
                answer = _call_gemini_native(cfg, SYSTEM_PROMPT, [*recent_turns, {"role": "user", "content": user_text}], max_tokens=None, timeout=90)
        else:
            answer = _call_gemini_native(cfg, SYSTEM_PROMPT, [*recent_turns, {"role": "user", "content": user_text}], max_tokens=None, timeout=90)
    else:
        if vision_images:
            mm_content = [{"type": "text", "text": user_text}] + [
                {"type": "image_url", "image_url": {"url": f"data:{im['mime']};base64,{im['data']}"}}
                for im in vision_images[:4]
            ]
            try:
                answer = _call_openai_compat(
                    cfg,
                    [{"role": "system", "content": SYSTEM_PROMPT}, *recent_turns, {"role": "user", "content": mm_content}],
                    max_tokens=None,
                    timeout=90,
                )
            except LLMError as exc:
                # Fallback gracefully to OCR text when user's selected model is text-only
                if exc.code in ("http_error", "model_not_found", "empty_response"):
                    answer = _call_openai_compat(
                        cfg,
                        [{"role": "system", "content": SYSTEM_PROMPT}, *recent_turns, {"role": "user", "content": user_text}],
                        max_tokens=None,
                        timeout=90,
                    )
                else:
                    raise
        else:
            answer = _call_openai_compat(
                cfg,
                [{"role": "system", "content": SYSTEM_PROMPT}, *recent_turns, {"role": "user", "content": user_text}],
                max_tokens=None,
                timeout=90,
            )

    elapsed_ms = int((time.time() - t0) * 1000)
    prov = get_provider(cfg.get("provider", ""))
    return {
        "answer": answer,
        "elapsed_ms": elapsed_ms,
        "model": cfg.get("model", ""),
        "provider_name": prov["name"] if prov else "自定义",
    }
