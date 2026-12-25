"""Universal whole-Mac file reader — PDF, video, photo, text, any file.

Reads any file on this Mac (Spotlight index) and returns a safe, text-grounded
summary the model can speak. Never sends raw image/video bytes to the model
(the Live model doesn't support image input) — returns metadata + extracted
text instead.

Safety:
  * Skips system/hidden dirs (.Trash, Library, Applications, System, .venv, .git)
  * Skips secret files (api_keys.json, .env, id_*, keychain, private keys)
  * Caps file size (25 MB text, 5 MB PDF/DOCX text extraction)
  * Read-only — never writes or deletes anything
  * Whole-Mac via Spotlight `mdfind -name`, not a single-folder crawl
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from core.security_guard import scan_injection, strip_credentials

HOME = Path.home()
MAX_TEXT_BYTES = 25_000_000      # 25 MB cap for plain-text reads
MAX_DOC_BYTES = 5_000_000        # 5 MB cap for PDF/DOCX extraction
SKIP_DIRS = frozenset({
    ".Trash", ".Trashes", ".Spotlight-V100", ".fseventsd", ".DocumentRevisions-V100",
    "Library", "Application Support", "Caches", "Cookies", "Local Storage",
    "node_modules", "__pycache__", ".venv", ".git", ".svn", ".hg",
    "Applications", "System", "System Resources", "CoreServices", "Frameworks",
    "PrivateFrameworks", "usr", "bin", "sbin", "etc", "var", "tmp",
})
SKIP_NAMES = frozenset({
    "api_keys.json", ".env", ".env.local", ".env.production",
    "id_rsa", "id_ed25519", "id_dsa", "id_ecdsa", "identity",
    "keychain", "login.keychain", "certs", "private_key",
})
TEXT_EXTS = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".htm", ".css", ".scss",
    ".sh", ".bash", ".zsh", ".fish", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".conf", ".plist", ".xml", ".svg", ".ipynb", ".java", ".c",
    ".cpp", ".h", ".hpp", ".go", ".rs", ".rb", ".php", ".swift", ".kt",
    ".dart", ".lua", ".pl", ".r", ".m", ".mm", ".vue", ".svelte",
})
DOC_EXTS = frozenset({".pdf", ".docx"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".webp", ".ico", ".heic"})
VIDEO_EXTS = frozenset({".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v", ".3gp"})
AUDIO_EXTS = frozenset({".mp3", ".wav", ".aac", ".flac", ".ogg", ".m4a", ".wma"})

_build_lock = threading.Lock()


def _should_skip(path: Path) -> bool:
    if is_sensitive_path(path):
        return True
    parts = path.parts
    if any(p.startswith(".") and p not in (".", "..") for p in parts):
        return True
    if any(p in SKIP_DIRS for p in parts):
        return True
    if path.name.lower() in SKIP_NAMES:
        return True
    if any(s in path.name.lower() for s in ("api_key", "secret", "token", "password", "credential")):
        return True
    return False


def _stat(path: Path) -> dict[str, Any]:
    try:
        st = path.stat()
        return {
            "name": path.name,
            "path": str(path),
            "size": st.st_size,
            "size_mb": round(st.st_size / 1_048_576, 2),
            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
        }
    except Exception:
        return {"name": path.name, "path": str(path), "size": 0, "size_mb": 0, "modified": "?"}


def _find_spotlight(name: str, max_results: int = 50) -> list[str]:
    """Whole-Mac file search via Spotlight mdfind."""
    try:
        proc = subprocess.run(
            ["mdfind", "-name", name, "-onlyin", str(HOME)],
            capture_output=True, text=True, timeout=20,
        )
        hits = [l for l in proc.stdout.splitlines() if l.strip() and not _should_skip(Path(l.strip()))]
        return hits[:max_results]
    except Exception:
        return []


def _read_text(path: Path) -> str:
    data = path.read_bytes()[:MAX_TEXT_BYTES]
    text = data.decode("utf-8", errors="replace")
    text = strip_credentials(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:MAX_TEXT_BYTES]


def _extract_pdf_pypdf(path: Path) -> str:
    """Primary PDF extraction using pypdf."""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    pages = []
    for i, page in enumerate(list(reader.pages)[:40]):
        t = page.extract_text() or ""
        if t.strip():
            pages.append(f"--- Page {i+1} ---\n{t.strip()}")
    return "\n\n".join(pages)


def _extract_pdf_pypdf2(path: Path) -> str:
    """Fallback PDF extraction using PyPDF2 (your code integrated)."""
    import PyPDF2  # noqa: F401  — user-supplied PDF reader
    extracted_text = ""
    with open(path, "rb") as file:
        reader = PyPDF2.PdfReader(file)
        num_pages = len(reader.pages)
        for page_num in range(min(num_pages, 40)):
            page = reader.pages[page_num]
            page_text = page.extract_text()
            if page_text:
                extracted_text += page_text + "\n"
    return extracted_text


def _extract_pdf(path: Path) -> str:
    """Extract text from a PDF — tries pypdf first, falls back to PyPDF2."""
    try:
        text = _extract_pdf_pypdf(path)
        if text.strip():
            return strip_credentials(text)[:MAX_DOC_BYTES]
    except Exception as exc_pypdf:
        # Fall back to PyPDF2 (your code)
        try:
            text = _extract_pdf_pypdf2(path)
            if text.strip():
                return strip_credentials(text)[:MAX_DOC_BYTES]
        except Exception as exc_pypdf2:
            return f"(PDF text extraction failed: pypdf={exc_pypdf}; PyPDF2={exc_pypdf2})"
    return strip_credentials(text)[:MAX_DOC_BYTES]


def _extract_docx(path: Path) -> str:
    try:
        from docx import Document
        doc = Document(str(path))
        paras = [p.text for p in doc.paragraphs if p.text.strip()]
        return strip_credentials("\n".join(paras))[:MAX_DOC_BYTES]
    except Exception as exc:
        return f"(DOCX text extraction failed: {exc})"


def _image_info(path: Path) -> str:
    """Return image metadata + dimensions without sending pixels to the model."""
    info = _stat(path)
    try:
        from PIL import Image
        with Image.open(path) as im:
            info.update({
                "format": im.format,
                "mode": im.mode,
                "size": f"{im.width}×{im.height}",
                "note": "Image file — pixels not sent to model (not supported). Metadata only.",
            })
    except Exception:
        info["note"] = "Image file — pixels not sent to model (not supported)."
    return json.dumps(info, ensure_ascii=False, indent=1)


def _video_info(path: Path) -> str:
    """Return video metadata via ffprobe if available, else basic file info."""
    info = _stat(path)
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_name,width,height,duration,r_frame_rate",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            streams = data.get("streams", [])
            vid = next((s for s in streams if s.get("codec_type") == "video"), {})
            info.update({
                "codec": vid.get("codec_name", "?"),
                "resolution": f"{vid.get('width','?')}×{vid.get('height','?')}",
                "fps": vid.get("r_frame_rate", "?"),
                "duration_sec": round(float(vid.get("duration", 0) or 0), 1),
                "note": "Video file — frames not sent to model. Metadata only.",
            })
        else:
            info["note"] = "Video file — frames not sent to model (ffprobe unavailable)."
    except Exception:
        info["note"] = "Video file — frames not sent to model."
    return json.dumps(info, ensure_ascii=False, indent=1)


def _audio_info(path: Path) -> str:
    info = _stat(path)
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_name,sample_rate,channels,duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            streams = data.get("streams", [])
            au = next((s for s in streams if s.get("codec_type") == "audio"), {})
            info.update({
                "codec": au.get("codec_name", "?"),
                "sample_rate": au.get("sample_rate", "?"),
                "channels": au.get("channels", "?"),
                "duration_sec": round(float(au.get("duration", 0) or 0), 1),
            })
    except Exception:
        pass
    info["note"] = "Audio file — waveform not sent to model. Metadata only."
    return json.dumps(info, ensure_ascii=False, indent=1)


def _classify(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in TEXT_EXTS:
        return "text"
    if ext in DOC_EXTS:
        return "document"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    mime, _ = mimetypes.guess_type(str(path))
    if mime:
        if mime.startswith("text/"):
            return "text"
        if mime.startswith("image/"):
            return "image"
        if mime.startswith("video/"):
            return "video"
        if mime.startswith("audio/"):
            return "audio"
    return "binary"


def read_file(path: str, max_chars: int = 6000) -> str:
    """Read one file from anywhere on the Mac and return a grounded summary."""
    p = Path(path).expanduser()
    if not p.is_file():
        return f"File not found: {path}"
    if _should_skip(p):
        return f"Skipped (protected/system path): {p}"
    kind = _classify(p)
    info = _stat(p)
    header = (
        f"FILE: {info['name']}\n"
        f"Path: {info['path']}\n"
        f"Type: {kind} | Size: {info['size_mb']} MB | Modified: {info['modified']}\n"
    )
    try:
        if kind == "text":
            body = _read_text(p)
            body = strip_credentials(body)
            if len(body) > max_chars:
                body = body[:max_chars] + f"\n… [{len(_read_text(p)) - max_chars:,} chars truncated] …"
            return header + "\nCONTENT:\n" + body
        if kind == "document":
            if p.suffix.lower() == ".pdf":
                body = _extract_pdf(p)
            else:
                body = _extract_docx(p)
            if len(body) > max_chars:
                body = body[:max_chars] + "\n… (truncated) …"
            return header + "\nEXTRACTED TEXT:\n" + body
        if kind == "image":
            return header + "\n" + _image_info(p)
        if kind == "video":
            return header + "\n" + _video_info(p)
        if kind == "audio":
            return header + "\n" + _audio_info(p)
        return header + "\n(Binary file — no readable text content.)"
    except Exception as exc:
        return header + f"\nREAD ERROR: {exc}"


def find_files(name: str, max_results: int = 30) -> str:
    """Whole-Mac Spotlight search — returns matching file paths."""
    hits = _find_spotlight(name, max_results=max_results)
    if not hits:
        return f"No files found matching '{name}' on this Mac."
    lines = [f"Found {len(hits)} file(s) matching '{name}':"]
    for h in hits:
        p = Path(h)
        lines.append(f"- {p.name}  ({p})")
    return "\n".join(lines)


def search_content(query: str, max_results: int = 10) -> str:
    """Search inside text files across common user folders (Documents, Desktop, Downloads)."""
    roots = [HOME / "Documents", HOME / "Desktop", HOME / "Downloads"]
    q = query.strip().lower()
    results: list[str] = []
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
            for fn in filenames:
                p = Path(dirpath) / fn
                if _should_skip(p) or p.suffix.lower() not in TEXT_EXTS:
                    continue
                try:
                    if p.stat().st_size > MAX_TEXT_BYTES:
                        continue
                    text = _read_text(p).lower()
                    if q in text:
                        idx = text.find(q)
                        snippet = text[max(0, idx - 80):idx + 160]
                        results.append(f"{p}:\n  …{snippet}…")
                        if len(results) >= max_results:
                            break
                except Exception:
                    continue
            if len(results) >= max_results:
                break
        if len(results) >= max_results:
            break
    if not results:
        return f"No text match for '{query}' in Documents/Desktop/Downloads."
    return "\n\n".join(results[:max_results])


TOOL = {
    "name": "file_reader",
    "description": (
        "Read ANY file on this Mac — PDF (via pypdf + PyPDF2 fallback), DOCX, "
        "text, code, image metadata, video metadata, audio metadata, or any other "
        "file. Whole-Mac search via Spotlight. Returns extracted text or metadata "
        "(never raw image/video bytes, since this model can't take image input). "
        "Read-only, safe. Actions: read (path), find (name), search (query text "
        "inside files)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: read, find, search",
            },
            "path": {
                "type": "STRING",
                "description": "Full path to a file (for read action).",
            },
            "name": {
                "type": "STRING",
                "description": "Filename to search for across the Mac (for find action).",
            },
            "query": {
                "type": "STRING",
                "description": "Text to search for inside files (for search action).",
            },
        },
        "required": ["action"],
    },
    "handler": None,  # set below
    "tier": "core",
    "brief": "Read any file on the Mac (PDF, video, photo, text, any)",
}


def file_reader(parameters: dict = None, player=None, **_kw) -> str:
    p = parameters or {}
    act = str(p.get("action", "read") or "read").strip().lower()
    try:
        if act == "read":
            path = str(p.get("path") or "").strip()
            if not path:
                return "Give me a file path to read."
            return read_file(path)
        if act == "find":
            name = str(p.get("name") or "").strip()
            if not name:
                return "Give me a filename to find."
            return find_files(name)
        if act == "search":
            query = str(p.get("query") or "").strip()
            if not query:
                return "Give me text to search for."
            return search_content(query)
        return "Unknown action. Use read, find, or search."
    except Exception as exc:
        return f"File reader failed: {exc}"


TOOL["handler"] = file_reader
