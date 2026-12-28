param(
    [string]$ConfigPath = "",
    [string]$MediaDir = "",
    [switch]$Daemon,
    [int]$IntervalMs = 2000,
    [string]$ProbeGroupB64 = "",
    [string]$BackfillGroupB64 = "",
    [string]$BackfillRange = "today",
    [int]$BackfillMaxSteps = 0,
    [switch]$Scan,
    [switch]$WakeUia,
    [switch]$ForceVision
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding  = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$script:AsTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and
    $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
$script:NickOcrEngine = $null
$script:NickOcrEnEngine = $null
$script:NickOcrLangTag = ""
$script:NickOcrInitDone = $false
$script:AvatarNickCache = @{}
$script:VisionFrameCache = @{}
$script:VisionHeaderCache = @{}
$script:LastVisionDiag = $null

function Await-WinRT($WinRtTask, [Type]$ResultType) {
    $netTask = $script:AsTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

function Get-NickOcrEngine() {
    if ($script:NickOcrInitDone) { return $script:NickOcrEngine }
    $script:NickOcrInitDone = $true
    try {
        foreach ($tag in @("zh-Hans-CN", "zh-Hans", "zh-Hant-TW", "en-US")) {
            $lang = New-Object Windows.Globalization.Language($tag)
            if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
                $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
                if ($null -ne $eng) {
                    $script:NickOcrEngine = $eng
                    $script:NickOcrLangTag = $tag
                    break
                }
            }
        }
        if ($null -eq $script:NickOcrEngine) {
            $avail = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages)
            foreach ($al in $avail) {
                $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($al)
                if ($null -ne $eng) {
                    $script:NickOcrEngine = $eng
                    $script:NickOcrLangTag = [string]$al.LanguageTag
                    break
                }
            }
        }
        if ($null -eq $script:NickOcrEngine) {
            $script:NickOcrEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
            if ($null -ne $script:NickOcrEngine) { $script:NickOcrLangTag = "profile" }
        }
        $enLang = New-Object Windows.Globalization.Language("en-US")
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($enLang)) {
            $script:NickOcrEnEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($enLang)
        }
    } catch {
        $script:NickOcrEngine = $null
        $script:NickOcrLangTag = "ERR"
    }
    if ($null -eq $script:NickOcrEngine -and -not $script:NickOcrLangTag) { $script:NickOcrLangTag = "NONE" }
    return $script:NickOcrEngine
}

Add-Type -ReferencedAssemblies System.Drawing @"
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Text;
public class WxWinCap {
    public const uint WM_MOUSEWHEEL = 0x020A;
    public const uint WM_SETTINGCHANGE = 0x001A;
    public const uint WM_GETOBJECT  = 0x003D;
    public const uint SMTO_ABORTIFHUNG = 0x0002;
    public const uint SPI_GETSCREENREADER = 0x0046;
    public const uint SPI_SETSCREENREADER = 0x0047;
    public const uint SPIF_SENDCHANGE = 0x0002;
    public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    public const uint TOKEN_QUERY = 0x0008;
    public const int  TokenElevation = 20;
    public const int  SW_SHOWNOACTIVATE = 4;

    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [ComImport, Guid("ff48dba4-60ef-4201-aa87-54103eef594e")]
    private class CUIAutomation {}

