import base64
import json
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

import agent_engine

TASK_TEMPLATES = [
    {
        "id": "secondhand",
        "name": "二手闲置收集台账",
        "desc": "自动收集群内闲置转让信息，去重更新「在售/降价/已出」表格",
        "default_schedule": {"kind": "daily", "times": ["12:30", "21:00"]},
        "default_range": "2days",
        "prompt": (
            "请帮我收集本群近期的二手闲置转让信息：\n"
            "1. 先读取本群已有的「二手闲置台账」（若无则新建）；\n"
            "2. 检索近2天群内聊天与图片OCR文字，识别所有转让/出售/降价/已出消息；\n"
            "3. 合并去重更新「二手闲置台账」，列为：物品名称 | 价格 | 成色/规格 | 位置/自提 | 发布人 | 状态(在售/降价/已出) | 发布时间；\n"
            "4. 调用 export_csv 导出最新台账，并在最终回答里先用 2 句话汇总「本次新增几件、降价几件、已出几件」，再输出完整表格。"
        ),
    },
    {
        "id": "parent_notice",
        "name": "家长群每日通知与作业清单",
        "desc": "每天自动梳理老师通知、作业要求、截止时间与接龙事项",
        "default_schedule": {"kind": "daily", "times": ["18:30", "21:00"]},
        "default_range": "today",
        "prompt": (
            "请帮我整理本群今天的家长群通知与作业清单：\n"
            "1. 检索今天的全部群消息、群文件（PDF/Word/Excel）与图片OCR文字；\n"
            "2. 过滤寒暄水话，提炼所有重要通知、作业要求、需准备物品、收费/接龙及截止时间；\n"
            "3. 更新「每日通知与待办台账」，列为：事项分类 | 具体要求 | 截止时间 | 需家长配合 | 状态；\n"
            "4. 先给核心提醒，再输出清晰表格。"
        ),
    },
    {
        "id": "quote_tracker",
        "name": "报价 / 接龙 / 报名统计表",
        "desc": "定期汇总群内多方报价、人数房间或采购分工并导出表格",
        "default_schedule": {"kind": "interval", "hours": 4},
        "default_range": "today",
        "content_mode": "ai",
        "wechat_delivery": "none",
        "prompt": (
            "请帮我统计本群最新的报价/接龙/分工信息：\n"
            "1. 先读取本群已有台账并检索最新聊天与附件内容；\n"
            "2. 自动识别前后改口与补充，以最新共识为准整理成规范表格（带合计/汇总行）；\n"
            "3. 更新「统计汇总台账」并调用 export_csv 导出可下载 Excel 表格。"
        ),
    },
    {
        "id": "daily_fixed_msg",
        "name": "每日定时发群消息 / 打卡提醒",
        "desc": "每天定点往微信群自动发送早安提醒、值日通知或开团预告（支持 {date} {weekday} 变量，零 AI 费用）",
        "default_schedule": {"kind": "daily", "times": ["09:00"]},
        "default_range": "today",
        "content_mode": "fixed",
        "wechat_delivery": "auto_send",
        "prompt": "各位早安！今天是 {date}（{weekday}），提醒大家查看群内今日通知并按时完成打卡/接龙，祝一天顺利~",
    },
    {
        "id": "daily_summary_broadcast",
        "name": "每日 AI 参谋总结与智能群发",
        "desc": "具备 Agent 能力：自主查背景、理清发言人、诊断问题与风险、给出建议和下一步规划（总结/早报/预警/管理通知/推广均可，支持多群）",
        "default_schedule": {"kind": "daily", "times": ["21:00"]},
        "default_range": "today",
        "content_mode": "ai",
        "wechat_delivery": "draft",
        "prompt": (
            "请像资深业务参谋一样分析本群/本聊天的最新动态，并生成一条可直接发送到微信的消息：\n"
            "1. 如有前序背景，先主动检索近 3 天记录与台账理清来龙去脉，精准区分每位发送人（分清「我」与对方，绝不张冠李戴）；\n"
            "2. 提炼核心进展、真正存在的问题或潜在风险，给出你的专业判断、建议和清晰的下一步行动规划；\n"
            "3. 你可以按实际需要自由改写本要求（如每日行业新闻、风险预警、管理通知、推广文案等），最终按最贴合该场景的真人微信风格自然输出。"
        ),
    },
]


def _bundle_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def send_desktop_toast(title: str, body: str) -> None:
    script = _bundle_dir() / "notify.ps1"
    if not script.exists():
        return
    t_b64 = base64.b64encode(title.encode("utf-8")).decode("ascii")
    b_b64 = base64.b64encode(body.encode("utf-8")).decode("ascii")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-TitleB64",
            t_b64,
            "-BodyB64",
            b_b64,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def get_autostart_status() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "WeChatGroupAI")
            return bool(str(val).strip())
    except OSError:
        return False


