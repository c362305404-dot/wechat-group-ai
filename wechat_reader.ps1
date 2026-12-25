param(
    [string]$ConfigPath = "",
    [string]$MediaDir = "",
    [switch]$Daemon,
    [int]$IntervalMs = 2000,
    [string]$ProbeGroupB64 = "",
    [string]$BackfillGroupB64 = "",
    [string]$BackfillRange = "today",
    [int]$BackfillMaxSteps = 0,
    [switch]$Scan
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
$script:NickOcrInitDone = $false
$script:AvatarNickCache = @{}

function Await-WinRT($WinRtTask, [Type]$ResultType) {
    $netTask = $script:AsTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

function Get-NickOcrEngine() {
    if ($script:NickOcrInitDone) { return $script:NickOcrEngine }
    $script:NickOcrInitDone = $true
    try {
        foreach ($tag in @("zh-Hans-CN", "zh-Hans", "en-US")) {
            $lang = New-Object Windows.Globalization.Language($tag)
            if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
                $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
                if ($null -ne $eng) { $script:NickOcrEngine = $eng; break }
            }
        }
        if ($null -eq $script:NickOcrEngine) {
            $script:NickOcrEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
        }
    } catch {
        $script:NickOcrEngine = $null
    }
    return $script:NickOcrEngine
}

Add-Type -ReferencedAssemblies System.Drawing @"
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
public class WxWinCap {
    public const uint WM_MOUSEWHEEL = 0x020A;
    public const int  SW_SHOWNOACTIVATE = 4;

    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hwnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    public static void EnableDpiAware() {
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch {}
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
            int bgOff = 2 * st + (w / 2) * 4;
            int bgB = buf[bgOff], bgG = buf[bgOff + 1], bgR = buf[bgOff + 2];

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
            if (rCnt > 350 && lCnt < 160) {
                side = "self";
                return null;
            }
            if (lCnt < 240) {
                side = "none";
                return null;
            }
            side = "other";

            // Fast 6x6 quantized FNV-1a fingerprint of the left avatar so repeated messages hit cache in 0ms
            int avX0 = 14, avY0 = 10, avS = 32;
            ulong hash = 14695981039346656037UL;
            for (int gy = 0; gy < 6; gy++) {
                int py = Math.Min(h - 1, avY0 + gy * avS / 6 + 2);
                for (int gx = 0; gx < 6; gx++) {
                    int px = Math.Min(w - 1, avX0 + gx * avS / 6 + 2);
                    int o = py * st + px * 4;
                    byte q = (byte)(((buf[o + 2] >> 5) << 4) | ((buf[o + 1] >> 5) << 2) | (buf[o] >> 6));
                    hash ^= q;
                    hash *= 1099511628211UL;
                }
            }
            avatarHash = hash.ToString("x16").Substring(0, 12);
            if (!needStrip) return null;

            // Detect first vertical text band (sender nickname above bubble) in x=58..min(w-50,420), y=2..min(h-8,40)
            int nx0 = 58;
            int nx1 = Math.Min(w - 50, 420);
            int maxY = Math.Min(h - 8, 40);
            int bandStart = -1, bandEnd = -1;
            for (int y = 2; y < maxY; y++) {
                int c = 0;
                for (int x = nx0; x < nx1; x++) {
                    int o = y * st + x * 4;
                    if (Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB) > 14) c++;
                }
                if (c >= 3) {
                    if (bandStart < 0) bandStart = y;
                    bandEnd = y;
                } else if (bandStart >= 0 && (y - bandEnd) >= 2) {
                    break;
                }
            }
            if (bandStart < 0 || (bandEnd - bandStart) < 5 || (bandEnd - bandStart) > 26) return null;

            int sy0 = Math.Max(0, bandStart - 3);
            int sy1 = Math.Min(h - 1, bandEnd + 3);
            int sh = sy1 - sy0 + 1;
            int tightX0 = nx1, tightX1 = nx0, maxDiff = 0;
            for (int y = sy0; y <= sy1; y++) {
                for (int x = nx0; x < nx1; x++) {
                    int o = y * st + x * 4;
                    int d = Math.Abs(buf[o + 2] - bgR) + Math.Abs(buf[o + 1] - bgG) + Math.Abs(buf[o] - bgB);
                    if (d > maxDiff) maxDiff = d;
                    if (d > 14) {
                        if (x < tightX0) tightX0 = x;
                        if (x > tightX1) tightX1 = x;
                    }
                }
            }
            if (tightX1 <= tightX0 || maxDiff < 25) return null;
            int sx0 = Math.Max(nx0, tightX0 - 3);
            int sw = Math.Min(nx1 - sx0, (tightX1 - sx0) + 6);
            if (sw < 8) return null;

            // Adaptive contrast normalization: faint gray nickname -> crisp black ink on pure white
            Bitmap rawStrip = new Bitmap(sw, sh, PixelFormat.Format32bppArgb);
            BitmapData rbd = rawStrip.LockBits(new Rectangle(0, 0, sw, sh), ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
            try {
                byte[] outBuf = new byte[rbd.Stride * sh];
                double denom = Math.Max(40.0, maxDiff * 0.85 - 12.0);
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
            $w = $wr.Right - $wr.Left
            $h = $wr.Bottom - $wr.Top
        } else {
            $r = $Win.Current.BoundingRectangle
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
        return $bmp
    } catch {
        return $null
    }
}

function Save-BubbleCrop([System.Drawing.Bitmap]$WinBmp, $WinRect, $ListRect, $ItemRect, [string]$OutDir) {
    if ($null -eq $WinBmp -or -not $OutDir) { return "" }
    try {
        # Ensure bubble is mostly inside visible chat list viewport (skip half-clipped scroll edges)
        $visTop = [math]::Max($ItemRect.Top, $ListRect.Top)
        $visBot = [math]::Min($ItemRect.Bottom, $ListRect.Bottom)
        $visH = $visBot - $visTop
        if ($ItemRect.Height -lt 40 -or $visH -lt ($ItemRect.Height * 0.72)) { return "" }

        $rx = [int][math]::Round($ItemRect.X - $WinRect.X)
        $ry = [int][math]::Round($visTop - $WinRect.Y)
        $rw = [int][math]::Round($ItemRect.Width)
        $rh = [int][math]::Round($visH)

        $tight = [WxWinCap]::FindTightImageRect($WinBmp, $rx, $ry, $rw, $rh)
        if ($tight.IsEmpty -or $tight.Width -lt 40 -or $tight.Height -lt 36) { return "" }

        # Save native 1:1 lossless PNG (no artificial bicubic blur; OCR upscales in-memory when needed)
        $crop = $WinBmp.Clone($tight, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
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
    $slotH = 110
    $stripX = 82
    $maxW = 540
    foreach ($p in $PendingStrips) {
        if (($stripX + $p.bmp.Width + 32) -gt $maxW) { $maxW = $stripX + $p.bmp.Width + 32 }
    }
    $tmp = ""
    try {
        $sheet = New-Object System.Drawing.Bitmap($maxW, ($PendingStrips.Count * $slotH), [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $sg = [System.Drawing.Graphics]::FromImage($sheet)
        $sg.Clear([System.Drawing.Color]::White)
        $anchorFont = New-Object System.Drawing.Font("Microsoft YaHei", 30, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
        $anchorText = ([string][char]0x540D + ":")
        for ($si = 0; $si -lt $PendingStrips.Count; $si++) {
            $sbmp = $PendingStrips[$si].bmp
            $yTop = $si * $slotH + [int](($slotH - $sbmp.Height) / 2)
            $sg.DrawString($anchorText, $anchorFont, [System.Drawing.Brushes]::Black, 14, ($yTop + [int](($sbmp.Height - 36) / 2)))
            $sg.DrawImage($sbmp, $stripX, $yTop)
            $sbmp.Dispose()
        }
        $anchorFont.Dispose()
        $sg.Dispose()

        $tmp = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), ("wxnicks_" + [guid]::NewGuid().ToString("N") + ".png"))
        $sheet.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
        $sheet.Dispose()

        $f = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
        $stm = Await-WinRT ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        try {
            $dec = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stm)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $sb = Await-WinRT ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        } finally {
            $stm.Dispose()
        }
        $ocrRes = Await-WinRT ($eng.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])

        $slotBuckets = @{}
        foreach ($ln in $ocrRes.Lines) {
            foreach ($wd in @($ln.Words)) {
                $br = $wd.BoundingRect
                $cx = [double]$br.X + [double]$br.Width / 2.0
                if ($cx -lt ($stripX - 4)) { continue }
                $cy = [double]$br.Y + [double]$br.Height / 2.0
                $slotIdx = [int][math]::Floor($cy / $slotH)
                if ($slotIdx -ge 0 -and $slotIdx -lt $PendingStrips.Count) {
                    if (-not $slotBuckets.ContainsKey($slotIdx)) { $slotBuckets[$slotIdx] = New-Object System.Collections.ArrayList }
                    [void]$slotBuckets[$slotIdx].Add(@{ x = [double]$br.X; t = [string]$wd.Text })
                }
            }
        }
        for ($si = 0; $si -lt $PendingStrips.Count; $si++) {
            if ($slotBuckets.ContainsKey($si)) {
                $sorted = @($slotBuckets[$si] | Sort-Object { $_.x } | ForEach-Object { $_.t })
                $got = [regex]::Replace(($sorted -join ' ').Trim(), '(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '')
                $got = [regex]::Replace($got, '(?<=\d)\s+(?=[\u4e00-\u9fff])|(?<=[\u4e00-\u9fff])\s+(?=\d)', '')
                $got = $got.Trim(' ', ':', [char]0xFF1A)
                if ($got.Length -ge 1) {
                    $results[$PendingStrips[$si].ah] = $got
                }
            }
        }
    } catch {
        foreach ($p in $PendingStrips) { try { if ($p.bmp) { $p.bmp.Dispose() } } catch {} }
    } finally {
        if ($tmp -and (Test-Path $tmp)) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
    }
    return $results
}

function Read-MessageList([System.Windows.Automation.AutomationElement]$Win, [string]$OutMediaDir) {
    $list = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondChatList)
    if ($null -eq $list) { return ,@() }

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

    $winBmp = $null
    $winRect = $Win.Current.BoundingRectangle
    $listRect = $list.Current.BoundingRectangle
    if ($OutMediaDir -and $rawNodes.Count -gt 0) {
        $winBmp = Capture-WindowBitmap $Win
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
            if ($null -ne $winBmp -and $n.kind -ne "time" -and $n.kind -ne "system") {
                $r = $n.rect
                if ($r.Top -ge ($listRect.Top - 4) -and $r.Bottom -le ($listRect.Bottom + 4)) {
                    $side = ""
                    $ahOut = ""
                    $rx = [int][math]::Round($r.X - $winRect.X)
                    $ry = [int][math]::Round($r.Y - $winRect.Y)
                    $rw = [int][math]::Round($r.Width)
                    $rh = [int][math]::Round($r.Height)
                    # Pass 1: fast side & avatar_hash detection; extract strip only if avatar_hash not cached yet
                    $probeStrip = [WxWinCap]::ExtractNickInfo($winBmp, $rx, $ry, $rw, $rh, $false, [ref]$side, [ref]$ahOut)
                    $ah = $ahOut
                    if ($side -eq "self") {
                        $sender = $selfLabel
                    } elseif ($side -eq "other" -and $ah) {
                        if ($script:AvatarNickCache.ContainsKey($ah)) {
                            $sender = [string]$script:AvatarNickCache[$ah]
                        } elseif (-not $seenPendingAh.ContainsKey($ah)) {
                            $side2 = ""; $ah2 = ""
                            $stBmp = [WxWinCap]::ExtractNickInfo($winBmp, $rx, $ry, $rw, $rh, $true, [ref]$side2, [ref]$ah2)
                            if ($null -ne $stBmp) {
                                $seenPendingAh[$ah] = $true
                                [void]$pendingNicks.Add(@{ ah = $ah; bmp = $stBmp })
                            }
                        }
                    }
                }
                if ($n.kind -eq "image") {
                    $imgFile = Save-BubbleCrop $winBmp $winRect $listRect $n.rect $OutMediaDir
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

        if ($pendingNicks.Count -gt 0) {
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
        if ($null -ne $winBmp) { $winBmp.Dispose() }
    }

    return ,$items.ToArray()
}

function Get-WindowChatTitle([System.Windows.Automation.AutomationElement]$Win) {
    $tn = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondTitleName)
    $title = if ($tn) { [string]$tn.Current.Name } else { [string]$Win.Current.Name }
    $tc = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondTitleCount)
    $count = if ($tc) { [string]$tc.Current.Name } else { "" }
    return @{ title = $title; count = $count }
}

function Collect-WeChatContext() {
    $procs = @(Get-Process -Name Weixin -ErrorAction SilentlyContinue)
    $legacyProcs = @(Get-Process -Name WeChat -ErrorAction SilentlyContinue)
    $legacyRunning = ($legacyProcs.Count -gt 0)
    if ($procs.Count -eq 0) {
        return @{
            running       = $false
            legacyRunning = $legacyRunning
            mainWin       = $null
            mainInfo      = $null
            otherWins     = @()
            sessions      = @()
            openChats     = @()
        }
    }

    $mainWin = $null
    $otherWins = New-Object System.Collections.ArrayList
    $openChats = New-Object System.Collections.ArrayList

    foreach ($p in $procs) {
        $pCond = New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::ProcessIdProperty,
            $p.Id
        )
        $wins = $Root.FindAll([System.Windows.Automation.TreeScope]::Children, $pCond)
        foreach ($w in $wins) {
            $cls = [string]$w.Current.ClassName
            $h = [IntPtr]$w.Current.NativeWindowHandle
            $isMinWin = ($h -ne [IntPtr]::Zero -and [WxWinCap]::IsIconic($h))
            $rect = $w.Current.BoundingRectangle
            $wPx = if ([double]::IsInfinity($rect.Width) -or [double]::IsNaN($rect.Width)) { 0 } else { $rect.Width }
            if (-not $isMinWin -and $wPx -lt 100) { continue }
            if ($cls -eq "mmui::MainWindow") {
                $mainWin = $w
            } else {
                $info = Get-WindowChatTitle $w
                $hasChatList = ($null -ne $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondChatList))
                if ($hasChatList) {
                    [void]$otherWins.Add(@{ win = $w; info = $info; winName = [string]$w.Current.Name; hwnd = [int64]$h; pid = [int]$p.Id })
                    if ($info.title) {
                        [void]$openChats.Add([ordered]@{ name = $info.title; count = $info.count; source = "independent_window"; hwnd = [int64]$h; pid = [int]$p.Id })
                    }
                }
            }
        }
    }

    $mainInfo = $null
    $sessions = New-Object System.Collections.ArrayList
    if ($null -ne $mainWin) {
        $mainInfo = Get-WindowChatTitle $mainWin
        if ($mainInfo.title) {
            [void]$openChats.Add([ordered]@{ name = $mainInfo.title; count = $mainInfo.count; source = "main_window" })
        }
        $cells = $mainWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $CondSessionCell)
        foreach ($cell in $cells) {
            $parsed = Parse-SessionCell $cell
            if ($parsed -and $parsed.group) {
                [void]$sessions.Add($parsed)
            }
        }
    }

    return @{
        running       = $true
        legacyRunning = $legacyRunning
        mainWin       = $mainWin
        mainInfo      = $mainInfo
        otherWins     = $otherWins.ToArray()
        sessions      = $sessions.ToArray()
        openChats     = $openChats.ToArray()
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
            $msgs = Read-MessageList $ow.win $OutMediaDir
            $hwnd = [IntPtr]$ow.win.Current.NativeWindowHandle
            $isMin = ($hwnd -ne [IntPtr]::Zero -and [WxWinCap]::IsIconic($hwnd))
            return [ordered]@{
                wechat_running  = $true
                mode            = $(if ($isMin) { "independent_minimized" } else { "independent_window" })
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
        $msgs = Read-MessageList $Ctx.mainWin $OutMediaDir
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

    return [ordered]@{
        wechat_running  = $true
        mode            = "not_found"
        window_title    = ""
        member_count    = ""
        session_preview = $null
        messages        = @()
    }
}

if ($Scan) {
    $ctx = Collect-WeChatContext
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
    }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Depth 6 -Compress))
    exit 0
}

