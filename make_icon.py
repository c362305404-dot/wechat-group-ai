"""Generate a clean Apple-style 256x256 PNG-in-ICO app icon using pure Python stdlib."""
import math
import struct
import zlib
from pathlib import Path


def make_png(size: int) -> bytes:
    rows = []
    r_corner = size * 0.22
    cx, cy = size / 2.0, size / 2.0

    for y in range(size):
        row = bytearray([0])  # filter type 0
        for x in range(size):
            # Rounded square SDF
            dx = max(abs(x + 0.5 - cx) - (size / 2.0 - r_corner), 0.0)
            dy = max(abs(y + 0.5 - cy) - (size / 2.0 - r_corner), 0.0)
            dist = math.hypot(dx, dy) - r_corner
            if dist > 1.0:
                row.extend((0, 0, 0, 0))
                continue
            alpha = int(max(0.0, min(1.0, 0.5 - dist)) * 255)

            # Deep Apple-slate to crisp blue subtle gradient
            t = (x * 0.4 + y * 0.6) / size
            bg_r = int(26 + t * 14)
            bg_g = int(28 + t * 24)
            bg_b = int(34 + t * 40)

            # Inner chat bubble silhouette (clean rounded pill + tail)
            nx = (x + 0.5) / size
            ny = (y + 0.5) / size
            # Main bubble centered at (0.5, 0.47), rx=0.31, ry=0.23
            bx = (nx - 0.50) / 0.30
            by = (ny - 0.47) / 0.23
            in_bubble = (bx * bx + by * by) <= 1.0
            # Subtle bottom-left speech tail
            in_tail = (0.26 <= nx <= 0.41) and (0.60 <= ny <= 0.76) and ((ny - 0.60) <= (0.41 - nx) * 1.15) and ((ny - 0.60) <= (nx - 0.25) * 2.2)

            if in_bubble or in_tail:
                # Vibrant Apple Blue gradient inside bubble
                bt = (nx + ny) * 0.5
                r_col = int(0 + bt * 18)
                g_col = int(122 + bt * 45)
                b_col = 255

                # Three crisp white AI dots inside bubble
                d1 = math.hypot(nx - 0.39, ny - 0.47)
                d2 = math.hypot(nx - 0.50, ny - 0.47)
                d3 = math.hypot(nx - 0.61, ny - 0.47)
                if min(d1, d2, d3) < 0.042:
                    r_col, g_col, b_col = 255, 255, 255

                row.extend((r_col, g_col, b_col, alpha))
            else:
                row.extend((bg_r, bg_g, bg_b, alpha))
        rows.append(bytes(row))

    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def write_ico(out_path: Path) -> None:
    pngs = [(s, make_png(s)) for s in (256, 64, 48, 32, 16)]
    header = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    entries = []
    blobs = []
    for size, data in pngs:
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    out_path.write_bytes(header + b"".join(entries) + b"".join(blobs))


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "app.ico"
    write_ico(out)
    print(f"Generated {out} ({out.stat().st_size} bytes)")