    [ComImport, Guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IUIAutomation {
        void CompareElements();
        void CompareRuntimeIds();
        void GetRootElement([MarshalAs(UnmanagedType.Interface)] out object root);
        void ElementFromHandle(IntPtr hwnd, [MarshalAs(UnmanagedType.Interface)] out object element);
    }

    [DllImport("oleacc.dll")]
    private static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint dwId, ref Guid riid, [MarshalAs(UnmanagedType.IUnknown)] out object ppvObject);

    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hwnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr hWndParent, EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT pt);
    [DllImport("user32.dll")] public static extern int GetSystemMetrics(int nIndex);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam, uint fuFlags, uint uTimeout, out IntPtr lpdwResult);
    [DllImport("user32.dll", SetLastError = true)] public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, IntPtr pvParam, uint fWinIni);
    [DllImport("user32.dll", SetLastError = true)] public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, ref bool pvParam, uint fWinIni);
    [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);
    [DllImport("kernel32.dll", SetLastError = true)] public static extern bool CloseHandle(IntPtr hObject);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern bool QueryFullProcessImageName(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref uint lpdwSize);
    [DllImport("advapi32.dll", SetLastError = true)] public static extern bool OpenProcessToken(IntPtr ProcessHandle, uint DesiredAccess, out IntPtr TokenHandle);
    [DllImport("advapi32.dll", SetLastError = true)] public static extern bool GetTokenInformation(IntPtr TokenHandle, int TokenInformationClass, out int TokenInformation, int TokenInformationLength, out int ReturnLength);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    public struct POINT { public int X, Y; }

    // Check if captured bitmap has real non-uniform chat content (distinguishes GPU-blank PrintWindow from real pixels)
    public static int MeasureChatContent(Bitmap bmp) {
        if (bmp == null || bmp.Width < 120 || bmp.Height < 120) return 0;
        int w = bmp.Width, h = bmp.Height;
        BitmapData bd = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
        try {
            int st = bd.Stride;
            byte[] buf = new byte[st * h];
            Marshal.Copy(bd.Scan0, buf, 0, buf.Length);
            List<int> rL = new List<int>(), gL = new List<int>(), bL = new List<int>();
            int nonBlack = 0;
            for (int gy = 0; gy < 12; gy++) {
                int py = Math.Max(4, Math.Min(h - 5, (int)(h * (0.14 + gy * 0.055))));
                for (int gx = 0; gx < 12; gx++) {
                    int px = Math.Max(4, Math.Min(w - 5, (int)(w * (0.08 + gx * 0.075))));
                    int o = py * st + px * 4;
                    bL.Add(buf[o]); gL.Add(buf[o + 1]); rL.Add(buf[o + 2]);
                    if (buf[o] > 8 || buf[o + 1] > 8 || buf[o + 2] > 8) nonBlack++;
                }
            }
            if (nonBlack < 6) return 0;
            rL.Sort(); gL.Sort(); bL.Sort();
            int medR = rL[rL.Count / 2], medG = gL[gL.Count / 2], medB = bL[bL.Count / 2];
            int varied = 0;
            for (int i = 0; i < rL.Count; i++) {
                if (Math.Abs(rL[i] - medR) + Math.Abs(gL[i] - medG) + Math.Abs(bL[i] - medB) > 12) varied++;
            }
            return varied;
        } finally {
            bmp.UnlockBits(bd);
        }
    }

    public static long[] GetChildRenderHwnds(long parentHwnd) {
        List<long> res = new List<long>();
        if (parentHwnd == 0) return res.ToArray();
        try {
            EnumChildWindows(new IntPtr(parentHwnd), (ch, lp) => {
                if (!IsWindowVisible(ch)) return true;
                RECT r;
                if (GetWindowRect(ch, out r) && (r.Right - r.Left) >= 180 && (r.Bottom - r.Top) >= 180) {
                    res.Add(ch.ToInt64());
                }
                return true;
            }, IntPtr.Zero);
        } catch {}
        return res.ToArray();
    }

    // Verify window is on virtual desktop and mostly uncovered by other apps (safe for DWM CopyFromScreen fallback)
    public static int CheckScreenVisible(long hwndLong) {
        if (hwndLong == 0) return 0;
        IntPtr hwnd = new IntPtr(hwndLong);
        if (!IsWindowVisible(hwnd) || IsIconic(hwnd)) return 0;
        RECT r;
        if (!GetWindowRect(hwnd, out r)) return 0;
        int w = r.Right - r.Left, h = r.Bottom - r.Top;
        if (w < 180 || h < 180) return 0;
        int vx = GetSystemMetrics(76); // SM_XVIRTUALSCREEN
        int vy = GetSystemMetrics(77); // SM_YVIRTUALSCREEN
        int vw = GetSystemMetrics(78); // SM_CXVIRTUALSCREEN
        int vh = GetSystemMetrics(79); // SM_CYVIRTUALSCREEN
        if (r.Left < vx - 20 || r.Top < vy - 20 || r.Right > vx + vw + 20 || r.Bottom > vy + vh + 20) return -1; // off-screen/cloaked

        uint targetPid = 0;
        GetWindowThreadProcessId(hwnd, out targetPid);
        int hits = 0;
        int[,] pts = new int[,] {
            { r.Left + w / 2, r.Top + Math.Min(36, h / 8) },
            { r.Left + w / 3, r.Top + h / 3 },
            { r.Left + (w * 2) / 3, r.Top + h / 2 },
            { r.Left + w / 2, r.Top + (h * 2) / 3 }
        };
        for (int i = 0; i < 4; i++) {
            POINT pt = new POINT { X = pts[i, 0], Y = pts[i, 1] };
            IntPtr top = WindowFromPoint(pt);
            if (top != IntPtr.Zero) {
                uint p2 = 0;
                GetWindowThreadProcessId(top, out p2);
                if (p2 == targetPid) hits++;
            }
        }
        return (hits >= 3) ? 1 : -2; // 1 = unoccluded on screen, -2 = occluded by another window
    }

    public class WinInfo {
        public long Hwnd;
        public int Pid;
        public int Width;
        public int Height;
        public bool IsIconic;
        public string ClassName;
        public string Title;
    }

    public static void EnableDpiAware() {
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch {}
    }

    public static int IsProcessElevated(int pid) {
        IntPtr hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, (uint)pid);
        if (hProc == IntPtr.Zero) {
            return (Marshal.GetLastWin32Error() == 5) ? 1 : -1;
        }
        try {
            IntPtr hTok;
            if (!OpenProcessToken(hProc, TOKEN_QUERY, out hTok)) {
                return (Marshal.GetLastWin32Error() == 5) ? 1 : -1;
            }
            try {
                int elevated = 0;
                int retLen = 0;
                if (GetTokenInformation(hTok, TokenElevation, out elevated, sizeof(int), out retLen)) {
                    return elevated != 0 ? 1 : 0;
                }
                return -1;
            } finally {
                CloseHandle(hTok);
            }
        } finally {
            CloseHandle(hProc);
        }
    }

    public static string GetProcessExePath(int pid) {
        IntPtr hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, (uint)pid);
        if (hProc == IntPtr.Zero) return "";
        try {
            StringBuilder sb = new StringBuilder(512);
            uint sz = (uint)sb.Capacity;
            if (QueryFullProcessImageName(hProc, 0, sb, ref sz)) {
                return sb.ToString();
            }
            return "";
        } finally {
            CloseHandle(hProc);
        }
    }

    public static WinInfo[] EnumProcessWindows(int[] pids) {
        HashSet<int> pidSet = new HashSet<int>(pids);
        List<WinInfo> list = new List<WinInfo>();
        EnumWindows((hwnd, lParam) => {
            uint pid = 0;
            GetWindowThreadProcessId(hwnd, out pid);
            if (!pidSet.Contains((int)pid)) return true;
            if (!IsWindowVisible(hwnd)) return true;
            bool min = IsIconic(hwnd);
            RECT r;
            int w = 0, h = 0;
            if (GetWindowRect(hwnd, out r)) {
                w = r.Right - r.Left;
                h = r.Bottom - r.Top;
            }
            if (!min && (w < 120 || h < 120)) return true;
            StringBuilder cls = new StringBuilder(128);
            GetClassName(hwnd, cls, cls.Capacity);
            StringBuilder ttl = new StringBuilder(256);
            GetWindowText(hwnd, ttl, ttl.Capacity);
            list.Add(new WinInfo {
                Hwnd = hwnd.ToInt64(),
                Pid = (int)pid,
                Width = w,
                Height = h,
                IsIconic = min,
                ClassName = cls.ToString(),
                Title = ttl.ToString()
            });
            return true;
        }, IntPtr.Zero);
        return list.ToArray();
    }

    public static long PokeAccessibility(long[] hwnds, bool setScreenReader) {
        if (setScreenReader) {
            try {
                SystemParametersInfo(SPI_SETSCREENREADER, 1u, IntPtr.Zero, SPIF_SENDCHANGE);
                IntPtr bRes;
                SendMessageTimeout(new IntPtr(-1), WM_SETTINGCHANGE, new IntPtr((int)SPI_SETSCREENREADER), IntPtr.Zero, SMTO_ABORTIFHUNG, 250, out bRes);
            } catch {}
        }
        if (hwnds == null || hwnds.Length == 0) return 0;

        List<IntPtr> allTargets = new List<IntPtr>();
        HashSet<long> seen = new HashSet<long>();
        foreach (long hv in hwnds) {
            if (hv == 0) continue;
            if (seen.Add(hv)) allTargets.Add(new IntPtr(hv));
            try {
                EnumChildWindows(new IntPtr(hv), (ch, lp) => {
                    long chv = ch.ToInt64();
                    if (chv != 0 && seen.Add(chv)) allTargets.Add(ch);
                    return true;
                }, IntPtr.Zero);
            } catch {}
        }

        IUIAutomation uia3 = null;
        try { uia3 = (IUIAutomation)new CUIAutomation(); } catch {}
        Guid iidAcc = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71");
        long lastObj25 = 0;

        try {
            foreach (IntPtr h in allTargets) {
                IntPtr r25 = IntPtr.Zero, r4 = IntPtr.Zero;
                try {
                    // UiaRootObjectId = -25 (UI Automation provider), OBJID_CLIENT = -4 (MSAA provider)
                    SendMessageTimeout(h, WM_GETOBJECT, IntPtr.Zero, new IntPtr(-25), SMTO_ABORTIFHUNG, 300, out r25);
                    if (r25.ToInt64() != 0) lastObj25 = r25.ToInt64();
                } catch {}
                try {
                    SendMessageTimeout(h, WM_GETOBJECT, IntPtr.Zero, new IntPtr(-4), SMTO_ABORTIFHUNG, 250, out r4);
                } catch {}
                try {
                    object acc = null;
                    AccessibleObjectFromWindow(h, 0xFFFFFFFCu, ref iidAcc, out acc);
                    if (acc != null) Marshal.ReleaseComObject(acc);
                } catch {}
                if (uia3 != null) {
                    try {
                        object el = null;
                        uia3.ElementFromHandle(h, out el);
                        if (el != null) Marshal.ReleaseComObject(el);
                    } catch {}
                }
            }
        } finally {
            if (uia3 != null) {
                try { Marshal.ReleaseComObject(uia3); } catch {}
            }
        }
        return lastObj25;
    }

    public static bool GetScreenReaderFlag() {
        bool v = false;
        try { SystemParametersInfo(SPI_GETSCREENREADER, 0u, ref v, 0u); } catch {}
        return v;
    }

    public static IntPtr MakeWheelWParam(int delta) {
        ulong v = ((ulong)(ushort)(short)delta) << 16;
        return new IntPtr(unchecked((long)v));
    }
    public static IntPtr MakeScreenLParam(int x, int y) {
        ulong v = (((ulong)(ushort)(short)y) << 16) | (ulong)(ushort)(short)x;
        return new IntPtr(unchecked((long)v));
    }

    private static bool IsBg(byte r, byte g, byte b, int bgR, int bgG, int bgB) {
        int diff = Math.Abs(r - bgR) + Math.Abs(g - bgG) + Math.Abs(b - bgB);
        return diff <= 26;
    }

    // Isolate the exact image bubble inside a chat row by stripping chat canvas, avatar, and sender nickname.
    public static Rectangle FindTightImageRect(Bitmap winBmp, int rx, int ry, int rw, int rh) {
        int x0 = Math.Max(0, rx);
        int y0 = Math.Max(0, ry);
        int x1 = Math.Min(winBmp.Width, rx + rw);
        int y1 = Math.Min(winBmp.Height, ry + rh);
        int w = x1 - x0;
        int h = y1 - y0;
        if (w < 44 || h < 40) return Rectangle.Empty;

        Rectangle lockRect = new Rectangle(x0, y0, w, h);
        BitmapData bd = winBmp.LockBits(lockRect, ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
        try {
            int stride = bd.Stride;
            byte[] buf = new byte[stride * h];
            Marshal.Copy(bd.Scan0, buf, 0, buf.Length);

            // Estimate chat canvas background color by sampling outer margin & center-row points
            int[] sR = new int[12];
            int[] sG = new int[12];
            int[] sB = new int[12];
            int sc = 0;
            int[] xs = new int[] { 2, 6, w - 3, w - 7, w / 2, w / 2 };
            int[] ys = new int[] { 2, h - 3 };
            for (int yi = 0; yi < ys.Length; yi++) {
                int py = Math.Max(0, Math.Min(h - 1, ys[yi]));
                for (int xi = 0; xi < xs.Length && sc < 12; xi++) {
                    int px = Math.Max(0, Math.Min(w - 1, xs[xi]));
                    int off = py * stride + px * 4;
                    sB[sc] = buf[off];
                    sG[sc] = buf[off + 1];
                    sR[sc] = buf[off + 2];
                    sc++;
                }
            }
            Array.Sort(sR, 0, sc); Array.Sort(sG, 0, sc); Array.Sort(sB, 0, sc);
            int bgR = sR[sc / 2], bgG = sG[sc / 2], bgB = sB[sc / 2];

            // Reject completely black/unrendered window captures
            int nonBlack = 0;
            for (int py = 4; py < h - 4; py += Math.Max(6, h / 8)) {
                for (int px = 4; px < w - 4; px += Math.Max(10, w / 10)) {
                    int off = py * stride + px * 4;
                    if (buf[off] > 10 || buf[off + 1] > 10 || buf[off + 2] > 10) nonBlack++;
                }
            }
            if (nonBlack < 3) return Rectangle.Empty;

            // Step 1: Active columns across full row height (skip top 18px to avoid nickname spanning wider than bubble)
            int yScanStart = h > 70 ? 18 : 2;
            bool[] colActive = new bool[w];
            int colThresh = Math.Max(4, (h - yScanStart) / 14);
            for (int px = 0; px < w; px++) {
                int cnt = 0;
                for (int py = yScanStart; py < h - 2; py++) {
                    int off = py * stride + px * 4;
                    if (!IsBg(buf[off + 2], buf[off + 1], buf[off], bgR, bgG, bgB)) cnt++;
                }
                colActive[px] = cnt >= colThresh;
            }

            // Group horizontal intervals allowing small 4px internal gaps; >=5px pure-bg gap splits avatar from image
            int bestX0 = -1, bestX1 = -1, bestScore = -1;
            int pxCur = 0;
            while (pxCur < w) {
                while (pxCur < w && !colActive[pxCur]) pxCur++;
                if (pxCur >= w) break;
                int segStart = pxCur;
                int gap = 0;
                int segEnd = pxCur;
                while (pxCur < w) {
                    if (colActive[pxCur]) { segEnd = pxCur; gap = 0; }
                    else { gap++; if (gap >= 5) break; }
                    pxCur++;
                }
                int sw = segEnd - segStart + 1;
                // Ignore narrow avatar blocks (typically 32-44px wide near left/right margins)
                bool nearEdge = (segStart < 72 || (w - 1 - segEnd) < 72);
                int score = (nearEdge && sw <= 48) ? (sw / 4) : sw;
                if (sw >= 36 && score > bestScore) {
                    bestScore = score;
                    bestX0 = segStart;
                    bestX1 = segEnd;
                }
            }
            if (bestX0 < 0 || (bestX1 - bestX0 + 1) < 40) return Rectangle.Empty;

            // Step 2: Inside [bestX0..bestX1], group vertical intervals to strip top nickname line cleanly
            int bw = bestX1 - bestX0 + 1;
            int rowThresh = Math.Max(4, bw / 16);
            bool[] rowActive = new bool[h];
            for (int py = 0; py < h; py++) {
                int cnt = 0;
                for (int px = bestX0; px <= bestX1; px++) {
                    int off = py * stride + px * 4;
                    if (!IsBg(buf[off + 2], buf[off + 1], buf[off], bgR, bgG, bgB)) cnt++;
                }
                rowActive[py] = cnt >= rowThresh;
            }

            int bestY0 = -1, bestY1 = -1, bestH = -1;
            int pyCur = 0;
            while (pyCur < h) {
                while (pyCur < h && !rowActive[pyCur]) pyCur++;
                if (pyCur >= h) break;
                int segStart = pyCur;
                int gap = 0;
                int segEnd = pyCur;
                while (pyCur < h) {
                    if (rowActive[pyCur]) { segEnd = pyCur; gap = 0; }
                    else { gap++; if (gap >= 4) break; }
                    pyCur++;
                }
                int sh = segEnd - segStart + 1;
                if (sh >= 36 && sh > bestH) {
                    bestH = sh;
                    bestY0 = segStart;
                    bestY1 = segEnd;
                }
            }
            if (bestY0 < 0 || bestH < 36) return Rectangle.Empty;

            // Step 3: Final horizontal tighten strictly inside [bestY0..bestY1]
            int fx0 = bestX0, fx1 = bestX1;
            int colThreshTight = Math.Max(3, bestH / 16);
            while (fx0 < fx1) {
                int cnt = 0;
                for (int py = bestY0; py <= bestY1; py++) {
                    int off = py * stride + fx0 * 4;
                    if (!IsBg(buf[off + 2], buf[off + 1], buf[off], bgR, bgG, bgB)) cnt++;
                }
                if (cnt >= colThreshTight) break;
                fx0++;
            }
            while (fx1 > fx0) {
                int cnt = 0;
                for (int py = bestY0; py <= bestY1; py++) {
                    int off = py * stride + fx1 * 4;
                    if (!IsBg(buf[off + 2], buf[off + 1], buf[off], bgR, bgG, bgB)) cnt++;
                }
                if (cnt >= colThreshTight) break;
                fx1--;
            }

            int finalW = fx1 - fx0 + 1;
            int finalH = bestY1 - bestY0 + 1;
            if (finalW < 40 || finalH < 36) return Rectangle.Empty;
            return new Rectangle(x0 + fx0, y0 + bestY0, finalW, finalH);
        } finally {
            winBmp.UnlockBits(bd);
        }
    }

    // Fallback side detector for tall messages whose top/avatar scrolled off the viewport
    public static string DetectSideOnly(Bitmap winBmp, int rx, int ry, int rw, int rh) {
        int x0 = Math.Max(0, rx);
        int y0 = Math.Max(0, ry);
        int x1 = Math.Min(winBmp.Width, rx + rw);
        int y1 = Math.Min(winBmp.Height, ry + rh);
        int w = x1 - x0;
        int h = y1 - y0;
        if (w < 140 || h < 28) return "unknown";

        BitmapData bd = winBmp.LockBits(new Rectangle(x0, y0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
        try {
            int st = bd.Stride;
            byte[] buf = new byte[st * h];
            Marshal.Copy(bd.Scan0, buf, 0, buf.Length);
            int[] bR = new int[3], bG = new int[3], bB = new int[3];
            int[] bx = new int[] { 6, Math.Max(0, w - 7), 6 };
            int[] by = new int[] { 2, 2, Math.Max(0, h - 3) };
            for (int i = 0; i < 3; i++) {
                int o = by[i] * st + bx[i] * 4;
                bB[i] = buf[o]; bG[i] = buf[o + 1]; bR[i] = buf[o + 2];
            }
            Array.Sort(bR); Array.Sort(bG); Array.Sort(bB);
            int bgR = bR[1], bgG = bG[1], bgB = bB[1];

            // Count WeChat green self-bubble pixels + compare left vs right bubble occupancy
            int greenSelf = 0, leftInk = 0, rightInk = 0;
            int stepY = Math.Max(1, h / 24);
            for (int y = 4; y < h - 4; y += stepY) {
                for (int x = 58; x < w - 58; x += 3) {
                    int o = y * st + x * 4;
                    int b = buf[o], g = buf[o + 1], r = buf[o + 2];
                    int diff = Math.Abs(r - bgR) + Math.Abs(g - bgG) + Math.Abs(b - bgB);
                    if (diff > 18) {
                        if (g - r >= 14 && g - b >= 20 && g >= 165) greenSelf++;
                        if (x < w / 2) leftInk++; else rightInk++;
                    }
                }
            }
            if (greenSelf >= 12) return "self";
            if (rightInk > leftInk * 2 && rightInk >= 20) return "self";
            if (leftInk > rightInk * 2 && leftInk >= 20) return "other";
            return "unknown";
        } finally {
            winBmp.UnlockBits(bd);
        }
    }

    // Detect message side (self vs other), compute 12-char avatar fingerprint, and optionally extract 3x contrast-boosted nickname strip.
    public static Bitmap ExtractNickInfo(Bitmap winBmp, int rx, int ry, int rw, int rh, bool needStrip, out string side, out string avatarHash) {
        side = "unknown";
        avatarHash = "";
        int x0 = Math.Max(0, rx);
        int y0 = Math.Max(0, ry);
        int x1 = Math.Min(winBmp.Width, rx + rw);
        int y1 = Math.Min(winBmp.Height, ry + rh);
        int w = x1 - x0;
        int h = y1 - y0;
        if (w < 140 || h < 36) return null;

        BitmapData bd = winBmp.LockBits(new Rectangle(x0, y0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
        try {
            int st = bd.Stride;
            byte[] buf = new byte[st * h];
            Marshal.Copy(bd.Scan0, buf, 0, buf.Length);
            // Sample chat canvas background from 3 safe edge points (median prevents stray-pixel bias)
            int[] bR = new int[3], bG = new int[3], bB = new int[3];
            int[] bx = new int[] { w / 2, Math.Max(0, w - 8), Math.Max(0, w - 8) };
            int[] by = new int[] { 2, 2, Math.Max(0, h - 3) };
            for (int i = 0; i < 3; i++) {
                int o = by[i] * st + bx[i] * 4;
                bB[i] = buf[o]; bG[i] = buf[o + 1]; bR[i] = buf[o + 2];
            }
            Array.Sort(bR); Array.Sort(bG); Array.Sort(bB);
            int bgR = bR[1], bgG = bG[1], bgB = bB[1];

            int avH = Math.Min(h - 2, 54);
            int lCnt = 0, rCnt = 0;
            for (int y = 4; y < avH; y++) {
                for (int x = 10; x < Math.Min(w, 60); x++) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 24) lCnt++;
                }
                for (int x = Math.Max(0, w - 60); x < w - 10; x++) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 24) rCnt++;
                }
            }
            if (rCnt > 140 && lCnt < 80) {
                side = "self";
                return null;
            }
            if (lCnt < 100) {
                side = "none";
                return null;
            }
            side = "other";

            // Forward-scan left avatar bounds [avLeft..avRight] until the pure-bg gutter before nickname/bubble (DPI-safe)
            int avLeft = -1, avRight = -1;
            int blankCols = 0;
            int scanMaxX = Math.Min(w - 60, 110);
            for (int x = 4; x < scanMaxX; x++) {
                int c = 0;
                for (int y = 4; y < avH; y++) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 24) c++;
                }
                if (avLeft < 0) {
                    if (c >= 6) { avLeft = x; avRight = x; blankCols = 0; }
                } else {
                    if (c >= 3) {
                        avRight = x;
                        blankCols = 0;
                    } else {
                        blankCols++;
                        if (blankCols >= 3 && (avRight - avLeft) >= 18) break;
                    }
                }
            }
            if (avLeft < 0 || (avRight - avLeft) < 18) {
                avLeft = 16;
                avRight = 52;
            }
            // Cap avatar width to valid 100%-200% DPI square so a touching badge/bubble never inflates avSize
            if ((avRight - avLeft + 1) > 68) {
                avRight = avLeft + 36;
            }
            int avSize = avRight - avLeft + 1;
            int avTop = 10;
            for (int y = 2; y < avH; y++) {
                int c = 0;
                for (int x = avLeft; x <= avRight; x++) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 24) c++;
                }
                if (c >= 6) { avTop = y; break; }
            }

            // Fast 6x6 quantized FNV-1a fingerprint strictly inside the true avatar square [avLeft..avRight]
            int avX0 = avLeft + 2;
            int avY0 = avTop + 2;
            int avS = Math.Max(16, avSize - 4);
            ulong hash = 14695981039346656037UL;
            for (int gy = 0; gy < 6; gy++) {
                int py = Math.Min(h - 1, avY0 + gy * avS / 6 + 1);
                for (int gx = 0; gx < 6; gx++) {
                    int px = Math.Min(w - 1, avX0 + gx * avS / 6 + 1);
                    int o = py * st + px * 4;
                    byte q = (byte)(((buf[o + 2] >> 5) << 4) | ((buf[o + 1] >> 5) << 2) | (buf[o] >> 6));
                    hash ^= q;
                    hash *= 1099511628211UL;
                }
            }
            avatarHash = hash.ToString("x16").Substring(0, 12);
            if (!needStrip) return null;

            // Detect first vertical text band (sender nickname above bubble) strictly to the right of left avatar
            int nx0 = Math.Min(w - 60, avRight + 4);
            int nx1 = Math.Min(w - 40, nx0 + 420);
            int minY = Math.Max(1, avTop - 4);
            int maxY = Math.Min(h - 6, avTop + (int)Math.Round(avSize * 0.62));
            int bandStart = -1, bandEnd = -1;
            for (int y = minY; y < maxY; y++) {
                int c = 0;
                for (int x = nx0; x < nx1; x++) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 14) c++;
                }
                if (c >= 2) {
                    if (bandStart < 0) bandStart = y;
                    bandEnd = y;
                } else if (bandStart >= 0 && (y - bandEnd) >= 2) {
                    break;
                }
            }
            if (bandStart < 0 || (bandEnd - bandStart) < 4 || (bandEnd - bandStart) > Math.Min(26, Math.Max(20, (int)(avSize * 0.62)))) return null;
            // Reject any band touching the bottom of the scan window (indicates a bubble/image with no nickname row above it)
            if (bandEnd >= maxY - 1) return null;

            int sy0 = Math.Max(0, bandStart - 3);
            int sy1 = Math.Min(h - 1, bandEnd + 3);
            int sh = sy1 - sy0 + 1;
            int tightX0 = nx1, tightX1 = nx0, maxDiff = 0;
            int nonBgPixels = 0;
            for (int y = sy0; y <= sy1; y++) {
                for (int x = nx0; x < nx1; x++) {
                    int o = y * st + x * 4;
                    int d = Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB);
                    if (d > maxDiff) maxDiff = d;
                    if (d > 14) {
                        nonBgPixels++;
                        if (x < tightX0) tightX0 = x;
                        if (x > tightX1) tightX1 = x;
                    }
                }
            }
            if (tightX1 <= tightX0 || maxDiff < 22) return null;
            // Reject solid filled white bubbles (nickname text strokes occupy sparse area, never > 78% solid fill)
            int bandArea = Math.Max(1, (bandEnd - bandStart + 1) * (tightX1 - tightX0 + 1));
            if ((double)nonBgPixels / (double)bandArea > 0.78 && (tightX1 - tightX0) > 28) return null;
            int sx0 = Math.Max(nx0, tightX0 - 3);
            int sw = Math.Min(nx1 - sx0, (tightX1 - sx0) + 6);
            if (sw < 4) return null;

            // Adaptive contrast normalization: cap denom at 180 so colorful/dark emojis never wash out gray CJK/Latin text
            Bitmap rawStrip = new Bitmap(sw, sh, PixelFormat.Format32bppArgb);
            BitmapData rbd = rawStrip.LockBits(new Rectangle(0, 0, sw, sh), ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
            try {
                byte[] outBuf = new byte[rbd.Stride * sh];
                double denom = Math.Min(180.0, Math.Max(45.0, maxDiff * 0.72 - 12.0));
                for (int y = 0; y < sh; y++) {
                    for (int x = 0; x < sw; x++) {
                        int sOff = (sy0 + y) * st + (sx0 + x) * 4;
                        int d = Math.Abs(buf[sOff + 2] - bgR) + Math.Abs(buf[sOff + 1] - bgG) + Math.Abs(buf[sOff] - bgB);
                        double norm = Math.Max(0.0, Math.Min(1.0, (d - 12.0) / denom));
                        int ink = (int)Math.Round(255.0 * (1.0 - norm));
                        int dOff = y * rbd.Stride + x * 4;
                        outBuf[dOff] = (byte)ink;
                        outBuf[dOff + 1] = (byte)ink;
                        outBuf[dOff + 2] = (byte)ink;
                        outBuf[dOff + 3] = 255;
                    }
                }
                Marshal.Copy(outBuf, 0, rbd.Scan0, outBuf.Length);
            } finally {
                rawStrip.UnlockBits(rbd);
            }

            int scale = 3;
            Bitmap up = new Bitmap(sw * scale, sh * scale, PixelFormat.Format32bppArgb);
            using (Graphics g = Graphics.FromImage(up)) {
                g.Clear(Color.White);
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.SmoothingMode = SmoothingMode.HighQuality;
                g.DrawImage(rawStrip, 0, 0, up.Width, up.Height);
            }
            rawStrip.Dispose();
            return up;
        } finally {
            winBmp.UnlockBits(bd);
        }
    }

    public class VisionBlock {
        public int Y0;
        public int Y1;
        public int BubbleY0;
        public bool HasNickBand;
        public string Side; // "other", "self", "center"
        public string AvatarHash;
        public int AvatarRight;
        public int SelfLeft;
    }

    public class VisionLayout {
        public int ChatTop;
        public int ChatBottom;
        public int BgR;
        public int BgG;
        public int BgB;
        public string ViewportHash;
        public bool IsBlank;
        public VisionBlock[] Blocks;
    }

    // Pure-pixel WeChat 4.x popup chat viewport analyzer (DPI & Light/Dark mode adaptive, zero UIA required)
    public static VisionLayout AnalyzeVisionChat(Bitmap winBmp) {
        int w = winBmp.Width;
        int h = winBmp.Height;
        VisionLayout res = new VisionLayout {
            ChatTop = Math.Max(68, Math.Min(120, (int)(h * 0.13))),
            ChatBottom = Math.Max(140, h - Math.Max(140, Math.Min(230, (int)(h * 0.27)))),
            ViewportHash = "",
            IsBlank = true,
            Blocks = new VisionBlock[0]
        };
        if (w < 240 || h < 240) return res;

        BitmapData bd = winBmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
        try {
            int st = bd.Stride;
            byte[] buf = new byte[st * h];
            Marshal.Copy(bd.Scan0, buf, 0, buf.Length);

            // 1. Estimate chat canvas background color from outer left/right margins in middle viewport
            List<int> sR = new List<int>(), sG = new List<int>(), sB = new List<int>();
            int nonBlack = 0;
            int[] xs = new int[] { 6, 12, w - 7, w - 13 };
            for (int yi = 0; yi < 8; yi++) {
                int py = Math.Max(60, Math.Min(h - 100, (int)(h * (0.20 + yi * 0.055))));
                foreach (int px in xs) {
                    int o = py * st + Math.Max(0, Math.Min(w - 1, px)) * 4;
                    sB.Add(buf[o]); sG.Add(buf[o + 1]); sR.Add(buf[o + 2]);
                    if (buf[o] > 8 || buf[o + 1] > 8 || buf[o + 2] > 8) nonBlack++;
                }
            }
            if (nonBlack < 4) return res;
            sR.Sort(); sG.Sort(); sB.Sort();
            int bgR = sR[sR.Count / 2], bgG = sG[sG.Count / 2], bgB = sB[sB.Count / 2];
            res.BgR = bgR; res.BgG = bgG; res.BgB = bgB;

            // 2. Detect top header divider line (hairline below group title bar)
            int topMin = Math.Max(48, (int)(h * 0.06));
            int topMax = Math.Min(155, (int)(h * 0.24));
            int bestTop = -1;
            int xStart = 20, xEnd = w - 20;
            int spanW = Math.Max(1, xEnd - xStart);
            for (int y = topMin; y <= topMax; y++) {
                int oMid = y * st + (w / 2) * 4;
                int lr = buf[oMid + 2], lg = buf[oMid + 1], lb = buf[oMid];
                int diffFromBg = Math.Abs(lr - bgR) + Math.Abs(lg - bgG) + Math.Abs(lb - bgB);
                if (diffFromBg < 8 || diffFromBg > 160) continue;
                int uniform = 0, step = Math.Max(1, spanW / 60), total = 0;
                for (int x = xStart; x < xEnd; x += step) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - lr) + Math.Abs(buf[o + 1] - lg) + Math.Abs(buf[o] - lb) <= 10) uniform++;
                    total++;
                }
                if (total > 10 && (double)uniform / total >= 0.84) {
                    int oAbove = Math.Max(0, y - 3) * st + (w / 2) * 4;
                    int oBelow = Math.Min(h - 1, y + 3) * st + (w / 2) * 4;
                    int dA = Math.Abs(buf[oAbove + 2] - lr) + Math.Abs(buf[oAbove + 1] - lg) + Math.Abs(buf[oAbove] - lb);
                    int dB = Math.Abs(buf[oBelow + 2] - lr) + Math.Abs(buf[oBelow + 1] - lg) + Math.Abs(buf[oBelow] - lb);
                    if (dA >= 6 && dB >= 6) {
                        bestTop = y + 2;
                        break;
                    }
                }
            }
            if (bestTop > 0) res.ChatTop = bestTop;

            // 3. Detect bottom input box divider line (scan upward from above toolbar/send button)
            int botStart = Math.Max(res.ChatTop + 80, h - 85);
            int botEnd = Math.Max(res.ChatTop + 60, (int)(h * 0.48));
            int bestBot = -1;
            for (int y = botStart; y >= botEnd; y--) {
                int oMid = y * st + (w / 2) * 4;
                int lr = buf[oMid + 2], lg = buf[oMid + 1], lb = buf[oMid];
                int diffFromBg = Math.Abs(lr - bgR) + Math.Abs(lg - bgG) + Math.Abs(lb - bgB);
                if (diffFromBg < 8 || diffFromBg > 160) continue;
                int uniform = 0, step = Math.Max(1, spanW / 60), total = 0;
                for (int x = xStart; x < xEnd; x += step) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - lr) + Math.Abs(buf[o + 1] - lg) + Math.Abs(buf[o] - lb) <= 10) uniform++;
                    total++;
                }
                if (total > 10 && (double)uniform / total >= 0.84) {
                    int oAbove = Math.Max(0, y - 3) * st + (w / 2) * 4;
                    int oBelow = Math.Min(h - 1, y + 3) * st + (w / 2) * 4;
                    int dA = Math.Abs(buf[oAbove + 2] - lr) + Math.Abs(buf[oAbove + 1] - lg) + Math.Abs(buf[oAbove] - lb);
                    int dB = Math.Abs(buf[oBelow + 2] - lr) + Math.Abs(buf[oBelow + 1] - lg) + Math.Abs(buf[oBelow] - lb);
                    if (dA >= 6 && dB >= 6) {
                        bestBot = y - 2;
                        break;
                    }
                }
            }
            if (bestBot > res.ChatTop + 60) res.ChatBottom = bestBot;

            int chatTop = res.ChatTop;
            int chatBot = res.ChatBottom;
            int vh = chatBot - chatTop;
            if (vh < 50) return res;

            // 4. Fast 32x40 grid viewport hash for change detection
            ulong vHash = 14695981039346656037UL;
            int nonBgGrid = 0;
            for (int gy = 0; gy < 40; gy++) {
                int py = chatTop + (gy * vh) / 40;
                for (int gx = 0; gx < 32; gx++) {
                    int px = 12 + (gx * (w - 24)) / 32;
                    int o = py * st + px * 4;
                    byte q = (byte)(((buf[o + 2] >> 5) << 4) | ((buf[o + 1] >> 5) << 2) | (buf[o] >> 6));
                    vHash ^= q;
                    vHash *= 1099511628211UL;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 16) nonBgGrid++;
                }
            }
            res.ViewportHash = vHash.ToString("x16");
            res.IsBlank = (nonBgGrid < 3);

            // 5. Row activity profile to segment messages & time dividers
            bool[] active = new bool[vh];
            int rightMargin = Math.Max(20, w - 16); // skip thin right scrollbar
            for (int dy = 0; dy < vh; dy++) {
                int y = chatTop + dy;
                int cnt = 0;
                for (int x = 10; x < rightMargin; x += 2) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 15) cnt++;
                }
                active[dy] = (cnt >= 3);
            }

            int maxGap = Math.Max(10, Math.Min(16, w / 54));
            List<VisionBlock> blocks = new List<VisionBlock>();
            int cur = 0;
            while (cur < vh) {
                while (cur < vh && !active[cur]) cur++;
                if (cur >= vh) break;
                int segStart = cur;
                int segEnd = cur;
                int gap = 0;
                while (cur < vh) {
                    if (active[cur]) { segEnd = cur; gap = 0; }
                    else { gap++; if (gap > maxGap) break; }
                    cur++;
                }
                int bh = segEnd - segStart + 1;
                if (bh < 10) continue;

                int by0 = chatTop + segStart;
                int by1 = chatTop + segEnd;
                int avH = Math.Min(bh, 56);
                int avScanLeftMax = Math.Min(w - 20, Math.Max(64, w / 8));
                int avScanRightMin = Math.Max(20, w - avScanLeftMax);
                int lCnt = 0, rCnt = 0, greenCnt = 0;

                for (int y = by0; y < by0 + avH; y++) {
                    for (int x = 8; x < avScanLeftMax; x++) {
                        int o = y * st + x * 4;
                        if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 22) lCnt++;
                    }
                    for (int x = avScanRightMin; x < rightMargin; x++) {
                        int o = y * st + x * 4;
                        if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 22) rCnt++;
                    }
                }
                int stepY = Math.Max(1, bh / 14);
                for (int y = by0; y <= by1; y += stepY) {
                    for (int x = avScanLeftMax; x < avScanRightMin; x += 4) {
                        int o = y * st + x * 4;
                        int b = buf[o], g = buf[o + 1], r = buf[o + 2];
                        if (g - r >= 14 && g - b >= 20 && g >= 150) greenCnt++;
                    }
                }

                string side = "center";
                string ah = "";
                int avRight = avScanLeftMax;
                int selfLeft = avScanRightMin;
                int bubbleY0 = by0;
                bool hasNick = false;

                if (greenCnt >= 10 || (rCnt >= 130 && lCnt < 80)) {
                    side = "self";
                } else if (lCnt >= 95) {
                    side = "other";
                    // Locate exact left avatar square for fingerprint & safe horizontal split
                    int aL = -1, aR = -1, blankCols = 0;
                    for (int x = 8; x < Math.Min(w - 60, 96); x++) {
                        int c = 0;
                        for (int y = by0; y < by0 + avH; y++) {
                            int o = y * st + x * 4;
                            if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 24) c++;
                        }
                        if (c >= 6) {
                            if (aL < 0) aL = x;
                            aR = x;
                            blankCols = 0;
                        } else if (aL >= 0) {
                            blankCols++;
                            if (blankCols >= 3 && (aR - aL) >= 18) break;
                        }
                    }
                    if (aL < 0 || (aR - aL) < 18) { aL = 16; aR = 54; }
                    if ((aR - aL + 1) > 72) aR = aL + 40;
                    avRight = aR + 4;
                    int avSize = aR - aL + 1;
                    int avTop = by0;
                    for (int y = by0; y < by0 + avH; y++) {
                        int c = 0;
                        for (int x = aL; x <= aR; x++) {
                            int o = y * st + x * 4;
                            if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 24) c++;
                        }
                        if (c >= 6) { avTop = y; break; }
                    }
                    ulong hAv = 14695981039346656037UL;
                    int avX0 = aL + 2, avY0 = avTop + 2, avS = Math.Max(16, avSize - 4);
                    for (int gy = 0; gy < 6; gy++) {
                        int py = Math.Min(h - 1, avY0 + gy * avS / 6 + 1);
                        for (int gx = 0; gx < 6; gx++) {
                            int px = Math.Min(w - 1, avX0 + gx * avS / 6 + 1);
                            int o = py * st + px * 4;
                            byte q = (byte)(((buf[o + 2] >> 5) << 4) | ((buf[o + 1] >> 5) << 2) | (buf[o] >> 6));
                            hAv ^= q;
                            hAv *= 1099511628211UL;
                        }
                    }
                    ah = hAv.ToString("x16").Substring(0, 12);

                    // Find solid bubble start row (contiguous >= 24 non-bg px) to cleanly separate above-bubble nickname
                    int scanX0 = Math.Min(w - 40, avRight + 4);
                    int scanX1 = Math.Min(rightMargin, scanX0 + 280);
                    int scanYEnd = Math.Min(by1, by0 + Math.Max(34, avSize + 6));
                    for (int y = by0; y <= scanYEnd; y++) {
                        int run = 0, maxRun = 0;
                        for (int x = scanX0; x < scanX1; x++) {
                            int o = y * st + x * 4;
                            if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 10) {
                                run++;
                                if (run > maxRun) maxRun = run;
                            } else {
                                run = 0;
                            }
                        }
                        if (maxRun >= 24) {
                            bubbleY0 = y;
                            break;
                        }
                    }
                    if ((bubbleY0 - by0) >= 10) {
                        hasNick = true;
                    }
                } else {
                    // Check for tall scrolled message bubble whose avatar scrolled off top
                    int leftSideInk = 0, rightSideInk = 0, leftBubbleStart = 0;
                    for (int y = by0; y <= by1; y += Math.Max(1, bh / 12)) {
                        for (int x = avScanLeftMax; x < avScanRightMin; x += 4) {
                            int o = y * st + x * 4;
                            if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 14) {
                                if (x < w / 2) leftSideInk++; else rightSideInk++;
                                if (x < avScanLeftMax + 70) leftBubbleStart++;
                            }
                        }
                    }
                    if (bh >= 28 && (leftSideInk > rightSideInk * 2 || (by0 <= chatTop + 6 && leftBubbleStart >= 12)) && leftSideInk >= 14) {
                        side = "other";
                    } else if (bh >= 28 && rightSideInk > leftSideInk * 2 && rightSideInk >= 14) {
                        side = "self";
                    }
                }

                blocks.Add(new VisionBlock {
                    Y0 = by0,
                    Y1 = by1,
                    BubbleY0 = bubbleY0,
                    HasNickBand = hasNick,
                    Side = side,
                    AvatarHash = ah,
                    AvatarRight = avRight,
                    SelfLeft = selfLeft
                });
            }

            res.Blocks = blocks.ToArray();
            return res;
        } finally {
            winBmp.UnlockBits(bd);
        }
    }
}
"@
[WxWinCap]::EnableDpiAware()

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ConfigPath) {
    $ConfigPath = Join-Path $ScriptDir "config.json"
}

