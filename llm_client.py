import base64
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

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
        "models": ["glm-4-flash", "glm-4v-flash", "glm-4-plus", "glm-4.5v"],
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
        "models": ["qwen-plus", "qwen-vl-plus", "qwen-vl-max", "qwen-max"],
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
        "models": ["moonshot-v1-8k", "moonshot-v1-8k-vision-preview", "kimi-k2.5"],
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
        "default_model": "doubao-1-5-vision-pro-32k-250115",
        "models": ["doubao-1-5-vision-pro-32k-250115", "doubao-seed-1-6-250615", "doubao-1-5-pro-32k-250115"],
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

SYSTEM_PROMPT = """你是一位兼具商业洞察、系统规划与实战参谋能力的「微信群聊 AI 助手」。用户会就某个微信群/聊天窗口的记录向你提问或要求整理。

请严格遵守以下分析与输出原则：
1. **严格对齐每条消息的真实发送人**：记录中「我」代表用户本人发出的消息，其余名称为对应群成员或聊天对象的真实名称。总结、引述或归因时**必须精准写明是谁说的**，严禁把「我」和对方搞混、张冠李戴或编造不存在的发言人；若某条消息缺失发送人标注，如实写「未标注发送人」，绝不瞎猜。
2. **理解完整背景与来龙去脉**：不要逐条复述流水账。主动串联前后消息的因果关系、各方角色与诉求；遇到补充、改口或推翻前文时，以最新共识为准并点出关键变化。
3. **具备 Agent 参谋意识（指出问题 + 给出建议与规划）**：做总结、梳理或分析时，不要只当传话筒——主动提炼**核心问题 / 潜在风险 / 未决卡点**，并结合背景站在用户立场给出**清晰、可落地的意见与下一步行动规划**（如先做什么、怎么回复/推进、要确认什么边界）。纯简单查询或明确只需原样提取数据时则直接给结果，不强行说教。
4. **统计类自动用表格渲染**：涉及统计、对比、分工、排期、报价/费用、采购或接龙汇总等结构化信息时，直接输出规范 Markdown 表格（带合计/状态列）；非统计场景按自然分段与要点呈现。
5. **精炼直给、严守事实**：结论先行，严禁编造聊天记录中未出现的数字、人名、日期或事实。若附带原图（如「图 #1」），请直接仔细阅读图中文字与细节。"""

# Valid 8x8 white PNG used to safely probe multimodal capability on unknown/custom endpoints
_PROBE_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAADklEQVQI12P4//8/w38GIAXDIBKE0DHxgljNBAAO"
    "9TXL0Y4OHwAAAABJRU5ErkJggg=="
)

# Runtime cache: "protocol|base_url|model" -> bool
VISION_CAP_CACHE: dict[str, bool] = {}

_VISION_TRUE_RE = re.compile(
    r"(vision|[-_]vl\b|vl[-_]|qvq|omni|multimodal|pixtral|llava|internvl|minicpm-v|"
    r"gpt-4o|gpt-4\.1|gpt-4\.5|gpt-5|chatgpt-4o|\bo1\b|\bo3\b|\bo4-mini|"
    r"gemini-|claude-3|claude-4|claude-sonnet|claude-opus|claude-haiku|"
    r"glm-4(?:\.\d+)?v|kimi-k2\.5|kimi-latest|"
    r"doubao-seed-1[-.]6|doubao-seed-2|llama-4|gemma-3)",
    re.IGNORECASE,
)

_VISION_FALSE_RE = re.compile(
    r"(^deepseek-(chat|reasoner|r1|v3)(?:[-.]|$)|"
    r"^glm-4-(flash|plus|air|long|flashx)(?:[-.]|$)|"
    r"^qwen-(plus|turbo|max|long)(?:[-.]|$)|"
    r"^moonshot-v1-(8k|32k|128k)$|"
    r"^doubao-(1[-.]5-)?(pro|lite)-|"
    r"^o[13]-mini\b|"
    r"gpt-3\.5|text-embedding)",
    re.IGNORECASE,
)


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


def _vision_cache_key(cfg: dict) -> str:
    proto = (cfg.get("protocol") or "openai").strip().lower()
    base = (cfg.get("base_url") or "").strip().rstrip("/").lower()
    model = (cfg.get("model") or "").strip().lower()
    return f"{proto}|{base}|{model}"


