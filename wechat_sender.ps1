param(
    [Parameter(Mandatory=$true)][string]$GroupNameB64,
    [Parameter(Mandatory=$true)][string]$TextB64,
    [ValidateSet("fill", "send")][string]$Mode = "fill",
    [int64]$Hwnd = 0
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding  = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WxSendWin32 {
    public const int SW_RESTORE = 9;
    public const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
    public const uint MOUSEEVENTF_LEFTUP   = 0x0004;

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    public struct POINT { public int X, Y; }

    [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT lpPoint);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    public static void EnableDpi() {
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch {}
    }

    public static bool ForceForeground(IntPtr hwnd) {
        if (hwnd == IntPtr.Zero || !IsWindow(hwnd)) return false;
        if (IsIconic(hwnd)) ShowWindow(hwnd, SW_RESTORE);
        IntPtr fg = GetForegroundWindow();
        uint curTid = GetCurrentThreadId();
        uint fgPid = 0;
        uint fgTid = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out fgPid) : 0;
        bool attached = false;
        if (fgTid != 0 && fgTid != curTid) {
            attached = AttachThreadInput(curTid, fgTid, true);
        }
        try {
            BringWindowToTop(hwnd);
            SetForegroundWindow(hwnd);
        } finally {
            if (attached) AttachThreadInput(curTid, fgTid, false);
        }
        return true;
    }

    public static void ClickAt(int x, int y) {
        POINT oldPt;
        bool hadOld = GetCursorPos(out oldPt);
        SetCursorPos(x, y);
        System.Threading.Thread.Sleep(35);
        mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, UIntPtr.Zero);
        System.Threading.Thread.Sleep(25);
        mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, UIntPtr.Zero);
        System.Threading.Thread.Sleep(35);
        if (hadOld) SetCursorPos(oldPt.X, oldPt.Y);
    }
}
"@
[WxSendWin32]::EnableDpi()

function Emit-Json($Obj) {
    [Console]::Out.WriteLine(($Obj | ConvertTo-Json -Depth 5 -Compress))
    [Console]::Out.Flush()
}

function Decode-B64([string]$b64) {
    if (-not $b64) { return "" }
    return [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($b64))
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

$targetName = Decode-B64 $GroupNameB64
$text = Decode-B64 $TextB64

if (-not $targetName -or -not $text) {
    Emit-Json ([ordered]@{ ok = $false; error = "empty_params" })
    exit 0
}

$procs = @(Get-Process -Name Weixin -ErrorAction SilentlyContinue)
if ($procs.Count -eq 0) {
    Emit-Json ([ordered]@{ ok = $false; error = "wechat_closed" })
    exit 0
}

$Root = [System.Windows.Automation.AutomationElement]::RootElement
$CondChatList = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
    "chat_message_list"
)
$CondTitleName = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
    "content_view.top_content_view.title_h_view.left_v_view.left_content_v_view.left_ui_.big_title_line_h_view.current_chat_name_label"
)
$CondEdit = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Edit
)
$CondBtn = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Button
)

function Get-ChatTitle($Win) {
    $tn = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondTitleName)
    if ($tn) { return [string]$tn.Current.Name }
    return [string]$Win.Current.Name
}

$targetWin = $null
$targetTitle = ""
$mainFallback = $null
$mainTitle = ""

foreach ($p in $procs) {
    $pCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty,
        $p.Id
    )
    $wins = $Root.FindAll([System.Windows.Automation.TreeScope]::Children, $pCond)
    foreach ($w in $wins) {
        try {
            $rawH = $w.Current.NativeWindowHandle
            $h = if ($null -ne $rawH -and [int64]$rawH -ne 0) { [int64]$rawH } else { 0 }
            if ($h -eq 0) { continue }
            $cls = [string]$w.Current.ClassName
            $hasList = ($null -ne $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondChatList))
            if (-not $hasList) { continue }
            $title = Get-ChatTitle $w
            $winName = [string]$w.Current.Name
            $matched = (Match-GroupName $title $targetName) -or (Match-GroupName $winName $targetName)
            if (-not $matched) { continue }

            if ($Hwnd -gt 0 -and $h -eq $Hwnd) {
                $targetWin = $w
                $targetTitle = $title
                break
            }
            if ($cls -ne "mmui::MainWindow") {
                $targetWin = $w
                $targetTitle = $title
                break
            } else {
                $mainFallback = $w
                $mainTitle = $title
            }
        } catch {
            continue
        }
    }
    if ($null -ne $targetWin) { break }
}

