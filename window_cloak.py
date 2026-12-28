"""Zero-hook Windows stealth window manager for WeChat 4.x independent chat windows.

Uses only standard Win32 Window Manager APIs + COM ITaskbarList:
- Cloaks independent WeChat group windows off-screen (outside all physical monitors)
  and removes them from the Taskbar & Alt+Tab while keeping WS_VISIBLE=True and
  !IsIconic so Windows UIA and PrintWindow (for offline OCR) keep reading 24/7.
- Supports instant 1-click summon back to original screen coordinates and automatic
  re-cloaking once focus leaves WeChat (with WeChat-PID tolerance so emoji pickers,
  image viewers, and file dialogs never trigger accidental re-cloaking).
- Persists original window styles & positions to disk and restores all cloaked
  windows automatically on exit or crash recovery.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import app_logger

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000

HWND_TOP = 0
HWND_BOTTOM = 1
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040

SW_SHOWNOACTIVATE = 4
SW_RESTORE = 9

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SPI_GETWORKAREA = 48

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
COINIT_APARTMENTTHREADED = 0x2


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wt.LONG),
        ("top", wt.LONG),
        ("right", wt.LONG),
        ("bottom", wt.LONG),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


if IS_WINDOWS:
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _ole32 = ctypes.windll.ole32

    _PTR = ctypes.c_ssize_t

    _user32.IsWindow.argtypes = [wt.HWND]
    _user32.IsWindow.restype = wt.BOOL
    _user32.IsWindowVisible.argtypes = [wt.HWND]
    _user32.IsWindowVisible.restype = wt.BOOL
    _user32.IsIconic.argtypes = [wt.HWND]
    _user32.IsIconic.restype = wt.BOOL
    _user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wt.BOOL
    _user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    _user32.SetWindowPos.restype = wt.BOOL
    _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wt.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wt.HWND
    _user32.SetForegroundWindow.argtypes = [wt.HWND]
    _user32.SetForegroundWindow.restype = wt.BOOL
    _user32.BringWindowToTop.argtypes = [wt.HWND]
    _user32.BringWindowToTop.restype = wt.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wt.DWORD
    _user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    _user32.AttachThreadInput.restype = wt.BOOL
    _user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _ENUM_WND_PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    _user32.EnumWindows.argtypes = [_ENUM_WND_PROC, wt.LPARAM]
    _user32.EnumWindows.restype = wt.BOOL
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
    _user32.SystemParametersInfoW.restype = wt.BOOL
    _user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32.SendMessageW.restype = ctypes.c_ssize_t
    _user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32.PostMessageW.restype = wt.BOOL
    _user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    _user32.LoadImageW.restype = wt.HANDLE

    _kernel32_err = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32_err.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    _kernel32_err.CreateMutexW.restype = wt.HANDLE

    if hasattr(_user32, "GetWindowLongPtrW"):
        _get_win_long = _user32.GetWindowLongPtrW
        _set_win_long = _user32.SetWindowLongPtrW
    else:
        _get_win_long = _user32.GetWindowLongW
        _set_win_long = _user32.SetWindowLongW
    _get_win_long.argtypes = [wt.HWND, ctypes.c_int]
    _get_win_long.restype = _PTR
    _set_win_long.argtypes = [wt.HWND, ctypes.c_int, _PTR]
    _set_win_long.restype = _PTR

    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wt.DWORD
    _kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _kernel32.OpenProcess.restype = wt.HANDLE
    _kernel32.CloseHandle.argtypes = [wt.HANDLE]
    _kernel32.CloseHandle.restype = wt.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _kernel32.QueryFullProcessImageNameW.restype = wt.BOOL

    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.c_long
    _ole32.CoUninitialize.argtypes = []
    _ole32.CoUninitialize.restype = None
    _ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _ole32.CoCreateInstance.restype = ctypes.c_long

    _CLSID_TASKBAR_LIST = _GUID(
        0x56FDF344, 0xFD6D, 0x11D0, (ctypes.c_ubyte * 8)(0x95, 0x8A, 0x00, 0x60, 0x97, 0xC9, 0xA0, 0x90)
    )
    _IID_ITASKBAR_LIST = _GUID(
        0x56FDF342, 0xFD6D, 0x11D0, (ctypes.c_ubyte * 8)(0x95, 0x8A, 0x00, 0x60, 0x97, 0xC9, 0xA0, 0x90)
    )


def _taskbar_tab(hwnd: int, show: bool) -> None:
    """Add or remove a window button on the Windows Taskbar via COM ITaskbarList without SW_HIDE."""
    if not IS_WINDOWS or not hwnd:
        return
    hr_init = _ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    need_uninit = hr_init in (0, 1)  # S_OK or S_FALSE
    ptr = ctypes.c_void_p()
    try:
        hr = _ole32.CoCreateInstance(
            ctypes.byref(_CLSID_TASKBAR_LIST),
            None,
            0x1,  # CLSCTX_INPROC_SERVER
            ctypes.byref(_IID_ITASKBAR_LIST),
            ctypes.byref(ptr),
        )
        if hr != 0 or not ptr.value:
            return
        vtable = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        hr_fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtable[3])
        if hr_fn(ptr) == 0:
            slot = 4 if show else 5  # AddTab=4, DeleteTab=5
            tab_fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.HWND)(vtable[slot])
            tab_fn(ptr, hwnd)
        rel_fn = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vtable[2])
        rel_fn(ptr)
    finally:
        if need_uninit:
            _ole32.CoUninitialize()


def _get_virtual_bounds() -> tuple[int, int, int, int]:
    vx = int(_user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    vy = int(_user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    vw = int(_user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)) or 1920
    vh = int(_user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)) or 1080
    return vx, vy, vx + vw, vy + vh


def _get_primary_work_area() -> tuple[int, int, int, int]:
    r = _RECT()
    if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
        return int(r.left), int(r.top), int(r.right), int(r.bottom)
    return 0, 0, 1920, 1040


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    r = _RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return int(r.left), int(r.top), max(0, int(r.right - r.left)), max(0, int(r.bottom - r.top))


def _get_window_pid(hwnd: int) -> int:
    if not hwnd:
        return 0
    pid = wt.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _get_process_image_name(pid: int) -> str:
    if not IS_WINDOWS or pid <= 0:
        return ""
    hproc = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hproc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wt.DWORD(512)
        if _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name.lower()
        return ""
    finally:
        _kernel32.CloseHandle(hproc)


def _is_weixin_pid(pid: int) -> bool:
    return _get_process_image_name(pid) == "weixin.exe"


def acquire_single_instance_mutex(name: str = "Local\\WeChatGroupAI_SingleInstance_v1") -> tuple[int, bool]:
    """Acquire an OS-level named mutex. Returns (handle, already_exists)."""
    if not IS_WINDOWS:
        return 0, False
    ctypes.set_last_error(0)
    handle = int(_kernel32_err.CreateMutexW(None, False, name) or 0)
    err = ctypes.get_last_error()
    return handle, (err == 183)  # ERROR_ALREADY_EXISTS


def release_single_instance_mutex(handle: int) -> None:
    if IS_WINDOWS and handle:
        try:
            _kernel32.CloseHandle(wt.HANDLE(handle))
        except Exception:
            pass


_APP_ICON_HANDLES: list[int] = []


def is_window_alive(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and _user32.IsWindow(hwnd))


def set_window_icon(hwnd: int, ico_path: Path) -> bool:
    """Apply app.ico directly to an Edge/Chrome --app HWND (title bar + taskbar icon)."""
    if not IS_WINDOWS or not hwnd or not _user32.IsWindow(hwnd) or not ico_path.exists():
        return False
    try:
        # IMAGE_ICON=1, LR_LOADFROMFILE=0x10; keep handles alive while app runs so taskbar retains icon
        h_small = _user32.LoadImageW(None, str(ico_path), 1, 16, 16, 0x10)
        h_big = _user32.LoadImageW(None, str(ico_path), 1, 48, 48, 0x10)
        if not h_big:
            h_big = _user32.LoadImageW(None, str(ico_path), 1, 32, 32, 0x10)
        if h_small:
            _user32.SendMessageW(hwnd, 0x0080, 0, int(h_small))  # WM_SETICON ICON_SMALL
            _APP_ICON_HANDLES.append(int(h_small))
        if h_big:
            _user32.SendMessageW(hwnd, 0x0080, 1, int(h_big))    # WM_SETICON ICON_BIG
            _APP_ICON_HANDLES.append(int(h_big))
        return bool(h_small or h_big)
    except Exception:
        return False


def close_app_window(title_exact: str = "微信群 AI 助手", cached_hwnd: int = 0) -> bool:
    """Gracefully close the app desktop UI window (e.g. when user quits from system tray)."""
    if not IS_WINDOWS:
        return False
    hwnd = cached_hwnd if (cached_hwnd and _user32.IsWindow(cached_hwnd)) else find_app_window(title_exact)
    if hwnd and _user32.IsWindow(hwnd):
        try:
            _user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            return True
        except Exception:
            return False
    return False


def _get_window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    n = _user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value if n > 0 else ""


def _get_window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    n = _user32.GetClassNameW(hwnd, buf, 128)
    return buf.value if n > 0 else ""


def find_app_window(title_exact: str = "微信群 AI 助手") -> int:
    """Locate an already-open Edge/Chrome --app desktop window for this client (never matches GitHub/docs tabs)."""
    if not IS_WINDOWS:
        return 0
    exact_hits: list[int] = []
    prefix_hits: list[int] = []

    def _cb(hwnd: int, _lp: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        if _get_window_class(hwnd) != "Chrome_WidgetWin_1":
            return True
        title = _get_window_title(hwnd)
        if not title:
            return True
        is_exact = title == title_exact
        is_prefix = (not is_exact) and (
            title.startswith(f"{title_exact} - ") or title.startswith(f"{title_exact} — ")
        )
        if not is_exact and not is_prefix:
            return True
        img = _get_process_image_name(_get_window_pid(hwnd))
        if img not in ("msedge.exe", "chrome.exe"):
            return True
        if is_exact:
            exact_hits.append(int(hwnd))
        else:
            prefix_hits.append(int(hwnd))
        return True

    cb_ref = _ENUM_WND_PROC(_cb)
    _user32.EnumWindows(cb_ref, 0)
    if exact_hits:
        return exact_hits[0]
    if prefix_hits:
        return prefix_hits[0]
    return 0


def focus_app_window(title_exact: str = "微信群 AI 助手", cached_hwnd: int = 0) -> int:
    """Restore (if minimized) and bring an existing app desktop window to the foreground. Returns hwnd or 0."""
    if not IS_WINDOWS:
        return 0
    hwnd = 0
    if cached_hwnd and _user32.IsWindow(cached_hwnd) and _user32.IsWindowVisible(cached_hwnd):
        t = _get_window_title(cached_hwnd)
        if t == title_exact or t.startswith(f"{title_exact} - ") or t.startswith(f"{title_exact} — "):
            hwnd = int(cached_hwnd)
    if not hwnd:
        hwnd = find_app_window(title_exact)
    if not hwnd:
        return 0
    _force_foreground(hwnd)
    return hwnd


def _is_rect_on_screen(rect: tuple[int, int, int, int]) -> bool:
    x, y, w, h = rect
    if w < 150 or h < 150:
        return False
    vx0, vy0, vx1, vy1 = _get_virtual_bounds()
    # At least part of window must intersect virtual desktop
    return (x + w > vx0 + 40) and (x < vx1 - 40) and (y + h > vy0 + 40) and (y < vy1 - 40)


def _clamp_to_work_area(rect: tuple[int, int, int, int] | None) -> tuple[int, int]:
    wl, wt_, wr, wb = _get_primary_work_area()
    if rect and _is_rect_on_screen(rect):
        return rect[0], rect[1]
    w = rect[2] if (rect and rect[2] >= 200) else 680
    h = rect[3] if (rect and rect[3] >= 200) else 620
    cx = wl + max(40, (wr - wl - w) // 2)
    cy = wt_ + max(40, (wb - wt_ - h) // 2)
    return cx, cy


def _force_foreground(hwnd: int) -> None:
    """Reliably bring a restored window to foreground across Windows focus-stealing protection."""
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, SW_RESTORE)
    fg = _user32.GetForegroundWindow()
    cur_tid = _kernel32.GetCurrentThreadId()
    fg_tid = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(_user32.AttachThreadInput(cur_tid, fg_tid, True))
    try:
        _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        _user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        _user32.BringWindowToTop(hwnd)
        _user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            _user32.AttachThreadInput(cur_tid, fg_tid, False)


class WindowCloakManager:
    """Manages stealth cloaking, 1-click summon, focus-loss auto-recloak, and crash-safe restore."""

    def __init__(self, data_root: Path, load_config_fn: Callable[[], dict], stop_event: threading.Event) -> None:
        self.data_root = data_root
        self.state_file = data_root / "cloaked_windows.json"
        self.load_config = load_config_fn
        self.stop_event = stop_event
        self.lock = threading.RLock()

        # group_id -> record dict:
        # {group_id, group_name, hwnd, pid, status: "cloaked"|"summoned"|"visible",
        #  orig_exstyle, orig_rect, summoned_at, blur_ticks}
        self.records: dict[str, dict] = {}
        # Groups explicitly released by user during this session (skip auto-cloak until user clicks cloak again)
        self.manually_released: set[str] = set()
        self._watcher_started = False

        if IS_WINDOWS:
            self._recover_from_disk()

    def _save_disk(self) -> None:
        self.data_root.mkdir(parents=True, exist_ok=True)
        persisted = [
            {
                "group_id": r["group_id"],
                "group_name": r["group_name"],
                "hwnd": r["hwnd"],
                "pid": r["pid"],
                "status": r["status"],
                "orig_exstyle": r["orig_exstyle"],
                "orig_rect": r["orig_rect"],
            }
            for r in self.records.values()
            if r.get("status") in ("cloaked", "summoned") and r.get("hwnd")
        ]
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(persisted, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def _recover_from_disk(self) -> None:
        if not self.state_file.exists():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return

        cfg = self.load_config()
        auto_cloak_on = bool((cfg.get("settings") or {}).get("auto_dock_windows", True))

        for item in raw:
            hwnd = int(item.get("hwnd") or 0)
            if not hwnd or not _user32.IsWindow(hwnd):
                continue
            pid = _get_window_pid(hwnd)
            if not _is_weixin_pid(pid):
                continue
            rec = {
                "group_id": str(item.get("group_id") or ""),
                "group_name": str(item.get("group_name") or ""),
                "hwnd": hwnd,
                "pid": pid,
                "status": "cloaked",
                "orig_exstyle": int(item.get("orig_exstyle") or 0),
                "orig_rect": item.get("orig_rect"),
                "summoned_at": 0.0,
                "blur_ticks": 0,
            }
            if auto_cloak_on and rec["group_id"]:
                self.records[rec["group_id"]] = rec
                app_logger.get_logger().info("cloak recover track group_id=%s hwnd=%s", rec["group_id"], hwnd)
            else:
                self._apply_restore_hwnd(rec, focus=False)
                app_logger.get_logger().info("cloak recover restore group_id=%s hwnd=%s", rec["group_id"], hwnd)
        self._save_disk()

    def start(self) -> None:
        if not IS_WINDOWS or self._watcher_started:
            return
        self._watcher_started = True
        threading.Thread(target=self._watch_loop, daemon=True, name="WindowCloakWatcher").start()

    def _apply_cloak_hwnd(self, rec: dict, slot_idx: int = 0) -> bool:
        hwnd = int(rec.get("hwnd") or 0)
        if not hwnd or not _user32.IsWindow(hwnd):
            return False

        # Wake minimized window without activating so UIA & PrintWindow stay live
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)

        cur_rect = _get_window_rect(hwnd)
        if cur_rect and _is_rect_on_screen(cur_rect):
            rec["orig_rect"] = list(cur_rect)

        cur_ex = int(_get_win_long(hwnd, GWL_EXSTYLE))
        # Preserve clean original extended style (without our cloak bits)
        if not rec.get("orig_exstyle"):
            rec["orig_exstyle"] = cur_ex & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)

        new_ex = (rec["orig_exstyle"] | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        _set_win_long(hwnd, GWL_EXSTYLE, new_ex)
        _taskbar_tab(hwnd, show=False)

        _, vy0, vx1, _ = _get_virtual_bounds()
        park_x = vx1 + 420 + (slot_idx % 8) * 32
        park_y = vy0 + 60 + (slot_idx % 4) * 24
        _user32.SetWindowPos(
            hwnd,
            HWND_BOTTOM,
            park_x,
            park_y,
            0,
            0,
            SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        rec["status"] = "cloaked"
        rec["blur_ticks"] = 0
        app_logger.get_logger().info("cloak applied group_id=%s hwnd=%s park=(%s,%s)", rec.get("group_id"), hwnd, park_x, park_y)
        return True

    def _apply_restore_hwnd(self, rec: dict, focus: bool = True) -> bool:
        hwnd = int(rec.get("hwnd") or 0)
        if not hwnd or not _user32.IsWindow(hwnd):
            return False

        orig_ex = int(rec.get("orig_exstyle") or 0)
        if orig_ex:
            _set_win_long(hwnd, GWL_EXSTYLE, orig_ex)
        else:
            cur_ex = int(_get_win_long(hwnd, GWL_EXSTYLE))
            _set_win_long(hwnd, GWL_EXSTYLE, cur_ex & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE))

        orig_rect = tuple(rec["orig_rect"]) if rec.get("orig_rect") else None
        rx, ry = _clamp_to_work_area(orig_rect)
        _user32.SetWindowPos(
            hwnd,
            HWND_TOP if focus else HWND_NOTOPMOST,
            rx,
            ry,
            0,
            0,
            SWP_NOSIZE | SWP_FRAMECHANGED | SWP_SHOWWINDOW | (0 if focus else SWP_NOACTIVATE),
        )
        _taskbar_tab(hwnd, show=True)
        if focus:
            _force_foreground(hwnd)
        app_logger.get_logger().info("cloak restored group_id=%s hwnd=%s pos=(%s,%s) focus=%s", rec.get("group_id"), hwnd, rx, ry, focus)
        return True

    def observe_group_window(self, group_id: str, group_name: str, hwnd: int, pid: int, mode: str) -> None:
        """Called on each UIA snapshot to track live HWNDs and auto-cloak when enabled."""
        if not IS_WINDOWS or not group_id:
            return
        with self.lock:
            rec = self.records.get(group_id)
            if mode not in ("independent_window", "independent_minimized") or not hwnd:
                # Independent window closed by user
                if rec and rec.get("hwnd") and not _user32.IsWindow(int(rec["hwnd"])):
                    self.records.pop(group_id, None)
                    self.manually_released.discard(group_id)
                    self._save_disk()
                return

            if not rec or int(rec.get("hwnd") or 0) != hwnd:
                # Brand new independent window handle
                self.manually_released.discard(group_id)
                rec = {
                    "group_id": group_id,
                    "group_name": group_name,
                    "hwnd": hwnd,
                    "pid": pid or _get_window_pid(hwnd),
                    "status": "visible",
                    "orig_exstyle": 0,
                    "orig_rect": None,
                    "summoned_at": 0.0,
                    "blur_ticks": 0,
                }
                self.records[group_id] = rec
            else:
                rec["group_name"] = group_name
                if pid:
                    rec["pid"] = pid

            cfg = self.load_config()
            auto_cloak = bool((cfg.get("settings") or {}).get("auto_dock_windows", True))
            if not auto_cloak or group_id in self.manually_released:
                return

            if rec["status"] == "visible" or mode == "independent_minimized":
                # Don't yank the window away while user is actively typing inside it right after popping it out?
                # Wait: if it just appeared from double-clicking in WeChat, give a subtle cloak only if not actively summoned,
                # OR cloak immediately so it disappears cleanly right away per user's expectation!
                slot = list(self.records.keys()).index(group_id)
                if self._apply_cloak_hwnd(rec, slot_idx=slot):
                    self._save_disk()

    def cloak_group(self, group_id: str = "") -> dict:
        if not IS_WINDOWS:
            return {"ok": False, "error": "仅支持 Windows 系统", "count": 0, "windows": []}
        with self.lock:
            targets = [self.records[group_id]] if (group_id and group_id in self.records) else list(self.records.values())
            cloaked = []
            for idx, rec in enumerate(targets):
                gid = rec["group_id"]
                self.manually_released.discard(gid)
                if self._apply_cloak_hwnd(rec, slot_idx=idx):
                    cloaked.append(rec["group_name"])
            self._save_disk()
            return {"ok": True, "action": "cloak", "count": len(cloaked), "windows": cloaked}

    def summon_group(self, group_id: str, auto_recloak: bool = True) -> dict:
        """Bring a cloaked or docked group window to foreground for immediate chatting."""
        if not IS_WINDOWS:
            return {"ok": False, "error": "仅支持 Windows 系统", "count": 0, "windows": []}
        with self.lock:
            rec = self.records.get(group_id)
            if not rec or not rec.get("hwnd") or not _user32.IsWindow(int(rec["hwnd"])):
                return {"ok": True, "action": "summon", "count": 0, "windows": []}
            if not auto_recloak:
                self.manually_released.add(group_id)
            else:
                self.manually_released.discard(group_id)
            self._apply_restore_hwnd(rec, focus=True)
            rec["status"] = "summoned" if auto_recloak else "visible"
            rec["summoned_at"] = time.time()
            rec["blur_ticks"] = 0
            self._save_disk()
            return {"ok": True, "action": "summon", "count": 1, "windows": [rec["group_name"]]}

    def release_group(self, group_id: str, focus: bool = True) -> dict:
        """Permanently restore a group window onto desktop & Taskbar (stop auto-cloaking it)."""
        if not IS_WINDOWS:
            return {"ok": True, "action": "release", "count": 0, "windows": []}
        with self.lock:
            self.manually_released.add(group_id)
            rec = self.records.get(group_id)
            if not rec or not rec.get("hwnd") or not _user32.IsWindow(int(rec["hwnd"])):
                return {"ok": True, "action": "release", "count": 0, "windows": []}
            self._apply_restore_hwnd(rec, focus=focus)
            rec["status"] = "visible"
            self._save_disk()
            return {"ok": True, "action": "release", "count": 1, "windows": [rec["group_name"]]}

    def restore_all(self, mark_released: bool = False) -> dict:
        """Restore every cloaked/summoned window back to its original desktop position & Taskbar."""
        if not IS_WINDOWS:
            return {"ok": True, "action": "restore_all", "count": 0, "windows": []}
        with self.lock:
            restored = []
            for gid, rec in list(self.records.items()):
                if mark_released:
                    self.manually_released.add(gid)
                if rec.get("status") in ("cloaked", "summoned") and rec.get("hwnd") and _user32.IsWindow(int(rec["hwnd"])):
                    self._apply_restore_hwnd(rec, focus=False)
                    rec["status"] = "visible"
                    restored.append(rec["group_name"])
            self._save_disk()
            return {"ok": True, "action": "restore_all", "count": len(restored), "windows": restored}

    def get_effective_mode(self, group_id: str, raw_mode: str) -> str:
        with self.lock:
            rec = self.records.get(group_id)
            if not rec or not rec.get("hwnd") or not _user32.IsWindow(int(rec["hwnd"])):
                return raw_mode
            if raw_mode in ("independent_window", "independent_minimized"):
                if rec["status"] == "cloaked":
                    return "cloaked"
                if rec["status"] == "summoned":
                    return "summoned"
            return raw_mode

    def cloaked_count(self) -> int:
        with self.lock:
            return sum(
                1
                for r in self.records.values()
                if r.get("status") == "cloaked" and r.get("hwnd") and _user32.IsWindow(int(r["hwnd"]))
            )

    def _watch_loop(self) -> None:
        """Lightweight 350ms watcher:
        1. Auto-recloaks a summoned window once focus leaves WeChat (after 1.8s grace + 2-tick debounce).
        2. Detects if user re-opened a cloaked group from WeChat main window (foreground == cloaked hwnd)
           and immediately restores it cleanly on-screen as 'summoned'.
        """
        while not self.stop_event.is_set():
            try:
                fg = int(_user32.GetForegroundWindow() or 0)
                fg_pid = _get_window_pid(fg) if fg else 0
                now = time.time()
                dirty = False

                with self.lock:
                    cfg = self.load_config()
                    st_cfg = cfg.get("settings") or {}
                    auto_recloak_on = bool(st_cfg.get("auto_recloak_on_blur", True))

                    for idx, (gid, rec) in enumerate(list(self.records.items())):
                        hwnd = int(rec.get("hwnd") or 0)
                        if not hwnd or not _user32.IsWindow(hwnd):
                            self.records.pop(gid, None)
                            dirty = True
                            continue

                        if rec["status"] == "cloaked":
                            # User double-clicked this group in WeChat main window -> WeChat focused it!
                            if fg == hwnd:
                                self._apply_restore_hwnd(rec, focus=True)
                                rec["status"] = "summoned"
                                rec["summoned_at"] = now
                                rec["blur_ticks"] = 0
                                dirty = True

                        elif rec["status"] == "summoned" and auto_recloak_on and gid not in self.manually_released:
                            if now - float(rec.get("summoned_at") or 0.0) < 1.8:
                                continue
                            # Keep visible while user interacts with WeChat (including emoji/image/file popups)
                            wx_pid = int(rec.get("pid") or 0) or _get_window_pid(hwnd)
                            if fg and fg_pid != wx_pid:
                                rec["blur_ticks"] = int(rec.get("blur_ticks") or 0) + 1
                                if rec["blur_ticks"] >= 2:
                                    # Save latest position before re-cloaking in case user moved it
                                    if self._apply_cloak_hwnd(rec, slot_idx=idx):
                                        app_logger.get_logger().info("cloak auto-recloaked on blur group_id=%s hwnd=%s", gid, hwnd)
                                        dirty = True
                            else:
                                rec["blur_ticks"] = 0

                    if dirty:
                        self._save_disk()
            except Exception:
                pass
            self.stop_event.wait(0.35)
