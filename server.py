import atexit
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from datetime import date, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import agent_engine
import app_logger
import file_parser
import kb_engine
import llm_client
import reply_engine
import scheduler
import tray_icon
import window_cloak

APP_NAME = "WeChatGroupAI"
APP_VERSION = "2.4.1"

# Bundle directory (supports both source run and PyInstaller frozen exe)
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    BUNDLE_DIR = Path(sys._MEIPASS)
    _DEFAULT_DATA_ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
else:
    BUNDLE_DIR = Path(__file__).resolve().parent
    _DEFAULT_DATA_ROOT = BUNDLE_DIR / "user_data"

DATA_ROOT = Path(os.environ["WECHAT_GROUP_AI_DATA_DIR"]) if os.environ.get("WECHAT_GROUP_AI_DATA_DIR") else _DEFAULT_DATA_ROOT

CONFIG_TEMPLATE = BUNDLE_DIR / "config.example.json"
READER_SCRIPT = BUNDLE_DIR / "wechat_reader.ps1"
INDEX_HTML = BUNDLE_DIR / "index.html"
MANUAL_HTML = BUNDLE_DIR / "manual.html"
APP_ICON_PNG = BUNDLE_DIR / "app_icon.png"
APP_ICON_ICO = BUNDLE_DIR / "app.ico"

CONFIG_FILE = DATA_ROOT / "config.json"
GROUPS_DATA_DIR = DATA_ROOT / "groups"
MEDIA_DIR = DATA_ROOT / "media"
UPLOADS_DIR = DATA_ROOT / "uploads"
EXPORTS_DIR = DATA_ROOT / "exports"
EDGE_PROFILE_DIR = DATA_ROOT / "app_window_profile"
LOG = app_logger.init_logger(DATA_ROOT)

OCR_CACHE: dict[str, str] = {}
OCR_PENDING: set[str] = set()
AGENT_JOBS: dict[str, dict] = {}
AGENT_JOBS_LOCK = threading.RLock()
BACKFILL_RUNNING: set[str] = set()
AUTO_BACKFILLED: set[str] = set()

STATE_LOCK = threading.RLock()
SERVER_REF: ThreadingHTTPServer | None = None
TRAY_REF: tray_icon.TrayIconManager | None = None
STOP_EVENT = threading.Event()
BOOT_ID = uuid.uuid4().hex[:8]
APP_WIN_TITLE = "微信群 AI 助手"
APP_WIN_LOCK = threading.Lock()
APP_WINDOW_HWND = 0
_LAST_WIN_LAUNCH_AT = 0.0
_TRAY_FOLD_NOTIFIED = False
_SINGLE_MUTEX_HANDLE = 0

CN_NUM_MAP = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}
WEEKDAY_MAP = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_spaces(text: str) -> str:
    return re.sub(r"[\u2005\u00a0\u3000\s]+", " ", text or "").strip()