def set_autostart(enabled: bool) -> dict:
    try:
        import winreg
        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}" --no-window'
                else:
                    script = Path(__file__).resolve().parent / "server.py"
                    pyw = Path(sys.executable).with_name("pythonw.exe")
                    exe = str(pyw) if pyw.exists() else sys.executable
                    cmd = f'"{exe}" "{script}" --no-window'
                winreg.SetValueEx(key, "WeChatGroupAI", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, "WeChatGroupAI")
                except FileNotFoundError:
                    pass
        return {"ok": True, "enabled": enabled}
    except Exception as exc:
        return {"ok": False, "error": f"设置开机自启失败：{exc}"}


def _extract_group_ids(payload: dict) -> list[str]:
    raw = payload.get("group_ids")
    out: list[str] = []
    if isinstance(raw, list):
        for g in raw:
            s = str(g or "").strip()
            if s and s not in out:
                out.append(s)
    if not out:
        single = str(payload.get("group_id") or "").strip()
        if single:
            out.append(single)
    return out


class TaskScheduler:
    def __init__(
        self,
        data_root: Path,
        exports_dir: Path,
        load_config_fn: Callable,
        get_store_fn: Callable,
        parse_scope_fn: Callable,
        stop_event: threading.Event,
        enqueue_wechat_fn: Callable | None = None,
        humanize_wechat_fn: Callable | None = None,
    ) -> None:
        self.data_root = data_root
        self.exports_dir = exports_dir
        self.load_config = load_config_fn
        self.get_store = get_store_fn
        self.parse_scope = parse_scope_fn
        self.stop_event = stop_event
        self.enqueue_wechat = enqueue_wechat_fn
        self.humanize_wechat = humanize_wechat_fn

        self.tasks_file = data_root / "schedules.json"
        self.runs_file = data_root / "schedule_runs.json"
        self.lock = threading.RLock()
        self.running_ids: set[str] = set()
        self._last_slot_fired: dict[str, str] = {}

    def load_tasks(self) -> list[dict]:
        if not self.tasks_file.exists():
            return []
        try:
            return json.loads(self.tasks_file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            return []

    def save_tasks(self, tasks: list[dict]) -> None:
        self.data_root.mkdir(parents=True, exist_ok=True)
        tmp = self.tasks_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.tasks_file)

    def load_runs(self) -> list[dict]:
        if not self.runs_file.exists():
            return []
        try:
            return json.loads(self.runs_file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            return []

    def save_runs(self, runs: list[dict]) -> None:
        self.data_root.mkdir(parents=True, exist_ok=True)
        tmp = self.runs_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(runs[:60], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.runs_file)

    def upsert_task(self, payload: dict) -> dict:
        with self.lock:
            tasks = self.load_tasks()
            tid = str(payload.get("id") or "").strip() or ("sch_" + uuid.uuid4().hex[:8])
            now_iso = datetime.now().astimezone().isoformat(timespec="seconds")

            existing = next((t for t in tasks if t.get("id") == tid), None)
            content_mode = str(payload.get("content_mode") or "ai").strip()
            if content_mode not in ("ai", "fixed"):
                content_mode = "ai"
            wechat_delivery = str(payload.get("wechat_delivery") or ("auto_send" if content_mode == "fixed" else "none")).strip()
            if wechat_delivery not in ("none", "draft", "auto_send"):
                wechat_delivery = "none"

            gids = _extract_group_ids(payload)
            item = {
                "id": tid,
                "name": str(payload.get("name") or "定时收集任务").strip(),
                "group_id": gids[0] if gids else "",
                "group_ids": gids,
                "template_id": str(payload.get("template_id") or "custom").strip(),
                "schedule": payload.get("schedule") or {"kind": "daily", "times": ["21:00"]},
                "range": str(payload.get("range") or "today").strip(),
                "content_mode": content_mode,
                "wechat_delivery": wechat_delivery,
                "prompt": str(payload.get("prompt") or "").strip(),
                "enabled": bool(payload.get("enabled", True)),
                "notify": bool(payload.get("notify", True)),
                "created_at": existing.get("created_at", now_iso) if existing else now_iso,
                "last_run_at": existing.get("last_run_at", "") if existing else "",
                "last_status": existing.get("last_status", "") if existing else "",
            }
            if existing:
                tasks = [item if t.get("id") == tid else t for t in tasks]
            else:
                tasks.insert(0, item)
            self.save_tasks(tasks)
            return item

    def delete_task(self, tid: str) -> None:
        with self.lock:
            tasks = [t for t in self.load_tasks() if t.get("id") != tid]
            self.save_tasks(tasks)

    def toggle_task(self, tid: str) -> dict | None:
        with self.lock:
            tasks = self.load_tasks()
            target = None
            for t in tasks:
                if t.get("id") == tid:
                    t["enabled"] = not bool(t.get("enabled", True))
                    target = t
                    break
            if target:
                self.save_tasks(tasks)
            return target

    def run_task_async(self, tid: str, trigger: str = "manual") -> dict:
        with self.lock:
            if tid in self.running_ids:
                return {"ok": False, "error": "该任务正在运行中，请稍候。"}
            task = next((t for t in self.load_tasks() if t.get("id") == tid), None)
            if not task:
                return {"ok": False, "error": "未找到对应的定时任务"}
            self.running_ids.add(tid)

        threading.Thread(target=self._execute_task, args=(task, trigger), daemon=True).start()
        return {"ok": True, "task_id": tid}

    def _execute_task(self, task: dict, trigger: str) -> None:
        tid = task["id"]
        run_id = "run_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
        started_at = datetime.now().astimezone().isoformat(timespec="seconds")

        try:
            cfg = self.load_config()
            target_gids = _extract_group_ids(task)
            all_groups = {g.get("id"): g for g in (cfg.get("groups") or [])}
            targets: list[tuple[dict, object]] = []
            for gid in target_gids:
                grp = all_groups.get(gid)
                st = self.get_store(gid) if grp else None
                if grp and st:
                    targets.append((grp, st))
            if not targets:
                raise RuntimeError("目标微信群已移除，请重新编辑任务绑定群聊。")

            content_mode = str(task.get("content_mode") or "ai").strip()
            wechat_delivery = str(task.get("wechat_delivery") or "none").strip()
            if content_mode == "fixed" and wechat_delivery == "none":
                wechat_delivery = "auto_send"

            llm_cfg = dict(cfg.get("llm") or {})
            if content_mode != "fixed" and not (llm_cfg.get("api_key") or "").strip():
                raise RuntimeError("尚未配置 AI 密钥，定时任务无法分析。")

            combined_answers: list[str] = []
            all_steps: list[dict] = []
            all_exports: list[dict] = []
            all_ledgers: list[str] = []
            enqueued_ids: list[str] = []
            total_elapsed_ms = 0
            used_model = "固定文案" if content_mode == "fixed" else llm_cfg.get("model", "")
            used_provider = "本地直发" if content_mode == "fixed" else ""

            now_dt = datetime.now().astimezone()
            wd_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][now_dt.weekday()]
            multi = len(targets) > 1

            for idx, (grp, store) in enumerate(targets):
                gid = grp["id"]
                gname = grp["name"]

                if content_mode == "fixed":
                    msg_text = (
                        str(task.get("prompt") or "")
                        .replace("{date}", f"{now_dt.month}月{now_dt.day}日")
                        .replace("{weekday}", wd_cn)
                        .replace("{time}", now_dt.strftime("%H:%M"))
                        .replace("{group}", gname)
                    ).strip()
                    if not msg_text:
                        raise RuntimeError("定时发送文案不能为空。")
                    res = {
                        "answer": msg_text,
                        "steps": [],
                        "exports": [],
                        "updated_ledgers": [],
                        "elapsed_ms": 1,
                        "model": "固定文案",
                        "provider_name": "本地直发",
                    }
                    wechat_text = msg_text
                else:
                    res = agent_engine.run_agent(
                        llm_cfg=llm_cfg,
                        group_name=gname,
                        store=store,
                        parse_scope_fn=self.parse_scope,
                        exports_dir=self.exports_dir,
                        question=task.get("prompt") or "请整理本群最新信息并输出表格。",
                        default_scope=task.get("range") or "today",
                        max_steps=6,
                        media_dir=self.data_root / "media",
                        ensure_ocr_fn=getattr(store, "ensure_images_ocr", None),
                    )
                    used_model = res.get("model") or used_model
                    used_provider = res.get("provider_name") or used_provider
                    wechat_text = res["answer"]
                    if wechat_delivery in ("draft", "auto_send") and self.humanize_wechat:
                        is_direct_fn = getattr(store, "_is_direct_chat", None)
                        c_type = "direct" if (callable(is_direct_fn) and is_direct_fn()) else "group"
                        wechat_text = self.humanize_wechat(
                            llm_cfg,
                            gname,
                            res["answer"],
                            style="human",
                            task_hint=task.get("name", ""),
                            user_intent=task.get("prompt", ""),
                            chat_type=c_type,
                        )

                total_elapsed_ms += int(res.get("elapsed_ms") or 0)
                all_steps.extend(res.get("steps") or [])
                all_exports.extend(res.get("exports") or [])
                all_ledgers.extend(res.get("updated_ledgers") or [])

                if wechat_delivery in ("draft", "auto_send") and self.enqueue_wechat:
                    drf = self.enqueue_wechat(
                        gid,
                        gname,
                        task.get("name", "定时消息"),
                        wechat_text,
                        wechat_delivery,
                        delay_offset_sec=idx * 6.0,
                    )
                    if drf:
                        enqueued_ids.append(drf.get("id", ""))

                display_text = wechat_text if (wechat_delivery in ("draft", "auto_send") and content_mode == "ai" and not res.get("exports") and not res.get("updated_ledgers")) else res["answer"]
                combined_answers.append(f"### {gname}\n{display_text}" if multi else display_text)

            final_answer = "\n\n".join(combined_answers)
            group_names = [g["name"] for g, _ in targets]
            run_entry = {
                "id": run_id,
                "task_id": tid,
                "task_name": task.get("name", ""),
                "group_id": targets[0][0]["id"],
                "group_ids": [g["id"] for g, _ in targets],
                "group_name": "、".join(group_names),
                "trigger": trigger,
                "started_at": started_at,
                "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "status": "ok",
                "answer": final_answer,
                "steps": all_steps,
                "exports": all_exports,
                "updated_ledgers": all_ledgers,
                "wechat_delivery": wechat_delivery,
                "draft_id": enqueued_ids[0] if enqueued_ids else "",
                "draft_ids": enqueued_ids,
                "elapsed_ms": total_elapsed_ms,
                "model": used_model,
                "provider_name": used_provider,
                "error": "",
            }
            with self.lock:
                runs = self.load_runs()
                runs.insert(0, run_entry)
                self.save_runs(runs)
                tasks = self.load_tasks()
                for t in tasks:
                    if t.get("id") == tid:
                        t["last_run_at"] = run_entry["finished_at"]
                        t["last_status"] = "ok"
                        break
                self.save_tasks(tasks)

            if task.get("notify", True):
                first_line = next((ln.strip("# *> ") for ln in final_answer.splitlines() if ln.strip()), "已完成整理")
                send_desktop_toast(f"定时任务完成 · {task.get('name', '')}", first_line[:60])

        except Exception as exc:
            run_entry = {
                "id": run_id,
                "task_id": tid,
                "task_name": task.get("name", ""),
                "group_id": task.get("group_id", ""),
                "group_name": "",
                "trigger": trigger,
                "started_at": started_at,
                "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "status": "error",
                "answer": "",
                "steps": [],
                "exports": [],
                "updated_ledgers": [],
                "elapsed_ms": 0,
                "error": str(exc),
            }
            with self.lock:
                runs = self.load_runs()
                runs.insert(0, run_entry)
                self.save_runs(runs)
                tasks = self.load_tasks()
                for t in tasks:
                    if t.get("id") == tid:
                        t["last_run_at"] = run_entry["finished_at"]
                        t["last_status"] = "error"
                        break
                self.save_tasks(tasks)
            if task.get("notify", True):
                send_desktop_toast(f"定时任务失败 · {task.get('name', '')}", str(exc)[:60])
        finally:
            with self.lock:
                self.running_ids.discard(tid)

    def _is_due(self, task: dict, now: datetime) -> str | None:
        if not task.get("enabled", True):
            return None
        sched = task.get("schedule") or {}
        kind = sched.get("kind", "daily")
        hhmm = now.strftime("%H:%M")
        date_str = now.strftime("%Y-%m-%d")

        if kind == "daily":
            times = [str(x).strip() for x in (sched.get("times") or [])]
            if hhmm in times:
                return f"{date_str}_{hhmm}"
            return None

        if kind == "weekly":
            days = [int(d) for d in (sched.get("weekdays") or [4])]  # 0=Mon..6=Sun
            t_str = str(sched.get("time") or "18:00").strip()
            if now.weekday() in days and hhmm == t_str:
                return f"{date_str}_{hhmm}"
            return None

        if kind == "interval":
            hours = max(1, int(sched.get("hours") or 4))
            last_iso = task.get("last_run_at") or ""
            if not last_iso:
                # Avoid firing immediately on creation; wait for next full interval from creation
                base_iso = task.get("created_at") or ""
            else:
                base_iso = last_iso
            try:
                base_dt = datetime.fromisoformat(base_iso)
                elapsed = (now - base_dt).total_seconds()
                if elapsed >= hours * 3600:
                    return f"int_{date_str}_{hhmm}"
            except ValueError:
                return None
        return None

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                now = datetime.now().astimezone()
                for task in self.load_tasks():
                    tid = task.get("id", "")
                    slot = self._is_due(task, now)
                    if slot and self._last_slot_fired.get(tid) != slot:
                        self._last_slot_fired[tid] = slot
                        self.run_task_async(tid, trigger="schedule")
            except Exception:
                pass
            self.stop_event.wait(25)