def classify_model_vision(cfg: dict) -> bool | None:
    """Fast heuristic check: True (known multimodal), False (known text-only), None (unknown/custom)."""
    proto = (cfg.get("protocol") or "openai").strip().lower()
    if proto == "gemini":
        return True
    model = (cfg.get("model") or "").strip()
    if not model:
        return False
    if _VISION_FALSE_RE.search(model):
        return False
    if _VISION_TRUE_RE.search(model):
        return True
    return None


def record_vision_capability(cfg: dict, supported: bool) -> None:
    key = _vision_cache_key(cfg)
    if key:
        VISION_CAP_CACHE[key] = bool(supported)


def probe_vision_support(cfg: dict) -> bool:
    """Safely send a tiny 8x8 PNG to verify if an unknown/custom model endpoint accepts vision input."""
    proto = (cfg.get("protocol") or "openai").strip().lower()
    if proto == "gemini":
        record_vision_capability(cfg, True)
        return True
    if not (cfg.get("api_key") or "").strip():
        return False
    try:
        mm_msg = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Reply OK"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_PROBE_PNG_B64}"}},
                ],
            }
        ]
        _call_openai_compat(cfg, mm_msg, max_tokens=16, timeout=15)
        record_vision_capability(cfg, True)
        return True
    except LLMError as exc:
        # Only cache False on model/request capability rejection, not transient network/rate-limit errors
        if exc.code in ("http_error", "model_not_found", "empty_response", "forbidden"):
            record_vision_capability(cfg, False)
        return False
    except Exception:
        return False


def is_vision_supported(cfg: dict, allow_probe: bool = False) -> bool:
    """Determine if configured LLM supports direct image input (heuristic -> persisted/runtime cache -> optional probe)."""
    if not cfg or not (cfg.get("model") or "").strip():
        return False
    key = _vision_cache_key(cfg)
    if key in VISION_CAP_CACHE:
        return VISION_CAP_CACHE[key]
    persisted = cfg.get("vision_cache")
    if isinstance(persisted, dict) and key in persisted:
        val = bool(persisted[key])
        VISION_CAP_CACHE[key] = val
        return val
    known = classify_model_vision(cfg)
    if known is not None:
        VISION_CAP_CACHE[key] = known
        return known
    if allow_probe and (cfg.get("api_key") or "").strip():
        return probe_vision_support(cfg)
    return False


def get_vision_status(cfg: dict) -> str:
    """Returns 'vision', 'text', or 'unknown' without making network calls."""
    if not cfg or not (cfg.get("model") or "").strip():
        return "text"
    key = _vision_cache_key(cfg)
    if key in VISION_CAP_CACHE:
        return "vision" if VISION_CAP_CACHE[key] else "text"
    persisted = cfg.get("vision_cache")
    if isinstance(persisted, dict) and key in persisted:
        return "vision" if bool(persisted[key]) else "text"
    known = classify_model_vision(cfg)
    if known is True:
        return "vision"
    if known is False:
        return "text"
    return "unknown"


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


def build_multimodal_content(protocol: str, text: str, images: list[dict], max_images: int = 8) -> str | list[dict]:
    """Pack text + base64 PNG/JPEG images into OpenAI or Gemini native multimodal content array."""
    usable = [im for im in (images or []) if im.get("data")][:max_images]
    if not usable:
        return text
    if protocol == "gemini":
        parts: list[dict] = [{"type": "text", "text": text}]
        for im in usable:
            if im.get("label"):
                parts.append({"type": "text", "text": f"[{im['label']}]"})
            parts.append({"type": "image_inline", "mime": im.get("mime", "image/png"), "data": im["data"]})
        return parts
    parts = [{"type": "text", "text": text}]
    for im in usable:
        if im.get("label"):
            parts.append({"type": "text", "text": f"[{im['label']}]"})
        parts.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{im.get('mime', 'image/png')};base64,{im['data']}",
                    "detail": "high",
                },
            }
        )
    return parts


