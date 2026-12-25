param(
    [Parameter(Mandatory=$true)]
    [string]$ImagePath
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and
    $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, [Type]$ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$tmpUpscaled = ""
try {
    $fullPath = [System.IO.Path]::GetFullPath($ImagePath)
    if (-not (Test-Path $fullPath)) {
        throw "File not found: $fullPath"
    }

    # Upscale small tightly-cropped chat thumbnails 2x in temp before WinRT OCR for sharper CJK recognition
    $ocrInputPath = $fullPath
    $srcImg = [System.Drawing.Image]::FromFile($fullPath)
    try {
        if ($srcImg.Width -lt 520 -or $srcImg.Height -lt 360) {
            $scale = if ($srcImg.Width -lt 260) { 3 } else { 2 }
            $up = New-Object System.Drawing.Bitmap(($srcImg.Width * $scale), ($srcImg.Height * $scale))
            $g = [System.Drawing.Graphics]::FromImage($up)
            $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
            $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $g.DrawImage($srcImg, 0, 0, $up.Width, $up.Height)
            $g.Dispose()
            $tmpUpscaled = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), ("wxocr_" + [guid]::NewGuid().ToString("N") + ".png"))
            $up.Save($tmpUpscaled, [System.Drawing.Imaging.ImageFormat]::Png)
            $up.Dispose()
            $ocrInputPath = $tmpUpscaled
        }
    } finally {
        $srcImg.Dispose()
    }

    $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ocrInputPath)) ([Windows.Storage.StorageFile])
    $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $sb = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    } finally {
        $stream.Dispose()
    }

    $engine = $null
    foreach ($tag in @("zh-Hans-CN", "zh-Hans", "en-US")) {
        $lang = New-Object Windows.Globalization.Language($tag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
            if ($null -ne $engine) { break }
        }
    }
    if ($null -eq $engine) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    if ($null -eq $engine) {
        throw "No OCR language installed"
    }

    $ocrRes = Await-WinRT ($engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
    $lines = @()
    foreach ($ln in $ocrRes.Lines) {
        $t = [string]$ln.Text
        if ($t -and $t.Trim().Length -gt 0) {
            $clean = [regex]::Replace($t.Trim(), '(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '')
            $lines += $clean
        }
    }
    $out = [ordered]@{ ok = $true; text = ($lines -join "`n") }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Compress))
} catch {
    $err = [ordered]@{ ok = $false; text = ""; error = $_.Exception.Message }
    [Console]::Out.WriteLine(($err | ConvertTo-Json -Compress))
} finally {
    if ($tmpUpscaled -and (Test-Path $tmpUpscaled)) {
        Remove-Item $tmpUpscaled -Force -ErrorAction SilentlyContinue
    }
}