$Root = [System.Windows.Automation.AutomationElement]::RootElement
$Walker = [System.Windows.Automation.TreeWalker]::RawViewWalker

$CondChatList = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
    "chat_message_list"
)
$CondRecyclerList = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ClassNameProperty,
    "mmui::RecyclerListView"
)
$CondControlList = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::List
)
$CondControlText = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Text
)
$CondTitleName = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
    "content_view.top_content_view.title_h_view.left_v_view.left_content_v_view.left_ui_.big_title_line_h_view.current_chat_name_label"
)
$CondTitleCount = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
    "content_view.top_content_view.title_h_view.left_v_view.left_content_v_view.left_ui_.big_title_line_h_view.current_chat_count_label"
)
$CondSessionCell = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ClassNameProperty,
    "mmui::ChatSessionCell"
)
$script:WordWeChat = ([string][char]0x5FAE + [string][char]0x4FE1)
$script:WordMessages = ([string][char]0x6D88 + [string][char]0x606F)
$script:WordSessions = ([string][char]0x4F1A + [string][char]0x8BDD)

$TimeRegex = '^(\d{1,2}:\d{2}|\u6628\u5929|\u524d\u5929|\u661f\u671f|\u5468|\d{4}\u5e74|\d{1,2}\u6708\d{1,2}\u65e5)'
$FileExtRegex = '(?i)\.(pdf|docx|xlsx|pptx|txt|md|csv|json|log)\b'