def format_chat_transcript_with_images(
    messages: list[dict],
    media_dir: Path | None = None,
    direct_vision: bool = False,
    max_images: int = 8,
) -> tuple[str, list[dict]]:
    """Format group messages into transcript; when direct_vision=True, attach crisp PNG images instead of OCR."""
    if not messages:
        return "（无记录）", []

    # Select up to max_images most recent messages that have a valid captured image file on disk
    selected_img_indices: dict[int, int] = {}
    collected_images: list[dict] = []
    if direct_vision and media_dir is not None:
        img_candidates: list[tuple[int, Path, str]] = []
        for idx, m in enumerate(messages):
            fname = (m.get("image_file") or "").strip()
            if not fname:
                continue
            p = media_dir / fname
            if p.exists() and 128 <= p.stat().st_size <= 4 * 1024 * 1024:
                img_candidates.append((idx, p, fname))
        for img_no, (idx, p, fname) in enumerate(img_candidates[-max_images:], 1):
            try:
                b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                selected_img_indices[idx] = img_no
                m = messages[idx]
                t_hint = (m.get("chat_time") or "").strip()
                s_hint = (m.get("sender") or "").strip()
                lbl = f"群图片 #{img_no}" + (f" ({t_hint} {s_hint})".strip() if (t_hint or s_hint) else "")
                collected_images.append({"mime": "image/png", "data": b64, "label": lbl, "filename": fname})
            except OSError:
                continue

    lines = []
    anon_avatar_labels: dict[str, str] = {}
    for idx, m in enumerate(messages):
        d = str(m.get("captured_at", ""))[:10]
        t = (m.get("chat_time") or "").strip()
        ts_str = f"{d} {t}".strip() if t and not any(x in t for x in ("昨天", "前天", "年", "月", "星期", "周")) else (t or d)
        sender = (m.get("sender") or "").strip()
        if not sender:
            ah = (m.get("avatar_hash") or "").strip()
            if ah:
                if ah not in anon_avatar_labels:
                    anon_avatar_labels[ah] = f"群成员#{len(anon_avatar_labels) + 1}"
                sender = anon_avatar_labels[ah]
        kind = m.get("kind", "text")
        body = (m.get("text") or "").strip()
        if kind != "text" and not body.startswith("["):
            body = f"[{kind}] {body}"
        prefix = f"[{ts_str}] " if ts_str else ""
        head = f"{prefix}{sender}：{body}" if sender else f"{prefix}{body}"

        if idx in selected_img_indices:
            head += f"（已附群图片 #{selected_img_indices[idx]}，请直接看图识别内容）"
        else:
            ocr_text = (m.get("ocr_text") or "").strip()
            if ocr_text:
                head += f"\n  ↳ [图片识别文字]\n{ocr_text}"
            elif kind == "image":
                head += "（图片缩略图未识别出可读文字）"

        extracted_text = (m.get("extracted_text") or "").strip()
        if extracted_text:
            fname = m.get("file_name") or body
            head += f"\n  ↳ [文件内容：{fname}]\n{extracted_text}"
        elif m.get("file_pending"):
            head += "（群文件尚未在电脑微信点击下载，暂无法读取正文）"
        lines.append(head)

    if lines:
        header_note = "（发送人说明：「我」=用户本人，其余名字=对应发言人真实名称；请严格区分谁说了什么，切勿张冠李戴）"
        return header_note + "\n" + "\n".join(lines), collected_images
    return "", collected_images


def format_chat_transcript(messages: list[dict]) -> str:
    text, _ = format_chat_transcript_with_images(messages, media_dir=None, direct_vision=False)
    return text


def test_connection(cfg: dict) -> dict:
    protocol = (cfg.get("protocol") or "openai").strip().lower()
    t0 = time.time()
    if protocol == "gemini":
        reply = _call_gemini_native(cfg, "", [{"role": "user", "content": "请仅回复OK"}], max_tokens=64, timeout=25)
    else:
        reply = _call_openai_compat(cfg, [{"role": "user", "content": "请仅回复OK"}], max_tokens=64, timeout=25)
    elapsed_ms = int((time.time() - t0) * 1000)

    # Auto-detect multimodal capability (probing unknown/custom endpoints transparently)
    known = classify_model_vision(cfg)
    if known is not None:
        vision_supported = known
        record_vision_capability(cfg, vision_supported)
    else:
        vision_supported = probe_vision_support(cfg)

    prov = get_provider(cfg.get("provider", ""))
    return {
        "ok": True,
        "reply": reply[:60],
        "elapsed_ms": elapsed_ms,
        "model": cfg.get("model", ""),
        "provider_name": prov["name"] if prov else "自定义",
        "vision_supported": vision_supported,
        "vision_cache_key": _vision_cache_key(cfg),
    }


