"""Pure-stdlib Windows System Tray (Notification Area) icon & native context menu.

Zero third-party dependencies (+0 KB installer size):
- Uses Win32 Shell_NotifyIconW + hidden message window + native PopupMenu.
- Left-click or double-click restores/opens the main desktop window.
- Right-click opens a native Windows menu: Open Main Window, Restore Cloaked
  WeChat Windows, and Quit cleanly.
- Automatically re-registers the tray icon if Windows Explorer restarts
  (TaskbarCreated broadcast).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import threading
from pathlib import Path
from typing import Callable

import app_logger

IS_WINDOWS = sys.platform == "win32"

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 101

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

NIIF_INFO = 0x00000001
NIIF_NOSOUND = 0x00000010

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
TPM_BOTTOMALIGN = 0x0020

MFS_DEFAULT = 0x00001000
MIIM_STATE = 0x00000001

CMD_OPEN = 1001
CMD_RESTORE_CLOAK = 1002
CMD_QUIT = 1003

if IS_WINDOWS:
    _LRESULT = ctypes.c_ssize_t
    _WPARAM = ctypes.c_size_t
    _LPARAM = ctypes.c_ssize_t
    _WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wt.HWND, wt.UINT, _WPARAM, _LPARAM)

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT),
            ("style", wt.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON),
            ("hCursor", wt.HANDLE),
            ("hbrBackground", wt.HANDLE),
            ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR),
            ("hIconSm", wt.HICON),
        ]

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wt.DWORD),
            ("Data2", wt.WORD),
            ("Data3", wt.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("hWnd", wt.HWND),
            ("uID", wt.UINT),
            ("uFlags", wt.UINT),
            ("uCallbackMessage", wt.UINT),
            ("hIcon", wt.HICON),
            ("szTip", wt.WCHAR * 128),
            ("dwState", wt.DWORD),
            ("dwStateMask", wt.DWORD),
            ("szInfo", wt.WCHAR * 256),
            ("uTimeoutOrVersion", wt.UINT),
            ("szInfoTitle", wt.WCHAR * 64),
            ("dwInfoFlags", wt.DWORD),
            ("guidItem", _GUID),
            ("hBalloonIcon", wt.HICON),
        ]

    class _MENUITEMINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT),
            ("fMask", wt.UINT),
            ("fType", wt.UINT),
            ("fState", wt.UINT),
            ("wID", wt.UINT),
            ("hSubMenu", wt.HMENU),
            ("hbmpChecked", wt.HBITMAP),
            ("hbmpUnchecked", wt.HBITMAP),
            ("dwItemData", ctypes.c_size_t),
            ("dwTypeData", wt.LPWSTR),
            ("cch", wt.UINT),
            ("hbmpItem", wt.HBITMAP),
        ]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wt.LONG), ("y", wt.LONG)]

    class _MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wt.HWND),
            ("message", wt.UINT),
            ("wParam", _WPARAM),
            ("lParam", _LPARAM),
            ("time", wt.DWORD),
            ("pt", _POINT),
        ]

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _shell32 = ctypes.windll.shell32

    _kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wt.HMODULE

    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wt.ATOM

    _user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wt.HWND

    _user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, _WPARAM, _LPARAM]
    _user32.DefWindowProcW.restype = _LRESULT

    _user32.DestroyWindow.argtypes = [wt.HWND]
    _user32.DestroyWindow.restype = wt.BOOL

    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None

    _user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, _WPARAM, _LPARAM]
    _user32.PostMessageW.restype = wt.BOOL

    _user32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), wt.HWND, wt.UINT, wt.UINT]
    _user32.GetMessageW.restype = wt.BOOL

    _user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
    _user32.TranslateMessage.restype = wt.BOOL

    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
    _user32.DispatchMessageW.restype = _LRESULT

    _user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
    _user32.RegisterWindowMessageW.restype = wt.UINT

    _user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    _user32.LoadImageW.restype = wt.HANDLE

    _user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
    _user32.LoadIconW.restype = wt.HICON

    _user32.DestroyIcon.argtypes = [wt.HICON]
    _user32.DestroyIcon.restype = wt.BOOL

    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wt.HMENU

    _user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    _user32.AppendMenuW.restype = wt.BOOL

    _user32.SetMenuItemInfoW.argtypes = [wt.HMENU, wt.UINT, wt.BOOL, ctypes.POINTER(_MENUITEMINFOW)]
    _user32.SetMenuItemInfoW.restype = wt.BOOL

    _user32.DestroyMenu.argtypes = [wt.HMENU]
    _user32.DestroyMenu.restype = wt.BOOL

    _user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    _user32.GetCursorPos.restype = wt.BOOL

    _user32.SetForegroundWindow.argtypes = [wt.HWND]
    _user32.SetForegroundWindow.restype = wt.BOOL

    _user32.TrackPopupMenuEx.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
    _user32.TrackPopupMenuEx.restype = wt.BOOL

    _shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wt.BOOL


class TrayIconManager:
    """Runs a native Windows notification-area tray icon on a dedicated daemon thread."""

    def __init__(
        self,
        icon_path: Path,
        tooltip: str,
        on_open: Callable[[], None],
        on_quit: Callable[[], None],
        on_restore_cloak: Callable[[], None] | None = None,
        get_cloaked_count: Callable[[], int] | None = None,
    ) -> None:
        self.icon_path = Path(icon_path)
        self.tooltip = tooltip[:120]
        self.on_open = on_open
        self.on_quit = on_quit
        self.on_restore_cloak = on_restore_cloak
        self.get_cloaked_count = get_cloaked_count

        self._hwnd: int = 0
        self._hicon: int = 0
        self._icon_owned: bool = False
        self._taskbar_created_msg: int = 0
        self._wndproc_ref = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stopped = threading.Event()

    def start(self) -> None:
        if not IS_WINDOWS or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run_loop, name="TrayIconThread", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.5)

    def stop(self) -> None:
        if not IS_WINDOWS or self._stopped.is_set():
            return
        self._stopped.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                _user32.PostMessageW(wt.HWND(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass

    def show_balloon(self, title: str, text: str) -> None:
        """Display a quiet 1-line Windows tray balloon (e.g. first time main window folds to tray)."""
        if not IS_WINDOWS or not self._hwnd or self._stopped.is_set():
            return
        try:
            nid = self._make_nid(NIF_INFO)
            nid.szInfoTitle = (title or "")[:63]
            nid.szInfo = (text or "")[:255]
            nid.dwInfoFlags = NIIF_INFO | NIIF_NOSOUND
            _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def _load_icon(self) -> None:
        if self.icon_path.exists():
            h = _user32.LoadImageW(
                None,
                str(self.icon_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            if h:
                self._hicon = int(h)
                self._icon_owned = True
                return
        self._hicon = int(_user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wt.LPCWSTR)) or 0)
        self._icon_owned = False

    def _make_nid(self, flags: int) -> _NOTIFYICONDATAW:
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = wt.HWND(self._hwnd)
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = wt.HICON(self._hicon)
        nid.szTip = self.tooltip
        return nid

    def _add_tray_icon(self) -> bool:
        nid = self._make_nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        ok = bool(_shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        if not ok:
            ok = bool(_shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))
        return ok

    def _remove_tray_icon(self) -> None:
        if not self._hwnd:
            return
        try:
            nid = self._make_nid(0)
            _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass

    def _show_context_menu(self) -> None:
        hmenu = _user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            _user32.AppendMenuW(hmenu, MF_STRING, CMD_OPEN, "打开主界面")
            # Bold default item for double-click discoverability
            mii = _MENUITEMINFOW()
            mii.cbSize = ctypes.sizeof(_MENUITEMINFOW)
            mii.fMask = MIIM_STATE
            mii.fState = MFS_DEFAULT
            _user32.SetMenuItemInfoW(hmenu, CMD_OPEN, False, ctypes.byref(mii))

            cloaked = 0
            if self.get_cloaked_count:
                try:
                    cloaked = int(self.get_cloaked_count() or 0)
                except Exception:
                    cloaked = 0
            if self.on_restore_cloak and cloaked > 0:
                _user32.AppendMenuW(hmenu, MF_STRING, CMD_RESTORE_CLOAK, f"恢复全部隐形群小窗 ({cloaked})")

            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, MF_STRING, CMD_QUIT, "退出微信群 AI 助手")

            pt = _POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(wt.HWND(self._hwnd))
            cmd = int(
                _user32.TrackPopupMenuEx(
                    hmenu,
                    TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD | TPM_BOTTOMALIGN,
                    pt.x,
                    pt.y,
                    wt.HWND(self._hwnd),
                    None,
                )
            )
            _user32.PostMessageW(wt.HWND(self._hwnd), WM_NULL, 0, 0)

            if cmd == CMD_OPEN:
                threading.Thread(target=self.on_open, daemon=True).start()
            elif cmd == CMD_RESTORE_CLOAK and self.on_restore_cloak:
                threading.Thread(target=self.on_restore_cloak, daemon=True).start()
            elif cmd == CMD_QUIT:
                threading.Thread(target=self.on_quit, daemon=True).start()
        finally:
            _user32.DestroyMenu(hmenu)

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        try:
            if msg == WM_TRAYICON:
                ev = int(lparam) & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    threading.Thread(target=self.on_open, daemon=True).start()
                    return 0
                if ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_context_menu()
                    return 0
            elif self._taskbar_created_msg and msg == self._taskbar_created_msg:
                self._add_tray_icon()
                return 0
            elif msg == WM_CLOSE:
                self._remove_tray_icon()
                _user32.DestroyWindow(wt.HWND(hwnd))
                return 0
            elif msg == WM_DESTROY:
                self._remove_tray_icon()
                _user32.PostQuitMessage(0)
                return 0
        except Exception as exc:
            app_logger.get_logger().warning("tray wndproc error: %s", exc)
        return int(_user32.DefWindowProcW(wt.HWND(hwnd), msg, wparam, lparam))

    def _run_loop(self) -> None:
        try:
            hinst = _kernel32.GetModuleHandleW(None)
            cls_name = "WeChatGroupAI_TrayWnd_v1"
            self._taskbar_created_msg = int(_user32.RegisterWindowMessageW("TaskbarCreated") or 0)
            self._wndproc_ref = _WNDPROC(self._wndproc)

            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            _user32.RegisterClassExW(ctypes.byref(wc))

            hwnd = _user32.CreateWindowExW(
                0, cls_name, "WeChatGroupAI Tray", 0,
                0, 0, 0, 0,
                None, None, hinst, None,
            )
            if not hwnd:
                app_logger.get_logger().warning("tray CreateWindowExW failed")
                self._ready.set()
                return

            self._hwnd = int(hwnd)
            self._load_icon()
            added = self._add_tray_icon()
            app_logger.get_logger().info("tray icon started hwnd=%s added=%s icon=%s", self._hwnd, added, self.icon_path.name)
            self._ready.set()

            msg = _MSG()
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            app_logger.get_logger().warning("tray loop error: %s", exc)
            self._ready.set()
        finally:
            self._remove_tray_icon()
            self._hwnd = 0
            if self._hicon and self._icon_owned:
                try:
                    _user32.DestroyIcon(wt.HICON(self._hicon))
                except Exception:
                    pass
                self._hicon = 0