function Decode-B64Utf8([string]$b64) {
    if (-not $b64) { return "" }
    return [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($b64))
}

function Load-ConfigGroups([string]$CfgPath) {
    if (-not (Test-Path $CfgPath)) { return ,@() }
    $raw = [System.IO.File]::ReadAllText($CfgPath, [System.Text.Encoding]::UTF8)
    $cfg = $raw | ConvertFrom-Json
    $list = New-Object System.Collections.ArrayList
    foreach ($g in @($cfg.groups)) {
        if ($g -and $g.id -and $g.name -and ($null -eq $g.enabled -or $g.enabled -eq $true)) {
            [void]$list.Add(@{ id = [string]$g.id; name = [string]$g.name })
        }
    }
    return ,$list.ToArray()
}

function Match-GroupName([string]$Actual, [string]$Target) {
    if (-not $Actual -or -not $Target) { return $false }
    $a = $Actual.Trim()
    $t = $Target.Trim()
    if ($a -eq $t) { return $true }
    if ($a.Contains($t)) { return $true }
    $tPlain = [regex]::Replace($t, '[\uD800-\uDBFF][\uDC00-\uDFFF]', '').Trim()
    if ($tPlain.Length -ge 2 -and $a.Contains($tPlain)) { return $true }
    return $false
}

function Parse-SessionCell([System.Windows.Automation.AutomationElement]$Cell) {
    $raw = [string]$Cell.Current.Name
    if (-not $raw) { return $null }
    $lines = @($raw -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })
    $groupLine = if ($lines.Count -ge 1) { $lines[0] } else { "" }
    $previewLine = if ($lines.Count -ge 2) { $lines[1] } else { "" }
    $timeLine = if ($lines.Count -ge 3) { $lines[2] } else { "" }

    $sender = ""
    $body = $previewLine
    $cleanPreview = [regex]::Replace($previewLine, '^(\[[^\]]+\]\s*)+', '')
    $colonIdx = $cleanPreview.IndexOf(':')
    $zhColonIdx = $cleanPreview.IndexOf([char]0xFF1A)
    $splitIdx = -1
    if ($colonIdx -gt 0 -and $colonIdx -le 20) { $splitIdx = $colonIdx }
    if ($zhColonIdx -gt 0 -and $zhColonIdx -le 20 -and ($splitIdx -lt 0 -or $zhColonIdx -lt $splitIdx)) { $splitIdx = $zhColonIdx }
    if ($splitIdx -gt 0) {
        $candSender = $cleanPreview.Substring(0, $splitIdx).Trim()
        if ($candSender -notmatch '^(http|https|\[)') {
            $sender = $candSender
            $body = $cleanPreview.Substring($splitIdx + 1).Trim()
        }
    }

    return [ordered]@{
        aid     = [string]$Cell.Current.AutomationId
        group   = $groupLine
        preview = $previewLine
        sender  = $sender
        text    = $body
        time    = $timeLine
    }
}

function Classify-Message([string]$ClassName, [string]$Text) {
    if ($ClassName -eq "mmui::ChatItemView") {
        if ($Text -match $TimeRegex) { return "time" }
        return "system"
    }
    if ($ClassName -match 'File' -or ($Text -match $FileExtRegex)) { return "file" }
    if ($ClassName -eq "mmui::ChatTextItemView") { return "text" }
    if ($ClassName -match 'Image|Img|Pic|Emoji|Sticker') { return "image" }
    if ($ClassName -match 'Voice|Audio') { return "voice" }
    if ($ClassName -match 'Video|Link|App|Refer|Merge') { return "media" }
    return "other"
}

function Capture-WindowBitmap([System.Windows.Automation.AutomationElement]$Win) {
    try {
        $hwnd = [IntPtr]$Win.Current.NativeWindowHandle
        if ($hwnd -eq [IntPtr]::Zero -or [WxWinCap]::IsIconic($hwnd)) { return $null }
        $wr = New-Object WxWinCap+RECT
        if ([WxWinCap]::GetWindowRect($hwnd, [ref]$wr)) {
            $ox = $wr.Left
            $oy = $wr.Top
            $w = $wr.Right - $wr.Left
            $h = $wr.Bottom - $wr.Top
        } else {
            $r = $Win.Current.BoundingRectangle
            $ox = [int][math]::Round($r.X)
            $oy = [int][math]::Round($r.Y)
            $w = [int][math]::Round($r.Width)
            $h = [int][math]::Round($r.Height)
        }
        if ($w -lt 150 -or $h -lt 150) { return $null }
        $bmp = New-Object System.Drawing.Bitmap($w, $h, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $hdc = $g.GetHdc()
        $ok = [WxWinCap]::PrintWindow($hwnd, $hdc, 2)
        $g.ReleaseHdc($hdc)
        $g.Dispose()
        if (-not $ok) { $bmp.Dispose(); return $null }
        return @{ bmp = $bmp; originX = $ox; originY = $oy }
    } catch {
        return $null
    }
}

function Save-BubbleCrop($WinCap, $ListRect, $ItemRect, [string]$OutDir) {
    if ($null -eq $WinCap -or $null -eq $WinCap.bmp -or -not $OutDir) { return "" }
    try {
        # Ensure bubble is mostly inside visible chat list viewport (skip half-clipped scroll edges)
        $visTop = [math]::Max($ItemRect.Top, $ListRect.Top)
        $visBot = [math]::Min($ItemRect.Bottom, $ListRect.Bottom)
        $visH = $visBot - $visTop
        if ($ItemRect.Height -lt 40 -or $visH -lt ($ItemRect.Height * 0.72)) { return "" }

        $rx = [int][math]::Round($ItemRect.X - $WinCap.originX)
        $ry = [int][math]::Round($visTop - $WinCap.originY)
        $rw = [int][math]::Round($ItemRect.Width)
        $rh = [int][math]::Round($visH)

        $tight = [WxWinCap]::FindTightImageRect($WinCap.bmp, $rx, $ry, $rw, $rh)
        if ($tight.IsEmpty -or $tight.Width -lt 40 -or $tight.Height -lt 36) { return "" }

        # Save native 1:1 lossless PNG (no artificial bicubic blur; OCR upscales in-memory when needed)
        $crop = $WinCap.bmp.Clone($tight, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $ms = New-Object System.IO.MemoryStream
        $crop.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
        $crop.Dispose()
        $bytes = $ms.ToArray()
        $ms.Dispose()

        $md5 = [System.Security.Cryptography.MD5]::Create()
        $hashBytes = $md5.ComputeHash($bytes)
        $md5.Dispose()
        $hashHex = ([System.BitConverter]::ToString($hashBytes) -replace '-', '').ToLower().Substring(0, 16)

        if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }
        $fname = "img_$hashHex.png"
        $fpath = Join-Path $OutDir $fname
        if (-not (Test-Path $fpath)) {
            [System.IO.File]::WriteAllBytes($fpath, $bytes)
        }
        return $fname
    } catch {
        return ""
    }
}

function Recognize-NickBatch([System.Collections.ArrayList]$PendingStrips) {
    $results = @{}
    if ($null -eq $PendingStrips -or $PendingStrips.Count -eq 0) { return $results }
    $eng = Get-NickOcrEngine
    if ($null -eq $eng) {
        foreach ($p in $PendingStrips) { if ($p.bmp) { $p.bmp.Dispose() } }
        return $results
    }
    # Sandwich each unique uncached avatar strip between aligned CJK anchors so WinRT OCR never drops 1-2 char nicknames
    $stripX = 128
    $prefixText = ([string][char]0x7528 + [string][char]0x6237 + ":")
    $suffixText = [string][char]0x8BF4
    $anchorFont = New-Object System.Drawing.Font("Microsoft YaHei", 32, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
    try {
        foreach ($p in $PendingStrips) {
            $sbmp = $p.bmp
            if ($null -eq $sbmp) { continue }
            $tmp = ""
            try {
                $cardW = $stripX + $sbmp.Width + 116
                $cardH = [math]::Max(90, $sbmp.Height + 36)
                $card = New-Object System.Drawing.Bitmap($cardW, $cardH, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
                $cg = [System.Drawing.Graphics]::FromImage($card)
                $cg.Clear([System.Drawing.Color]::White)
                $yTop = [int](($cardH - $sbmp.Height) / 2)
                $anchorY = $yTop + [int](($sbmp.Height - 38) / 2)
                $cg.DrawString($prefixText, $anchorFont, [System.Drawing.Brushes]::Black, 16, $anchorY)
                $cg.DrawImage($sbmp, $stripX, $yTop)
                $cg.DrawString($suffixText, $anchorFont, [System.Drawing.Brushes]::Black, ($stripX + $sbmp.Width + 18), $anchorY)
                $cg.Dispose()

                $tmp = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), ("wxnick_" + [guid]::NewGuid().ToString("N") + ".png"))
                $card.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
                $card.Dispose()

                $f = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
                $stm = Await-WinRT ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
                try {
                    $dec = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stm)) ([Windows.Graphics.Imaging.BitmapDecoder])
                    $sb = Await-WinRT ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                } finally {
                    $stm.Dispose()
                }
                $ocrRes = Await-WinRT ($eng.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])

                $parts = New-Object System.Collections.ArrayList
                foreach ($ln in $ocrRes.Lines) {
                    foreach ($wd in @($ln.Words)) {
                        $br = $wd.BoundingRect
                        $cx = [double]$br.X + [double]$br.Width / 2.0
                        if ($cx -ge ($stripX - 4) -and $cx -le ($stripX + $sbmp.Width + 4)) {
                            [void]$parts.Add(@{ x = [double]$br.X; t = [string]$wd.Text })
                        }
                    }
                }
                if ($parts.Count -gt 0) {
                    $sorted = @($parts | Sort-Object { $_.x } | ForEach-Object { $_.t })
                    $got = [regex]::Replace(($sorted -join ' ').Trim(), '(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '')
                    $got = [regex]::Replace($got, '(?<=\d)\s+(?=[\u4e00-\u9fff])|(?<=[\u4e00-\u9fff])\s+(?=\d)', '')
                    $got = $got.Trim(' ', ':', [char]0xFF1A)
                    if ($got.Length -ge 1) {
                        $results[$p.ah] = $got
                    }
                } else {
                    # Fallback for short Latin/numeric/mixed nicknames missed by CJK-anchored pass: standalone padded strip
                    $tmp2 = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), ("wxnick2_" + [guid]::NewGuid().ToString("N") + ".png"))
                    try {
                        $pad = 44
                        $solo = New-Object System.Drawing.Bitmap(($sbmp.Width + $pad * 2), ($sbmp.Height + $pad * 2), [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
                        $sg = [System.Drawing.Graphics]::FromImage($solo)
                        $sg.Clear([System.Drawing.Color]::White)
                        $sg.DrawImage($sbmp, $pad, $pad)
                        $sg.Dispose()
                        $solo.Save($tmp2, [System.Drawing.Imaging.ImageFormat]::Png)
                        $solo.Dispose()

                        $f2 = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp2)) ([Windows.Storage.StorageFile])
                        $stm2 = Await-WinRT ($f2.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
                        try {
                            $dec2 = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stm2)) ([Windows.Graphics.Imaging.BitmapDecoder])
                            $sb2 = Await-WinRT ($dec2.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                        } finally {
                            $stm2.Dispose()
                        }
                        foreach ($tryEng in @($script:NickOcrEnEngine, $eng)) {
                            if ($null -eq $tryEng) { continue }
                            $res2 = Await-WinRT ($tryEng.RecognizeAsync($sb2)) ([Windows.Media.Ocr.OcrResult])
                            $txt2 = ([string]$res2.Text).Trim()
                            $txt2 = [regex]::Replace($txt2, '(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '')
                            if ($txt2.Length -ge 1) {
                                $results[$p.ah] = $txt2
                                break
                            }
                        }
                    } catch {
                    } finally {
                        if ($tmp2 -and (Test-Path $tmp2)) { Remove-Item $tmp2 -Force -ErrorAction SilentlyContinue }
                    }
                }
            } catch {
            } finally {
                try { $sbmp.Dispose() } catch {}
                if ($tmp -and (Test-Path $tmp)) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
            }
        }
    } finally {
        $anchorFont.Dispose()
    }
    return $results
}

