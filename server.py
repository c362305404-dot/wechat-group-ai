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
import file_parser
import llm_client
import scheduler

APP_NAME = "WeChatGroupAI"
APP_VERSION = "2.0.0"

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
DOCK_SCRIPT = BUNDLE_DIR / "window_dock.ps1"
INDEX_HTML = BUNDLE_DIR / "index.html"
MANUAL_HTML = BUNDLE_DIR / "manual.html"

CONFIG_FILE = DATA_ROOT / "config.json"
GROUPS_DATA_DIR = DATA_ROOT / "groups"
MEDIA_DIR = DATA_ROOT / "media"
UPLOADS_DIR = DATA_ROOT / "uploads"
EXPORTS_DIR = DATA_ROOT / "exports"
EDGE_PROFILE_DIR = DATA_ROOT / "app_window_profile"

OCR_CACHE: dict[str, str] = {}
OCR_PENDING: set[str] = set()
AGENT_JOBS: dict[str, dict] = {}
AGENT_JOBS_LOCK = threading.RLock()
DOCKED_GROUPS: set[str] = set()

STATE_LOCK = threading.RLock()
SERVER_REF: ThreadingHTTPServer | None = None
STOP_EVENT = threading.Event()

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

        self.mode = "waiting"
        self.window_title = ""
        self.member_count = ""
        self.last_poll_at = ""
        self.last_frame_keys: list[tuple[str, str, str]] = []
        self.messages: list[dict] = self._load_messages()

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
    def _longest_overlap(prev: list, curr: list) -> int:
        max_k = min(len(prev), len(curr))
        for k in range(max_k, 0, -1):
            if prev[-k:] == curr[:k]:
                return k
        return 0

    def _align_new(self, frame_items: list[dict]) -> list[dict]:
        keys = [(m["kind"], m["chat_time"], m["text"]) for m in frame_items]
        if not keys:
            return []
        if not self.last_frame_keys:
            persisted = [(m["kind"], m.get("chat_time", ""), m["text"]) for m in self.messages[-len(keys) * 2 :]]
            overlap = self._longest_overlap(persisted, keys)
            self.last_frame_keys = keys
            return frame_items[overlap:]
        if keys == self.last_frame_keys:
            return []
        overlap = self._longest_overlap(self.last_frame_keys, keys)
        self.last_frame_keys = keys
        if overlap > 0:
            return frame_items[overlap:]
        recent_set = {(m["kind"], m.get("chat_time", ""), m["text"]) for m in self.messages[-120:]}
        return [m for m in frame_items if (m["kind"], m["chat_time"], m["text"]) not in recent_set]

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

    def _apply_ocr_result(self, image_file: str, ocr_text: str) -> None:
        changed = False
        for m in self.messages:
            if m.get("image_file") == image_file and m.get("ocr_text") != ocr_text:
                m["ocr_text"] = ocr_text
                changed = True
        if changed:
            self._rewrite_messages()

    def ingest(self, snap: dict, ts: str) -> None:
        self.last_poll_at = ts
        self.mode = snap.get("mode") or "unknown"
        self.window_title = snap.get("window_title") or ""
        self.member_count = snap.get("member_count") or ""

        raw_msgs = snap.get("messages") or []
        if isinstance(raw_msgs, dict):
            raw_msgs = [raw_msgs]
        if not raw_msgs:
            return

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
            item = {
                "captured_at": ts,
                "chat_time": current_chat_time,
                "kind": kind,
                "text": text,
                "height": int(m.get("height") or 0),
                "sender": "",
            }
            img_file = (m.get("image_file") or "").strip()
            if img_file:
                item["image_file"] = img_file
                if img_file in OCR_CACHE:
                    item["ocr_text"] = OCR_CACHE[img_file]
            frame_items.append(item)

        preview = snap.get("session_preview")
        if frame_items and preview and preview.get("sender") and preview.get("text"):
            last_msg = frame_items[-1]
            p_norm = normalize_spaces(preview["text"])
            m_norm = normalize_spaces(last_msg["text"])
            if p_norm and m_norm and (m_norm.startswith(p_norm[:8]) or p_norm.startswith(m_norm[:8])):
                last_msg["sender"] = preview["sender"]

        new_items = self._align_new(frame_items)
        for ni in new_items:
            if ni.get("kind") == "file" or file_parser.extract_filename_from_text(ni.get("text", "")):
                ni["kind"] = "file"
                self._enrich_file_message(ni)
        self._append_messages(new_items)

        # Backfill image_file onto already-recorded visible image messages if window was previously minimized
        updated_media = False
        for fi in frame_items:
            img_f = fi.get("image_file")
            if not img_f:
                continue
            for existing in reversed(self.messages[-40:]):
                if existing.get("kind") == "image" and existing.get("chat_time") == fi.get("chat_time") and not existing.get("image_file"):
                    existing["image_file"] = img_f
                    updated_media = True
                    break
            self._schedule_image_ocr(img_f)
        if updated_media:
            self._rewrite_messages()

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

    def _resolved_dates(self) -> list[tuple[dict, date]]:
        pairs = [(m, self._infer_date(m)) for m in self.messages]
        for i in range(len(pairs) - 2, -1, -1):
            m_curr, d_curr = pairs[i]
            m_next, d_next = pairs[i + 1]
            if not str(m_curr.get("chat_time", "")).strip() and str(m_curr.get("captured_at", ""))[:10] == str(m_next.get("captured_at", ""))[:10]:
                if d_next < d_curr:
                    pairs[i] = (m_curr, d_next)
        return pairs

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
        self.last_poll_at = ""
        self.last_error = ""
        self.open_chats: list[dict] = []
        self.stores: dict[str, GroupStore] = {}
        self._last_auto_dock_ts = 0.0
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
            self.last_error = payload.get("error") or ""
            open_chats = payload.get("open_chats") or []
            if isinstance(open_chats, dict):
                open_chats = [open_chats]
            self.open_chats = open_chats

            results = payload.get("results") or {}
            need_auto_dock = False
            cfg = load_config()
            auto_dock_on = bool((cfg.get("settings") or {}).get("auto_dock_windows", False))
            gname_map = {g["id"]: g["name"] for g in (cfg.get("groups") or [])}
            for gid, snap in results.items():
                if gid in self.stores and isinstance(snap, dict):
                    self.stores[gid].ingest(snap, ts)
                    gn = gname_map.get(gid, "")
                    md = snap.get("mode")
                    if auto_dock_on and gn and md in ("independent_window", "independent_minimized") and (gn not in DOCKED_GROUPS or md == "independent_minimized"):
                        need_auto_dock = True
            if need_auto_dock and (time.time() - self._last_auto_dock_ts > 12):
                self._last_auto_dock_ts = time.time()
                def _bg_dock() -> None:
                    res = run_dock_script("dock", "")
                    if res.get("ok"):
                        wins = res.get("windows") or []
                        if isinstance(wins, str):
                            wins = [wins]
                        for gn in gname_map.values():
                            if any(gn == w or gn in w or w in gn for w in wins):
                                DOCKED_GROUPS.add(gn)
                threading.Thread(target=_bg_dock, daemon=True).start()


