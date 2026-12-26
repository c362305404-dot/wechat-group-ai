import csv
import io
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

MAX_EXTRACTED_CHARS = 10000
FILE_EXT_RE = re.compile(
    r"([^\r\n\\/:*?\"<>|]{1,120}\.(?:pdf|docx|xlsx|pptx|txt|md|csv|json|log))",
    re.IGNORECASE,
)


def _bundle_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def discover_wechat_file_dirs() -> list[Path]:
    """Locate local WeChat 4.x (xwechat_files) and legacy (WeChat Files) unencrypted file directories."""
    roots: list[Path] = []
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        cfg_dir = Path(appdata) / "Tencent" / "xwechat" / "config"
        if cfg_dir.exists():
            for ini in cfg_dir.glob("*.ini"):
                try:
                    raw = ini.read_text(encoding="utf-8-sig", errors="ignore").strip()
                    if raw:
                        p = Path(raw) / "xwechat_files"
                        if p.exists() and p not in roots:
                            roots.append(p)
                except OSError:
                    continue

    home = Path.home()
    for cand in (home / "xwechat_files", home / "Documents" / "xwechat_files", home / "Documents" / "WeChat Files"):
        if cand.exists() and cand not in roots:
            roots.append(cand)

    file_dirs: list[Path] = []
    for r in roots:
        try:
            for acct in r.iterdir():
                if not acct.is_dir():
                    continue
                for sub in (acct / "msg" / "file", acct / "FileStorage" / "File"):
                    if sub.exists() and sub.is_dir():
                        file_dirs.append(sub)
        except OSError:
            continue
    return file_dirs


def extract_filename_from_text(text: str) -> str:
    m = FILE_EXT_RE.search(text or "")
    return m.group(1).strip() if m else ""


def find_wechat_file(filename: str) -> Path | None:
    """Find a WeChat received file by exact or suffix-deduplicated name in recent month folders."""
    if not filename:
        return None
    target_low = filename.lower()
    stem = Path(filename).stem.lower()
    suffix = Path(filename).suffix.lower()

    candidates: list[tuple[float, Path]] = []
    now = datetime.now()
    ym_curr = now.strftime("%Y-%m")
    ym_prev = f"{now.year - 1}-12" if now.month == 1 else f"{now.year}-{now.month - 1:02d}"

    for froot in discover_wechat_file_dirs():
        # Check current and previous month subfolders first, then top-level
        search_dirs = []
        for ym in (ym_curr, ym_prev):
            d = froot / ym
            if d.exists():
                search_dirs.append(d)
        search_dirs.append(froot)

        for d in search_dirs:
            try:
                for p in d.iterdir():
                    if not p.is_file():
                        continue
                    plow = p.name.lower()
                    if plow == target_low:
                        return p
                    # Match WeChat duplicate suffix like "report(1).pdf"
                    if p.suffix.lower() == suffix and p.stem.lower().startswith(stem):
                        candidates.append((p.stat().st_mtime, p))
            except OSError:
                continue

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    return None


def _clip(text: str, limit: int = MAX_EXTRACTED_CHARS) -> str:
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    return t[:limit].rstrip() + f"\n…（内容较长，已截取前 {limit} 字）"


def _parse_txt(path: Path, max_chars: int = MAX_EXTRACTED_CHARS) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return _clip(raw.decode(enc), max_chars)
        except UnicodeDecodeError:
            continue
    return _clip(raw.decode("utf-8", errors="replace"), max_chars)


def _parse_csv(path: Path, max_chars: int = MAX_EXTRACTED_CHARS, max_rows: int = 120) -> str:
    text = _parse_txt(path, max_chars=max(max_chars, 200000))
    rows = list(csv.reader(io.StringIO(text)))[:max_rows]
    if not rows:
        return ""
    lines = [" | ".join(c.strip() for c in r) for r in rows if any(c.strip() for c in r)]
    return _clip("\n".join(lines), max_chars)