if ($null -eq $targetWin -and $null -ne $mainFallback) {
    $targetWin = $mainFallback
    $targetTitle = $mainTitle
}

if ($null -eq $targetWin) {
    Emit-Json ([ordered]@{ ok = $false; error = "window_not_open" })
    exit 0
}

$winHwnd = [IntPtr][int64]$targetWin.Current.NativeWindowHandle
[void][WxSendWin32]::ForceForeground($winHwnd)
Start-Sleep -Milliseconds 160

# Strict safety verification: abort if target WeChat window is not foreground
if ([WxSendWin32]::GetForegroundWindow() -ne $winHwnd) {
    [void][WxSendWin32]::ForceForeground($winHwnd)
    Start-Sleep -Milliseconds 140
}
if ([WxSendWin32]::GetForegroundWindow() -ne $winHwnd) {
    Emit-Json ([ordered]@{ ok = $false; error = "focus_failed" })
    exit 0
}

$listEl = $targetWin.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondChatList)
if ($null -eq $listEl) {
    Emit-Json ([ordered]@{ ok = $false; error = "chat_list_not_found" })
    exit 0
}
$lr = $listEl.Current.BoundingRectangle
$wr = New-Object WxSendWin32+RECT
[void][WxSendWin32]::GetWindowRect($winHwnd, [ref]$wr)

# Locate the chat composer input strictly BELOW chat_message_list (never top search bar)
$inputX = [int][math]::Round($lr.Left + $lr.Width * 0.5)
$inputY = [int][math]::Round([math]::Min($wr.Bottom - 54, $lr.Bottom + 62))
$edits = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $CondEdit)
foreach ($ed in $edits) {
    try {
        $er = $ed.Current.BoundingRectangle
        if ($er.Top -ge ($lr.Bottom - 6) -and $er.Width -ge 120 -and $er.Height -ge 24) {
            $inputX = [int][math]::Round($er.Left + [math]::Min($er.Width * 0.4, 140))
            $inputY = [int][math]::Round($er.Top + [math]::Min($er.Height * 0.5, 36))
            break
        }
    } catch {}
}

# Copy text to Windows Clipboard cleanly (preserves Unicode/newlines/emojis)
[System.Windows.Forms.Clipboard]::SetText($text, [System.Windows.Forms.TextDataFormat]::UnicodeText)
[WxSendWin32]::ClickAt($inputX, $inputY)
Start-Sleep -Milliseconds 90

# Re-check foreground right before pasting
if ([WxSendWin32]::GetForegroundWindow() -ne $winHwnd) {
    Emit-Json ([ordered]@{ ok = $false; error = "focus_lost_before_paste" })
    exit 0
}

[System.Windows.Forms.SendKeys]::SendWait("^v")
Start-Sleep -Milliseconds 130

$usedSendBtn = $false
if ($Mode -eq "send") {
    if ([WxSendWin32]::GetForegroundWindow() -ne $winHwnd) {
        Emit-Json ([ordered]@{ ok = $false; error = "focus_lost_before_send" })
        exit 0
    }
    $sendZh = ([string][char]0x53D1 + [string][char]0x9001)
    $btns = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $CondBtn)
    foreach ($b in $btns) {
        try {
            $bn = ([string]$b.Current.Name).Trim()
            $br = $b.Current.BoundingRectangle
            if (($bn -eq $sendZh -or $bn -match ("^" + $sendZh + "\b") -or $bn -match "^Send(\s|\(|$)") -and $br.Top -ge ($lr.Bottom - 4) -and $br.Width -ge 40) {
                $bx = [int][math]::Round($br.Left + $br.Width / 2.0)
                $by = [int][math]::Round($br.Top + $br.Height / 2.0)
                [WxSendWin32]::ClickAt($bx, $by)
                $usedSendBtn = $true
                break
            }
        } catch {}
    }
    if (-not $usedSendBtn) {
        [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
    }
    Start-Sleep -Milliseconds 100
}

Emit-Json ([ordered]@{
    ok            = $true
    mode          = $Mode
    hwnd          = [int64]$winHwnd
    title         = $targetTitle
    used_send_btn = $usedSendBtn
})