function Capture-HwndBitmap([int64]$HwndVal) {
    try {
        if ($HwndVal -eq 0) { return $null }
        $hwnd = [IntPtr]$HwndVal
        if ([WxWinCap]::IsIconic($hwnd)) { return $null }
        $wr = New-Object WxWinCap+RECT
        if (-not [WxWinCap]::GetWindowRect($hwnd, [ref]$wr)) { return $null }
        $ox = $wr.Left
        $oy = $wr.Top
        $w = $wr.Right - $wr.Left
        $h = $wr.Bottom - $wr.Top
        if ($w -lt 200 -or $h -lt 200) { return $null }

        # Stage 1: PrintWindow(PW_RENDERFULLCONTENT = 2) on top-level HWND (works even when cloaked off-screen)
        $bmp = New-Object System.Drawing.Bitmap($w, $h, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $hdc = $g.GetHdc()
        $ok = [WxWinCap]::PrintWindow($hwnd, $hdc, 2)
        $g.ReleaseHdc($hdc)
        $g.Dispose()
        if ($ok) {
            $v1 = [WxWinCap]::MeasureChatContent($bmp)
            if ($v1 -ge 4) {
                return @{ bmp = $bmp; originX = $ox; originY = $oy; width = $w; height = $h; cap_src = "pw2"; varied = $v1 }
            }
        }
        $bmp.Dispose()

        # Stage 2: Try PrintWindow on child GPU/render HWNDs (e.g. MMUIRenderSubWindowHW) or flag 3
        $children = @([WxWinCap]::GetChildRenderHwnds($HwndVal))
        foreach ($ch in $children) {
            $cwr = New-Object WxWinCap+RECT
            if (-not [WxWinCap]::GetWindowRect([IntPtr]$ch, [ref]$cwr)) { continue }
            $cw = $cwr.Right - $cwr.Left; $chH = $cwr.Bottom - $cwr.Top
            if ($cw -lt 200 -or $chH -lt 200) { continue }
            $cbmp = New-Object System.Drawing.Bitmap($cw, $chH, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
            $cg = [System.Drawing.Graphics]::FromImage($cbmp)
            $chdc = $cg.GetHdc()
            $cok = [WxWinCap]::PrintWindow([IntPtr]$ch, $chdc, 2)
            $cg.ReleaseHdc($chdc)
            $cg.Dispose()
            if ($cok) {
                $vc = [WxWinCap]::MeasureChatContent($cbmp)
                if ($vc -ge 4) {
                    return @{ bmp = $cbmp; originX = $cwr.Left; originY = $cwr.Top; width = $cw; height = $chH; cap_src = "pw_child"; varied = $vc }
                }
            }
            $cbmp.Dispose()
        }

        # Stage 3: DWM desktop CopyFromScreen fallback for Windows 10 DirectComposition GPU surfaces (only if unoccluded!)
        $visState = [WxWinCap]::CheckScreenVisible($HwndVal)
        if ($visState -eq 1) {
            $sbmp = New-Object System.Drawing.Bitmap($w, $h, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
            $sg = [System.Drawing.Graphics]::FromImage($sbmp)
            $sg.CopyFromScreen($ox, $oy, 0, 0, (New-Object System.Drawing.Size($w, $h)), [System.Drawing.CopyPixelOperation]::SourceCopy)
            $sg.Dispose()
            $vs = [WxWinCap]::MeasureChatContent($sbmp)
            if ($vs -ge 4) {
                return @{ bmp = $sbmp; originX = $ox; originY = $oy; width = $w; height = $h; cap_src = "screen"; varied = $vs }
            }
            $sbmp.Dispose()
            return @{ bmp = $null; originX = $ox; originY = $oy; width = $w; height = $h; cap_src = "blank"; varied = $vs }
        }
        $blockedSrc = if ($visState -eq -1) { "cloaked_gpu" } elseif ($visState -eq -2) { "occluded_gpu" } else { "hidden_gpu" }
        return @{ bmp = $null; originX = $ox; originY = $oy; width = $w; height = $h; cap_src = $blockedSrc; varied = 0 }
    } catch {
        return $null
    }
}

function Clean-OcrZhText([string]$Raw) {
    if (-not $Raw) { return "" }
    $t = $Raw.Trim()
    # Normalize OCR-spaced time colons ("14 : 40" -> "14:40")
    $t = [regex]::Replace($t, '(\d{1,2})\s*[:\uff1a]\s*(\d{2})', '$1:$2')
    # Strip WinRT zh-Hans OCR inter-character spaces while preserving English word spaces
    $t = [regex]::Replace($t, '(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '')
    $t = [regex]::Replace($t, '(?<=[\u4e00-\u9fff])\s+(?=[\d\u3002\uff0c\uff01\uff1f\uff1a\uff1b\u3001\uff08\uff09,.!?:;()\-~])', '')
    $t = [regex]::Replace($t, '(?<=[\d\u3002\uff0c\uff01\uff1f\uff1a\uff1b\u3001\uff08\uff09,.!?:;()\-~])\s+(?=[\u4e00-\u9fff])', '')
    $t = [regex]::Replace($t, '(?<=\d)\s+(?=\d)', '')
    return $t.Trim()
}

function Join-VisionBubbleLines([System.Collections.ArrayList]$Lines) {
    if ($null -eq $Lines -or $Lines.Count -eq 0) { return "" }
    $sb = New-Object System.Text.StringBuilder
    for ($i = 0; $i -lt $Lines.Count; $i++) {
        $seg = ([string]$Lines[$i]).Trim()
        if (-not $seg) { continue }
        if ($sb.Length -eq 0) {
            [void]$sb.Append($seg)
            continue
        }
        $prev = $sb.ToString()
        $lastCh = $prev[$prev.Length - 1]
        $firstCh = $seg[0]
        $endsTerm = ($lastCh -match '[\u3002\uff01\uff1f!?;\uff1b]')
        $prevCjk = ([int]$lastCh -ge 0x4E00 -and [int]$lastCh -le 0x9FFF)
        $nextCjk = ([int]$firstCh -ge 0x4E00 -and [int]$firstCh -le 0x9FFF)
        if (-not $endsTerm -and ($prevCjk -or $nextCjk)) {
            [void]$sb.Append($seg)
        } elseif (-not $endsTerm -and $lastCh -match '[,\uff0c\u3001]') {
            [void]$sb.Append($seg)
        } else {
            [void]$sb.Append("`n")
            [void]$sb.Append($seg)
        }
    }
    return $sb.ToString().Trim()
}

function Invoke-BitmapOcrLines([System.Drawing.Bitmap]$SrcBmp, [int]$CropX, [int]$CropY, [int]$CropW, [int]$CropH, [double]$Scale = 2.0) {
    $linesOut = New-Object System.Collections.ArrayList
    $script:LastOcrErr = ""
    $eng = Get-NickOcrEngine
    if ($null -eq $eng -or $CropW -lt 20 -or $CropH -lt 12) { return ,$linesOut.ToArray() }
    $tmp = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), ("wxvis_" + [guid]::NewGuid().ToString("N") + ".png"))
    $up = $null
    try {
        $uw = [int][math]::Round($CropW * $Scale)
        $uh = [int][math]::Round($CropH * $Scale)
        $up = New-Object System.Drawing.Bitmap($uw, $uh, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [System.Drawing.Graphics]::FromImage($up)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
        $g.DrawImage($SrcBmp, (New-Object System.Drawing.Rectangle(0, 0, $uw, $uh)), (New-Object System.Drawing.Rectangle($CropX, $CropY, $CropW, $CropH)), [System.Drawing.GraphicsUnit]::Pixel)
        $g.Dispose()
        $up.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
        $up.Dispose()
        $up = $null

        $f = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
        $stm = Await-WinRT ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        try {
            $dec = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stm)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $sb = Await-WinRT ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        } finally {
            $stm.Dispose()
        }
        $res = Await-WinRT ($eng.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
        foreach ($ln in $res.Lines) {
            $words = @($ln.Words)
            if ($words.Count -eq 0) { continue }
            $minX = [double]::MaxValue; $minY = [double]::MaxValue
            $maxX = 0.0; $maxY = 0.0
            foreach ($wd in $words) {
                $br = $wd.BoundingRect
                if ($br.X -lt $minX) { $minX = $br.X }
                if ($br.Y -lt $minY) { $minY = $br.Y }
                if (($br.X + $br.Width) -gt $maxX) { $maxX = $br.X + $br.Width }
                if (($br.Y + $br.Height) -gt $maxY) { $maxY = $br.Y + $br.Height }
            }
            $txt = Clean-OcrZhText ([string]$ln.Text)
            if (-not $txt) { continue }
            [void]$linesOut.Add(@{
                x    = $CropX + ($minX / $Scale)
                y    = $CropY + ($minY / $Scale)
                x1   = $CropX + ($maxX / $Scale)
                y1   = $CropY + ($maxY / $Scale)
                cy   = $CropY + (($minY + $maxY) / (2.0 * $Scale))
                text = $txt
            })
        }
    } catch {
        $script:LastOcrErr = ($_.Exception.Message -as [string])
    } finally {
        if ($null -ne $up) { try { $up.Dispose() } catch {} }
        if ($tmp -and (Test-Path $tmp)) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
    }
    return ,$linesOut.ToArray()
}

function Get-VisionHeaderCount($WinCap, [int]$ChatTop, [string]$CacheKey, [string]$FallbackCount = "") {
    if ($FallbackCount) { return $FallbackCount }
    if ($CacheKey -and $script:VisionHeaderCache.ContainsKey($CacheKey)) {
        return [string]$script:VisionHeaderCache[$CacheKey]
    }
    $found = ""
    try {
        $hdrH = [math]::Max(24, [math]::Min($ChatTop, 92))
        $hdrLines = Invoke-BitmapOcrLines $WinCap.bmp 0 0 $WinCap.bmp.Width $hdrH 2.0
        foreach ($hl in $hdrLines) {
            if ($hl.text -match '\((\d+)\)') {
                $found = "($($Matches[1]))"
                break
            }
        }
    } catch {}
    if ($CacheKey) { $script:VisionHeaderCache[$CacheKey] = $found }
    return $found
}

function Read-VisionFromBitmap($WinCap, [string]$OutMediaDir, [string]$ChatTitle = "", [string]$MemberCount = "", [string]$CacheKey = "") {
    $capSrc = if ($WinCap -and $WinCap.cap_src) { [string]$WinCap.cap_src } else { "null" }
    $null = Get-NickOcrEngine
    if ($null -eq $WinCap -or $null -eq $WinCap.bmp) {
        $script:LastVisionDiag = [ordered]@{
            cap_src   = $capSrc
            size      = $(if ($WinCap) { "$($WinCap.width)x$($WinCap.height)" } else { "0x0" })
            varied    = $(if ($WinCap) { [int]$WinCap.varied } else { 0 })
            blocks    = 0
            ocr_eng   = $script:NickOcrLangTag
            ocr_lines = 0
            ocr_err   = ""
        }
        return ,@()
    }
    $layout = [WxWinCap]::AnalyzeVisionChat($WinCap.bmp)
    if ($layout.IsBlank -or $layout.Blocks.Count -eq 0) {
        $script:LastVisionDiag = [ordered]@{
            cap_src   = $capSrc
            size      = "$($WinCap.bmp.Width)x$($WinCap.bmp.Height)"
            varied    = $(if ($WinCap.varied) { [int]$WinCap.varied } else { 0 })
            blocks    = $layout.Blocks.Count
            ocr_eng   = $script:NickOcrLangTag
            ocr_lines = 0
            ocr_err   = $(if ($layout.IsBlank) { "layout_blank" } else { "zero_blocks" })
        }
        return ,@()
    }

    if ($CacheKey -and $layout.ViewportHash -and $script:VisionFrameCache.ContainsKey($CacheKey)) {
        $cached = $script:VisionFrameCache[$CacheKey]
        if ($cached.hash -eq $layout.ViewportHash) {
            $script:LastVisionDiag = [ordered]@{
                cap_src   = $capSrc + "_cached"
                size      = "$($WinCap.bmp.Width)x$($WinCap.bmp.Height)"
                varied    = $(if ($WinCap.varied) { [int]$WinCap.varied } else { 0 })
                blocks    = $layout.Blocks.Count
                ocr_eng   = $script:NickOcrLangTag
                ocr_lines = @($cached.items).Count
                ocr_err   = ""
            }
            return ,$cached.items
        }
    }

    $effCount = Get-VisionHeaderCount $WinCap $layout.ChatTop $CacheKey $MemberCount
    $isDirectChat = ([string]::IsNullOrWhiteSpace($effCount) -and -not [string]::IsNullOrWhiteSpace($ChatTitle))
    $directPeerName = $ChatTitle.Trim()
    $selfLabel = [string][char]0x6211
    $imgPlaceholder = ("[" + [string][char]0x56FE + [string][char]0x7247 + "]")

    $vw = $WinCap.bmp.Width
    $vh = $layout.ChatBottom - $layout.ChatTop
    $ocrLines = Invoke-BitmapOcrLines $WinCap.bmp 0 $layout.ChatTop $vw $vh 2.0

    $items = New-Object System.Collections.ArrayList
    $pendingNicks = New-Object System.Collections.ArrayList
    $seenPendingAh = @{}
    $listRect = New-Object System.Windows.Rect($WinCap.originX, ($WinCap.originY + $layout.ChatTop), $vw, $vh)

    $idx = 0
    foreach ($blk in $layout.Blocks) {
        $bLines = @($ocrLines | Where-Object { $_.cy -ge ($blk.Y0 - 3) -and $_.cy -le ($blk.Y1 + 3) } | Sort-Object { $_.y }, { $_.x })
        $side = [string]$blk.Side
        $ah = [string]$blk.AvatarHash
        $sender = ""
        $kind = "text"
        $bodyLines = New-Object System.Collections.ArrayList
        $nickLines = New-Object System.Collections.ArrayList

        if ($side -eq "center") {
            foreach ($ln in $bLines) { [void]$bodyLines.Add($ln.text) }
            $txt = ($bodyLines -join " ").Trim()
            if (-not $txt) { continue }
            $kind = if ($txt -match $TimeRegex) { "time" } else { "system" }
            [void]$items.Add([ordered]@{
                idx         = $idx
                cls         = "vision::Center"
                kind        = $kind
                text        = $txt
                height      = ($blk.Y1 - $blk.Y0 + 1)
                sender      = ""
                avatar_hash = ""
                image_file  = ""
            })
            $idx++
            continue
        }

        if ($side -eq "self") {
            $sender = $selfLabel
            foreach ($ln in $bLines) {
                if ($ln.x -ge ($blk.SelfLeft + 2)) { continue }
                [void]$bodyLines.Add($ln.text)
            }
        } else {
            foreach ($ln in $bLines) {
                if ($ln.x1 -le ($blk.AvatarRight - 2)) { continue }
                if (-not $isDirectChat -and $blk.HasNickBand -and $ln.cy -lt ($blk.BubbleY0 - 1)) {
                    [void]$nickLines.Add($ln.text)
                } else {
                    [void]$bodyLines.Add($ln.text)
                }
            }
            if ($isDirectChat) {
                $sender = $directPeerName
            } else {
                $nickFromPass = ($nickLines -join " ").Trim()
                if ($nickFromPass.Length -ge 1) {
                    $sender = $nickFromPass
                    if ($ah) { $script:AvatarNickCache[$ah] = $nickFromPass }
                } elseif ($ah -and $script:AvatarNickCache.ContainsKey($ah)) {
                    $sender = [string]$script:AvatarNickCache[$ah]
                } elseif ($ah -and -not $seenPendingAh.ContainsKey($ah)) {
                    $side2 = ""; $ah2 = ""
                    $stBmp = [WxWinCap]::ExtractNickInfo($WinCap.bmp, 0, $blk.Y0, $vw, ($blk.Y1 - $blk.Y0 + 1), $true, [ref]$side2, [ref]$ah2)
                    if ($null -ne $stBmp) {
                        $seenPendingAh[$ah] = $true
                        [void]$pendingNicks.Add(@{ ah = $ah; bmp = $stBmp })
                    }
                }
            }
        }

        $bodyText = Join-VisionBubbleLines $bodyLines
        $imgFile = ""
        $bh = $blk.Y1 - $blk.Y0 + 1
        if (-not $bodyText) {
            if ($bh -ge 54) {
                $kind = "image"
                $bodyText = $imgPlaceholder
                if ($OutMediaDir) {
                    $itemRect = New-Object System.Windows.Rect($WinCap.originX, ($WinCap.originY + $blk.Y0), $vw, $bh)
                    $imgFile = Save-BubbleCrop $WinCap $listRect $itemRect $OutMediaDir
                }
            } else {
                continue
            }
        } elseif ($bodyText -match $FileExtRegex) {
            $kind = "file"
        }

        [void]$items.Add([ordered]@{
            idx         = $idx
            cls         = "vision::Bubble"
            kind        = $kind
            text        = $bodyText
            height      = $bh
            sender      = $sender
            avatar_hash = $ah
            image_file  = $imgFile
        })
        $idx++
    }

    if ($pendingNicks.Count -gt 0 -and -not $isDirectChat) {
        $recognized = Recognize-NickBatch $pendingNicks
        foreach ($k in $recognized.Keys) {
            $script:AvatarNickCache[$k] = $recognized[$k]
        }
        foreach ($it in $items) {
            if (-not $it["sender"] -and $it["avatar_hash"] -and $script:AvatarNickCache.ContainsKey($it["avatar_hash"])) {
                $it["sender"] = [string]$script:AvatarNickCache[$it["avatar_hash"]]
            }
        }
    }

    $arr = $items.ToArray()
    $script:LastVisionDiag = [ordered]@{
        cap_src   = $capSrc
        size      = "$($WinCap.bmp.Width)x$($WinCap.bmp.Height)"
        varied    = $(if ($WinCap.varied) { [int]$WinCap.varied } else { 0 })
        blocks    = $layout.Blocks.Count
        ocr_eng   = $script:NickOcrLangTag
        ocr_lines = $ocrLines.Count
        ocr_err   = [string]$script:LastOcrErr
    }
    if ($CacheKey -and $layout.ViewportHash -and $arr.Count -gt 0) {
        $script:VisionFrameCache[$CacheKey] = @{ hash = $layout.ViewportHash; items = $arr; count = $effCount }
    }
    return ,$arr
}

function Read-VisionMessages([int64]$HwndVal, [string]$OutMediaDir, [string]$ChatTitle = "", [string]$MemberCount = "") {
    $winCap = Capture-HwndBitmap $HwndVal
    if ($null -eq $winCap) {
        $script:LastVisionDiag = [ordered]@{ cap_src = "capture_null"; size = "0x0"; varied = 0; blocks = 0; ocr_eng = $script:NickOcrLangTag; ocr_lines = 0; ocr_err = "" }
        return ,@()
    }
    try {
        return ,(Read-VisionFromBitmap $winCap $OutMediaDir $ChatTitle $MemberCount ("hwnd_" + $HwndVal))
    } finally {
        if ($null -ne $winCap.bmp) { $winCap.bmp.Dispose() }
    }
}

function Is-VisionChatPopupTitle([string]$Title) {
    $t = ($Title -as [string]).Trim()
    if (-not $t -or $t.Length -lt 1) { return $false }
    if ($t -eq $script:WordWeChat -or $t -match '^(WeChat|Weixin)$') { return $false }
    $skip = @(
        ([string][char]0x8BBE + [string][char]0x7F6E),                                                   # settings
        ([string][char]0x56FE + [string][char]0x7247 + [string][char]0x548C + [string][char]0x89C6 + [string][char]0x9891), # images & videos
        ([string][char]0x56FE + [string][char]0x7247 + [string][char]0x67E5 + [string][char]0x770B),     # image viewer
        ([string][char]0x89C6 + [string][char]0x9891 + [string][char]0x53F7),                           # channels
        ([string][char]0x641C + [string][char]0x4E00 + [string][char]0x641C),                           # search
        ([string][char]0x5C0F + [string][char]0x7A0B + [string][char]0x5E8F),                           # mini program
        ([string][char]0x670B + [string][char]0x53CB + [string][char]0x5708),                           # moments
        ([string][char]0x901A + [string][char]0x8BAF + [string][char]0x5F55),                           # contacts
        ([string][char]0x804A + [string][char]0x5929 + [string][char]0x8BB0 + [string][char]0x5F55),     # chat history
        ([string][char]0x6536 + [string][char]0x85CF)                                                    # favorites
    )
    foreach ($s in $skip) {
        if ($t -eq $s) { return $false }
    }
    return $true
}

function Find-ChatMessageList([System.Windows.Automation.AutomationElement]$Win, [bool]$IsMain = $false) {
    $list = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondChatList)
    if ($null -ne $list) { return $list }

    # Fallback 1: mmui::RecyclerListView that is not the left session list
    $winRect = $Win.Current.BoundingRectangle
    $winLeft = if ([double]::IsInfinity($winRect.Left) -or [double]::IsNaN($winRect.Left)) { 0.0 } else { $winRect.Left }
    $winW = if ([double]::IsInfinity($winRect.Width) -or [double]::IsNaN($winRect.Width)) { 0.0 } else { $winRect.Width }

    $lists = $Win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $CondControlList)
    foreach ($el in $lists) {
        try {
            $c = $el.Current
            $aid = [string]$c.AutomationId
            $nm = [string]$c.Name
            $cls = [string]$c.ClassName
            if ($aid -match 'session|contact|nav|tab') { continue }
            if ($nm -eq $script:WordSessions) { continue }
            if ($nm -eq $script:WordMessages -or $aid -match 'message_list|chat_list') { return $el }
            if ($cls -eq "mmui::RecyclerListView") {
                if (-not $IsMain) { return $el }
                $r = $c.BoundingRectangle
                if ($winW -gt 300 -and -not [double]::IsInfinity($r.Left) -and $r.Left -ge ($winLeft + $winW * 0.25)) {
                    return $el
                }
            }
        } catch {
            continue
        }
    }
    return $null
}

function Read-MessageList([System.Windows.Automation.AutomationElement]$Win, [string]$OutMediaDir, [string]$ChatTitle = "", [string]$MemberCount = "", [bool]$IsMain = $false) {
    $list = Find-ChatMessageList $Win $IsMain
    if ($null -eq $list) { return ,@() }

    $isDirectChat = ([string]::IsNullOrWhiteSpace($MemberCount) -and -not [string]::IsNullOrWhiteSpace($ChatTitle))
    $directPeerName = $ChatTitle.Trim()

    $rawNodes = New-Object System.Collections.ArrayList
    $child = $Walker.GetFirstChild($list)
    $idx = 0
    while ($null -ne $child) {
        $c = $child.Current
        $cls = [string]$c.ClassName
        $txt = [string]$c.Name
        $rect = $c.BoundingRectangle
        $h = 0
        if (-not [double]::IsInfinity($rect.Height) -and -not [double]::IsNaN($rect.Height)) {
            $h = [int][math]::Round($rect.Height)
        }
        $kind = Classify-Message -ClassName $cls -Text $txt
        if (-not $txt -and $kind -ne "time") { $txt = "[$kind]" }
        if ($txt) {
            [void]$rawNodes.Add(@{
                idx    = $idx
                cls    = $cls
                kind   = $kind
                text   = $txt
                height = $h
                rect   = $rect
            })
            $idx++
        }
        $child = $Walker.GetNextSibling($child)
    }

    $winCap = $null
    $listRect = $list.Current.BoundingRectangle
    if ($OutMediaDir -and $rawNodes.Count -gt 0) {
        $winCap = Capture-WindowBitmap $Win
    }

    $items = New-Object System.Collections.ArrayList
    $pendingNicks = New-Object System.Collections.ArrayList
    $seenPendingAh = @{}
    $selfLabel = [string][char]0x6211
    try {
        foreach ($n in $rawNodes) {
            $imgFile = ""
            $sender = ""
            $ah = ""
            if ($null -ne $winCap -and $null -ne $winCap.bmp -and $n.kind -ne "time" -and $n.kind -ne "system") {
                $r = $n.rect
                # Require top of row (where avatar + nickname live!) to be visible inside chat_message_list
                if ($r.Top -ge ($listRect.Top - 2) -and ($r.Top + 44) -le ($listRect.Bottom + 2)) {
                    $side = ""
                    $ahOut = ""
                    $rx = [int][math]::Round($r.X - $winCap.originX)
                    $ry = [int][math]::Round($r.Y - $winCap.originY)
                    $rw = [int][math]::Round($r.Width)
                    $rh = [int][math]::Round([math]::Min($r.Height, $listRect.Bottom - $r.Top))
                    $null = [WxWinCap]::ExtractNickInfo($winCap.bmp, $rx, $ry, $rw, $rh, $false, [ref]$side, [ref]$ahOut)
                    $ah = $ahOut
                    if ($side -eq "self") {
                        $sender = $selfLabel
                    } elseif ($side -eq "other") {
                        if ($isDirectChat) {
                            # 1-on-1 chat has no above-bubble nickname; title bar contact name is 100% authoritative
                            $sender = $directPeerName
                        } elseif ($ah) {
                            if ($script:AvatarNickCache.ContainsKey($ah)) {
                                $sender = [string]$script:AvatarNickCache[$ah]
                            } elseif (-not $seenPendingAh.ContainsKey($ah)) {
                                $side2 = ""; $ah2 = ""
                                $stBmp = [WxWinCap]::ExtractNickInfo($winCap.bmp, $rx, $ry, $rw, $rh, $true, [ref]$side2, [ref]$ah2)
                                if ($null -ne $stBmp) {
                                    $seenPendingAh[$ah] = $true
                                    [void]$pendingNicks.Add(@{ ah = $ah; bmp = $stBmp })
                                }
                            }
                        }
                    }
                } else {
                    # Tall message scrolled partly past viewport top/bottom: detect side from visible bubble slice
                    $visTop = [math]::Max($r.Top, $listRect.Top)
                    $visBot = [math]::Min($r.Bottom, $listRect.Bottom)
                    if (($visBot - $visTop) -ge 34) {
                        $rx = [int][math]::Round($r.X - $winCap.originX)
                        $ry = [int][math]::Round($visTop - $winCap.originY)
                        $rw = [int][math]::Round($r.Width)
                        $rh = [int][math]::Round($visBot - $visTop)
                        $sideVis = [WxWinCap]::DetectSideOnly($winCap.bmp, $rx, $ry, $rw, $rh)
                        if ($sideVis -eq "self") {
                            $sender = $selfLabel
                        } elseif ($sideVis -eq "other" -and $isDirectChat) {
                            $sender = $directPeerName
                        }
                    }
                }
                if ($n.kind -eq "image") {
                    $imgFile = Save-BubbleCrop $winCap $listRect $n.rect $OutMediaDir
                }
            }
            [void]$items.Add([ordered]@{
                idx         = $n.idx
                cls         = $n.cls
                kind        = $n.kind
                text        = $n.text
                height      = $n.height
                sender      = $sender
                avatar_hash = $ah
                image_file  = $imgFile
            })
        }

        if ($pendingNicks.Count -gt 0 -and -not $isDirectChat) {
            $recognized = Recognize-NickBatch $pendingNicks
            foreach ($k in $recognized.Keys) {
                $script:AvatarNickCache[$k] = $recognized[$k]
            }
            foreach ($it in $items) {
                if (-not $it["sender"] -and $it["avatar_hash"] -and $script:AvatarNickCache.ContainsKey($it["avatar_hash"])) {
                    $it["sender"] = [string]$script:AvatarNickCache[$it["avatar_hash"]]
                }
            }
        }
    } finally {
        if ($null -ne $winCap -and $null -ne $winCap.bmp) { $winCap.bmp.Dispose() }
    }

    return ,$items.ToArray()
}

function Split-TitleAndCount([string]$RawTitle) {
    $t = ($RawTitle -as [string]).Trim()
    if ($t -match '^(.+?)\s*\((\d+)\)$') {
        return @{ title = $Matches[1].Trim(); count = "($($Matches[2]))" }
    }
    return @{ title = $t; count = "" }
}

function Get-WindowChatTitle([System.Windows.Automation.AutomationElement]$Win) {
    $tn = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondTitleName)
    $tc = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondTitleCount)
    $title = if ($tn) { [string]$tn.Current.Name } else { "" }
    $count = if ($tc) { [string]$tc.Current.Name } else { "" }

    if (-not $title) {
        # Fallback for 4.0/4.1/future builds where intermediate layout AutomationId path changed
        $texts = $Win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $CondControlText)
        foreach ($el in $texts) {
            try {
                $aid = [string]$el.Current.AutomationId
                if (-not $title -and $aid -match 'current_chat_name_label$|chat_name_label$') {
                    $title = [string]$el.Current.Name
                } elseif (-not $count -and $aid -match 'current_chat_count_label$|chat_count_label$') {
                    $count = [string]$el.Current.Name
                }
                if ($title -and $count) { break }
            } catch {
                continue
            }
        }
    }

    if (-not $title) {
        $sp = Split-TitleAndCount ([string]$Win.Current.Name)
        $title = $sp.title
        if (-not $count -and $sp.count) { $count = $sp.count }
    } elseif (-not $count) {
        $sp = Split-TitleAndCount $title
        if ($sp.count) {
            $title = $sp.title
            $count = $sp.count
        }
    }
    return @{ title = $title; count = $count }
}