def _parse_docx(path: Path, max_chars: int = MAX_EXTRACTED_CHARS) -> str:
    parts = []
    with zipfile.ZipFile(path) as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        root = ET.fromstring(zf.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        for p in root.findall(".//w:p", ns):
            texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
            line = "".join(texts).strip()
            if line:
                parts.append(line)
    return _clip("\n".join(parts), max_chars)


def _parse_xlsx(path: Path, max_chars: int = MAX_EXTRACTED_CHARS, max_sheets: int = 5, max_rows: int = 120) -> str:
    out_sections = []
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    txt = "".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t")
                    shared.append(txt)

        sheet_files = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
        for idx, sf in enumerate(sheet_files[:max_sheets]):
            s_root = ET.fromstring(zf.read(sf))
            rows = []
            for row_el in s_root.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                row_vals = []
                for c in row_el:
                    if not (c.tag.endswith("}c") or c.tag == "c"):
                        continue
                    ctype = c.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter() if t.tag.endswith("}t") or t.tag == "t")
                    else:
                        v_el = next((ch for ch in c if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            if ctype == "s" and v_el.text.isdigit() and int(v_el.text) < len(shared):
                                val = shared[int(v_el.text)]
                            else:
                                val = v_el.text
                    row_vals.append(val.strip().replace("\n", " "))
                if any(row_vals):
                    rows.append(row_vals)
                if len(rows) >= max_rows:
                    break
            if rows:
                md_lines = [f"[工作表 {idx + 1}]"]
                max_cols = max(len(r) for r in rows)
                header = [rows[0][i] if i < len(rows[0]) else "" for i in range(max_cols)]
                md_lines.append("| " + " | ".join(header) + " |")
                md_lines.append("| " + " | ".join("---" for _ in range(max_cols)) + " |")
                for r in rows[1:]:
                    padded = [r[i] if i < len(r) else "" for i in range(max_cols)]
                    md_lines.append("| " + " | ".join(padded) + " |")
                out_sections.append("\n".join(md_lines))
    return _clip("\n\n".join(out_sections), max_chars)


def _parse_pptx(path: Path, max_chars: int = MAX_EXTRACTED_CHARS, max_slides: int = 40) -> str:
    slides_out = []
    with zipfile.ZipFile(path) as zf:
        slide_files = sorted(
            n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)
        )
        for idx, sf in enumerate(slide_files[:max_slides]):
            root = ET.fromstring(zf.read(sf))
            texts = [el.text.strip() for el in root.iter() if (el.tag.endswith("}t") or el.tag == "t") and el.text and el.text.strip()]
            if texts:
                slides_out.append(f"[第{idx + 1}页] " + " ".join(texts))
    return _clip("\n".join(slides_out), max_chars)


def _parse_pdf(path: Path, max_chars: int = MAX_EXTRACTED_CHARS, max_pages: int = 30) -> str:
    if PdfReader is None:
        return "（缺少 PDF 解析模块，未能读取文本）"
    reader = PdfReader(str(path))
    pages = []
    for idx, page in enumerate(reader.pages[:max_pages]):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages.append(f"[第{idx + 1}页]\n{txt}")
    if not pages:
        return "（该 PDF 为扫描件/纯图片格式，未含可直接提取的文字）"
    return _clip("\n\n".join(pages), max_chars)


def ocr_image(image_path: Path) -> str:
    script = _bundle_dir() / "ocr_helper.ps1"
    if not script.exists() or not image_path.exists():
        return ""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-ImagePath",
            str(image_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        creationflags=creationflags,
    )
    out = (proc.stdout or "").strip()
    if not out:
        return ""
    try:
        data = json.loads(out.splitlines()[-1])
        return (data.get("text") or "").strip() if data.get("ok") else ""
    except json.JSONDecodeError:
        return ""


def parse_file(path: Path, for_kb: bool = False) -> dict:
    ext = path.suffix.lower()
    max_chars = 150000 if for_kb else MAX_EXTRACTED_CHARS
    try:
        if ext in (".txt", ".md", ".json", ".log"):
            text = _parse_txt(path, max_chars=max_chars)
        elif ext == ".csv":
            text = _parse_csv(path, max_chars=max_chars, max_rows=1500 if for_kb else 120)
        elif ext == ".docx":
            text = _parse_docx(path, max_chars=max_chars)
        elif ext == ".xlsx":
            text = _parse_xlsx(path, max_chars=max_chars, max_sheets=15 if for_kb else 5, max_rows=1500 if for_kb else 120)
        elif ext == ".pptx":
            text = _parse_pptx(path, max_chars=max_chars, max_slides=100 if for_kb else 40)
        elif ext == ".pdf":
            text = _parse_pdf(path, max_chars=max_chars, max_pages=150 if for_kb else 30)
        elif ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
            text = ocr_image(path)
        else:
            return {"ok": False, "text": "", "error": f"暂不支持直接解析 {ext} 格式文件"}
        return {"ok": True, "text": text, "chars": len(text), "ext": ext}
    except Exception as exc:
        return {"ok": False, "text": "", "error": f"解析文件失败：{exc}"}
