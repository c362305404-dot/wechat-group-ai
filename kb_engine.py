"""Pure-stdlib local Knowledge Base & hybrid CJK+EN BM25 retrieval engine.

Stores reusable documents (PDF/DOCX/XLSX/PPTX/TXT/MD/CSV) and structured Q&A pairs
under `<DATA_ROOT>/kb/`, allowing any Smart Reply Bot to upload directly AND share
across multiple bots/groups with zero binary dependencies.
"""

from __future__ import annotations

import collections
import difflib
import json
import math
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

import file_parser

_EN_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_./-]*")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_PAGE_TAG_RE = re.compile(r"^\[(第\d+页|工作表\s*\d+)\]\s*$")
_STOP_WORDS = {
    "的", "了", "吗", "呢", "吧", "啊", "呀", "哦", "嗯", "哈", "在", "是", "有", "和", "与",
    "这", "那", "个", "请问", "一下", "什么", "怎么", "这个", "那个", "可以", "有没有",
}


def tokenize(text: str) -> list[str]:
    """Hybrid tokenizer: lowercase EN/model tokens + overlapping CJK bigrams (unigram fallback)."""
    raw = (text or "").lower()
    if not raw.strip():
        return []
    tokens: list[str] = []
    for m in _EN_TOKEN_RE.finditer(raw):
        tok = m.group(0).strip("./-_")
        if len(tok) >= 2 or tok.isdigit():
            tokens.append(tok)
    for m in _CJK_RUN_RE.finditer(raw):
        run = m.group(0)
        if len(run) == 1:
            if run not in _STOP_WORDS:
                tokens.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in _STOP_WORDS:
                    tokens.append(bg)
            # Also index 3-char phrases sparsely when run is short (e.g. product names)
            if 3 <= len(run) <= 5 and run not in _STOP_WORDS:
                tokens.append(run)
    return tokens


def _chunk_document(doc_id: str, doc_name: str, text: str, max_len: int = 420, overlap: int = 60) -> list[dict]:
    """Split parsed document text into header-preserving, page-tagged chunks with precomputed term frequencies."""
    clean = (text or "").replace("\r\n", "\n").strip()
    if not clean:
        return []

    lines = clean.split("\n")
    chunks_raw: list[tuple[str, str]] = []  # (section_label, chunk_text)
    cur_section = ""
    table_header = ""
    buf: list[str] = []
    buf_len = 0

    def _flush() -> None:
        nonlocal buf, buf_len
        body = "\n".join(buf).strip()
        if body:
            chunks_raw.append((cur_section, body))
        if body and overlap > 0 and not body.startswith("| "):
            tail = body[-overlap:].strip()
            buf = [tail] if tail else []
            buf_len = len(tail)
        else:
            buf = []
            buf_len = 0

    i = 0
    while i < len(lines):
        ln = lines[i].rstrip()
        stripped = ln.strip()
        if not stripped:
            if buf_len >= max_len * 0.72:
                _flush()
            table_header = ""
            i += 1
            continue

        m_sec = _PAGE_TAG_RE.match(stripped)
        if m_sec:
            if buf_len > 60:
                _flush()
            buf = []
            buf_len = 0
            cur_section = m_sec.group(1)
            table_header = ""
            i += 1
            continue

        # Preserve Markdown table header across split chunks (e.g. Excel price sheets)
        if (
            stripped.startswith("|")
            and i + 1 < len(lines)
            and re.match(r"^\s*\|[\s:-]+\|", lines[i + 1])
        ):
            table_header = stripped + "\n" + lines[i + 1].strip()
            if buf_len + len(table_header) > max_len and buf_len > 0:
                _flush()
            buf.append(table_header)
            buf_len += len(table_header) + 1
            i += 2
            continue

        # Handle very long single paragraph
        if len(stripped) > max_len:
            if buf_len > 0:
                _flush()
            pos = 0
            while pos < len(stripped):
                part = stripped[pos : pos + max_len].strip()
                if part:
                    chunks_raw.append((cur_section, part))
                pos += max(120, max_len - overlap)
            i += 1
            continue

        if buf_len + len(stripped) + 1 > max_len and buf_len > 0:
            _flush()
            if table_header and stripped.startswith("|"):
                buf = [table_header]
                buf_len = len(table_header) + 1

        buf.append(stripped)
        buf_len += len(stripped) + 1
        i += 1

    if buf:
        body = "\n".join(buf).strip()
        if body and (not chunks_raw or body != chunks_raw[-1][1]):
            chunks_raw.append((cur_section, body))

    out: list[dict] = []
    for idx, (sec, body) in enumerate(chunks_raw, 1):
        toks = tokenize(body)
        if not toks:
            continue
        tf = dict(collections.Counter(toks))
        src = f"{doc_name} · {sec}" if sec else doc_name
        out.append({
            "id": f"{doc_id}#{idx}",
            "doc_id": doc_id,
            "source": src,
            "text": body,
            "tf": tf,
            "dl": len(toks),
        })
    return out


