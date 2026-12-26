"""Build multi-resolution Windows app.ico from high-fidelity app_icon.png (Nano Banana).

Uses Pillow when available, or built-in Windows System.Drawing via PowerShell,
preserving full 32-bit RGBA transparency across 256/128/64/48/32/24/16 px layers.
"""

from __future__ import annotations

import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC_PNG = ROOT / "app_icon.png"
OUT_ICO = ROOT / "app.ico"
SIZES = (256, 128, 64, 48, 32, 24, 16)


def _pack_ico(png_layers: list[tuple[int, bytes]], out_path: Path) -> None:
    header = struct.pack("<HHH", 0, 1, len(png_layers))
    offset = 6 + 16 * len(png_layers)
    entries = []
    blobs = []
    for size, data in png_layers:
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    out_path.write_bytes(header + b"".join(entries) + b"".join(blobs))


def _build_with_pillow(src_png: Path, out_ico: Path) -> bool:
    try:
        from io import BytesIO
        from PIL import Image
    except ImportError:
        return False

    img = Image.open(src_png).convert("RGBA")
    layers: list[tuple[int, bytes]] = []
    for s in SIZES:
        resized = img.resize((s, s), Image.Resampling.LANCZOS)
        buf = BytesIO()
        resized.save(buf, format="PNG", optimize=True)
        layers.append((s, buf.getvalue()))
    _pack_ico(layers, out_ico)
    return True


def _build_with_windows_gdi(src_png: Path, out_ico: Path) -> bool:
    if sys.platform != "win32":
        return False
    ps = r"""
param([string]$Src, [string]$OutDir)
Add-Type -AssemblyName System.Drawing
$img = [System.Drawing.Image]::FromFile($Src)
try {
    foreach ($s in @(256, 128, 64, 48, 32, 24, 16)) {
        $bmp = New-Object System.Drawing.Bitmap($s, $s, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CompositingMode = [System.Drawing.Drawing2D.CompositingMode]::SourceCopy
        $g.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
        $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
        $g.DrawImage($img, 0, 0, $s, $s)
        $g.Dispose()
        $bmp.Save((Join-Path $OutDir "$s.png"), [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()
    }
} finally {
    $img.Dispose()
}
"""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="wx_ico_") as td:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps, "-Src", str(src_png), "-OutDir", td],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode != 0:
            return False
        layers = [(s, (Path(td) / f"{s}.png").read_bytes()) for s in SIZES]
        _pack_ico(layers, out_ico)
        return True


def main() -> None:
    if not SRC_PNG.exists():
        if OUT_ICO.exists():
            print(f"Using existing {OUT_ICO} ({OUT_ICO.stat().st_size} bytes)")
            return
        raise FileNotFoundError(f"Missing {SRC_PNG}")

    if _build_with_pillow(SRC_PNG, OUT_ICO) or _build_with_windows_gdi(SRC_PNG, OUT_ICO):
        print(f"Generated {OUT_ICO} ({OUT_ICO.stat().st_size} bytes) from {SRC_PNG.name}")
        return

    if OUT_ICO.exists():
        print(f"Kept existing {OUT_ICO} ({OUT_ICO.stat().st_size} bytes)")
        return
    raise RuntimeError("No image resizer available to build app.ico")


if __name__ == "__main__":
    main()