STATE = AppState()
SCHEDULER = scheduler.TaskScheduler(
    data_root=DATA_ROOT,
    exports_dir=EXPORTS_DIR,
    load_config_fn=load_config,
    get_store_fn=STATE.get_store,
    parse_scope_fn=parse_requested_scope,
    stop_event=STOP_EVENT,
)


def run_dock_script(action: str = "dock", target_name: str = "") -> dict:
    if not DOCK_SCRIPT.exists():
        return {"ok": False, "error": "缺少窗口挂机辅助脚本"}
    args = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(DOCK_SCRIPT),
        "-ConfigPath",
        str(CONFIG_FILE),
        "-Action",
        action,
    ]
    if target_name:
        b64 = base64.b64encode(target_name.encode("utf-8")).decode("ascii")
        args.extend(["-TargetNameB64", b64])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, creationflags=creationflags)
    out = (proc.stdout or "").strip()
    if not out:
        return {"ok": False, "error": proc.stderr.strip() or "窗口操作未返回结果"}
    return json.loads(out.splitlines()[-1])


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


def launch_wechat() -> dict:
    candidates = [
        Path(r"C:\Program Files\Tencent\Weixin\Weixin.exe"),
        Path(r"C:\Program Files (x86)\Tencent\Weixin\Weixin.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Tencent" / "Weixin" / "Weixin.exe",
    ]
    for p in candidates:
        if p.exists():
            subprocess.Popen([str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "message": "正在启动电脑微信，请在微信登录后稍等 2 秒。"}
    return {"ok": False, "error": "未在默认目录找到微信 4.0+，请手动打开电脑微信或前往官网下载。"}


def probe_wechat_group(group_name: str) -> dict:
    name = (group_name or "").strip()
    if not name:
        raise ValueError("请输入微信群名称")
    b64 = base64.b64encode(name.encode("utf-8")).decode("ascii")
    raw = run_ps_reader(["-ProbeGroupB64", b64], timeout=12)
    mode = raw.get("mode", "not_found")
    title = raw.get("window_title") or name
    count = raw.get("member_count") or ""
    vis = int(raw.get("visible_count") or 0)
    legacy = bool(raw.get("legacy_wechat_running"))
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
            }
        return {
            "connected": False,
            "level": "error",
            "mode": "wechat_closed",
            "action": "launch_wechat",
            "message": "电脑微信尚未打开，请先启动并登录电脑版微信。",
            "open_chats": [],
        }
    if mode == "independent_window":
        return {
            "connected": True,
            "level": "ok",
            "mode": mode,
            "window_title": title,
            "member_count": count,
            "visible_count": vis,
            "message": f"已连上「{title}」{count}（独立小窗），当前读到 {vis} 条消息。",
            "open_chats": open_chats,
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
        }
    if mode == "session_preview_only":
        return {
            "connected": False,
            "level": "warn",
            "mode": mode,
            "window_title": title,
            "message": f"找到了「{title}」，请去电脑微信点开这个群（双击弹小窗更稳），点开后会自动变绿。",
            "open_chats": open_chats,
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
    }


def reader_loop() -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    while not STOP_EVENT.is_set():
        cfg = load_config()
        interval_ms = max(1200, int(float(cfg.get("poll_interval_sec", 2.0)) * 1000))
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
        assert proc.stdout is not None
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
                continue
        proc.wait()
        if not STOP_EVENT.is_set():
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
                    eff_mode = "docked_stealth" if (raw_mode == "independent_window" and g["name"] in DOCKED_GROUPS) else raw_mode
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
                            "last_poll_at": st.last_poll_at if st else "",
                        }
                    )

                llm_cfg = dict(cfg.get("llm") or {})
                llm_cfg["provider"] = llm_client.normalize_provider_id(llm_cfg.get("provider", "deepseek"))
                raw_key = llm_cfg.pop("api_key", "")
                llm_cfg["has_api_key"] = bool(raw_key.strip())
                llm_cfg["api_key_masked"] = llm_client.mask_api_key(raw_key)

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
                        "data_dir": str(DATA_ROOT),
                        "wechat_running": STATE.wechat_running,
                        "legacy_wechat_running": STATE.legacy_wechat_running,
                        "autostart": scheduler.get_autostart_status(),
                        "last_poll_at": STATE.last_poll_at,
                        "last_error": STATE.last_error,
                    },
                    "default_scope": cfg.get("default_scope", "today"),
                    "max_context_messages": cfg.get("max_context_messages", 300),
                    "settings": {
                        "auto_dock_windows": bool((cfg.get("settings") or {}).get("auto_dock_windows", False)),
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
                }
            self._send_json(payload)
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
                self._send_json({
                    "ok": True,
                    "wechat_running": bool(data.get("wechat_running")),
                    "legacy_wechat_running": bool(data.get("legacy_wechat_running")),
                    "chats": merged,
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

        if path == "/api/wechat/launch":
            self._send_json(launch_wechat())
            return

        if path == "/api/wechat/dock":
            action = str(body.get("action") or "dock").strip()
            target_name = str(body.get("name") or "").strip()
            try:
                res = run_dock_script(action=action, target_name=target_name)
                if res.get("ok"):
                    wins = res.get("windows") or []
                    if isinstance(wins, str):
                        wins = [wins]
                    cfg = load_config()
                    for g in cfg.get("groups") or []:
                        gn = g.get("name", "")
                        if any(gn == w or gn in w or w in gn for w in wins):
                            if action == "dock":
                                DOCKED_GROUPS.add(gn)
                            elif action == "bring_front":
                                DOCKED_GROUPS.discard(gn)
                self._send_json(res)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)})
            return

        if path == "/api/settings/save":
            with STATE_LOCK:
                cfg = load_config()
                st_cfg = dict(cfg.get("settings") or {})
                for key in ("auto_dock_windows", "notify_enabled", "enable_ocr"):
                    if key in body:
                        st_cfg[key] = bool(body[key])
                cfg["settings"] = st_cfg
                save_config(cfg)
            auto_res = {"ok": True}
            if "autostart" in body:
                auto_res = scheduler.set_autostart(bool(body["autostart"]))
            if st_cfg.get("auto_dock_windows"):
                threading.Thread(target=run_dock_script, args=("dock", ""), daemon=True).start()
            self._send_json({"ok": bool(auto_res.get("ok", True)), "settings": st_cfg, "autostart": scheduler.get_autostart_status(), "error": auto_res.get("error", "")})
            return

        if path == "/api/system/autostart":
            enabled = bool(body.get("enabled", False))
            self._send_json(scheduler.set_autostart(enabled))
            return

        if path == "/api/schedules/save":
            if not str(body.get("group_id") or "").strip():
                self._send_json({"ok": False, "error": "请选择目标微信群"}, status=HTTPStatus.BAD_REQUEST)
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

            resolved_atts = [
                {
                    "name": a.get("name", "附件"),
                    "kind": a.get("kind", "file"),
                    "text": a.get("text", ""),
                    "preview_url": a.get("preview_url", ""),
                }
                for a in raw_attachments
            ]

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
                    )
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
                except llm_client.LLMError as exc:
                    with AGENT_JOBS_LOCK:
                        AGENT_JOBS[jid]["status"] = "error"
                        AGENT_JOBS[jid]["error"] = exc.user_message
                        AGENT_JOBS[jid]["error_obj"] = exc.to_dict()
                except Exception as exc:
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
            self._send_json({
                "ok": True,
                "provider_name": prov["name"] if prov else "自定义",
                "model": llm_cfg.get("model", ""),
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
            parsed = file_parser.parse_file(saved_path)
            is_img = ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp")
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
                )
            except llm_client.LLMError as exc:
                self._send_json(exc.to_dict(), status=HTTPStatus.BAD_GATEWAY)
                return
            except Exception as exc:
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
            STOP_EVENT.set()
            if SERVER_REF is not None:
                threading.Thread(target=SERVER_REF.shutdown, daemon=True).start()
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def is_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def open_client_window(url: str) -> None:
    """Open native-feeling chromeless desktop window via built-in Edge/Chrome --app mode, fallback to default browser."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for exe in candidates:
        if os.path.exists(exe):
            EDGE_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                [
                    exe,
                    f"--app={url}",
                    "--window-size=1320,860",
                    f"--user-data-dir={EDGE_PROFILE_DIR}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
    webbrowser.open(url)


def main() -> None:
    global SERVER_REF
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    no_window = "--no-window" in sys.argv
    cfg = load_config()
    port = int(cfg.get("port", 8765))
    url = f"http://127.0.0.1:{port}"

    # Single-instance behavior: if already running, just bring up the desktop window
    if is_port_open(port):
        if not no_window:
            open_client_window(url)
        return

    t = threading.Thread(target=reader_loop, daemon=True)
    t.start()
    SCHEDULER.start()

    SERVER_REF = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    if sys.stdout:
        print(f"WeChat Group AI running at {url} (data: {DATA_ROOT})", flush=True)

    if not no_window:
        threading.Timer(0.6, open_client_window, args=(url,)).start()

    try:
        SERVER_REF.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STOP_EVENT.set()
        SERVER_REF.server_close()


if __name__ == "__main__":
    main()