if ($ProbeGroupB64) {
    $target = Decode-B64Utf8 $ProbeGroupB64
    $ctx = Collect-WeChatContext
    $res = Read-TargetFromContext $ctx $target ""
    $res["ts"] = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    $res["target"] = $target
    $res["open_chats"] = $ctx.openChats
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
        }
        if ($match) { $bestK = $k; break }
    }
    if ($bestK -gt 0) {
        $prefixCount = $oCount - $bestK
        for ($i = $prefixCount - 1; $i -ge 0; $i--) {
            $Stitched.Insert(0, $OlderFrame[$i])
        }
        return
    }
    # Fallback: locate last overlapping anchor inside top 25 items of Stitched
    $headLimit = [math]::Min(25, $Stitched.Count)
    $headKeys = @{}
    for ($h = 0; $h -lt $headLimit; $h++) {
        $headKeys["$($Stitched[$h].kind)|$($Stitched[$h].text)"] = $true
    }
    $toInsert = New-Object System.Collections.ArrayList
    foreach ($m in $OlderFrame) {
        $kStr = "$($m.kind)|$($m.text)"
        if ($headKeys.ContainsKey($kStr)) { break }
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
    $mode = ""
    foreach ($ow in $ctx.otherWins) {
        if ((Match-GroupName $ow.info.title $target) -or (Match-GroupName $ow.winName $target)) {
            $targetWin = $ow.win
            $mode = "independent_window"
            break
        }
    }
    if ($null -eq $targetWin -and $null -ne $ctx.mainWin -and $null -ne $ctx.mainInfo -and (Match-GroupName $ctx.mainInfo.title $target)) {
        $targetWin = $ctx.mainWin
        $mode = "main_window"
    }
    if ($null -eq $targetWin) {
        [Console]::Out.WriteLine((([ordered]@{ ok = $false; error = "window_not_open"; messages = @() }) | ConvertTo-Json -Compress))
        exit 0
    }

    $hwnd = [IntPtr]$targetWin.Current.NativeWindowHandle
    if ($hwnd -eq [IntPtr]::Zero) {
        [Console]::Out.WriteLine((([ordered]@{ ok = $false; error = "invalid_hwnd"; messages = @() }) | ConvertTo-Json -Compress))
        exit 0
    }
    if ([WxWinCap]::IsIconic($hwnd)) {
        [void][WxWinCap]::ShowWindow($hwnd, [WxWinCap]::SW_SHOWNOACTIVATE)
        Start-Sleep -Milliseconds 180
    }

    $listEl = $targetWin.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondChatList)
    if ($null -eq $listEl) {
        [Console]::Out.WriteLine((([ordered]@{ ok = $false; error = "chat_list_not_found"; messages = @() }) | ConvertTo-Json -Compress))
        exit 0
    }

    $lr = $listEl.Current.BoundingRectangle
    $cx = [int][math]::Round($lr.Left + $lr.Width / 2.0)
    $cy = [int][math]::Round($lr.Top + $lr.Height / 2.0)
    $lp = [WxWinCap]::MakeScreenLParam($cx, $cy)
    $wpUp = [WxWinCap]::MakeWheelWParam(420)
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
            "3days" { 48 }
            "week"  { 72 }
            default { 28 }
        }
    }

    $stitched = New-Object System.Collections.ArrayList
    $frame0 = Read-MessageList $targetWin $MediaDir
    Prepend-FrameChrono $stitched $frame0
    $prevSig = Frame-Signature $frame0
    $reachedCutoff = Frame-ReachedCutoff $frame0 $cutoff
    $reachedTop = $false
    $stalls = 0
    $stepsDone = 0

    while (-not $reachedCutoff -and $stepsDone -lt $maxSteps) {
        for ($w = 0; $w -lt 3; $w++) {
            [void][WxWinCap]::PostMessage($hwnd, [WxWinCap]::WM_MOUSEWHEEL, $wpUp, $lp)
            Start-Sleep -Milliseconds 35
        }
        Start-Sleep -Milliseconds 220
        $stepsDone++

        $frame = Read-MessageList $targetWin $MediaDir
        $sig = Frame-Signature $frame
        if ($sig -eq $prevSig) {
            # WeChat may be lazily loading the next history page from SQLite; wait briefly and re-read
            Start-Sleep -Milliseconds 320
            $frame = Read-MessageList $targetWin $MediaDir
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

    # Return scroll position cleanly to the newest messages at bottom
    $downBursts = [math]::Max(4, ($stepsDone * 3) + 6)
    for ($d = 0; $d -lt $downBursts; $d++) {
        [void][WxWinCap]::PostMessage($hwnd, [WxWinCap]::WM_MOUSEWHEEL, $wpDown, $lp)
        if (($d % 6) -eq 5) { Start-Sleep -Milliseconds 25 }
    }

    $out = [ordered]@{
        ok             = $true
        ts             = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
        mode           = $mode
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