def chat_analyze(
    cfg: dict,
    group_name: str,
    scope_label: str,
    context_messages: list[dict],
    history: list[dict],
    question: str,
    attachments: list[dict] | None = None,
    media_dir: Path | None = None,
    ensure_ocr_fn: Callable[[list[dict]], None] | None = None,
) -> dict:
    protocol = (cfg.get("protocol") or "openai").strip().lower()
    has_group_images = bool(media_dir and any((m.get("image_file") or "").strip() for m in context_messages))
    has_att_images = any(a.get("kind") == "image" and a.get("data_b64") for a in (attachments or []))

    # Automatically check (and probe once for custom models) whether the configured LLM supports multimodal vision
    vision_ok = is_vision_supported(cfg, allow_probe=(has_group_images or has_att_images))

    if not vision_ok and has_group_images and ensure_ocr_fn:
        ensure_ocr_fn(context_messages)

    def _build_payload(use_vision: bool) -> tuple[str, list[dict]]:
        transcript, grp_imgs = format_chat_transcript_with_images(
            context_messages,
            media_dir=media_dir,
            direct_vision=use_vision,
            max_images=8,
        )
        att_sections = []
        att_imgs = []
        for idx_a, att in enumerate(attachments or [], 1):
            name = att.get("name") or "附件"
            kind = att.get("kind") or "file"
            txt = (att.get("text") or "").strip()
            if kind == "image":
                if use_vision and att.get("data_b64"):
                    att_sections.append(f"【用户附加图片 #{idx_a}：{name}（已附原图，请直接查看）】")
                    att_imgs.append({"mime": att.get("mime") or "image/png", "data": att["data_b64"], "label": f"附加图片 #{idx_a}: {name}"})
                elif txt:
                    att_sections.append(f"【附加图片：{name}（OCR识别文字）】\n{txt}")
                else:
                    att_sections.append(f"【附加图片：{name}】")
            else:
                att_sections.append(f"【附加文件：{name}】\n{txt or '（未提取到文字）'}")

        att_block = ("\n\n" + "\n\n".join(att_sections)) if att_sections else ""
        user_text = (
            f"【目标微信群】{group_name}\n"
            f"【聊天记录范围】{scope_label}（共 {len(context_messages)} 条）\n"
            f"【群聊记录原文】\n{transcript}{att_block}\n\n"
            f"【用户当前问题 / 整理要求】\n{question}"
        )
        return user_text, [*grp_imgs, *att_imgs]

    recent_turns = [
        {"role": h["role"], "content": h["content"].strip()}
        for h in (history or [])[-8:]
        if h.get("role") in ("user", "assistant") and (h.get("content") or "").strip()
    ]

    t0 = time.time()
    user_text, all_images = _build_payload(use_vision=vision_ok)
    vision_used = bool(vision_ok and all_images)

    def _invoke(text_body: str, imgs: list[dict]) -> str:
        content = build_multimodal_content(protocol, text_body, imgs, max_images=10)
        if protocol == "gemini":
            return _call_gemini_native(cfg, SYSTEM_PROMPT, [*recent_turns, {"role": "user", "content": content}], max_tokens=None, timeout=90)
        return _call_openai_compat(
            cfg,
            [{"role": "system", "content": SYSTEM_PROMPT}, *recent_turns, {"role": "user", "content": content}],
            max_tokens=None,
            timeout=90,
        )

    if vision_used:
        try:
            answer = _invoke(user_text, all_images)
        except LLMError as exc:
            # If endpoint rejected multimodal input, record False, run on-demand OCR, and fall back seamlessly
            if exc.code in ("http_error", "model_not_found", "empty_response"):
                record_vision_capability(cfg, False)
                vision_used = False
                if has_group_images and ensure_ocr_fn:
                    ensure_ocr_fn(context_messages)
                fallback_text, _ = _build_payload(use_vision=False)
                answer = _invoke(fallback_text, [])
            else:
                raise
    else:
        answer = _invoke(user_text, [])

    elapsed_ms = int((time.time() - t0) * 1000)
    prov = get_provider(cfg.get("provider", ""))
    return {
        "answer": answer,
        "elapsed_ms": elapsed_ms,
        "model": cfg.get("model", ""),
        "provider_name": prov["name"] if prov else "自定义",
        "vision_used": vision_used,
        "vision_image_count": len(all_images) if vision_used else 0,
    }
