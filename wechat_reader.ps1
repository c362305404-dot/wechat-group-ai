param(
    [string]$ConfigPath = "",
    [string]$MediaDir = "",
    [switch]$Daemon,
    [int]$IntervalMs = 2000,
    [string]$ProbeGroupB64 = "",
    [switch]$Scan
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding  = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WxWinCap {
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
}
"@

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
        $r = $Win.Current.BoundingRectangle
        $w = [int][math]::Round($r.Width)
        $h = [int][math]::Round($r.Height)
        if ($w -lt 150 -or $h -lt 150) { return $null }
        $bmp = New-Object System.Drawing.Bitmap($w, $h)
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

function Save-BubbleCrop([System.Drawing.Bitmap]$WinBmp, $WinRect, $ItemRect, [string]$OutDir) {
    if ($null -eq $WinBmp -or -not $OutDir) { return "" }
    try {
        $rx = [int][math]::Round($ItemRect.X - $WinRect.X)
        $ry = [int][math]::Round($ItemRect.Y - $WinRect.Y)
        $rw = [int][math]::Round($ItemRect.Width)
        $rh = [int][math]::Round($ItemRect.Height)
        # Trim avatar margins slightly on both sides while keeping full bubble area
        $padX = [math]::Min(48, [int]($rw * 0.1))
        $cx = [math]::Max(0, $rx + $padX)
        $cy = [math]::Max(0, $ry)
        $cw = [math]::Min($WinBmp.Width - $cx, $rw - 2 * $padX)
        $ch = [math]::Min($WinBmp.Height - $cy, $rh)
        if ($cw -lt 40 -or $ch -lt 30) { return "" }

        # Sample pixels to make sure capture is not blank/black
        $nonBlack = 0
        for ($sx = $cx + 10; $sx -lt ($cx + $cw - 10); $sx += [math]::Max(15, [int]($cw / 6))) {
            for ($sy = $cy + 8; $sy -lt ($cy + $ch - 8); $sy += [math]::Max(12, [int]($ch / 5))) {
                $px = $WinBmp.GetPixel($sx, $sy)
                if ($px.R -gt 12 -or $px.G -gt 12 -or $px.B -gt 12) { $nonBlack++ }
            }
        }
        if ($nonBlack -lt 2) { return "" }

        # Upscale 2x for sharp Windows OCR accuracy on small chat thumbnails
        $scale = 2
        $crop = New-Object System.Drawing.Bitmap(($cw * $scale), ($ch * $scale))
        $g = [System.Drawing.Graphics]::FromImage($crop)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $srcRect = New-Object System.Drawing.Rectangle($cx, $cy, $cw, $ch)
        $dstRect = New-Object System.Drawing.Rectangle(0, 0, ($cw * $scale), ($ch * $scale))
        $g.DrawImage($WinBmp, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)
        $g.Dispose()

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

function Read-MessageList([System.Windows.Automation.AutomationElement]$Win, [string]$OutMediaDir) {
    $list = $Win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $CondChatList)
    if ($null -eq $list) { return ,@() }

    $rawNodes = New-Object System.Collections.ArrayList
    $hasImage = $false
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
        if ($kind -eq "image") { $hasImage = $true }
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
    if ($hasImage -and $OutMediaDir) {
        $winBmp = Capture-WindowBitmap $Win
    }

    $items = New-Object System.Collections.ArrayList
    try {
        foreach ($n in $rawNodes) {
            $imgFile = ""
            if ($n.kind -eq "image" -and $null -ne $winBmp) {
                $imgFile = Save-BubbleCrop $winBmp $winRect $n.rect $OutMediaDir
            }
            [void]$items.Add([ordered]@{
                idx        = $n.idx
                cls        = $n.cls
                kind       = $n.kind
                text       = $n.text
                height     = $n.height
                image_file = $imgFile
            })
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
