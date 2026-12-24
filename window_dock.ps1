param(
    [string]$ConfigPath = "",
    [ValidateSet("dock", "bring_front", "status")]
    [string]$Action = "dock",
    [string]$TargetNameB64 = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WxDockWin {
    public static readonly IntPtr HWND_BOTTOM = new IntPtr(1);
    public static readonly IntPtr HWND_TOP    = new IntPtr(0);
    public const uint SWP_NOSIZE     = 0x0001;
    public const uint SWP_NOMOVE     = 0x0002;
    public const uint SWP_NOACTIVATE = 0x0010;
    public const int  SW_SHOWNOACTIVATE = 4;
    public const int  SW_RESTORE        = 9;

    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
}
"@

$Root = [System.Windows.Automation.AutomationElement]::RootElement
$CondTitleName = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
    "content_view.top_content_view.title_h_view.left_v_view.left_content_v_view.left_ui_.big_title_line_h_view.current_chat_name_label"
)

function Match-Name([string]$Actual, [string]$Target) {
    if (-not $Actual -or -not $Target) { return $false }
    $a = $Actual.Trim()
    $t = $Target.Trim()
    if ($a -eq $t -or $a.Contains($t)) { return $true }
    $tPlain = [regex]::Replace($t, '[\uD800-\uDBFF][\uDC00-\uDFFF]', '').Trim()
    return ($tPlain.Length -ge 2 -and $a.Contains($tPlain))
}

$targets = @()
if ($TargetNameB64) {
    $targets = @([System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($TargetNameB64)))
} elseif ($ConfigPath -and (Test-Path $ConfigPath)) {
    $cfg = [System.IO.File]::ReadAllText($ConfigPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    foreach ($g in @($cfg.groups)) {
        if ($g -and $g.name) { $targets += [string]$g.name }
    }
}

$matched = New-Object System.Collections.ArrayList
foreach ($p in @(Get-Process -Name Weixin -ErrorAction SilentlyContinue)) {
    $pCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty,
        $p.Id
    )
    foreach ($w in $Root.FindAll([System.Windows.Automation.TreeScope]::Children, $pCond)) {
        $cls = [string]$w.Current.ClassName
        if ($cls -eq "mmui::MainWindow") { continue }
        $tn = $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondTitleName)
        $title = if ($tn) { [string]$tn.Current.Name } else { [string]$w.Current.Name }
        if (-not $title) { continue }

        $hit = ($targets.Count -eq 0)
        foreach ($t in $targets) {
            if (Match-Name $title $t) { $hit = $true; break }
        }
        if (-not $hit) { continue }

        $hwnd = [IntPtr]$w.Current.NativeWindowHandle
        if ($hwnd -eq [IntPtr]::Zero) { continue }

        if ($Action -eq "dock") {
            if ([WxDockWin]::IsIconic($hwnd)) {
                [void][WxDockWin]::ShowWindow($hwnd, [WxDockWin]::SW_SHOWNOACTIVATE)
            }
            [void][WxDockWin]::SetWindowPos(
                $hwnd,
                [WxDockWin]::HWND_BOTTOM,
                0, 0, 0, 0,
                ([WxDockWin]::SWP_NOMOVE -bor [WxDockWin]::SWP_NOSIZE -bor [WxDockWin]::SWP_NOACTIVATE)
            )
        } elseif ($Action -eq "bring_front") {
            if ([WxDockWin]::IsIconic($hwnd)) {
                [void][WxDockWin]::ShowWindow($hwnd, [WxDockWin]::SW_RESTORE)
            }
            [void][WxDockWin]::SetForegroundWindow($hwnd)
        }
        [void]$matched.Add($title)
    }
}

$out = [ordered]@{
    ok      = $true
    action  = $Action
    count   = $matched.Count
    windows = $matched.ToArray()
}
[Console]::Out.WriteLine(($out | ConvertTo-Json -Compress))