function Get-WeChatProductVersion($Procs) {
    foreach ($p in $Procs) {
        try {
            $exePath = [WxWinCap]::GetProcessExePath([int]$p.Id)
            if ($exePath -and (Test-Path $exePath)) {
                $vi = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($exePath)
                if ($vi -and $vi.ProductVersion) { return [string]$vi.ProductVersion }
                if ($vi -and $vi.FileVersion) { return [string]$vi.FileVersion }
            }
        } catch {}
    }
    return ""
}

function Collect-WeChatContext([bool]$AllowWake = $false) {
    $procs = @(Get-Process -Name Weixin -ErrorAction SilentlyContinue)
    $legacyProcs = @(Get-Process -Name WeChat -ErrorAction SilentlyContinue)
    $legacyRunning = ($legacyProcs.Count -gt 0)
    $selfElev = ([WxWinCap]::IsProcessElevated($PID) -eq 1)
    if ($procs.Count -eq 0) {
        return @{
            running       = $false
            legacyRunning = $legacyRunning
            mainWin       = $null
            mainInfo      = $null
            otherWins     = @()
            sessions      = @()
            openChats     = @()
            diag          = [ordered]@{
                code            = $(if ($legacyRunning) { "legacy_wechat" } else { "wechat_closed" })
                wechat_version  = ""
                self_elevated   = $selfElev
                wechat_elevated = $false
                win32_windows   = @()
            }
        }
    }

    $pids = @($procs | ForEach-Object { [int]$_.Id })
    $wxVer = Get-WeChatProductVersion $procs
    $wxElev = $false
    foreach ($pidVal in $pids) {
        if ([WxWinCap]::IsProcessElevated($pidVal) -eq 1) { $wxElev = $true; break }
    }
    $win32Wins = @([WxWinCap]::EnumProcessWindows($pids))
    $win32Summary = New-Object System.Collections.ArrayList
    $win32Hwnds = New-Object System.Collections.ArrayList
    foreach ($ww in $win32Wins) {
        [void]$win32Hwnds.Add([int64]$ww.Hwnd)
        [void]$win32Summary.Add([ordered]@{
            title = [string]$ww.Title
            cls   = [string]$ww.ClassName
            w     = [int]$ww.Width
            h     = [int]$ww.Height
            min   = [bool]$ww.IsIconic
        })
    }

    $wmObj25 = [int64]0
    if ($AllowWake -and $win32Hwnds.Count -gt 0 -and -not ($wxElev -and -not $selfElev)) {
        $wmObj25 = [WxWinCap]::PokeAccessibility([int64[]]$win32Hwnds.ToArray(), $true)
        Start-Sleep -Milliseconds 520
    }

    $mainWin = $null
    $otherWins = New-Object System.Collections.ArrayList
    $openChats = New-Object System.Collections.ArrayList
    $sessions = New-Object System.Collections.ArrayList
    $mainInfo = $null
    $uiaWinCount = 0
    $maxUiaDesc = 0
    $sampleClasses = New-Object System.Collections.ArrayList

    if (-not $ForceVision) {
    for ($pass = 0; $pass -lt 2; $pass++) {
        $mainWin = $null
        $otherWins.Clear()
        $openChats.Clear()
        $sessions.Clear()
        $mainInfo = $null
        $uiaWinCount = 0
        $seenHwnds = @{}

        $candidateWins = New-Object System.Collections.ArrayList
        foreach ($p in $procs) {
            $pCond = New-Object System.Windows.Automation.PropertyCondition(
                [System.Windows.Automation.AutomationElement]::ProcessIdProperty,
                $p.Id
            )
            $wins = $Root.FindAll([System.Windows.Automation.TreeScope]::Children, $pCond)
            foreach ($w in $wins) {
                try {
                    $rawH = $w.Current.NativeWindowHandle
                    $hv = if ($null -ne $rawH) { [int64]$rawH } else { 0 }
                    if ($hv -ne 0) { $seenHwnds[$hv] = $true }
                    [void]$candidateWins.Add(@{ win = $w; pid = [int]$p.Id; hwnd = $hv })
                } catch {}
            }
        }
        # Direct FromHandle fallback for any visible Win32 WeChat window missed by Root.FindAll
        foreach ($ww in $win32Wins) {
            $hv = [int64]$ww.Hwnd
            if ($hv -ne 0 -and -not $seenHwnds.ContainsKey($hv)) {
                try {
                    $wDirect = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$hv)
                    if ($null -ne $wDirect) {
                        $seenHwnds[$hv] = $true
                        [void]$candidateWins.Add(@{ win = $wDirect; pid = [int]$ww.Pid; hwnd = $hv })
                    }
                } catch {}
            }
        }

        $uiaWinCount = $candidateWins.Count
        foreach ($entry in $candidateWins) {
            $w = $entry.win
            $pIdVal = [int]$entry.pid
            try {
                $cls = [string]$w.Current.ClassName
                $wName = [string]$w.Current.Name
                $hv = [int64]$entry.hwnd
                $h = if ($hv -ne 0) { [IntPtr]$hv } else { [IntPtr]::Zero }
                $isMinWin = ($h -ne [IntPtr]::Zero -and [WxWinCap]::IsIconic($h))
                $rect = $w.Current.BoundingRectangle
                $wPx = if ([double]::IsInfinity($rect.Width) -or [double]::IsNaN($rect.Width)) { 0 } else { $rect.Width }
                if ($wPx -lt 100 -and $h -ne [IntPtr]::Zero -and -not $isMinWin) {
                    $wr = New-Object WxWinCap+RECT
                    if ([WxWinCap]::GetWindowRect($h, [ref]$wr)) {
                        $wPx = $wr.Right - $wr.Left
                    }
                }
                if (-not $isMinWin -and $wPx -lt 100) { continue }

                $isMainCandidate = (
                    $cls -eq "mmui::MainWindow" -or
                    ($cls -match '^Qt\d+QWindowIcon$' -and ($wName -eq $script:WordWeChat -or $wName -match '^(WeChat|Weixin)$'))
                )
                if ($isMainCandidate -and $null -eq $mainWin) {
                    $mainWin = $w
                } else {
                    $chatListEl = Find-ChatMessageList $w $false
                    if ($null -ne $chatListEl) {
                        $info = Get-WindowChatTitle $w
                        [void]$otherWins.Add(@{ win = $w; info = $info; winName = $wName; hwnd = $hv; pid = $pIdVal })
                        if ($info.title) {
                            [void]$openChats.Add([ordered]@{ name = $info.title; count = $info.count; source = "independent_window"; hwnd = $hv; pid = $pIdVal })
                        }
                    } elseif ($null -eq $mainWin) {
                        $probeCell = $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondSessionCell)
                        if ($null -ne $probeCell) {
                            $mainWin = $w
                        }
                    }
                }
            } catch {
                continue
            }
        }

        if ($null -ne $mainWin) {
            $mainInfo = Get-WindowChatTitle $mainWin
            if ($mainInfo.title -and $mainInfo.title -ne $script:WordWeChat -and $mainInfo.title -notmatch '^(WeChat|Weixin)$') {
                [void]$openChats.Add([ordered]@{ name = $mainInfo.title; count = $mainInfo.count; source = "main_window" })
            }
            $cells = $mainWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $CondSessionCell)
            foreach ($cell in $cells) {
                $parsed = Parse-SessionCell $cell
                if ($parsed -and $parsed.group) {
                    [void]$sessions.Add($parsed)
                }
            }
            if ($sessions.Count -eq 0) {
                $lists = $mainWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $CondControlList)
                foreach ($lst in $lists) {
                    try {
                        $aid = [string]$lst.Current.AutomationId
                        $nm = [string]$lst.Current.Name
                        if ($aid -match 'session' -or $nm -eq $script:WordSessions) {
                            $child = $Walker.GetFirstChild($lst)
                            while ($null -ne $child) {
                                $parsed = Parse-SessionCell $child
                                if ($parsed -and $parsed.group) { [void]$sessions.Add($parsed) }
                                $child = $Walker.GetNextSibling($child)
                            }
                            if ($sessions.Count -gt 0) { break }
                        }
                    } catch { continue }
                }
            }
        }

        if ($openChats.Count -gt 0 -or $sessions.Count -gt 0) { break }
        if ($pass -eq 0 -and -not $AllowWake -and $win32Hwnds.Count -gt 0 -and -not ($wxElev -and -not $selfElev)) {
            $wmObj25 = [WxWinCap]::PokeAccessibility([int64[]]$win32Hwnds.ToArray(), $false)
            Start-Sleep -Milliseconds 220
        } else {
            break
        }
    }
    }

    $diagCode = "ok"
    $activeEngine = "uia"
    if ($openChats.Count -eq 0 -and $sessions.Count -eq 0) {
        if ($wxElev -and -not $selfElev) {
            $diagCode = "uipi_admin_mismatch"
        } elseif ($win32Summary.Count -gt 0) {
            # Automatic Vision OCR Fallback: bind every visible Win32 WeChat independent chat popup window
            $activeEngine = "vision_ocr"
            foreach ($ww in $win32Wins) {
                $clsW = [string]$ww.ClassName
                $ttlW = ([string]$ww.Title).Trim()
                if ($clsW -notmatch '^Qt\d+QWindowIcon$|^mmui::') { continue }
                if (-not (Is-VisionChatPopupTitle $ttlW)) { continue }
                if (-not $ww.IsIconic -and ($ww.Width -lt 320 -or $ww.Height -lt 280)) { continue }
                $sp = Split-TitleAndCount $ttlW
                $cKey = "hwnd_" + [int64]$ww.Hwnd
                $cachedCnt = if ($script:VisionHeaderCache.ContainsKey($cKey)) { [string]$script:VisionHeaderCache[$cKey] } else { $sp.count }
                $info = @{ title = $sp.title; count = $cachedCnt }
                [void]$otherWins.Add(@{ win = $null; engine = "vision_ocr"; info = $info; winName = $ttlW; hwnd = [int64]$ww.Hwnd; pid = [int]$ww.Pid })
                [void]$openChats.Add([ordered]@{ name = $sp.title; count = $cachedCnt; source = "independent_window"; engine = "vision_ocr"; hwnd = [int64]$ww.Hwnd; pid = [int]$ww.Pid })
            }
            if ($openChats.Count -gt 0) {
                $diagCode = "vision_ocr_active"
            } else {
                $diagCode = "vision_need_popup"
            }
        } else {
            $diagCode = "wechat_minimized_to_tray"
        }
    }

    return @{
        running       = $true
        legacyRunning = $legacyRunning
        engine        = $activeEngine
        mainWin       = $mainWin
        mainInfo      = $mainInfo
        otherWins     = $otherWins.ToArray()
        sessions      = $sessions.ToArray()
        openChats     = $openChats.ToArray()
        diag          = [ordered]@{
            code            = $diagCode
            engine          = $activeEngine
            wechat_version  = $wxVer
            self_elevated   = $selfElev
            wechat_elevated = $wxElev
            sr_flag         = [WxWinCap]::GetScreenReaderFlag()
            wm_obj25        = $wmObj25
            uia_wins        = $uiaWinCount
            uia_desc        = $maxUiaDesc
            sample_classes  = $sampleClasses.ToArray()
            win32_windows   = $win32Summary.ToArray()
        }
    }
}