class KBManager:
    """Thread-safe local store for reusable documents, Q&A pairs, and fast BM25 retrieval."""

    def __init__(self, kb_root: Path) -> None:
        self.root = kb_root
        self.index_file = kb_root / "index.json"
        self.files_dir = kb_root / "files"
        self.chunks_dir = kb_root / "chunks"
        self.lock = threading.RLock()
        self._chunk_cache: dict[str, tuple[float, list[dict]]] = {}

    def _now_iso(self) -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _ensure_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.chunks_dir.mkdir(parents=True, exist_ok=True)

    def load_index(self) -> dict:
        if not self.index_file.exists():
            return {"docs": [], "qa_pairs": []}
        try:
            data = json.loads(self.index_file.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return {
                    "docs": list(data.get("docs") or []),
                    "qa_pairs": list(data.get("qa_pairs") or []),
                }
        except (OSError, json.JSONDecodeError):
            pass
        return {"docs": [], "qa_pairs": []}

    def _save_index(self, idx: dict) -> None:
        self._ensure_dirs()
        tmp = self.index_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.index_file)

    def _load_doc_chunks(self, doc_id: str) -> list[dict]:
        cpath = self.chunks_dir / f"{doc_id}.json"
        if not cpath.exists():
            return []
        try:
            mtime = cpath.stat().st_mtime
            cached = self._chunk_cache.get(doc_id)
            if cached and cached[0] == mtime:
                return cached[1]
            chunks = json.loads(cpath.read_text(encoding="utf-8-sig"))
            if isinstance(chunks, list):
                self._chunk_cache[doc_id] = (mtime, chunks)
                return chunks
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def add_document(self, filename: str, raw_bytes: bytes) -> dict:
        if not raw_bytes:
            return {"ok": False, "error": "文件内容为空"}
        if len(raw_bytes) > 25 * 1024 * 1024:
            return {"ok": False, "error": "单个知识库文档请控制在 25MB 以内"}

        clean_name = Path(filename or "资料.txt").name.strip()
        ext = Path(clean_name).suffix.lower() or ".txt"
        if ext not in (".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".csv", ".json", ".log"):
            return {"ok": False, "error": f"暂不支持 {ext}，请上传 PDF / Word / Excel / PPT / TXT / MD / CSV"}

        self._ensure_dirs()
        doc_id = "doc_" + uuid.uuid4().hex[:8]
        saved_file = self.files_dir / f"{doc_id}{ext}"
        saved_file.write_bytes(raw_bytes)

        parsed = file_parser.parse_file(saved_file, for_kb=True)
        if not parsed.get("ok") or not (parsed.get("text") or "").strip():
            saved_file.unlink(missing_ok=True)
            return {"ok": False, "error": parsed.get("error") or "未能从该文件中提取到可读文字"}

        text = parsed["text"]
        if text.startswith("（该 PDF 为扫描件"):
            saved_file.unlink(missing_ok=True)
            return {"ok": False, "error": text}

        chunks = _chunk_document(doc_id, clean_name, text)
        if not chunks:
            saved_file.unlink(missing_ok=True)
            return {"ok": False, "error": "文档有效文本为空，无法建立索引"}

        cpath = self.chunks_dir / f"{doc_id}.json"
        tmp = cpath.with_suffix(".tmp")
        tmp.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cpath)

        entry = {
            "id": doc_id,
            "name": clean_name,
            "ext": ext,
            "chars": len(text),
            "chunk_count": len(chunks),
            "preview": text[:160].replace("\n", " "),
            "updated_at": self._now_iso(),
        }
        with self.lock:
            idx = self.load_index()
            idx["docs"].insert(0, entry)
            self._save_index(idx)
            self._chunk_cache.pop(doc_id, None)
        return {"ok": True, "doc": entry}

    def delete_document(self, doc_id: str) -> None:
        with self.lock:
            idx = self.load_index()
            target = next((d for d in idx["docs"] if d.get("id") == doc_id), None)
            idx["docs"] = [d for d in idx["docs"] if d.get("id") != doc_id]
            self._save_index(idx)
            self._chunk_cache.pop(doc_id, None)
        if target:
            (self.files_dir / f"{doc_id}{target.get('ext', '')}").unlink(missing_ok=True)
        (self.chunks_dir / f"{doc_id}.json").unlink(missing_ok=True)

    def upsert_qa(self, payload: dict) -> dict:
        q = str(payload.get("q") or "").strip()
        a = str(payload.get("a") or "").strip()
        if not q or not a:
            return {"ok": False, "error": "标准问题和回答不能为空"}
        raw_kw = payload.get("keywords")
        if isinstance(raw_kw, str):
            kws = [k.strip() for k in re.split(r"[,，\n]+", raw_kw) if k.strip()]
        elif isinstance(raw_kw, list):
            kws = [str(k).strip() for k in raw_kw if str(k).strip()]
        else:
            kws = []

        qid = str(payload.get("id") or "").strip() or ("qa_" + uuid.uuid4().hex[:8])
        entry = {
            "id": qid,
            "q": q,
            "a": a,
            "keywords": kws,
            "updated_at": self._now_iso(),
        }
        with self.lock:
            idx = self.load_index()
            existing = next((x for x in idx["qa_pairs"] if x.get("id") == qid), None)
            if existing:
                idx["qa_pairs"] = [entry if x.get("id") == qid else x for x in idx["qa_pairs"]]
            else:
                idx["qa_pairs"].insert(0, entry)
            self._save_index(idx)
        return {"ok": True, "qa": entry}

    def delete_qa(self, qid: str) -> None:
        with self.lock:
            idx = self.load_index()
            idx["qa_pairs"] = [x for x in idx["qa_pairs"] if x.get("id") != qid]
            self._save_index(idx)

    def retrieve(
        self,
        query: str,
        doc_ids: list[str] | None = None,
        qa_ids: list[str] | None = None,
        ledgers: list[dict] | None = None,
        max_chars: int = 2600,
        top_k: int = 6,
    ) -> list[dict]:
        """Hybrid 3-source retrieval: deterministic Q&A fast-path + BM25 on local docs + live group ledgers."""
        q_raw = (query or "").strip()
        if not q_raw:
            return []
        q_low = q_raw.lower()
        q_tokens = tokenize(q_raw)
        q_tok_set = set(q_tokens)

        idx = self.load_index()
        candidates: list[dict] = []

        # 1. Standard Q&A Fast-Path (high-precision deterministic matching)
        qa_id_set = set(qa_ids or [])
        if qa_id_set:
            for qa in idx["qa_pairs"]:
                if qa.get("id") not in qa_id_set:
                    continue
                score = 0.0
                for kw in qa.get("keywords") or []:
                    kl = str(kw).strip().lower()
                    if kl and kl in q_low:
                        score += 1.6
                qa_q = str(qa.get("q") or "")
                qa_toks = set(tokenize(qa_q + " " + " ".join(qa.get("keywords") or [])))
                if q_tok_set and qa_toks:
                    overlap = len(q_tok_set & qa_toks) / max(1, min(len(q_tok_set), len(qa_toks)))
                    score += overlap * 1.4
                seq_ratio = difflib.SequenceMatcher(None, q_low[:120], qa_q.lower()[:120]).ratio()
                if seq_ratio >= 0.45:
                    score += seq_ratio * 1.1
                if score >= 0.48:
                    qa_text = f"问：{qa_q}\n标准答：{qa.get('a', '')}"
                    candidates.append({
                        "kind": "qa",
                        "source": f"标准问答 · {qa_q[:20]}",
                        "text": qa_text,
                        "snippet": str(qa.get("a") or "")[:100],
                        "score": round(score + 1.0, 3),  # Priority boost for curated Q&A
                    })

        # 2. BM25 over bound local document chunks + live group ledgers
        corpus: list[dict] = []
        for did in (doc_ids or []):
            for ch in self._load_doc_chunks(did):
                corpus.append({
                    "kind": "doc",
                    "source": ch.get("source") or did,
                    "text": ch.get("text") or "",
                    "tf": ch.get("tf") or {},
                    "dl": int(ch.get("dl") or 1),
                })

        for lg in (ledgers or []):
            lname = str(lg.get("name") or "数据台账")
            cols = [str(c) for c in (lg.get("columns") or [])]
            for r in (lg.get("rows") or [])[:150]:
                if not isinstance(r, list):
                    continue
                pairs = [
                    f"{cols[i]}:{r[i]}" if i < len(cols) and cols[i] else str(r[i])
                    for i in range(len(r))
                    if str(r[i]).strip()
                ]
                if not pairs:
                    continue
                row_txt = f"台账「{lname}」：" + "，".join(pairs)
                toks = tokenize(row_txt)
                if toks:
                    corpus.append({
                        "kind": "ledger",
                        "source": f"数据台账 · {lname}",
                        "text": row_txt,
                        "tf": dict(collections.Counter(toks)),
                        "dl": len(toks),
                    })

        if corpus and q_tokens:
            n_docs = len(corpus)
            avgdl = sum(c["dl"] for c in corpus) / max(1, n_docs)
            df: dict[str, int] = collections.Counter()
            for c in corpus:
                for t in q_tok_set:
                    if t in c["tf"]:
                        df[t] += 1

            k1, b = 1.5, 0.75
            # Extract 2+ char verbatim CJK/EN phrases from query for exact boost
            phrases = [
                p for p in re.findall(r"[a-z0-9][a-z0-9_.-]{1,}|[\u4e00-\u9fff]{2,6}", q_low)
                if p not in _STOP_WORDS
            ]

            for c in corpus:
                bm25 = 0.0
                tf_map = c["tf"]
                dl = c["dl"]
                for t in q_tok_set:
                    f = tf_map.get(t, 0)
                    if f <= 0:
                        continue
                    idf = math.log(1.0 + (n_docs - df[t] + 0.5) / (df[t] + 0.5))
                    bm25 += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / max(1.0, avgdl)))

                if bm25 <= 0:
                    continue

                low_txt = c["text"].lower()
                phrase_hits = sum(1 for p in phrases if p in low_txt)
                if phrase_hits > 0:
                    bm25 *= 1.0 + min(0.5, 0.22 * phrase_hits)

                if bm25 >= 0.35:
                    candidates.append({
                        "kind": c["kind"],
                        "source": c["source"],
                        "text": c["text"],
                        "snippet": c["text"].replace("\n", " ")[:100],
                        "score": round(bm25, 3),
                    })

        candidates.sort(key=lambda x: x["score"], reverse=True)

        selected: list[dict] = []
        used_chars = 0
        for item in candidates:
            if len(selected) >= top_k:
                break
            tlen = len(item["text"])
            if selected and used_chars + tlen > max_chars:
                continue
            cid = f"K{len(selected) + 1}"
            selected.append({
                "id": cid,
                "kind": item["kind"],
                "source": item["source"],
                "snippet": item["snippet"],
                "text": item["text"][: max(300, max_chars - used_chars)],
                "score": item["score"],
            })
            used_chars += len(selected[-1]["text"])
        return selected