def ensure_storage() -> None:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    GROUPS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        if CONFIG_TEMPLATE.exists():
            shutil.copyfile(CONFIG_TEMPLATE, CONFIG_FILE)
        else:
            CONFIG_FILE.write_text(
                json.dumps(
                    {
                        "port": 8765,
                        "poll_interval_sec": 2.0,
                        "default_scope": "today",
                        "max_context_messages": 300,
                        "groups": [],
                        "llm": {
                            "provider": "deepseek",
                            "protocol": "openai",
                            "base_url": "https://api.deepseek.com/v1",
                            "model": "deepseek-chat",
                            "api_key": "",
                            "temperature": 0.2,
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )


def load_config() -> dict:
    ensure_storage()
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))


def save_config(cfg: dict) -> None:
    ensure_storage()
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


def _persist_vision_cache(llm_cfg: dict) -> None:
    key = llm_client._vision_cache_key(llm_cfg)
    if not key or key not in llm_client.VISION_CAP_CACHE:
        return
    val = bool(llm_client.VISION_CAP_CACHE[key])
    with STATE_LOCK:
        cfg = load_config()
        llm = dict(cfg.get("llm") or {})
        vcache = dict(llm.get("vision_cache") or {})
        if vcache.get(key) is val:
            return
        vcache[key] = val
        llm["vision_cache"] = vcache
        cfg["llm"] = llm
        save_config(cfg)


def parse_cn_int(token: str) -> int:
    token = (token or "").strip()
    if token.isdigit():
        return int(token)
    if token in CN_NUM_MAP:
        return CN_NUM_MAP[token]
    if token.startswith("十") and len(token) == 2 and token[1] in CN_NUM_MAP:
        return 10 + CN_NUM_MAP[token[1]]
    return 0


def parse_requested_scope(instruction: str, explicit_scope: str, default_scope: str, default_limit: int) -> dict:
    today = datetime.now().astimezone().date()
    text = normalize_spaces(instruction)

    # Natural language date/count range inside user's question overrides selector
    m_days = re.search(r"(?:最近|近|这|过去)\s*(\d+|[一二两三四五六七八九十]+)\s*天", text)
    if m_days:
        n = max(1, min(90, parse_cn_int(m_days.group(1)) or 3))
        start = today - timedelta(days=n - 1)
        return {"mode": "date_range", "start": start, "end": today, "limit": max(default_limit, 500), "label": f"近{n}天（{start.strftime('%m-%d')}~{today.strftime('%m-%d')}）"}

    m_cnt = re.search(r"(?:最近|近)\s*(\d+)\s*条", text)
    if m_cnt:
        n = max(5, min(1000, int(m_cnt.group(1))))
        return {"mode": "recent_count", "count": n, "label": f"最近 {n} 条"}

    m_since_md = re.search(r"(\d{1,2})[月./-](\d{1,2})日?(?:以来|起|至今|到今天|到现在|以后|之后)?", text)
    if m_since_md:
        mo, dy = int(m_since_md.group(1)), int(m_since_md.group(2))
        try:
            start = date(today.year, mo, dy)
            if start > today:
                start = date(today.year - 1, mo, dy)
            end = today if re.search(r"(以来|起|至今|到今|到现|以后|之后)", text) else start
            lbl = f"{start.strftime('%m-%d')}~{end.strftime('%m-%d')}" if start != end else f"{start.strftime('%Y-%m-%d')}"
            return {"mode": "date_range", "start": start, "end": end, "limit": max(default_limit, 500), "label": lbl}
        except ValueError:
            pass

    if re.search(r"(昨天和今天|昨今|这两天|前天到现在|前天起)", text):
        days = 3 if "前天" in text else 2
        start = today - timedelta(days=days - 1)
        return {"mode": "date_range", "start": start, "end": today, "limit": max(default_limit, 500), "label": f"近{days}天（{start.strftime('%m-%d')}~{today.strftime('%m-%d')}）"}

    if re.search(r"(昨天|昨日)", text):
        yest = today - timedelta(days=1)
        return {"mode": "date_range", "start": yest, "end": yest, "limit": max(default_limit, 500), "label": f"昨日（{yest.strftime('%Y-%m-%d')}）"}

    if re.search(r"(前天)", text):
        d2 = today - timedelta(days=2)
        return {"mode": "date_range", "start": d2, "end": d2, "limit": max(default_limit, 500), "label": f"前日（{d2.strftime('%Y-%m-%d')}）"}

    if re.search(r"(本周|这周|本星期|这星期)", text):
        start = today - timedelta(days=today.weekday())
        return {"mode": "date_range", "start": start, "end": today, "limit": max(default_limit, 600), "label": f"本周（{start.strftime('%m-%d')}~{today.strftime('%m-%d')}）"}

    if re.search(r"(上周|上星期)", text):
        this_mon = today - timedelta(days=today.weekday())
        start = this_mon - timedelta(days=7)
        end = this_mon - timedelta(days=1)
        return {"mode": "date_range", "start": start, "end": end, "limit": max(default_limit, 600), "label": f"上周（{start.strftime('%m-%d')}~{end.strftime('%m-%d')}）"}

    if re.search(r"(本月|这个月)", text):
        start = today.replace(day=1)
        return {"mode": "date_range", "start": start, "end": today, "limit": max(default_limit, 800), "label": f"本月（{start.strftime('%m-%d')}~{today.strftime('%m-%d')}）"}

    if re.search(r"(全部记录|所有记录|全部聊天|所有聊天|历史全部|全量)", text):
        return {"mode": "all", "limit": 1000, "label": "全部已缓冲记录"}

    if re.search(r"(今天|今日|当日|当天)", text):
        return {"mode": "date_range", "start": today, "end": today, "limit": default_limit, "label": f"当日（{today.strftime('%Y-%m-%d')}）"}

    sc = (explicit_scope or default_scope or "today").strip()
    if sc == "today":
        return {"mode": "date_range", "start": today, "end": today, "limit": default_limit, "label": f"当日（{today.strftime('%Y-%m-%d')}）"}
    if sc == "2days":
        start = today - timedelta(days=1)
        return {"mode": "date_range", "start": start, "end": today, "limit": max(default_limit, 500), "label": f"昨今两天（{start.strftime('%m-%d')}~{today.strftime('%m-%d')}）"}
    if sc == "3days":
        start = today - timedelta(days=2)
        return {"mode": "date_range", "start": start, "end": today, "limit": max(default_limit, 500), "label": f"近3天（{start.strftime('%m-%d')}~{today.strftime('%m-%d')}）"}
    if sc == "week":
        start = today - timedelta(days=today.weekday())
        return {"mode": "date_range", "start": start, "end": today, "limit": max(default_limit, 600), "label": f"本周（{start.strftime('%m-%d')}~{today.strftime('%m-%d')}）"}
    if sc == "all":
        return {"mode": "all", "limit": 1000, "label": "全部已缓冲记录"}
    if sc.startswith("recent:"):
        n = max(5, min(1000, int(sc.split(":", 1)[1] or 50)))
        return {"mode": "recent_count", "count": n, "label": f"最近 {n} 条"}
    return {"mode": "date_range", "start": today, "end": today, "limit": default_limit, "label": f"当日（{today.strftime('%Y-%m-%d')}）"}


class GroupStore:
    def __init__(self, group_id: str) -> None:
        self.group_id = group_id
        self.dir = GROUPS_DATA_DIR / group_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.messages_file = self.dir / "messages.jsonl"
        self.chat_file = self.dir / "chat.json"
        self.ledgers_file = self.dir / "ledgers.json"
        self.avatars_file = self.dir / "avatars.json"

        self.mode = "waiting"
        self.hwnd = 0
        self.pid = 0
        self.window_title = ""
        self.member_count = ""
        self.last_poll_at = ""
        self.last_frame_keys: list[tuple[str, str]] = []
        self._last_zero_nick_sig: tuple[int, int] | None = None
        self._need_v2_avatar_reset = False
        self.avatar_map: dict[str, dict] = self._load_avatars()
        self.messages: list[dict] = self._load_messages()
        dirty_init = False
        if self._need_v2_avatar_reset:
            for m in self.messages:
                if m.pop("avatar_hash", None):
                    dirty_init = True
            self._save_avatars()
            LOG.info("migrated avatar_hash to v2 group_id=%s msgs=%d", self.group_id, len(self.messages))
        if self._propagate_avatar_names():
            dirty_init = True
        if dirty_init:
            self._rewrite_messages()

    def _load_avatars(self) -> dict[str, dict]:
        if not self.avatars_file.exists():
            return {"_v": 2}
        try:
            data = json.loads(self.avatars_file.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                return {"_v": 2}
            # Migrate stale v1 (pre-DWM-fix) avatar hashes so old cached messages upgrade cleanly without duplicates
            if data.get("_v") != 2:
                self._need_v2_avatar_reset = True
                return {"_v": 2}
            return data
        except (OSError, json.JSONDecodeError):
            return {"_v": 2}

    def _save_avatars(self) -> None:
        self.avatar_map["_v"] = 2
        tmp = self.avatars_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.avatar_map, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.avatars_file)

    def _resolve_sender(self, raw_sender: str, avatar_hash: str) -> str:
        s = (raw_sender or "").strip()
        if s == "我":
            return "我"
        # In confirmed 1-on-1 direct chats, the window title is the single authoritative peer name
        if self._is_direct_chat():
            peer = self.window_title.strip()
            if peer and (avatar_hash or s):
                return peer
        ah = (avatar_hash or "").strip()
        if ah and ah in self.avatar_map and isinstance(self.avatar_map[ah], dict):
            cached = self.avatar_map[ah]
            if cached.get("exact") and cached.get("name"):
                return str(cached["name"])
            if cached.get("name"):
                # Keep one consistent canonical name per avatar instead of oscillating between OCR variants
                return str(cached["name"])
        if ah and s and ah not in self.avatar_map:
            self.avatar_map[ah] = {"name": s, "exact": False}
            self._save_avatars()
        return s

    def _is_direct_chat(self) -> bool:
        return bool(
            self.window_title.strip()
            and not (self.member_count or "").strip()
            and self.mode in ("independent_window", "independent_minimized", "main_window")
        )

    def _reconcile_direct_chat_senders(self) -> bool:
        """For 1-on-1 chats, heal any legacy bubble-OCR'd sender names to the authoritative contact title."""
        if not self._is_direct_chat():
            return False
        peer = self.window_title.strip()
        changed = False
        av_dirty = False
        for ah, info in list(self.avatar_map.items()):
            if ah == "_v" or not isinstance(info, dict):
                continue
            if info.get("name") != peer or not info.get("exact"):
                self.avatar_map[ah] = {"name": peer, "exact": True}
                av_dirty = True
        for m in self.messages:
            if m.get("kind") in ("time", "system"):
                continue
            sd = (m.get("sender") or "").strip()
            ah = (m.get("avatar_hash") or "").strip()
            if sd == "我":
                continue
            if ah or (sd and sd != peer):
                if sd != peer:
                    m["sender"] = peer
                    changed = True
                if ah and (ah not in self.avatar_map or self.avatar_map[ah].get("name") != peer):
                    self.avatar_map[ah] = {"name": peer, "exact": True}
                    av_dirty = True
        if av_dirty:
            self._save_avatars()
        return changed

    def _record_exact_avatar(self, avatar_hash: str, exact_name: str) -> bool:
        ah = (avatar_hash or "").strip()
        nm = (exact_name or "").strip()
        if not ah or not nm or nm == "我":
            return False
        cur = self.avatar_map.get(ah)
        if not isinstance(cur, dict) or cur.get("name") != nm or not cur.get("exact"):
            self.avatar_map[ah] = {"name": nm, "exact": True}
            self._save_avatars()
        changed = False
        for m in self.messages:
            if m.get("avatar_hash") == ah and m.get("sender") != nm:
                m["sender"] = nm
                changed = True
        return changed

    def _load_messages(self) -> list[dict]:
        if not self.messages_file.exists():
            return []
        items = []
        for line in self.messages_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return items[-5000:]

    def _append_messages(self, new_msgs: list[dict]) -> None:
        if not new_msgs:
            return
        with self.messages_file.open("a", encoding="utf-8") as f:
            for m in new_msgs:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
        self.messages.extend(new_msgs)
        if len(self.messages) > 5000:
            self.messages = self.messages[-5000:]

    def load_chat(self) -> list[dict]:
        if not self.chat_file.exists():
            return []
        try:
            return json.loads(self.chat_file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            return []

    def save_chat(self, turns: list[dict]) -> None:
        tmp = self.chat_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(turns[-100:], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.chat_file)

    def load_ledgers(self) -> list[dict]:
        if not self.ledgers_file.exists():
            return []
        try:
            return json.loads(self.ledgers_file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            return []

    def save_ledgers(self, ledgers: list[dict]) -> None:
        tmp = self.ledgers_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(ledgers, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.ledgers_file)

    def upsert_ledger(self, name: str, columns: list[str], rows: list[list[str]], summary: str = "") -> dict:
        ledgers = self.load_ledgers()
        ts = now_iso()
        entry = {
            "name": name,
            "columns": columns,
            "rows": rows,
            "summary": summary,
            "updated_at": ts,
            "group_id": self.group_id,
        }
        idx = next((i for i, l in enumerate(ledgers) if l.get("name") == name), None)
        if idx is not None:
            ledgers[idx] = entry
        else:
            ledgers.insert(0, entry)
        self.save_ledgers(ledgers)
        return entry

    def delete_ledger(self, name: str) -> None:
        ledgers = [l for l in self.load_ledgers() if l.get("name") != name]
        self.save_ledgers(ledgers)

    @staticmethod
    def _msgs_match(a: dict, b: dict, check_avatar: bool = False) -> bool:
        if a.get("kind") != b.get("kind") or a.get("text") != b.get("text"):
            return False
        if check_avatar:
            ah_a = (a.get("avatar_hash") or "").strip()
            ah_b = (b.get("avatar_hash") or "").strip()
            if ah_a and ah_b and ah_a != ah_b:
                return False
        return True

    @staticmethod
    def _is_homogeneous(seq: list[dict]) -> bool:
        return len({(m.get("kind"), m.get("text")) for m in seq}) <= 1

    def _sync_item_meta(self, dst: dict, src: dict) -> bool:
        changed = False
        src_ah = (src.get("avatar_hash") or "").strip()
        if src_ah and (not dst.get("avatar_hash") or (not dst.get("sender") and src.get("sender"))):
            if dst.get("avatar_hash") != src_ah:
                dst["avatar_hash"] = src_ah
                changed = True
        eff_ah = (dst.get("avatar_hash") or src_ah).strip()
        src_sender = self._resolve_sender(src.get("sender") or "", eff_ah)
        cached = self.avatar_map.get(eff_ah)
        is_exact = bool(isinstance(cached, dict) and cached.get("exact"))
        if src_sender and (not dst.get("sender") or (is_exact and dst.get("sender") != src_sender)):
            dst["sender"] = src_sender
            changed = True
        if not dst.get("chat_time") and src.get("chat_time"):
            dst["chat_time"] = src["chat_time"]
            changed = True
        if src.get("image_file") and dst.get("kind") == "image" and not dst.get("image_file"):
            dst["image_file"] = src["image_file"]
            changed = True
        return changed

    def _propagate_avatar_names(self) -> bool:
        changed = False
        for m in self.messages:
            ah = (m.get("avatar_hash") or "").strip()
            if not ah or ah not in self.avatar_map or not isinstance(self.avatar_map[ah], dict):
                continue
            info = self.avatar_map[ah]
            nm = str(info.get("name") or "").strip()
            if not nm:
                continue
            if not m.get("sender") or (info.get("exact") and m.get("sender") != nm):
                m["sender"] = nm
                changed = True
        return changed

    @classmethod
    def _longest_overlap_msgs(cls, prev: list[dict], curr: list[dict]) -> int:
        max_k = min(len(prev), len(curr))
        strict_av = cls._is_homogeneous(curr)
        for k in range(max_k, 0, -1):
            if all(cls._msgs_match(prev[len(prev) - k + j], curr[j], check_avatar=strict_av) for j in range(k)):
                return k
        return 0

    @classmethod
    def _find_subseq_msgs(cls, haystack: list[dict], needle: list[dict]) -> int:
        n, m = len(haystack), len(needle)
        if m == 0 or m > n:
            return -1
        strict_av = cls._is_homogeneous(needle)
        for i in range(n - m, -1, -1):
            if cls._msgs_match(haystack[i], needle[0], check_avatar=strict_av) and all(
                cls._msgs_match(haystack[i + j], needle[j], check_avatar=strict_av) for j in range(1, m)
            ):
                return i
        return -1

    def _align_and_merge(self, frame_items: list[dict]) -> tuple[list[dict], bool]:
        """Bidirectional avatar-aware timeline merge with exact positional metadata sync."""
        keys = [(m["kind"], m["text"]) for m in frame_items]
        if not keys:
            return [], False

        if not self.messages:
            self.last_frame_keys = keys
            self._append_messages(frame_items)
            return frame_items, False

        # 1. Already contained in cached history (including identical frame with newly OCR'd nicknames/images)
        win_start = max(0, len(self.messages) - 400)
        sub_pos = self._find_subseq_msgs(self.messages[win_start:], frame_items)
        if sub_pos >= 0:
            self.last_frame_keys = keys
            meta_changed = False
            base = win_start + sub_pos
            for j, fi in enumerate(frame_items):
                if self._sync_item_meta(self.messages[base + j], fi):
                    meta_changed = True
            return [], meta_changed

        # 2. Forward overlap (normal live stream at bottom)
        tail_len = min(len(self.messages), max(len(frame_items) * 2, 40))
        tail_start = len(self.messages) - tail_len
        fwd_ov = self._longest_overlap_msgs(self.messages[tail_start:], frame_items)
        if fwd_ov > 0:
            self.last_frame_keys = keys
            meta_changed = False
            ov_start = len(self.messages) - fwd_ov
            for j in range(fwd_ov):
                if self._sync_item_meta(self.messages[ov_start + j], frame_items[j]):
                    meta_changed = True
            added = frame_items[fwd_ov:]
            if added:
                if meta_changed:
                    self.messages = (self.messages + added)[-5000:]
                    self._rewrite_messages()
                    meta_changed = False
                else:
                    self._append_messages(added)
            return added, meta_changed

        # 3. Backward overlap (user scrolled UP past oldest cached message -> prepend chronologically!)
        head_len = min(len(self.messages), max(len(frame_items) * 2, 40))
        back_ov = self._longest_overlap_msgs(frame_items, self.messages[:head_len])
        if back_ov > 0:
            self.last_frame_keys = keys
            meta_changed = False
            for j in range(back_ov):
                if self._sync_item_meta(self.messages[j], frame_items[len(frame_items) - back_ov + j]):
                    meta_changed = True
            prefix = frame_items[:-back_ov]
            if prefix:
                self.messages = (prefix + self.messages)[-5000:]
                self._rewrite_messages()
                meta_changed = False
            return prefix, meta_changed

        # 4. Non-overlapping fresh batch (e.g. burst > 1 screen) -> dedupe & append (avatar-aware for group buys)
        self.last_frame_keys = keys
        recent_set = {(m["kind"], m.get("chat_time", ""), m.get("avatar_hash", ""), m["text"]) for m in self.messages[-160:]}
        added = [m for m in frame_items if (m["kind"], m["chat_time"], m.get("avatar_hash", ""), m["text"]) not in recent_set]
        self._append_messages(added)
        return added, False

    def merge_backfill(
        self,
        raw_msgs: list[dict],
        ts: str,
        range_key: str = "today",
        authoritative: bool = False,
    ) -> dict:
        """Merge a full chronologically stitched [oldest..newest] backfill batch with universal positional metadata sync."""
        if not raw_msgs:
            return {"added": 0, "total": len(self.messages), "today": len(self.get_today_messages())}

        current_chat_time = ""
        ordered: list[dict] = []
        for m in raw_msgs:
            kind = m.get("kind", "text")
            text = (m.get("text") or "").strip()
            if not text:
                continue
            if kind == "time":
                current_chat_time = text
                continue
            ah = (m.get("avatar_hash") or "").strip()
            resolved_sender = self._resolve_sender(m.get("sender") or "", ah)
            item = {
                "captured_at": ts,
                "chat_time": current_chat_time,
                "kind": kind,
                "text": text,
                "height": int(m.get("height") or 0),
                "sender": resolved_sender,
            }
            if ah:
                item["avatar_hash"] = ah
            img_file = (m.get("image_file") or "").strip()
            if img_file:
                item["image_file"] = img_file
                if img_file in OCR_CACHE:
                    item["ocr_text"] = OCR_CACHE[img_file]
            if item["kind"] == "file" or file_parser.extract_filename_from_text(item["text"]):
                item["kind"] = "file"
                self._enrich_file_message(item)
            ordered.append(item)

        if not ordered:
            return {"added": 0, "total": len(self.messages), "today": len(self.get_today_messages())}

        # Carry over already-parsed OCR/file text from existing cache before merging/reconciling
        ocr_by_img = {m["image_file"]: m["ocr_text"] for m in self.messages if m.get("image_file") and m.get("ocr_text")}
        file_by_text = {
            m["text"]: (m.get("extracted_text", ""), m.get("file_path", ""), m.get("file_name", ""))
            for m in self.messages
            if m.get("kind") == "file" and m.get("extracted_text")
        }
        for it in ordered:
            if it.get("image_file") and not it.get("ocr_text") and it["image_file"] in ocr_by_img:
                it["ocr_text"] = ocr_by_img[it["image_file"]]
            if it.get("kind") == "file" and not it.get("extracted_text") and it["text"] in file_by_text:
                ex_t, f_p, f_n = file_by_text[it["text"]]
                it["extracted_text"] = ex_t
                if f_p:
                    it["file_path"] = f_p
                if f_n:
                    it["file_name"] = f_n

        before_len = len(self.messages)
        dirty = False
        if not self.messages:
            self.messages = ordered[-5000:]
            dirty = True
        elif authoritative:
            # Backfill reached the full cutoff/top: preserve strictly older history & replace [cutoff..newest] cleanly
            today_d = datetime.now().astimezone().date()
            cutoff_d = (
                today_d - timedelta(days=2)
                if range_key == "3days"
                else (today_d - timedelta(days=6) if range_key == "week" else today_d)
            )
            older_kept = [m for m, d in self._resolved_dates() if d < cutoff_d]
            if not older_kept:
                self.messages = ordered[-5000:]
            else:
                ord_pairs = self._resolve_dates_for(ordered)
                in_range = [m for m, d in ord_pairs if d >= cutoff_d]
                self.messages = (older_kept + (in_range or ordered))[-5000:]
            dirty = True
        else:
            # Case A: Existing oldest messages appear inside the backfilled batch -> prepend before anchor & sync overlap
            anchor_sig_len = min(3, len(self.messages))
            anchor_pos = -1
            for i in range(len(ordered) - anchor_sig_len + 1):
                if all(self._msgs_match(ordered[i + j], self.messages[j]) for j in range(anchor_sig_len)):
                    anchor_pos = i
                    break

            if anchor_pos >= 0:
                prefix = ordered[:anchor_pos]
                tail_sig_len = min(3, len(self.messages))
                suffix = []
                for i in range(len(ordered) - tail_sig_len, anchor_pos - 1, -1):
                    if all(
                        self._msgs_match(ordered[i + j], self.messages[len(self.messages) - tail_sig_len + j])
                        for j in range(tail_sig_len)
                    ):
                        suffix = ordered[i + tail_sig_len :]
                        break
                for j in range(min(len(self.messages), len(ordered) - anchor_pos)):
                    if not self._msgs_match(self.messages[j], ordered[anchor_pos + j]):
                        break
                    if self._sync_item_meta(self.messages[j], ordered[anchor_pos + j]):
                        dirty = True
                if prefix or suffix:
                    self.messages = (prefix + self.messages + suffix)[-5000:]
                    dirty = True
            else:
                # Case A2: Backfill slice (e.g. today-only) is contained inside or overlaps the tail of self.messages
                sub_pos = self._find_subseq_msgs(self.messages, ordered)
                if sub_pos >= 0:
                    for j, src_m in enumerate(ordered):
                        if self._sync_item_meta(self.messages[sub_pos + j], src_m):
                            dirty = True
                else:
                    fwd_ov = self._longest_overlap_msgs(self.messages, ordered)
                    if fwd_ov > 0:
                        ov_start = len(self.messages) - fwd_ov
                        for j in range(fwd_ov):
                            if self._sync_item_meta(self.messages[ov_start + j], ordered[j]):
                                dirty = True
                        suffix = ordered[fwd_ov:]
                        if suffix:
                            self.messages = (self.messages + suffix)[-5000:]
                            dirty = True
                    else:
                        # Case B: Suffix of ordered overlaps prefix of existing
                        back_ov = self._longest_overlap_msgs(ordered, self.messages[: min(len(self.messages), len(ordered))])
                        if back_ov > 0:
                            for j in range(back_ov):
                                if self._sync_item_meta(self.messages[j], ordered[len(ordered) - back_ov + j]):
                                    dirty = True
                            prefix = ordered[:-back_ov]
                            if prefix:
                                self.messages = (prefix + self.messages)[-5000:]
                                dirty = True
                        else:
                            # Case C: Non-contiguous -> monotonic 1-to-1 metadata sync + prepend genuinely missing messages
                            scan_start = 0
                            matched_ordered: set[int] = set()
                            for oi, src_m in enumerate(ordered):
                                for idx in range(scan_start, len(self.messages)):
                                    if self._msgs_match(self.messages[idx], src_m):
                                        if self._sync_item_meta(self.messages[idx], src_m):
                                            dirty = True
                                        matched_ordered.add(oi)
                                        scan_start = idx + 1
                                        break
                            existing_keys = {(m["kind"], m["text"]) for m in self.messages}
                            prefix = [
                                m for oi, m in enumerate(ordered)
                                if oi not in matched_ordered and (m["kind"], m["text"]) not in existing_keys
                            ]
                            if prefix:
                                self.messages = (prefix + self.messages)[-5000:]
                                dirty = True

        if self._reconcile_direct_chat_senders():
            dirty = True
        if self._propagate_avatar_names():
            dirty = True
        if dirty:
            self._rewrite_messages()

        for it in ordered:
            if it.get("image_file"):
                self._schedule_image_ocr(it["image_file"])

        # Reset frame anchor to newest bottom messages so live poller aligns cleanly
        self.last_frame_keys = [(m["kind"], m["text"]) for m in self.messages[-20:]]
        added = max(0, len(self.messages) - before_len)
        return {"added": added, "total": len(self.messages), "today": len(self.get_today_messages())}

    def _rewrite_messages(self) -> None:
        tmp = self.messages_file.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for m in self.messages:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
        tmp.replace(self.messages_file)

    def _enrich_file_message(self, msg: dict) -> bool:
        fname = msg.get("file_name") or file_parser.extract_filename_from_text(msg.get("text", ""))
        if not fname:
            return False
        msg["file_name"] = fname
        found = file_parser.find_wechat_file(fname)
        if not found:
            msg["file_pending"] = True
            return False
        parsed = file_parser.parse_file(found)
        msg["file_pending"] = False
        msg["file_path"] = str(found)
        if parsed.get("ok") and parsed.get("text"):
            msg["extracted_text"] = parsed["text"]
            return True
        if parsed.get("error"):
            msg["extracted_text"] = f"（{parsed['error']}）"
            return True
        return False

    def refresh_pending_files(self) -> None:
        changed = False
        for m in self.messages[-80:]:
            if m.get("file_pending") or (m.get("kind") == "file" and not m.get("extracted_text")):
                if self._enrich_file_message(m):
                    changed = True
        if changed:
            self._rewrite_messages()

    def _schedule_image_ocr(self, image_file: str) -> None:
        if not image_file:
            return
        cfg = load_config()
        if not (cfg.get("settings") or {}).get("enable_ocr", True):
            return
        # If the user's active LLM supports multimodal vision, skip background OCR (send original image directly)
        if llm_client.is_vision_supported(cfg.get("llm") or {}, allow_probe=False):
            return
        if image_file in OCR_CACHE:
            self._apply_ocr_result(image_file, OCR_CACHE[image_file])
            return
        if image_file in OCR_PENDING:
            return
        OCR_PENDING.add(image_file)

        def _worker() -> None:
            try:
                img_path = MEDIA_DIR / image_file
                text = file_parser.ocr_image(img_path)
                OCR_CACHE[image_file] = text
                with STATE_LOCK:
                    self._apply_ocr_result(image_file, text)
            finally:
                OCR_PENDING.discard(image_file)

        threading.Thread(target=_worker, daemon=True).start()

    def ensure_images_ocr(self, msgs: list[dict]) -> None:
        """On-demand OCR fallback for text-only models when images were captured while a vision model was active."""
        cfg = load_config()
        if not (cfg.get("settings") or {}).get("enable_ocr", True):
            return
        changed = False
        for m in (msgs or [])[-12:]:
            fname = (m.get("image_file") or "").strip()
            if not fname or (m.get("ocr_text") or "").strip():
                continue
            if fname in OCR_CACHE:
                text = OCR_CACHE[fname]
            else:
                img_path = MEDIA_DIR / fname
                if not img_path.exists():
                    continue
                text = file_parser.ocr_image(img_path)
                OCR_CACHE[fname] = text
            m["ocr_text"] = text
            with STATE_LOCK:
                self._apply_ocr_result(fname, text)
            changed = True
        if changed:
            with STATE_LOCK:
                self._rewrite_messages()

    def _apply_ocr_result(self, image_file: str, ocr_text: str) -> None:
        changed = False
        for m in self.messages:
            if m.get("image_file") == image_file and m.get("ocr_text") != ocr_text:
                m["ocr_text"] = ocr_text
                changed = True
        if changed:
            self._rewrite_messages()

    def ingest(self, snap: dict, ts: str) -> list[dict]:
        self.last_poll_at = ts
        self.mode = snap.get("mode") or "unknown"
        self.hwnd = int(snap.get("hwnd") or 0)
        self.pid = int(snap.get("pid") or 0)
        self.window_title = snap.get("window_title") or ""
        self.member_count = snap.get("member_count") or ""

        raw_msgs = snap.get("messages") or []
        if isinstance(raw_msgs, dict):
            raw_msgs = [raw_msgs]
        if not raw_msgs:
            return []

        current_chat_time = ""
        frame_items = []
        for m in raw_msgs:
            kind = m.get("kind", "text")
            text = (m.get("text") or "").strip()
            if not text:
                continue
            if kind == "time":
                current_chat_time = text
                continue
            ah = (m.get("avatar_hash") or "").strip()
            resolved_sender = self._resolve_sender(m.get("sender") or "", ah)
            item = {
                "captured_at": ts,
                "chat_time": current_chat_time,
                "kind": kind,
                "text": text,
                "height": int(m.get("height") or 0),
                "sender": resolved_sender,
            }
            if ah:
                item["avatar_hash"] = ah
            img_file = (m.get("image_file") or "").strip()
            if img_file:
                item["image_file"] = img_file
                if img_file in OCR_CACHE:
                    item["ocr_text"] = OCR_CACHE[img_file]
            frame_items.append(item)

        preview = snap.get("session_preview")
        exact_upgraded = False
        # Session preview only has "sender: text" in group chats (never in 1-on-1 chats, and never for my own "我" messages)
        if frame_items and not self._is_direct_chat() and preview and preview.get("sender") and preview.get("text"):
            last_msg = frame_items[-1]
            if last_msg.get("sender") != "我":
                p_norm = normalize_spaces(preview["text"])
                m_norm = normalize_spaces(last_msg["text"])
                if p_norm and m_norm and (m_norm.startswith(p_norm[:8]) or p_norm.startswith(m_norm[:8])):
                    last_msg["sender"] = preview["sender"]
                    if last_msg.get("avatar_hash"):
                        exact_upgraded = self._record_exact_avatar(last_msg["avatar_hash"], preview["sender"])

        new_items, meta_changed = self._align_and_merge(frame_items)
        file_enriched = False
        for ni in new_items:
            if ni.get("kind") == "file" or file_parser.extract_filename_from_text(ni.get("text", "")):
                ni["kind"] = "file"
                if self._enrich_file_message(ni):
                    file_enriched = True

        reconciled_direct = self._reconcile_direct_chat_senders()
        updated_existing = exact_upgraded or meta_changed or file_enriched or reconciled_direct
        if self._propagate_avatar_names():
            updated_existing = True
        for fi in frame_items:
            img_f = (fi.get("image_file") or "").strip()
            if img_f:
                self._schedule_image_ocr(img_f)
        if updated_existing:
            self._rewrite_messages()

        non_sys = [m for m in frame_items if m.get("kind") not in ("time", "system")]
        f_sender = sum(1 for m in non_sys if m.get("sender"))
        f_avatar = sum(1 for m in non_sys if m.get("avatar_hash"))
        f_img = sum(1 for m in non_sys if m.get("image_file"))
        if new_items or updated_existing:
            LOG.info(
                "ingest group_id=%s mode=%s frame=%d added=%d updated=%s with_sender=%d/%d with_avatar=%d with_img=%d avatars_cached=%d",
                self.group_id, self.mode, len(non_sys), len(new_items), updated_existing,
                f_sender, len(non_sys), f_avatar, f_img, sum(1 for k in self.avatar_map if k != "_v"),
            )
        elif non_sys and f_sender == 0:
            sig = (len(non_sys), f_avatar)
            if self._last_zero_nick_sig != sig:
                self._last_zero_nick_sig = sig
                LOG.warning(
                    "ingest zero nicknames detected group_id=%s mode=%s frame=%d with_avatar=%d",
                    self.group_id, self.mode, len(non_sys), f_avatar,
                )
        return new_items

    @staticmethod
    def _infer_date(msg: dict) -> date:
        cap = str(msg.get("captured_at", ""))[:10]
        try:
            base = date.fromisoformat(cap)
        except ValueError:
            base = datetime.now().astimezone().date()

        ct = str(msg.get("chat_time", "")).strip()
        if not ct:
            return base
        if ct.startswith("昨天"):
            return base - timedelta(days=1)
        if ct.startswith("前天"):
            return base - timedelta(days=2)
        m_wd = re.match(r"^(?:星期|周)([一二三四五六日天])", ct)
        if m_wd:
            target_wd = WEEKDAY_MAP[m_wd.group(1)]
            diff = (base.weekday() - target_wd) % 7
            return base - timedelta(days=7 if diff == 0 else diff)
        m_ymd = re.match(r"^(\d{4})年(\d{1,2})月(\d{1,2})日", ct)
        if m_ymd:
            try:
                return date(int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3)))
            except ValueError:
                return base
        m_md = re.match(r"^(\d{1,2})月(\d{1,2})日", ct)
        if m_md:
            try:
                cand = date(base.year, int(m_md.group(1)), int(m_md.group(2)))
                return cand if cand <= base else date(base.year - 1, int(m_md.group(1)), int(m_md.group(2)))
            except ValueError:
                return base
        return base

    @classmethod
    def _resolve_dates_for(cls, msgs: list[dict]) -> list[tuple[dict, date]]:
        pairs = [(m, cls._infer_date(m)) for m in msgs]
        for i in range(len(pairs) - 2, -1, -1):
            m_curr, d_curr = pairs[i]
            m_next, d_next = pairs[i + 1]
            if not str(m_curr.get("chat_time", "")).strip() and str(m_curr.get("captured_at", ""))[:10] == str(m_next.get("captured_at", ""))[:10]:
                if d_next < d_curr:
                    pairs[i] = (m_curr, d_next)
        return pairs

    def _resolved_dates(self) -> list[tuple[dict, date]]:
        return self._resolve_dates_for(self.messages)

    def get_today_messages(self) -> list[dict]:
        today = datetime.now().astimezone().date()
        return [m for m, d in self._resolved_dates() if d == today]

    def select_messages(self, spec: dict) -> list[dict]:
        mode = spec.get("mode")
        if mode == "date_range":
            start, end = spec["start"], spec["end"]
            limit = int(spec.get("limit") or 300)
            matched = [m for m, d in self._resolved_dates() if start <= d <= end]
            return matched[-limit:] if limit > 0 else matched
        if mode == "recent_count":
            return self.messages[-int(spec.get("count") or 60) :]
        return self.messages[-int(spec.get("limit") or 1000) :]


class AppState:
    def __init__(self) -> None:
        ensure_storage()
        self.wechat_running = False
        self.legacy_wechat_running = False
        self.wechat_diag: dict = {}
        self._last_logged_diag = ""
        self._last_logged_vdiag: dict[str, str] = {}
        self.last_poll_at = ""
        self.last_error = ""
        self._last_logged_err = ""
        self.open_chats: list[dict] = []
        self.stores: dict[str, GroupStore] = {}
        self.sync_stores_with_config()

    def sync_stores_with_config(self) -> None:
        with STATE_LOCK:
            cfg = load_config()
            valid_ids = set()
            for g in cfg.get("groups") or []:
                gid = g.get("id")
                if gid:
                    valid_ids.add(gid)
                    if gid not in self.stores:
                        self.stores[gid] = GroupStore(gid)
            for gid in list(self.stores.keys()):
                if gid not in valid_ids:
                    self.stores.pop(gid, None)

    def get_store(self, group_id: str) -> GroupStore | None:
        with STATE_LOCK:
            if group_id not in self.stores:
                self.sync_stores_with_config()
            return self.stores.get(group_id)

    def ingest_batch(self, payload: dict) -> None:
        with STATE_LOCK:
            ts = payload.get("ts") or now_iso()
            self.last_poll_at = ts
            self.wechat_running = bool(payload.get("wechat_running"))
            self.legacy_wechat_running = bool(payload.get("legacy_wechat_running"))
            raw_diag = payload.get("diag") if isinstance(payload.get("diag"), dict) else {}
            self.wechat_diag = _normalize_wechat_diag(raw_diag)
            diag_sig = f"{self.wechat_diag.get('code','')}|{self.wechat_diag.get('wechat_version','')}|{self.wechat_diag.get('self_elevated')}|{self.wechat_diag.get('wechat_elevated')}|{len(self.wechat_diag.get('win32_windows') or [])}"
            if self.wechat_diag.get("code") and diag_sig != self._last_logged_diag:
                self._last_logged_diag = diag_sig
                if self.wechat_diag.get("code") not in ("ok", "vision_ocr_active"):
                    LOG.warning("wechat diag %s", diag_sig)
                else:
                    LOG.info("wechat diag %s", diag_sig)
            self.last_error = payload.get("error") or ""
            if self.last_error and self.last_error != self._last_logged_err:
                self._last_logged_err = self.last_error
                LOG.warning("reader batch error: %s", self.last_error)
            elif not self.last_error:
                self._last_logged_err = ""
            open_chats = payload.get("open_chats") or []
            if isinstance(open_chats, dict):
                open_chats = [open_chats]
            self.open_chats = open_chats

            results = payload.get("results") or {}
            cfg = load_config()
            gname_map = {g["id"]: g["name"] for g in (cfg.get("groups") or [])}
            for gid, snap in results.items():
                if gid in self.stores and isinstance(snap, dict):
                    gn = gname_map.get(gid, "")
                    prev_md = self.stores[gid].mode
                    md = str(snap.get("mode") or "")
                    hwnd = int(snap.get("hwnd") or 0)
                    pid = int(snap.get("pid") or 0)
                    if md and md != prev_md:
                        LOG.info("group mode changed group_id=%s %s->%s hwnd=%s", gid, prev_md, md, hwnd)
                    snap_engine = str(snap.get("engine") or "uia")
                    vdiag = snap.get("vision_diag") if isinstance(snap.get("vision_diag"), dict) else {}
                    cap_src = str(vdiag.get("cap_src") or "")
                    if snap_engine == "vision_ocr" and vdiag:
                        vsig = f"{cap_src}|{vdiag.get('size','')}|{vdiag.get('varied',0)}|{vdiag.get('blocks',0)}|{vdiag.get('ocr_eng','')}|{vdiag.get('ocr_lines',0)}|{vdiag.get('ocr_err','')}"
                        if vsig != self._last_logged_vdiag.get(gid):
                            self._last_logged_vdiag[gid] = vsig
                            LOG.info("vision_diag group_id=%s %s", gid, vsig)
                    # Skip ingesting mid-scroll frames while silent history backfill is running for this group
                    if gid not in BACKFILL_RUNNING:
                        newly_ingested = self.stores[gid].ingest(snap, ts)
                        if newly_ingested:
                            REPLIES.on_new_messages(gid, gn, newly_ingested)
                    else:
                        self.stores[gid].mode = md or self.stores[gid].mode
                        self.stores[gid].hwnd = hwnd or self.stores[gid].hwnd
                        self.stores[gid].pid = pid or self.stores[gid].pid
                        self.stores[gid].last_poll_at = ts
                    # Never auto-cloak GPU-only Vision windows whose PrintWindow fails (they need on-screen DWM capture)
                    if snap_engine == "vision_ocr" and cap_src and not cap_src.startswith("pw"):
                        if cap_src == "cloaked_gpu" and gid in CLOAK.records:
                            CLOAK.release_group(gid, focus=False)
                    else:
                        CLOAK.observe_group_window(gid, gn, hwnd, pid, md)
                    # Auto-backfill today's history once when a newly added group's independent window connects
                    if (
                        md == "independent_window"
                        and gid not in AUTO_BACKFILLED
                        and gid not in BACKFILL_RUNNING
                        and len(self.stores[gid].messages) < 60
                    ):
                        AUTO_BACKFILLED.add(gid)
                        threading.Thread(
                            target=_delayed_auto_backfill,
                            args=(gid, "today"),
                            daemon=True,
                        ).start()


STATE = AppState()
KB = kb_engine.KBManager(DATA_ROOT / "kb")
CLOAK = window_cloak.WindowCloakManager(
    data_root=DATA_ROOT,
    load_config_fn=load_config,
    stop_event=STOP_EVENT,
)
REPLIES = reply_engine.ReplyManager(
    data_root=DATA_ROOT,
    load_config_fn=load_config,
    get_store_fn=STATE.get_store,
    cloak_mgr=CLOAK,
    stop_event=STOP_EVENT,
    kb_mgr=KB,
)
SCHEDULER = scheduler.TaskScheduler(
    data_root=DATA_ROOT,
    exports_dir=EXPORTS_DIR,
    load_config_fn=load_config,
    get_store_fn=STATE.get_store,
    parse_scope_fn=parse_requested_scope,
    stop_event=STOP_EVENT,
    enqueue_wechat_fn=REPLIES.enqueue_scheduled_message,
    humanize_wechat_fn=reply_engine.humanize_for_wechat,
)


def run_ps_reader(args: list[str], timeout: int = 12) -> dict:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(READER_SCRIPT),
        "-ConfigPath",
        str(CONFIG_FILE),
        *args,
    ]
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
        raise RuntimeError(proc.stderr.strip() or f"微信探测脚本退出码 {proc.returncode}")
    out = proc.stdout.strip()
    if not out:
        raise RuntimeError("微信探测未返回数据")
    return json.loads(out.splitlines()[-1])