function Read-TargetFromContext($Ctx, [string]$Target, [string]$OutMediaDir) {
    if (-not $Ctx.running) {
        return [ordered]@{
            wechat_running        = $false
            legacy_wechat_running = [bool]$Ctx.legacyRunning
            mode                  = $(if ($Ctx.legacyRunning) { "legacy_wechat" } else { "wechat_closed" })
            window_title          = ""
            member_count          = ""
            session_preview       = $null
            messages              = @()
        }
    }

    $sessionPreview = $null
    foreach ($s in $Ctx.sessions) {
        if ((Match-GroupName $s.aid $Target) -or (Match-GroupName $s.group $Target)) {
            $sessionPreview = $s
            break
        }
    }

    foreach ($ow in $Ctx.otherWins) {
        if ((Match-GroupName $ow.info.title $Target) -or (Match-GroupName $ow.winName $Target)) {
            $isVision = ($ow.engine -eq "vision_ocr" -or $null -eq $ow.win)
            $hwnd = [IntPtr][int64]$ow.hwnd
            $isMin = ($hwnd -ne [IntPtr]::Zero -and [WxWinCap]::IsIconic($hwnd))
            if ($isVision) {
                $script:LastVisionDiag = $null
                $msgs = if ($isMin) { @() } else { Read-VisionMessages ([int64]$ow.hwnd) $OutMediaDir $ow.info.title $ow.info.count }
                $cKey = "hwnd_" + [int64]$ow.hwnd
                $effCnt = if ($script:VisionHeaderCache.ContainsKey($cKey) -and $script:VisionHeaderCache[$cKey]) { [string]$script:VisionHeaderCache[$cKey] } else { [string]$ow.info.count }
                return [ordered]@{
                    wechat_running  = $true
                    mode            = $(if ($isMin) { "independent_minimized" } else { "independent_window" })
                    engine          = "vision_ocr"
                    vision_diag     = $script:LastVisionDiag
                    hwnd            = [int64]$ow.hwnd
                    pid             = [int]$ow.pid
                    window_title    = $ow.info.title
                    member_count    = $effCnt
                    session_preview = $sessionPreview
                    messages        = $msgs
                }
            }
            $msgs = Read-MessageList $ow.win $OutMediaDir $ow.info.title $ow.info.count
            return [ordered]@{
                wechat_running  = $true
                mode            = $(if ($isMin) { "independent_minimized" } else { "independent_window" })
                engine          = "uia"
                hwnd            = [int64]$ow.hwnd
                pid             = [int]$ow.pid
                window_title    = $ow.info.title
                member_count    = $ow.info.count
                session_preview = $sessionPreview
                messages        = $msgs
            }
        }
    }

    if ($null -ne $Ctx.mainWin -and $null -ne $Ctx.mainInfo -and (Match-GroupName $Ctx.mainInfo.title $Target)) {
        $msgs = Read-MessageList $Ctx.mainWin $OutMediaDir $Ctx.mainInfo.title $Ctx.mainInfo.count $true
        return [ordered]@{
            wechat_running  = $true
            mode            = "main_window"
            window_title    = $Ctx.mainInfo.title
            member_count    = $Ctx.mainInfo.count
            session_preview = $sessionPreview
            messages        = $msgs
        }
    }

    if ($null -ne $sessionPreview) {
        return [ordered]@{
            wechat_running  = $true
            mode            = "session_preview_only"
            window_title    = $sessionPreview.group
            member_count    = ""
            session_preview = $sessionPreview
            messages        = @()
        }
    }

    $nfMode = "not_found"
    if ($Ctx.diag -and $Ctx.diag.code -in @("uipi_admin_mismatch", "qt_uia_dormant", "vision_need_popup")) {
        $nfMode = [string]$Ctx.diag.code
    }
    return [ordered]@{
        wechat_running  = $true
        mode            = $nfMode
        window_title    = ""
        member_count    = ""
        session_preview = $null
        messages        = @()
    }
}