def ensure_qt_accessibility_env() -> bool:
    """Persist official Qt environment variable QT_ACCESSIBILITY=1 for current user."""
    os.environ["QT_ACCESSIBILITY"] = "1"
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "QT_ACCESSIBILITY", 0, winreg.REG_SZ, "1")
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 500, None)
        return True
    except Exception:
        return False


def find_wechat_exe() -> Path | None:
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Tencent\Weixin") as k:
                inst, _ = winreg.QueryValueEx(k, "InstallPath")
                cand = Path(str(inst)) / "Weixin.exe"
                if cand.exists():
                    return cand
        except Exception:
            pass
    candidates = [
        Path(r"C:\Program Files\Tencent\Weixin\Weixin.exe"),
        Path(r"C:\Program Files (x86)\Tencent\Weixin\Weixin.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Tencent" / "Weixin" / "Weixin.exe",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def launch_wechat() -> dict:
    ensure_qt_accessibility_env()
    exe = find_wechat_exe()
    if exe:
        env = dict(os.environ)
        env["QT_ACCESSIBILITY"] = "1"
        subprocess.Popen([str(exe)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "message": "正在以无障碍兼容模式启动电脑微信，请在微信登录后稍等 2 秒。"}
    return {"ok": False, "error": "未在默认目录找到微信 4.0+，请手动打开电脑微信或前往官网下载。"}


def restart_wechat_with_accessibility() -> dict:
    """Safely restart Weixin.exe with software-render & Qt accessibility flags; falls back cleanly to Vision OCR if WeChat ignores them."""
    ensure_qt_accessibility_env()
    exe = find_wechat_exe()
    if not exe:
        return {"ok": False, "error": "未找到 Weixin.exe 安装路径，请手动退出并重开电脑微信。"}
    CLOAK.restore_all(mark_released=False)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["taskkill", "/IM", "Weixin.exe"], capture_output=True, timeout=6, creationflags=creationflags)
    time.sleep(1.2)
    subprocess.run(["taskkill", "/F", "/IM", "Weixin.exe"], capture_output=True, timeout=6, creationflags=creationflags)
    time.sleep(0.8)
    env = dict(os.environ)
    env["QT_ACCESSIBILITY"] = "1"
    env["QT_OPENGL"] = "software"
    env["QT_ANGLE_PLATFORM"] = "warp"
    subprocess.Popen(
        [str(exe), "--disable-gpu"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    LOG.info("wechat restarted with QT_OPENGL=software + --disable-gpu + QT_ACCESSIBILITY=1 exe=%s", exe)
    return {
        "ok": True,
        "restarted": True,
        "message": "已用软件渲染模式重开电脑微信，请在微信登录后点「重新检测」（若仍未开放原生控件，双击群弹小窗即可自动走视觉模式）。",
    }


def _normalize_wechat_diag(raw_diag: dict | None) -> dict:
    d = dict(raw_diag) if isinstance(raw_diag, dict) else {}
    wins = d.get("win32_windows") or []
    if isinstance(wins, dict):
        wins = [wins]
    d["win32_windows"] = [w for w in wins if isinstance(w, dict)]
    return d


def _diag_guidance(diag: dict | None) -> dict | None:
    d = _normalize_wechat_diag(diag)
    code = str(d.get("code") or "")
    ver = str(d.get("wechat_version") or "").strip()
    ver_tag = f"（微信 {ver}）" if ver else ""
    win_titles = [
        str(w.get("title") or "").strip()
        for w in d.get("win32_windows") or []
        if str(w.get("title") or "").strip()
    ]
    win_hint = "、".join(dict.fromkeys(win_titles[:3]))
    if code == "uipi_admin_mismatch":
        return {
            "code": code,
            "level": "error",
            "action": "relaunch_admin",
            "message": f"检测到电脑微信{ver_tag}正以「管理员权限」运行，而本助手是普通权限，被 Windows 拦截无法读取聊天内容。请点下方「以管理员身份重启助手」，或彻底退出微信后重新打开。",
        }
    if code == "vision_need_popup":
        return {
            "code": code,
            "level": "warn",
            "action": "vision_need_popup",
            "message": f"已自动切换「视觉兼容模式」{ver_tag}（免讲述人、零外挂）。请在电脑微信左侧双击目标群弹出独立小窗后点「重新检测」，或点下方尝试软渲重开微信切原生模式。",
        }
    if code == "vision_ocr_active":
        return None
    if code == "qt_uia_dormant":
        seen_part = f"「{win_hint}」" if win_hint else ""
        sr_on = bool(d.get("sr_flag"))
        obj25 = d.get("wm_obj25", 0)
        u_wins = d.get("uia_wins", 0)
        u_desc = d.get("uia_desc", 0)
        cls_list = d.get("sample_classes") or []
        if isinstance(cls_list, str):
            cls_list = [cls_list]
        cls_str = ",".join(str(x) for x in cls_list[:4]) or "-"
        detail = f"wx={ver or '?'} · sr={1 if sr_on else 0} · obj25={obj25} · uia={u_wins}/{u_desc} · cls={cls_str}"
        steps_tip = (
            "若重开微信后仍未读到，请按 3 步开启微信 4.x 控件：① 彻底退出微信 → ② 按 Win+Ctrl+Enter 闪开系统「讲述人」→ ③ 重开并登录微信，聊天窗口出来后再按 Win+Ctrl+Enter 关掉讲述人即可。"
            if sr_on
            else "微信 4.x 仅在启动时读取无障碍状态，已运行的微信不会中途开启。可点下方一键写入配置并重开微信，或升级微信至最新 4.2.2.14+。"
        )
        return {
            "code": code,
            "level": "error",
            "action": "wake_uia",
            "message": f"已检测到微信窗口{seen_part}{ver_tag}，但微信无障碍控件树未激活。{steps_tip}",
            "detail": detail,
        }
    if code == "wechat_minimized_to_tray":
        return {
            "code": code,
            "level": "warn",
            "action": "rescan",
            "message": f"电脑微信{ver_tag}正在托盘后台运行，当前没有展开任何窗口。请点开微信主窗口或双击群聊弹小窗后再刷新。",
        }
    return None


def relaunch_as_admin() -> dict:
    if sys.platform != "win32":
        return {"ok": False, "error": "仅支持 Windows 系统"}
    import ctypes

    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = "--wait-takeover"
        cwd = str(Path(sys.executable).resolve().parent)
    else:
        exe = sys.executable
        params = f'"{Path(__file__).resolve()}" --wait-takeover'
        cwd = str(Path(__file__).resolve().parent)

    ret = int(ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, cwd, 1) or 0)
    if ret <= 32:
        return {"ok": False, "error": "已取消管理员授权，也可以尝试彻底退出微信后重新双击打开微信。"}

    def _delayed_exit() -> None:
        time.sleep(0.25)
        if TRAY_REF is not None:
            TRAY_REF.stop()
        CLOAK.restore_all(mark_released=False)
        STOP_EVENT.set()
        window_cloak.release_single_instance_mutex(_SINGLE_MUTEX_HANDLE)
        if SERVER_REF is not None:
            SERVER_REF.shutdown()

    threading.Thread(target=_delayed_exit, daemon=True).start()
    return {"ok": True, "relaunching": True, "message": "正在以管理员身份重启助手，请稍候 2 秒…"}


def probe_wechat_group(group_name: str, wake_uia: bool = False) -> dict:
    name = (group_name or "").strip()
    if not name:
        raise ValueError("请输入微信群名称")
    b64 = base64.b64encode(name.encode("utf-8")).decode("ascii")
    ps_args = ["-ProbeGroupB64", b64]
    if wake_uia:
        ps_args.append("-WakeUia")
    raw = run_ps_reader(ps_args, timeout=14 if wake_uia else 12)
    mode = raw.get("mode", "not_found")
    title = raw.get("window_title") or name
    count = raw.get("member_count") or ""
    vis = int(raw.get("visible_count") or 0)
    legacy = bool(raw.get("legacy_wechat_running"))
    diag = _normalize_wechat_diag(raw.get("diag"))
    open_chats = raw.get("open_chats") or []
    if isinstance(open_chats, dict):
        open_chats = [open_chats]

    if not raw.get("wechat_running"):
        if legacy:
            return {
                "connected": False,
                "level": "error",
                "mode": "legacy_wechat",
                "action": "download_wechat4",
                "message": "检测到你正在使用旧版微信 3.x，需要升级到官方「微信 4.0+」才能读取群消息。",
                "open_chats": [],
                "diag": diag,
            }
        return {
            "connected": False,
            "level": "error",
            "mode": "wechat_closed",
            "action": "launch_wechat",
            "message": "电脑微信尚未打开，请先启动并登录电脑版微信。",
            "open_chats": [],
            "diag": diag,
        }
    if mode in ("independent_window", "independent_minimized"):
        eng = str(raw.get("engine") or "uia")
        vdiag = raw.get("vision_diag") if isinstance(raw.get("vision_diag"), dict) else {}
        cap_src = str(vdiag.get("cap_src") or "")
        ocr_eng = str(vdiag.get("ocr_eng") or "")
        eng_tag = "独立小窗 · 视觉兼容模式" if eng == "vision_ocr" else "独立小窗"
        if eng == "vision_ocr" and vis == 0:
            v_detail = (
                f"cap={cap_src or '?'} · sz={vdiag.get('size','?')} · var={vdiag.get('varied',0)} · "
                f"blk={vdiag.get('blocks',0)} · ocr={ocr_eng or '?'}/{vdiag.get('ocr_lines',0)}"
                + (f" · err={vdiag.get('ocr_err')}" if vdiag.get("ocr_err") else "")
            )
            if cap_src in ("occluded_gpu", "cloaked_gpu"):
                msg = f"已连上「{title}」（{eng_tag}），但微信小窗当前被其他窗口遮挡或隐藏，请把该小窗移到一旁露出来后即可读到消息。"
                lvl = "warn"
            elif ocr_eng in ("NONE", "ERR"):
                msg = f"已连上「{title}」（{eng_tag}），但系统缺少 Windows 中文 OCR 组件，请在 Windows 设置 → 时间和语言 → 语言中安装简体中文功能包。"
                lvl = "warn"
            else:
                msg = f"已连上「{title}」{count}（{eng_tag}），暂未读到消息（请确保小窗未最小化且有聊天内容）。"
                lvl = "warn"
            return {
                "connected": True,
                "level": lvl,
                "mode": mode,
                "engine": eng,
                "hwnd": int(raw.get("hwnd") or 0),
                "pid": int(raw.get("pid") or 0),
                "window_title": title,
                "member_count": count,
                "visible_count": vis,
                "message": msg,
                "detail": v_detail,
                "open_chats": open_chats,
                "diag": diag,
                "vision_diag": vdiag,
            }
        return {
            "connected": True,
            "level": "ok",
            "mode": mode,
            "engine": eng,
            "hwnd": int(raw.get("hwnd") or 0),
            "pid": int(raw.get("pid") or 0),
            "window_title": title,
            "member_count": count,
            "visible_count": vis,
            "message": f"已连上「{title}」{count}（{eng_tag}），当前读到 {vis} 条消息。",
            "open_chats": open_chats,
            "diag": diag,
            "vision_diag": vdiag,
        }
    if mode == "main_window":
        return {
            "connected": True,
            "level": "ok",
            "mode": mode,
            "window_title": title,
            "member_count": count,
            "visible_count": vis,
            "message": f"已连上「{title}」{count}，当前读到 {vis} 条消息。提示：在微信双击该群可弹小窗，切别的聊天不断连。",
            "open_chats": open_chats,
            "diag": diag,
        }
    if mode == "session_preview_only":
        return {
            "connected": False,
            "level": "warn",
            "mode": mode,
            "window_title": title,
            "message": f"找到了「{title}」，请去电脑微信点开这个群（双击弹小窗更稳），点开后会自动变绿。",
            "open_chats": open_chats,
            "diag": diag,
        }
    guide = _diag_guidance(diag)
    if guide and not open_chats:
        return {
            "connected": False,
            "level": guide["level"],
            "mode": guide["code"],
            "action": guide["action"],
            "message": guide["message"],
            "detail": guide.get("detail", ""),
            "open_chats": [],
            "diag": diag,
        }
    opened_names = "、".join(c.get("name", "") for c in open_chats if c.get("name"))
    hint = f"（当前打开的窗口：{opened_names}）" if opened_names else ""
    return {
        "connected": False,
        "level": "error",
        "mode": mode,
        "action": "rescan",
        "message": f"微信里没看到「{name}」，可能改名或被折叠了{hint}。",
        "open_chats": open_chats,
        "diag": diag,
    }


def run_backfill_group(group_id: str, range_key: str = "today") -> dict:
    """Silently scroll up via background WM_MOUSEWHEEL and prepend historical messages in chronological order."""
    if range_key not in ("today", "3days", "week"):
        range_key = "today"
    cfg = load_config()
    grp = next((g for g in (cfg.get("groups") or []) if g.get("id") == group_id), None)
    store = STATE.get_store(group_id)
    if not grp or not store:
        return {"ok": False, "error": "未找到对应的微信群"}
    with STATE_LOCK:
        if group_id in BACKFILL_RUNNING:
            return {"ok": False, "error": "该群正在后台补录历史消息，请稍候。"}
        BACKFILL_RUNNING.add(group_id)
    t0 = time.monotonic()
    LOG.info("backfill start group_id=%s range=%s", group_id, range_key)
    try:
        b64 = base64.b64encode(grp["name"].encode("utf-8")).decode("ascii")
        timeout_sec = 45 if range_key == "today" else (75 if range_key == "3days" else 110)
        res = run_ps_reader(
            ["-MediaDir", str(MEDIA_DIR), "-BackfillGroupB64", b64, "-BackfillRange", range_key],
            timeout=timeout_sec,
        )
        if not res.get("ok"):
            err = res.get("error") or "补录失败"
            LOG.warning("backfill failed group_id=%s range=%s error=%s", group_id, range_key, err)
            msg_map = {
                "wechat_closed": "电脑微信未打开，请先打开微信。",
                "window_not_open": "未找到该群打开的窗口，请在微信双击该群弹出小窗后再补录。",
                "chat_list_not_found": "未定位到群聊消息列表，请确认微信版本为 4.0+。",
            }
            return {"ok": False, "error": msg_map.get(err, f"补录失败：{err}")}
        raw_msgs = res.get("messages") or []
        if isinstance(raw_msgs, dict):
            raw_msgs = [raw_msgs]
        ts = res.get("ts") or now_iso()
        with STATE_LOCK:
            if res.get("window_title"):
                store.window_title = str(res["window_title"])
            if "member_count" in res:
                store.member_count = str(res.get("member_count") or "")
            if res.get("mode"):
                store.mode = str(res["mode"])
            authoritative = bool(res.get("reached_cutoff") or res.get("reached_top"))
            merged = store.merge_backfill(raw_msgs, ts, range_key=range_key, authoritative=authoritative)
            today_msgs = store.get_today_messages()
            today_with_sender = sum(1 for m in today_msgs if m.get("sender"))
        non_sys = [m for m in raw_msgs if m.get("kind") not in ("time", "system")]
        raw_sender = sum(1 for m in non_sys if m.get("sender"))
        raw_avatar = sum(1 for m in non_sys if m.get("avatar_hash"))
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        LOG.info(
            "backfill done group_id=%s range=%s steps=%d raw=%d raw_sender=%d/%d raw_avatar=%d added=%d today=%d today_sender=%d/%d reached_cutoff=%s reached_top=%s elapsed_ms=%d",
            group_id, range_key, int(res.get("steps") or 0), len(non_sys),
            raw_sender, len(non_sys), raw_avatar, merged["added"],
            merged["today"], today_with_sender, len(today_msgs),
            bool(res.get("reached_cutoff")), bool(res.get("reached_top")), elapsed_ms,
        )
        return {
            "ok": True,
            "range": range_key,
            "steps": int(res.get("steps") or 0),
            "reached_cutoff": bool(res.get("reached_cutoff")),
            "reached_top": bool(res.get("reached_top")),
            **merged,
        }
    except Exception as exc:
        LOG.exception("backfill exception group_id=%s range=%s", group_id, range_key)
        return {"ok": False, "error": f"后台补录异常：{exc}"}
    finally:
        with STATE_LOCK:
            BACKFILL_RUNNING.discard(group_id)


def _delayed_auto_backfill(group_id: str, range_key: str = "today") -> None:
    # Let cloak move the independent window cleanly off-screen first
    time.sleep(0.9)
    if STOP_EVENT.is_set():
        return
    run_backfill_group(group_id, range_key)


def reader_loop() -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    while not STOP_EVENT.is_set():
        cfg = load_config()
        interval_ms = max(1200, int(float(cfg.get("poll_interval_sec", 2.0)) * 1000))
        LOG.info("reader daemon starting interval_ms=%d", interval_ms)
        proc = subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(READER_SCRIPT),
                "-ConfigPath",
                str(CONFIG_FILE),
                "-MediaDir",
                str(MEDIA_DIR),
                "-Daemon",
                "-IntervalMs",
                str(interval_ms),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        assert proc.stdout is not None and proc.stderr is not None

        def _drain_stderr(pipe) -> None:
            for err_line in pipe:
                s = err_line.strip()
                if s:
                    LOG.warning("reader stderr: %s", s[:400])

        threading.Thread(target=_drain_stderr, args=(proc.stderr,), daemon=True).start()
        for line in proc.stdout:
            if STOP_EVENT.is_set():
                proc.terminate()
                break
            line = line.strip()
            if not line:
                continue
            try:
                STATE.ingest_batch(json.loads(line))
            except json.JSONDecodeError:
                LOG.warning("reader invalid json line: %s", line[:200])
                continue
        proc.wait()
        if not STOP_EVENT.is_set():
            LOG.warning("reader daemon exited rc=%s, restarting in 2s", proc.returncode)
            time.sleep(2)


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def _send_json(self, data: dict, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        query = self.path.split("?", 1)[1] if "?" in self.path else ""

        if path in ("/", "/index.html"):
            html = INDEX_HTML.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html)
            return

        if path in ("/app_icon.png", "/favicon.ico"):
            target = APP_ICON_PNG if path == "/app_icon.png" else (APP_ICON_ICO if APP_ICON_ICO.exists() else APP_ICON_PNG)
            if target.exists():
                data = target.read_bytes()
                mime = "image/png" if target.suffix.lower() == ".png" else "image/x-icon"
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache, must-revalidate")
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path in ("/manual", "/manual.html"):
            if MANUAL_HTML.exists():
                html = MANUAL_HTML.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path.startswith("/api/media/"):
            fname = path.split("/api/media/", 1)[1]
            if re.match(r"^[a-zA-Z0-9_.-]+\.(png|jpg|jpeg|webp|bmp)$", fname):
                target = MEDIA_DIR / fname
                if not target.exists():
                    target = UPLOADS_DIR / fname
                if target.exists() and target.is_file():
                    mime = "image/png" if fname.lower().endswith(".png") else "image/jpeg"
                    data = target.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path.startswith("/api/exports/"):
            fname = path.split("/api/exports/", 1)[1]
            fname = urllib.parse.unquote(fname) if hasattr(urllib, "parse") else fname
            if re.match(r"^[^\\/:*?\"<>|]+\.csv$", fname):
                target = EXPORTS_DIR / fname
                if target.exists() and target.is_file():
                    data = target.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", f'attachment; filename="export.csv"; filename*=UTF-8\'\'{urllib.parse.quote(fname)}')
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path.startswith("/api/agent/job/"):
            jid = path.split("/api/agent/job/", 1)[1]
            with AGENT_JOBS_LOCK:
                job = AGENT_JOBS.get(jid)
            if not job:
                self._send_json({"ok": False, "error": "任务不存在"}, status=HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True, "job": job})
            return

        if path == "/api/state":
            with STATE_LOCK:
                cfg = load_config()
                STATE.sync_stores_with_config()
                groups_out = []
                for g in cfg.get("groups") or []:
                    gid = g["id"]
                    st = STATE.stores.get(gid)
                    raw_mode = st.mode if st else "waiting"
                    eff_mode = CLOAK.get_effective_mode(gid, raw_mode)
                    groups_out.append(
                        {
                            "id": gid,
                            "name": g["name"],
                            "enabled": g.get("enabled", True),
                            "mode": eff_mode,
                            "window_title": st.window_title if st else "",
                            "member_count": st.member_count if st else "",
                            "today_count": len(st.get_today_messages()) if st else 0,
                            "total_count": len(st.messages) if st else 0,
                            "backfilling": gid in BACKFILL_RUNNING,
                            "last_poll_at": st.last_poll_at if st else "",
                        }
                    )

                llm_cfg = dict(cfg.get("llm") or {})
                llm_cfg["provider"] = llm_client.normalize_provider_id(llm_cfg.get("provider", "deepseek"))
                raw_key = llm_cfg.pop("api_key", "")
                llm_cfg["has_api_key"] = bool(raw_key.strip())
                llm_cfg["api_key_masked"] = llm_client.mask_api_key(raw_key)
                llm_cfg["vision_status"] = llm_client.get_vision_status(cfg.get("llm") or {})
                llm_cfg["vision_supported"] = llm_cfg["vision_status"] == "vision"

                # Optional active group details
                active_gid = ""
                for kv in query.split("&"):
                    if kv.startswith("group_id="):
                        active_gid = kv.split("=", 1)[1]
                valid_gids = {g["id"] for g in groups_out}
                if (not active_gid or active_gid not in valid_gids) and groups_out:
                    active_gid = groups_out[0]["id"]

                active_store = STATE.stores.get(active_gid) if active_gid else None
                group_name_map = {g["id"]: g["name"] for g in groups_out}
                all_ledgers = []
                for gid, st in STATE.stores.items():
                    for lg in st.load_ledgers():
                        item = dict(lg)
                        item["group_id"] = gid
                        item["group_name"] = group_name_map.get(gid, gid)
                        all_ledgers.append(item)
                all_ledgers.sort(key=lambda x: x.get("updated_at", ""), reverse=True)

                payload = {
                    "app": {
                        "version": APP_VERSION,
                        "boot_id": BOOT_ID,
                        "data_dir": str(DATA_ROOT),
                        "wechat_running": STATE.wechat_running,
                        "legacy_wechat_running": STATE.legacy_wechat_running,
                        "wechat_diag": STATE.wechat_diag,
                        "autostart": scheduler.get_autostart_status(),
                        "cloaked_count": CLOAK.cloaked_count(),
                        "last_poll_at": STATE.last_poll_at,
                        "last_error": STATE.last_error,
                    },
                    "default_scope": cfg.get("default_scope", "today"),
                    "max_context_messages": cfg.get("max_context_messages", 300),
                    "settings": {
                        "auto_dock_windows": bool((cfg.get("settings") or {}).get("auto_dock_windows", True)),
                        "auto_recloak_on_blur": bool((cfg.get("settings") or {}).get("auto_recloak_on_blur", True)),
                        "notify_enabled": bool((cfg.get("settings") or {}).get("notify_enabled", True)),
                        "enable_ocr": bool((cfg.get("settings") or {}).get("enable_ocr", True)),
                    },
                    "providers": llm_client.PROVIDERS,
                    "llm": llm_cfg,
                    "groups": groups_out,
                    "active_group_id": active_gid,
                    "today_messages": active_store.get_today_messages()[-80:] if active_store else [],
                    "all_messages": active_store.messages[-100:] if active_store else [],
                    "chat_history": active_store.load_chat() if active_store else [],
                    "ledgers": all_ledgers,
                    "schedules": SCHEDULER.load_tasks(),
                    "schedule_runs": SCHEDULER.load_runs()[:30],
                    "running_schedule_ids": list(SCHEDULER.running_ids),
                    "task_templates": scheduler.TASK_TEMPLATES,
                    "reply_rules": REPLIES.load_rules(),
                    "reply_drafts": REPLIES.load_drafts()[:40],
                    "reply_auto_paused": REPLIES.auto_paused,
                    "reply_templates": reply_engine.REPLY_RULE_TEMPLATES,
                    "bot_avatars": reply_engine.BOT_AVATARS,
                    "knowledge_bases": KB.load_index(),
                }
            self._send_json(payload)
            return

        if path == "/api/logs":
            limit = 200
            for kv in query.split("&"):
                if kv.startswith("lines="):
                    try:
                        limit = int(kv.split("=", 1)[1])
                    except ValueError:
                        limit = 200
            lf = app_logger.get_log_file()
            self._send_json({
                "ok": True,
                "path": str(lf) if lf else "",
                "lines": app_logger.read_tail_lines(limit),
            })
            return

        if path == "/api/wechat/scan":
            try:
                data = run_ps_reader(["-Scan"], timeout=12)
                open_chats = data.get("open_chats") or []
                sessions = data.get("sessions") or []
                if isinstance(open_chats, dict):
                    open_chats = [open_chats]
                if isinstance(sessions, dict):
                    sessions = [sessions]
                seen = set()
                merged = []
                for item in [*open_chats, *sessions]:
                    nm = (item.get("name") or "").strip()
                    if nm and nm not in seen:
                        seen.add(nm)
                        merged.append(item)
                diag = _normalize_wechat_diag(data.get("diag"))
                guide = _diag_guidance(diag) if not merged else None
                self._send_json({
                    "ok": True,
                    "wechat_running": bool(data.get("wechat_running")),
                    "legacy_wechat_running": bool(data.get("legacy_wechat_running")),
                    "chats": merged,
                    "diag": diag,
                    "guidance": guide,
                })
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            body = self._read_json()
        except Exception as exc:
            self._send_json({"ok": False, "error": f"请求格式错误：{exc}"}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/app/activate":
            focus_only = bool(body.get("focus_only", False))
            cfg = load_config()
            port = int(cfg.get("port", 8765))
            hwnd = open_client_window(f"http://127.0.0.1:{port}", focus_only=focus_only)
            self._send_json({"ok": True, "activated": bool(hwnd), "hwnd": hwnd})
            return

        if path == "/api/logs/open_dir":
            lf = app_logger.get_log_file()
            log_dir = lf.parent if lf else (DATA_ROOT / "logs")
            log_dir.mkdir(parents=True, exist_ok=True)
            try:
                if lf and lf.exists():
                    subprocess.Popen(["explorer.exe", f"/select,{lf}"])
                else:
                    subprocess.Popen(["explorer.exe", str(log_dir)])
                self._send_json({"ok": True, "path": str(lf or log_dir)})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)})
            return

        if path == "/api/wechat/send":
            gids = reply_engine.normalize_group_ids(body)
            text = str(body.get("text") or "").strip()
            mode = str(body.get("mode") or "fill").strip()
            draft_id = str(body.get("draft_id") or "").strip()
            cfg = load_config()
            gmap = {g.get("id"): g for g in (cfg.get("groups") or [])}
            targets = [(gid, gmap[gid]["name"]) for gid in gids if gid in gmap]
            if not targets:
                self._send_json({"ok": False, "error": "请至少选择一个有效的微信群"}, status=HTTPStatus.BAD_REQUEST)
                return
            res = REPLIES.execute_send_or_fill_multi(
                targets=targets,
                text=text,
                mode=mode,
                draft_id=draft_id,
            )
            self._send_json(res)
            return

        if path == "/api/replies/format":
            gids = reply_engine.normalize_group_ids(body)
            text = str(body.get("text") or "")
            tone = str(body.get("tone") or "human").strip()
            user_intent = str(body.get("user_intent") or "").strip()
            cfg = load_config()
            gmap = {g.get("id"): g["name"] for g in (cfg.get("groups") or [])}
            names = [gmap[g] for g in gids if g in gmap]
            gname = "、".join(names[:3]) + (f" 等 {len(names)} 个群" if len(names) > 3 else "")
            res = REPLIES.create_manual_draft(
                group_id=gids[0] if gids else "",
                group_name=gname,
                source_text=text,
                tone=tone,
                user_intent=user_intent,
            )
            self._send_json(res)
            return

        if path == "/api/replies/rules/save":
            if not reply_engine.normalize_group_ids(body):
                self._send_json({"ok": False, "error": "请至少选择一个监听微信群"}, status=HTTPStatus.BAD_REQUEST)
                return
            item = REPLIES.upsert_rule(body)
            self._send_json({"ok": True, "rule": item})
            return

        if path == "/api/replies/rules/toggle":
            r = REPLIES.toggle_rule(str(body.get("id") or "").strip())
            self._send_json({"ok": bool(r), "rule": r})
            return

        if path == "/api/replies/rules/delete":
            REPLIES.delete_rule(str(body.get("id") or "").strip())
            self._send_json({"ok": True})
            return

        if path == "/api/replies/drafts/action":
            did = str(body.get("id") or "").strip()
            act = str(body.get("action") or "dismiss").strip()
            txt = str(body.get("draft_text") or "")
            res = REPLIES.update_draft_status(did, act, txt)
            self._send_json({"ok": bool(res), "draft": res})
            return

        if path == "/api/replies/drafts/clear_history":
            REPLIES.clear_history()
            self._send_json({"ok": True})
            return

        if path == "/api/replies/pause":
            paused = REPLIES.set_auto_paused(bool(body.get("paused", False)))
            self._send_json({"ok": True, "auto_paused": paused})
            return

        if path == "/api/replies/test_bot":
            bot_cfg = body.get("bot") if isinstance(body.get("bot"), dict) else {}
            sim_sender = str(body.get("sender") or "").strip()
            sim_msg = str(body.get("message") or "").strip()
            gid = str(body.get("group_id") or "").strip()
            chat_type = str(body.get("chat_type") or "auto").strip()
            if not sim_msg:
                self._send_json({"ok": False, "error": "请输入模拟对方发送的消息"}, status=HTTPStatus.BAD_REQUEST)
                return
            res = REPLIES.test_bot(bot_cfg, sim_sender, sim_msg, gid, chat_type=chat_type)
            self._send_json(res)
            return

        if path == "/api/kb/doc/upload":
            name = str(body.get("name") or "资料.txt").strip()
            data_b64 = str(body.get("data_b64") or "").strip()
            if not data_b64:
                self._send_json({"ok": False, "error": "文件内容为空"}, status=HTTPStatus.BAD_REQUEST)
                return
            if "," in data_b64 and data_b64.startswith("data:"):
                data_b64 = data_b64.split(",", 1)[1]
            raw = base64.b64decode(data_b64)
            res = KB.add_document(name, raw)
            LOG.info("kb doc upload name_len=%d ok=%s", len(name), res.get("ok"))
            self._send_json(res)
            return

        if path == "/api/kb/doc/delete":
            KB.delete_document(str(body.get("id") or "").strip())
            self._send_json({"ok": True})
            return

        if path == "/api/kb/qa/save":
            res = KB.upsert_qa(body)
            self._send_json(res)
            return

        if path == "/api/kb/qa/delete":
            KB.delete_qa(str(body.get("id") or "").strip())
            self._send_json({"ok": True})
            return

        if path == "/api/wechat/launch":
            self._send_json(launch_wechat())
            return

        if path == "/api/wechat/wake-uia":
            try:
                want_restart = bool(body.get("restart_wechat", False))
                ensure_qt_accessibility_env()
                data = run_ps_reader(["-WakeUia", "-Scan"], timeout=14)
                open_chats = data.get("open_chats") or []
                sessions = data.get("sessions") or []
                if isinstance(open_chats, dict):
                    open_chats = [open_chats]
                if isinstance(sessions, dict):
                    sessions = [sessions]
                seen = set()
                merged = []
                for item in [*open_chats, *sessions]:
                    nm = (item.get("name") or "").strip()
                    if nm and nm not in seen:
                        seen.add(nm)
                        merged.append(item)
                diag = _normalize_wechat_diag(data.get("diag"))
                restarted = False
                restart_msg = ""
                is_uia_active = bool(merged) and diag.get("engine") == "uia"
                if want_restart and not is_uia_active:
                    rr = restart_wechat_with_accessibility()
                    restarted = bool(rr.get("restarted"))
                    restart_msg = rr.get("message") or rr.get("error") or ""
                guide = _diag_guidance(diag) if not merged else None
                LOG.info("wake_uia completed chats=%d engine=%s restarted=%s diag_code=%s", len(merged), diag.get("engine", ""), restarted, diag.get("code", ""))
                self._send_json({
                    "ok": True,
                    "woke": is_uia_active,
                    "restarted": restarted,
                    "message": restart_msg,
                    "wechat_running": bool(data.get("wechat_running")),
                    "chats": merged,
                    "diag": diag,
                    "guidance": guide,
                })
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/api/app/relaunch-admin":
            try:
                self._send_json(relaunch_as_admin())
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/api/wechat/dock":
            action = str(body.get("action") or "cloak").strip()
            target_gid = str(body.get("group_id") or "").strip()
            target_name = str(body.get("name") or "").strip()
            try:
                cfg = load_config()
                if not target_gid and target_name:
                    for g in cfg.get("groups") or []:
                        if g.get("name") == target_name:
                            target_gid = g.get("id", "")
                            break
                # If we haven't captured this group's live HWND yet, do one fast probe
                if target_gid and action in ("dock", "cloak", "summon", "bring_front"):
                    st_cur = STATE.stores.get(target_gid)
                    if not (target_gid in CLOAK.records) and target_name:
                        pr = probe_wechat_group(target_name)
                        if pr.get("hwnd") and pr.get("mode") in ("independent_window", "independent_minimized"):
                            CLOAK.observe_group_window(target_gid, target_name, int(pr["hwnd"]), int(pr.get("pid") or 0), pr["mode"])

                auto_recloak = bool((cfg.get("settings") or {}).get("auto_recloak_on_blur", True))
                if action in ("dock", "cloak"):
                    res = CLOAK.cloak_group(target_gid)
                elif action in ("summon", "bring_front"):
                    res = CLOAK.summon_group(target_gid, auto_recloak=auto_recloak) if target_gid else CLOAK.restore_all(mark_released=False)
                elif action == "release":
                    res = CLOAK.release_group(target_gid, focus=True) if target_gid else CLOAK.restore_all(mark_released=True)
                elif action == "restore_all":
                    res = CLOAK.restore_all(mark_released=True)
                else:
                    res = {"ok": False, "error": f"不支持的窗口操作：{action}"}
                LOG.info("api dock action=%s group_id=%s ok=%s count=%s", action, target_gid, res.get("ok"), res.get("count"))
                self._send_json(res)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)})
            return

        if path == "/api/settings/save":
            with STATE_LOCK:
                cfg = load_config()
                st_cfg = dict(cfg.get("settings") or {})
                for key in ("auto_dock_windows", "auto_recloak_on_blur", "notify_enabled", "enable_ocr"):
                    if key in body:
                        st_cfg[key] = bool(body[key])
                cfg["settings"] = st_cfg
                save_config(cfg)
            auto_res = {"ok": True}
            if "autostart" in body:
                auto_res = scheduler.set_autostart(bool(body["autostart"]))
            if st_cfg.get("auto_dock_windows", True):
                CLOAK.cloak_group("")
            else:
                CLOAK.restore_all(mark_released=False)
            self._send_json({"ok": bool(auto_res.get("ok", True)), "settings": st_cfg, "autostart": scheduler.get_autostart_status(), "error": auto_res.get("error", "")})
            return

        if path == "/api/system/autostart":
            enabled = bool(body.get("enabled", False))
            self._send_json(scheduler.set_autostart(enabled))
            return

        if path == "/api/schedules/save":
            if not reply_engine.normalize_group_ids(body):
                self._send_json({"ok": False, "error": "请至少选择一个目标微信群"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not str(body.get("prompt") or "").strip():
                self._send_json({"ok": False, "error": "请填写整理任务说明"}, status=HTTPStatus.BAD_REQUEST)
                return
            item = SCHEDULER.upsert_task(body)
            self._send_json({"ok": True, "task": item})
            return

        if path == "/api/schedules/toggle":
            t = SCHEDULER.toggle_task(str(body.get("id") or "").strip())
            self._send_json({"ok": bool(t), "task": t})
            return

        if path == "/api/schedules/delete":
            SCHEDULER.delete_task(str(body.get("id") or "").strip())
            self._send_json({"ok": True})
            return

        if path == "/api/schedules/run":
            res = SCHEDULER.run_task_async(str(body.get("id") or "").strip(), trigger="manual")
            self._send_json(res)
            return

        if path == "/api/ledgers/save_from_table":
            gid = str(body.get("group_id") or "").strip()
            name = str(body.get("name") or "").strip() or f"数据台账_{datetime.now().strftime('%m%d')}"
            cols = [str(c).strip() for c in (body.get("columns") or []) if str(c).strip()]
            rows = body.get("rows") or []
            store = STATE.get_store(gid)
            if not store or not cols:
                self._send_json({"ok": False, "error": "缺少群聊或表头信息"}, status=HTTPStatus.BAD_REQUEST)
                return
            with STATE_LOCK:
                entry = store.upsert_ledger(name, cols, rows, summary="从对话表格保存")
            self._send_json({"ok": True, "ledger": entry})
            return

        if path == "/api/ledgers/export":
            gid = str(body.get("group_id") or "").strip()
            name = str(body.get("name") or "").strip()
            store = STATE.get_store(gid)
            if not store:
                self._send_json({"ok": False, "error": "未找到目标群"}, status=HTTPStatus.NOT_FOUND)
                return
            lg = next((l for l in store.load_ledgers() if l.get("name") == name), None)
            if not lg:
                self._send_json({"ok": False, "error": "未找到对应台账"}, status=HTTPStatus.NOT_FOUND)
                return
            exp = agent_engine._write_csv_export(EXPORTS_DIR, lg["name"], lg.get("columns") or [], lg.get("rows") or [])
            self._send_json({"ok": True, "export": exp})
            return

        if path == "/api/ledgers/delete":
            gid = str(body.get("group_id") or "").strip()
            name = str(body.get("name") or "").strip()
            store = STATE.get_store(gid)
            if store:
                with STATE_LOCK:
                    store.delete_ledger(name)
            self._send_json({"ok": True})
            return

        if path == "/api/agent/start":
            gid = str(body.get("group_id") or "").strip()
            question = str(body.get("question") or "").strip()
            explicit_scope = str(body.get("scope") or "").strip()
            raw_attachments = body.get("attachments") or []
            if not gid or (not question and not raw_attachments):
                self._send_json({"ok": False, "error_code": "bad_request", "error": "请先选择微信群并输入您的问题"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not question:
                question = "请结合当前群聊记录与历史台账，帮我深度整理附带的文件/图片内容"

            cfg = load_config()
            llm_cfg = dict(cfg.get("llm") or {})
            if not (llm_cfg.get("api_key") or "").strip():
                self._send_json({"ok": False, "error_code": "missing_key", "error": "还没填 AI 密钥，请先完成设置。", "action": "edit_key"}, status=HTTPStatus.BAD_REQUEST)
                return
            group_info = next((g for g in (cfg.get("groups") or []) if g.get("id") == gid), None)
            store = STATE.get_store(gid)
            if not group_info or not store:
                self._send_json({"ok": False, "error_code": "group_not_found", "error": "未找到对应的微信群配置"}, status=HTTPStatus.NOT_FOUND)
                return

            if not store.messages and not raw_attachments and not store.load_ledgers():
                self._send_json(
                    {
                        "ok": False,
                        "error_code": "empty_messages",
                        "error": "该群还没有读到任何消息记录，请先在电脑微信打开该群窗口。",
                        "action": "open_wechat_group",
                    },
                    status=HTTPStatus.OK,
                )
                return

            jid = "job_" + uuid.uuid4().hex[:10]
            job_state = {
                "id": jid,
                "status": "running",
                "steps": [],
                "error": "",
                "error_obj": None,
                "user_turn": None,
                "ai_turn": None,
            }
            with AGENT_JOBS_LOCK:
                AGENT_JOBS[jid] = job_state

            resolved_atts = []
            for a in raw_attachments:
                item = {
                    "name": a.get("name", "附件"),
                    "kind": a.get("kind", "file"),
                    "mime": a.get("mime", "image/png"),
                    "text": a.get("text", ""),
                    "preview_url": a.get("preview_url", ""),
                }
                if item["kind"] == "image" and a.get("saved_name"):
                    p = UPLOADS_DIR / str(a["saved_name"])
                    if p.exists() and p.stat().st_size <= 6 * 1024 * 1024:
                        item["data_b64"] = base64.b64encode(p.read_bytes()).decode("ascii")
                resolved_atts.append(item)

            def _run_job() -> None:
                def _on_step(step_dict: dict) -> None:
                    with AGENT_JOBS_LOCK:
                        # Update existing step number in place or append
                        st_list = AGENT_JOBS[jid]["steps"]
                        idx = next((i for i, s in enumerate(st_list) if s.get("step") == step_dict.get("step")), None)
                        if idx is not None:
                            st_list[idx] = dict(step_dict)
                        else:
                            st_list.append(dict(step_dict))

                try:
                    with STATE_LOCK:
                        history = store.load_chat()
                    res = agent_engine.run_agent(
                        llm_cfg=llm_cfg,
                        group_name=group_info["name"],
                        store=store,
                        parse_scope_fn=parse_requested_scope,
                        exports_dir=EXPORTS_DIR,
                        question=question,
                        default_scope=explicit_scope or cfg.get("default_scope", "today"),
                        history=history,
                        attachments=resolved_atts,
                        on_step=_on_step,
                        max_steps=6,
                        media_dir=MEDIA_DIR,
                        ensure_ocr_fn=store.ensure_images_ocr,
                    )
                    # Persist any newly auto-probed vision capability into config.json
                    _persist_vision_cache(llm_cfg)
                    ts = now_iso()
                    user_turn = {
                        "id": "m_" + uuid.uuid4().hex[:10],
                        "role": "user",
                        "content": question,
                        "ts": ts,
                        "mode": "agent",
                        "scope_label": res["scope_label"],
                        "msg_count": res["msg_count"],
                        "attachments": [{"name": a["name"], "kind": a["kind"], "preview_url": a["preview_url"]} for a in resolved_atts],
                    }
                    ai_turn = {
                        "id": "m_" + uuid.uuid4().hex[:10],
                        "role": "assistant",
                        "mode": "agent",
                        "content": res["answer"],
                        "steps": res["steps"],
                        "exports": res["exports"],
                        "updated_ledgers": res["updated_ledgers"],
                        "ts": now_iso(),
                        "scope_label": res["scope_label"],
                        "msg_count": res["msg_count"],
                        "model": res["model"],
                        "provider_name": res["provider_name"],
                        "elapsed_ms": res["elapsed_ms"],
                        "raw_messages": res["cited_messages"],
                    }
                    with STATE_LOCK:
                        updated = store.load_chat()
                        updated.extend([user_turn, ai_turn])
                        store.save_chat(updated)
                    with AGENT_JOBS_LOCK:
                        AGENT_JOBS[jid]["status"] = "done"
                        AGENT_JOBS[jid]["user_turn"] = user_turn
                        AGENT_JOBS[jid]["ai_turn"] = ai_turn
                    LOG.info(
                        "agent done group_id=%s model=%s steps=%d msg_count=%d elapsed_ms=%d",
                        gid, res.get("model"), len(res.get("steps") or []), res.get("msg_count", 0), res.get("elapsed_ms", 0),
                    )
                except llm_client.LLMError as exc:
                    LOG.warning("agent llm_error group_id=%s code=%s", gid, exc.code)
                    with AGENT_JOBS_LOCK:
                        AGENT_JOBS[jid]["status"] = "error"
                        AGENT_JOBS[jid]["error"] = exc.user_message
                        AGENT_JOBS[jid]["error_obj"] = exc.to_dict()
                except Exception as exc:
                    LOG.exception("agent exception group_id=%s", gid)
                    with AGENT_JOBS_LOCK:
                        AGENT_JOBS[jid]["status"] = "error"
                        AGENT_JOBS[jid]["error"] = str(exc)
                        AGENT_JOBS[jid]["error_obj"] = {"ok": False, "error_code": "unknown", "error": str(exc), "detail": str(exc), "action": "retry"}

            threading.Thread(target=_run_job, daemon=True).start()
            self._send_json({"ok": True, "job_id": jid})
            return

        if path == "/api/groups/test":
            try:
                res = probe_wechat_group(str(body.get("name", "")))
                self._send_json({"ok": True, **res})
            except Exception as exc:
                self._send_json({"ok": False, "connected": False, "level": "error", "message": str(exc)})
            return

        if path == "/api/groups/backfill":
            gid = str(body.get("group_id") or "").strip()
            range_key = str(body.get("range") or "today").strip()
            res = run_backfill_group(gid, range_key)
            self._send_json(res)
            return

        if path == "/api/groups/save":
            name = str(body.get("name", "")).strip()
            gid = str(body.get("id", "")).strip()
            if not name:
                self._send_json({"ok": False, "error": "群名称不能为空"}, status=HTTPStatus.BAD_REQUEST)
                return
            with STATE_LOCK:
                cfg = load_config()
                groups = list(cfg.get("groups") or [])
                if gid:
                    found = False
                    for g in groups:
                        if g.get("id") == gid:
                            g["name"] = name
                            g["enabled"] = True
                            found = True
                            break
                    if not found:
                        groups.append({"id": gid, "name": name, "enabled": True})
                else:
                    gid = "grp_" + uuid.uuid4().hex[:8]
                    groups.append({"id": gid, "name": name, "enabled": True})
                cfg["groups"] = groups
                save_config(cfg)
                STATE.sync_stores_with_config()
            self._send_json({"ok": True, "id": gid, "name": name})
            return

        if path == "/api/groups/delete":
            gid = str(body.get("id", "")).strip()
            CLOAK.release_group(gid, focus=False)
            with STATE_LOCK:
                cfg = load_config()
                cfg["groups"] = [g for g in (cfg.get("groups") or []) if g.get("id") != gid]
                save_config(cfg)
                STATE.sync_stores_with_config()
            self._send_json({"ok": True})
            return

        if path == "/api/llm/save":
            with STATE_LOCK:
                cfg = load_config()
                llm_cfg = dict(cfg.get("llm") or {})
                if "provider" in body:
                    llm_cfg["provider"] = llm_client.normalize_provider_id(str(body["provider"]))
                for field in ("protocol", "base_url", "model"):
                    if field in body:
                        llm_cfg[field] = str(body[field]).strip()
                if "temperature" in body:
                    llm_cfg["temperature"] = float(body["temperature"])
                if body.get("clear_api_key"):
                    llm_cfg["api_key"] = ""
                elif "api_key" in body and str(body["api_key"]).strip():
                    llm_cfg["api_key"] = str(body["api_key"]).strip()
                if not llm_cfg.get("api_key"):
                    self._send_json({"ok": False, "error": "请先填写 API 密钥"}, status=HTTPStatus.BAD_REQUEST)
                    return
                if not llm_cfg.get("base_url") or not llm_cfg.get("model"):
                    self._send_json({"ok": False, "error": "请完整填写接口地址和模型名称"}, status=HTTPStatus.BAD_REQUEST)
                    return
                cfg["llm"] = llm_cfg
                if "default_scope" in body and body["default_scope"] in ("today", "2days", "3days", "week", "all"):
                    cfg["default_scope"] = body["default_scope"]
                save_config(cfg)
            prov = llm_client.get_provider(llm_cfg.get("provider", ""))
            # Auto-probe unknown/custom models in background so UI & OCR skip stay accurate
            if llm_client.get_vision_status(llm_cfg) == "unknown":
                def _bg_probe(c_copy: dict) -> None:
                    llm_client.probe_vision_support(c_copy)
                    _persist_vision_cache(c_copy)
                threading.Thread(target=_bg_probe, args=(dict(llm_cfg),), daemon=True).start()
            self._send_json({
                "ok": True,
                "provider_name": prov["name"] if prov else "自定义",
                "model": llm_cfg.get("model", ""),
                "vision_status": llm_client.get_vision_status(llm_cfg),
            })
            return

        if path == "/api/llm/test":
            cfg = load_config()
            saved_llm = dict(cfg.get("llm") or {})
            test_cfg = {
                "provider": str(body.get("provider") or saved_llm.get("provider", "deepseek")).strip(),
                "protocol": str(body.get("protocol") or saved_llm.get("protocol", "openai")).strip(),
                "base_url": str(body.get("base_url") or saved_llm.get("base_url", "")).strip(),
                "model": str(body.get("model") or saved_llm.get("model", "")).strip(),
                "api_key": str(body.get("api_key") or "").strip() or str(saved_llm.get("api_key", "")).strip(),
                "temperature": float(body.get("temperature", saved_llm.get("temperature", 0.2))),
            }
            try:
                res = llm_client.test_connection(test_cfg)
                _persist_vision_cache(test_cfg)
                self._send_json(res)
            except llm_client.LLMError as exc:
                self._send_json(exc.to_dict())
            except Exception as exc:
                self._send_json({"ok": False, "error_code": "unknown", "error": f"测试失败：{exc}", "detail": str(exc), "action": "retry"})
            return

        if path == "/api/llm/test_and_save":
            cfg = load_config()
            saved_llm = dict(cfg.get("llm") or {})
            new_cfg = {
                "provider": str(body.get("provider") or saved_llm.get("provider", "zhipu")).strip(),
                "protocol": str(body.get("protocol") or saved_llm.get("protocol", "openai")).strip(),
                "base_url": str(body.get("base_url") or saved_llm.get("base_url", "")).strip(),
                "model": str(body.get("model") or saved_llm.get("model", "")).strip(),
                "api_key": str(body.get("api_key") or "").strip() or str(saved_llm.get("api_key", "")).strip(),
                "temperature": float(body.get("temperature", saved_llm.get("temperature", 0.2))),
            }
            try:
                res = llm_client.test_connection(new_cfg)
            except llm_client.LLMError as exc:
                self._send_json(exc.to_dict())
                return
            except Exception as exc:
                self._send_json({"ok": False, "error_code": "unknown", "error": f"验证失败：{exc}", "detail": str(exc), "action": "retry"})
                return

            with STATE_LOCK:
                cfg = load_config()
                vcache = dict((cfg.get("llm") or {}).get("vision_cache") or {})
                if res.get("vision_cache_key"):
                    vcache[res["vision_cache_key"]] = bool(res.get("vision_supported"))
                new_cfg["vision_cache"] = vcache
                cfg["llm"] = new_cfg
                if "default_scope" in body and body["default_scope"] in ("today", "2days", "3days", "week", "all"):
                    cfg["default_scope"] = body["default_scope"]
                save_config(cfg)
            self._send_json(res)
            return

        if path == "/api/attachments/upload":
            name = str(body.get("name") or "附件").strip()
            mime = str(body.get("mime") or "").strip()
            data_b64 = str(body.get("data_b64") or "").strip()
            if not data_b64:
                self._send_json({"ok": False, "error": "附件数据为空"}, status=HTTPStatus.BAD_REQUEST)
                return
            if "," in data_b64 and data_b64.startswith("data:"):
                data_b64 = data_b64.split(",", 1)[1]
            raw = base64.b64decode(data_b64)
            if len(raw) > 20 * 1024 * 1024:
                self._send_json({"ok": False, "error": "单个文件请控制在 20MB 以内"}, status=HTTPStatus.BAD_REQUEST)
                return
            ext = Path(name).suffix.lower()
            if not ext:
                ext = ".png" if "png" in mime else (".jpg" if "jpeg" in mime or "jpg" in mime else ".txt")
                name = name + ext
            uid = "att_" + uuid.uuid4().hex[:10]
            saved_name = f"{uid}{ext}"
            saved_path = UPLOADS_DIR / saved_name
            saved_path.write_bytes(raw)
            is_img = ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp")
            # Skip OCR for uploaded images when user's active LLM supports multimodal vision
            cfg_now = load_config()
            if is_img and llm_client.is_vision_supported(cfg_now.get("llm") or {}, allow_probe=False):
                parsed = {"ok": True, "text": "", "error": ""}
            else:
                parsed = file_parser.parse_file(saved_path)
            self._send_json(
                {
                    "ok": True,
                    "id": uid,
                    "name": name,
                    "kind": "image" if is_img else "file",
                    "mime": mime or ("image/png" if ext == ".png" else "image/jpeg"),
                    "text": parsed.get("text", ""),
                    "chars": len(parsed.get("text", "")),
                    "parse_error": "" if parsed.get("ok") else parsed.get("error", ""),
                    "preview_url": f"/api/media/{saved_name}" if is_img else "",
                    "saved_name": saved_name,
                }
            )
            return

        if path == "/api/chat/ask":
            gid = str(body.get("group_id", "")).strip()
            question = str(body.get("question", "")).strip()
            explicit_scope = str(body.get("scope", "")).strip()
            raw_attachments = body.get("attachments") or []
            if not gid or (not question and not raw_attachments):
                self._send_json({"ok": False, "error_code": "bad_request", "error": "请先选择微信群并输入您的问题"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not question:
                question = "请结合当前群聊记录，帮我解析并整理附带的文件/图片内容"

            cfg = load_config()
            llm_cfg = dict(cfg.get("llm") or {})
            if not (llm_cfg.get("api_key") or "").strip():
                self._send_json({"ok": False, "error_code": "missing_key", "error": "还没填 AI 密钥，请先完成设置。", "action": "edit_key"}, status=HTTPStatus.BAD_REQUEST)
                return

            group_info = next((g for g in (cfg.get("groups") or []) if g.get("id") == gid), None)
            store = STATE.get_store(gid)
            if not group_info or not store:
                self._send_json({"ok": False, "error_code": "group_not_found", "error": "未找到对应的微信群配置"}, status=HTTPStatus.NOT_FOUND)
                return

            spec = parse_requested_scope(
                question,
                explicit_scope,
                cfg.get("default_scope", "today"),
                int(cfg.get("max_context_messages", 300)),
            )
            with STATE_LOCK:
                store.refresh_pending_files()
                ctx_msgs = store.select_messages(spec)
                history = store.load_chat()
                has_any_history = len(store.messages) > 0

            if not ctx_msgs and not raw_attachments:
                self._send_json(
                    {
                        "ok": False,
                        "error_code": "empty_messages",
                        "error": f"「{spec['label']}」还没有读到新消息，本次未调用 AI（不扣费）。",
                        "action": "try_all_scope" if has_any_history else "open_wechat_group",
                        "has_any_history": has_any_history,
                    },
                    status=HTTPStatus.OK,
                )
                return

            resolved_atts = []
            for att in raw_attachments:
                item = {
                    "name": att.get("name", "附件"),
                    "kind": att.get("kind", "file"),
                    "mime": att.get("mime", "image/png"),
                    "text": att.get("text", ""),
                    "preview_url": att.get("preview_url", ""),
                }
                if item["kind"] == "image" and att.get("saved_name"):
                    p = UPLOADS_DIR / str(att["saved_name"])
                    if p.exists() and p.stat().st_size <= 6 * 1024 * 1024:
                        item["data_b64"] = base64.b64encode(p.read_bytes()).decode("ascii")
                resolved_atts.append(item)

            try:
                res = llm_client.chat_analyze(
                    cfg=llm_cfg,
                    group_name=group_info["name"],
                    scope_label=spec["label"],
                    context_messages=ctx_msgs,
                    history=history,
                    question=question,
                    attachments=resolved_atts,
                    media_dir=MEDIA_DIR,
                    ensure_ocr_fn=store.ensure_images_ocr,
                )
                _persist_vision_cache(llm_cfg)
                LOG.info(
                    "chat done group_id=%s model=%s msg_count=%d vision=%s elapsed_ms=%d",
                    gid, res.get("model"), len(ctx_msgs), llm_client.get_vision_status(llm_cfg), res.get("elapsed_ms", 0),
                )
            except llm_client.LLMError as exc:
                LOG.warning("chat llm_error group_id=%s code=%s", gid, exc.code)
                self._send_json(exc.to_dict(), status=HTTPStatus.BAD_GATEWAY)
                return
            except Exception as exc:
                LOG.exception("chat exception group_id=%s", gid)
                self._send_json({"ok": False, "error_code": "unknown", "error": f"分析失败：{exc}", "detail": str(exc), "action": "retry"}, status=HTTPStatus.BAD_GATEWAY)
                return

            ts = now_iso()
            user_turn = {
                "id": "m_" + uuid.uuid4().hex[:10],
                "role": "user",
                "content": question,
                "ts": ts,
                "scope_label": spec["label"],
                "msg_count": len(ctx_msgs),
                "attachments": [{"name": a["name"], "kind": a["kind"], "preview_url": a["preview_url"]} for a in resolved_atts],
            }
            ai_turn = {
                "id": "m_" + uuid.uuid4().hex[:10],
                "role": "assistant",
                "content": res["answer"],
                "ts": now_iso(),
                "scope_label": spec["label"],
                "msg_count": len(ctx_msgs),
                "model": res["model"],
                "provider_name": res.get("provider_name", ""),
                "elapsed_ms": res["elapsed_ms"],
                "raw_messages": ctx_msgs[-60:],
            }
            with STATE_LOCK:
                updated = store.load_chat()
                updated.extend([user_turn, ai_turn])
                store.save_chat(updated)

            self._send_json({"ok": True, "user_turn": user_turn, "ai_turn": ai_turn})
            return

        if path == "/api/chat/clear":
            gid = str(body.get("group_id", "")).strip()
            store = STATE.get_store(gid)
            if store:
                with STATE_LOCK:
                    store.save_chat([])
            self._send_json({"ok": True})
            return

        if path == "/api/shutdown":
            self._send_json({"ok": True})
            threading.Thread(target=shutdown_app, args=(False,), daemon=True).start()
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def is_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def shutdown_app(close_ui_window: bool = True) -> None:
    """Cleanly exit the client: restore cloaked WeChat windows, remove tray icon, close UI window, stop server."""
    LOG.info("shutdown requested close_ui=%s", close_ui_window)
    CLOAK.restore_all(mark_released=False)
    if TRAY_REF is not None:
        TRAY_REF.stop()
    if close_ui_window:
        window_cloak.close_app_window(APP_WIN_TITLE, cached_hwnd=APP_WINDOW_HWND)
    STOP_EVENT.set()
    if SERVER_REF is not None:
        try:
            SERVER_REF.shutdown()
        except Exception:
            pass


def open_client_window(url: str, focus_only: bool = False) -> int:
    """Single-instance desktop window launcher: restores/focuses existing app window before ever spawning a new one."""
    global APP_WINDOW_HWND, _LAST_WIN_LAUNCH_AT
    with APP_WIN_LOCK:
        existing = window_cloak.focus_app_window(APP_WIN_TITLE, cached_hwnd=APP_WINDOW_HWND)
        if existing:
            APP_WINDOW_HWND = existing
            window_cloak.set_window_icon(existing, APP_ICON_ICO)
            LOG.info("app window activated existing hwnd=%s", existing)
            return existing
        if focus_only:
            return 0

        # Guard against rapid double-click while Edge/Chrome is still initializing its window
        if time.monotonic() - _LAST_WIN_LAUNCH_AT < 3.0:
            for _ in range(10):
                time.sleep(0.25)
                existing = window_cloak.focus_app_window(APP_WIN_TITLE, cached_hwnd=APP_WINDOW_HWND)
                if existing:
                    APP_WINDOW_HWND = existing
                    window_cloak.set_window_icon(existing, APP_ICON_ICO)
                    LOG.info("app window activated after launch wait hwnd=%s", existing)
                    return existing
            return 0

        candidates = [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
        launched = False
        for exe in candidates:
            if os.path.exists(exe):
                EDGE_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
                subprocess.Popen(
                    [
                        exe,
                        f"--app={url}",
                        "--window-size=1320,860",
                        f"--user-data-dir={EDGE_PROFILE_DIR}",
                        "--no-first-run",
                        "--no-default-browser-check",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                launched = True
                _LAST_WIN_LAUNCH_AT = time.monotonic()
                LOG.info("app window launched exe=%s", Path(exe).name)
                break
        if not launched:
            webbrowser.open(url)
            _LAST_WIN_LAUNCH_AT = time.monotonic()
            LOG.info("app window launched via default browser")

    def _capture_hwnd() -> None:
        global APP_WINDOW_HWND
        for _ in range(24):
            time.sleep(0.25)
            h = window_cloak.find_app_window(APP_WIN_TITLE)
            if h:
                APP_WINDOW_HWND = h
                window_cloak.set_window_icon(h, APP_ICON_ICO)
                LOG.info("app window tracked hwnd=%s", h)
                # Re-apply once after Edge completes initial page load so titlebar/taskbar icon sticks
                time.sleep(0.9)
                if window_cloak.is_window_alive(h):
                    window_cloak.set_window_icon(h, APP_ICON_ICO)
                return

    threading.Thread(target=_capture_hwnd, daemon=True).start()
    return 0


def _window_tray_watcher() -> None:
    """Detect when user clicks X on the main desktop window; keep running folded in system tray."""
    global APP_WINDOW_HWND, _TRAY_FOLD_NOTIFIED
    was_open = False
    while not STOP_EVENT.is_set():
        h = APP_WINDOW_HWND
        alive = bool(h and window_cloak.is_window_alive(h))
        if alive:
            was_open = True
        elif was_open and not STOP_EVENT.is_set():
            was_open = False
            APP_WINDOW_HWND = 0
            LOG.info("app window closed by user; folded to system tray")
            if TRAY_REF is not None and not _TRAY_FOLD_NOTIFIED:
                _TRAY_FOLD_NOTIFIED = True
                TRAY_REF.show_balloon("微信群 AI 助手已折叠到状态栏", "后台监听继续运行，左键托盘图标打开，右键可退出。")
        STOP_EVENT.wait(0.8)


def _activate_running_instance(port: int) -> None:
    """Bring the already-running single instance window to foreground (or ask primary backend to open 1 window)."""
    if window_cloak.focus_app_window(APP_WIN_TITLE):
        LOG.info("secondary launch focused existing app window directly")
        return
    url = f"http://127.0.0.1:{port}/api/app/activate"
    for _ in range(8):
        try:
            req = urllib.request.Request(
                url,
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                resp.read()
            LOG.info("secondary launch requested primary instance activation")
            return
        except Exception:
            time.sleep(0.25)


def main() -> None:
    global SERVER_REF, TRAY_REF, _SINGLE_MUTEX_HANDLE
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    no_window = "--no-window" in sys.argv
    wait_takeover = "--wait-takeover" in sys.argv
    cfg = load_config()
    port = int(cfg.get("port", 8765))
    url = f"http://127.0.0.1:{port}"

    # OS-level atomic single-instance lock + port check: never allow duplicate backends or duplicate app windows
    mutex_handle, already_exists = window_cloak.acquire_single_instance_mutex()
    if wait_takeover and (already_exists or is_port_open(port)):
        for _ in range(24):
            if already_exists and mutex_handle:
                window_cloak.release_single_instance_mutex(mutex_handle)
                mutex_handle = 0
            time.sleep(0.25)
            if not is_port_open(port):
                mutex_handle, already_exists = window_cloak.acquire_single_instance_mutex()
                if not already_exists:
                    break
    if already_exists or is_port_open(port):
        if mutex_handle:
            window_cloak.release_single_instance_mutex(mutex_handle)
        if not no_window:
            _activate_running_instance(port)
        return
    _SINGLE_MUTEX_HANDLE = mutex_handle

    atexit.register(CLOAK.restore_all)
    t = threading.Thread(target=reader_loop, daemon=True)
    t.start()
    CLOAK.start()
    SCHEDULER.start()
    REPLIES.start()

    TRAY_REF = tray_icon.TrayIconManager(
        icon_path=APP_ICON_ICO,
        tooltip="微信群 AI 助手（左键打开 / 右键退出）",
        on_open=lambda: open_client_window(url),
        on_quit=lambda: shutdown_app(close_ui_window=True),
        on_restore_cloak=lambda: CLOAK.restore_all(mark_released=True),
        get_cloaked_count=CLOAK.cloaked_count,
    )
    TRAY_REF.start()
    threading.Thread(target=_window_tray_watcher, daemon=True).start()

    SERVER_REF = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    LOG.info(
        "app started version=%s port=%d data_dir=%s log_file=%s frozen=%s",
        APP_VERSION, port, DATA_ROOT, app_logger.get_log_file(), getattr(sys, "frozen", False),
    )
    if sys.stdout:
        print(f"WeChat Group AI running at {url} (data: {DATA_ROOT})", flush=True)

    if not no_window:
        threading.Timer(0.6, open_client_window, args=(url,)).start()

    try:
        SERVER_REF.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        LOG.info("app shutting down")
        STOP_EVENT.set()
        if TRAY_REF is not None:
            TRAY_REF.stop()
        CLOAK.restore_all(mark_released=False)
        SERVER_REF.server_close()
        window_cloak.release_single_instance_mutex(_SINGLE_MUTEX_HANDLE)


if __name__ == "__main__":
    main()