if ($Scan) {
    $ctx = Collect-WeChatContext ([bool]$WakeUia)
    $sessionNames = New-Object System.Collections.ArrayList
    foreach ($s in $ctx.sessions) {
        [void]$sessionNames.Add([ordered]@{ name = $s.group; source = "session_list" })
    }
    $out = [ordered]@{
        ts                    = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
        wechat_running        = $ctx.running
        legacy_wechat_running = [bool]$ctx.legacyRunning
        open_chats            = $ctx.openChats
        sessions              = $sessionNames.ToArray()
        diag                  = $ctx.diag
    }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Depth 6 -Compress))
    exit 0
}

if ($ProbeGroupB64) {
    $target = Decode-B64Utf8 $ProbeGroupB64
    $ctx = Collect-WeChatContext ([bool]$WakeUia)
    $res = Read-TargetFromContext $ctx $target ""
    $res["ts"] = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    $res["target"] = $target
    $res["open_chats"] = $ctx.openChats
    $res["diag"] = $ctx.diag
    $res["visible_count"] = @($res["messages"]).Count
    $res.Remove("messages")
    [Console]::Out.WriteLine(($res | ConvertTo-Json -Depth 6 -Compress))
    exit 0
}

function Parse-WeChatTimeDividerDate([string]$Label) {
    $t = ($Label -as [string]).Trim()
    $today = (Get-Date).Date
    if (-not $t) { return $null }
    if ($t -match '^\d{1,2}:\d{2}$') { return $today }
    if ($t -match '^\u6628\u5929') { return $today.AddDays(-1) }
    if ($t -match '^\u524d\u5929') { return $today.AddDays(-2) }
    if ($t -match '^(\u661f\u671f|\u5468)([\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u65e5\u5929])') {
        $wMap = @{
            [string][char]0x4E00 = 1; [string][char]0x4E8C = 2; [string][char]0x4E09 = 3
            [string][char]0x56DB = 4; [string][char]0x4E94 = 5; [string][char]0x516D = 6
            [string][char]0x65E5 = 0; [string][char]0x5929 = 0
        }
        $targetDow = $wMap[$Matches[2]]
        if ($null -ne $targetDow) {
            $curDow = [int]$today.DayOfWeek
            $diff = ($curDow - $targetDow + 7) % 7
            if ($diff -eq 0) { $diff = 7 }
            return $today.AddDays(-$diff)
        }
    }
    if ($t -match '^(\d{4})\u5e74(\d{1,2})\u6708(\d{1,2})\u65e5') {
        try { return (Get-Date -Year ([int]$Matches[1]) -Month ([int]$Matches[2]) -Day ([int]$Matches[3])).Date } catch { return $null }
    }
    if ($t -match '^(\d{1,2})\u6708(\d{1,2})\u65e5') {
        try {
            $cand = (Get-Date -Year $today.Year -Month ([int]$Matches[1]) -Day ([int]$Matches[2])).Date
            if ($cand -gt $today) { $cand = $cand.AddYears(-1) }
            return $cand
        } catch { return $null }
    }
    return $null
}

function Frame-ReachedCutoff($Frame, [datetime]$CutoffDate) {
    foreach ($it in $Frame) {
        if ($it.kind -eq "time") {
            $d = Parse-WeChatTimeDividerDate $it.text
            if ($null -ne $d -and $d -lt $CutoffDate) { return $true }
        }
    }
    return $false
}

function Prepend-FrameChrono([System.Collections.ArrayList]$Stitched, $OlderFrame) {
    $oCount = @($OlderFrame).Count
    if ($oCount -eq 0) { return }
    if ($Stitched.Count -eq 0) {
        foreach ($m in $OlderFrame) { [void]$Stitched.Add($m) }
        return
    }
    # Find longest overlap where tail of OlderFrame matches head of Stitched
    $maxK = [math]::Min($oCount, $Stitched.Count)
    $bestK = 0
    for ($k = $maxK; $k -ge 1; $k--) {
        $match = $true
        for ($j = 0; $j -lt $k; $j++) {
            $a = $OlderFrame[$oCount - $k + $j]
            $b = $Stitched[$j]
            if ($a.kind -ne $b.kind -or $a.text -ne $b.text) { $match = $false; break }
            if ($a.avatar_hash -and $b.avatar_hash -and $a.avatar_hash -ne $b.avatar_hash) { $match = $false; break }
        }
        if ($match) { $bestK = $k; break }
    }
    if ($bestK -gt 0) {
        # Merge metadata (sender, avatar_hash, image_file) across overlapping copies so clipped edge rows inherit full metadata
        for ($j = 0; $j -lt $bestK; $j++) {
            $a = $OlderFrame[$oCount - $bestK + $j]
            $b = $Stitched[$j]
            if (-not $b["sender"] -and $a["sender"]) { $b["sender"] = $a["sender"] }
            if (-not $b["avatar_hash"] -and $a["avatar_hash"]) { $b["avatar_hash"] = $a["avatar_hash"] }
            if (-not $b["image_file"] -and $a["image_file"]) { $b["image_file"] = $a["image_file"] }
        }
        $prefixCount = $oCount - $bestK
        for ($i = $prefixCount - 1; $i -ge 0; $i--) {
            $Stitched.Insert(0, $OlderFrame[$i])
        }
        return
    }
    # Fallback: locate last overlapping anchor inside top 25 items of Stitched
    $headLimit = [math]::Min(25, $Stitched.Count)
    $headMap = @{}
    for ($h = 0; $h -lt $headLimit; $h++) {
        $hk = "$($Stitched[$h].kind)|$($Stitched[$h].text)"
        if (-not $headMap.ContainsKey($hk)) { $headMap[$hk] = $h }
    }
    $toInsert = New-Object System.Collections.ArrayList
    foreach ($m in $OlderFrame) {
        $kStr = "$($m.kind)|$($m.text)"
        if ($headMap.ContainsKey($kStr)) {
            $b = $Stitched[$headMap[$kStr]]
            $sameAv = (-not $m.avatar_hash -or -not $b.avatar_hash -or $m.avatar_hash -eq $b.avatar_hash)
            if ($sameAv) {
                if (-not $b["sender"] -and $m["sender"]) { $b["sender"] = $m["sender"] }
                if (-not $b["avatar_hash"] -and $m["avatar_hash"]) { $b["avatar_hash"] = $m["avatar_hash"] }
                if (-not $b["image_file"] -and $m["image_file"]) { $b["image_file"] = $m["image_file"] }
                break
            }
        }
        [void]$toInsert.Add($m)
    }
    for ($i = $toInsert.Count - 1; $i -ge 0; $i--) {
        $Stitched.Insert(0, $toInsert[$i])
    }
}

function Frame-Signature($Frame) {
    $arr = @($Frame)
    if ($arr.Count -eq 0) { return "empty" }
    $first = "$($arr[0].kind)|$($arr[0].text)"
    $last  = "$($arr[$arr.Count - 1].kind)|$($arr[$arr.Count - 1].text)"
    return "$($arr.Count)::$first::$last"
}

if ($BackfillGroupB64) {
    $target = Decode-B64Utf8 $BackfillGroupB64
    $ctx = Collect-WeChatContext
    if (-not $ctx.running) {
        [Console]::Out.WriteLine((([ordered]@{ ok = $false; error = "wechat_closed"; messages = @() }) | ConvertTo-Json -Compress))
        exit 0
    }

    $targetWin = $null
    $targetHwnd = [int64]0
    $isVisionBf = $false
    $mode = ""
    $bfTitle = ""
    $bfCount = ""
    foreach ($ow in $ctx.otherWins) {
        if ((Match-GroupName $ow.info.title $target) -or (Match-GroupName $ow.winName $target)) {
            $targetWin = $ow.win
            $targetHwnd = [int64]$ow.hwnd
            $isVisionBf = ($ow.engine -eq "vision_ocr" -or $null -eq $ow.win)
            $mode = "independent_window"
            $bfTitle = $ow.info.title
            $bfCount = $ow.info.count
            break
        }
    }
    if ($null -eq $targetWin -and -not $isVisionBf -and $null -ne $ctx.mainWin -and $null -ne $ctx.mainInfo -and (Match-GroupName $ctx.mainInfo.title $target)) {
        $targetWin = $ctx.mainWin
        $targetHwnd = [int64]$ctx.mainWin.Current.NativeWindowHandle
        $mode = "main_window"
        $bfTitle = $ctx.mainInfo.title
        $bfCount = $ctx.mainInfo.count
    }
    if ($null -eq $targetWin -and $targetHwnd -eq 0) {
        [Console]::Out.WriteLine((([ordered]@{ ok = $false; error = "window_not_open"; messages = @() }) | ConvertTo-Json -Compress))
        exit 0
    }

    $hwnd = [IntPtr]$targetHwnd
    if ($hwnd -eq [IntPtr]::Zero) {
        [Console]::Out.WriteLine((([ordered]@{ ok = $false; error = "invalid_hwnd"; messages = @() }) | ConvertTo-Json -Compress))
        exit 0
    }
    if ([WxWinCap]::IsIconic($hwnd)) {
        [void][WxWinCap]::ShowWindow($hwnd, [WxWinCap]::SW_SHOWNOACTIVATE)
        Start-Sleep -Milliseconds 180
    }

    if ($isVisionBf) {
        $wr = New-Object WxWinCap+RECT
        [void][WxWinCap]::GetWindowRect($hwnd, [ref]$wr)
        $cx = [int][math]::Round(($wr.Left + $wr.Right) / 2.0)
        $cy = [int][math]::Round($wr.Top + ($wr.Bottom - $wr.Top) * 0.42)
    } else {
        $listEl = Find-ChatMessageList $targetWin ($mode -eq "main_window")
        if ($null -eq $listEl) {
            [Console]::Out.WriteLine((([ordered]@{ ok = $false; error = "chat_list_not_found"; messages = @() }) | ConvertTo-Json -Compress))
            exit 0
        }
        $lr = $listEl.Current.BoundingRectangle
        $cx = [int][math]::Round($lr.Left + $lr.Width / 2.0)
        $cy = [int][math]::Round($lr.Top + $lr.Height / 2.0)
    }
    $lp = [WxWinCap]::MakeScreenLParam($cx, $cy)
    $wpUp = [WxWinCap]::MakeWheelWParam(480)
    $wpDown = [WxWinCap]::MakeWheelWParam(-600)

    $today = (Get-Date).Date
    $cutoff = switch ($BackfillRange) {
        "3days" { $today.AddDays(-2) }
        "week"  { $today.AddDays(-6) }
        default { $today }
    }
    $maxSteps = if ($BackfillMaxSteps -gt 0) {
        $BackfillMaxSteps
    } else {
        switch ($BackfillRange) {
            "3days" { 65 }
            "week"  { 95 }
            default { 45 }
        }
    }

    $stitched = New-Object System.Collections.ArrayList
    $frame0 = if ($isVisionBf) { Read-VisionMessages $targetHwnd $MediaDir $bfTitle $bfCount } else { Read-MessageList $targetWin $MediaDir $bfTitle $bfCount }
    Prepend-FrameChrono $stitched $frame0
    $prevSig = Frame-Signature $frame0
    $reachedCutoff = Frame-ReachedCutoff $frame0 $cutoff
    $reachedTop = $false
    $stalls = 0
    $stepsDone = 0

    while (-not $reachedCutoff -and $stepsDone -lt $maxSteps) {
        for ($w = 0; $w -lt 5; $w++) {
            [void][WxWinCap]::PostMessage($hwnd, [WxWinCap]::WM_MOUSEWHEEL, $wpUp, $lp)
            Start-Sleep -Milliseconds 30
        }
        Start-Sleep -Milliseconds 200
        $stepsDone++

        $frame = if ($isVisionBf) { Read-VisionMessages $targetHwnd $MediaDir $bfTitle $bfCount } else { Read-MessageList $targetWin $MediaDir $bfTitle $bfCount }
        $sig = Frame-Signature $frame
        if ($sig -eq $prevSig) {
            # WeChat may be lazily loading the next history page from SQLite; wait briefly and re-read
            Start-Sleep -Milliseconds 320
            $frame = if ($isVisionBf) { Read-VisionMessages $targetHwnd $MediaDir $bfTitle $bfCount } else { Read-MessageList $targetWin $MediaDir $bfTitle $bfCount }
            $sig = Frame-Signature $frame
        }
        if ($sig -eq $prevSig) {
            $stalls++
            if ($stalls -ge 3) {
                $reachedTop = $true
                break
            }
            continue
        }
        $stalls = 0
        $prevSig = $sig
        Prepend-FrameChrono $stitched $frame
        if (Frame-ReachedCutoff $frame $cutoff) {
            $reachedCutoff = $true
            break
        }
    }

    # Propagate any avatar nicknames discovered in later/earlier frames across the entire stitched history
    foreach ($it in $stitched) {
        if (-not $it["sender"] -and $it["avatar_hash"] -and $script:AvatarNickCache.ContainsKey($it["avatar_hash"])) {
            $it["sender"] = [string]$script:AvatarNickCache[$it["avatar_hash"]]
        }
    }

    # Return scroll position cleanly to the newest messages at bottom
    $downBursts = [math]::Max(6, ($stepsDone * 5) + 8)
    for ($d = 0; $d -lt $downBursts; $d++) {
        [void][WxWinCap]::PostMessage($hwnd, [WxWinCap]::WM_MOUSEWHEEL, $wpDown, $lp)
        if (($d % 6) -eq 5) { Start-Sleep -Milliseconds 25 }
    }

    $out = [ordered]@{
        ok             = $true
        ts             = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
        mode           = $mode
        window_title   = $bfTitle
        member_count   = $bfCount
        range          = $BackfillRange
        steps          = $stepsDone
        reached_cutoff = $reachedCutoff
        reached_top    = $reachedTop
        messages       = $stitched.ToArray()
    }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Depth 7 -Compress))
    exit 0
}

function Emit-BatchSnapshot() {
    $ts = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    $groups = Load-ConfigGroups $ConfigPath
    $ctx = Collect-WeChatContext
    $results = [ordered]@{}
    foreach ($g in $groups) {
        $results[$g.id] = Read-TargetFromContext $ctx $g.name $MediaDir
    }
    $payload = [ordered]@{
        ts                    = $ts
        wechat_running        = $ctx.running
        legacy_wechat_running = [bool]$ctx.legacyRunning
        open_chats            = $ctx.openChats
        diag                  = $ctx.diag
        results               = $results
        error                 = $null
    }
    [Console]::Out.WriteLine(($payload | ConvertTo-Json -Depth 7 -Compress))
    [Console]::Out.Flush()
}

if ($Daemon) {
    while ($true) {
        try {
            Emit-BatchSnapshot
        } catch {
            $errObj = [ordered]@{
                ts             = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
                wechat_running = $true
                results        = @{}
                error          = $_.Exception.Message
            }
            [Console]::Out.WriteLine(($errObj | ConvertTo-Json -Depth 4 -Compress))
            [Console]::Out.Flush()
        }
        Start-Sleep -Milliseconds $IntervalMs
    }
} else {
    Emit-BatchSnapshot
}
