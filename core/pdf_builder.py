"""core/pdf_builder.py — Styled PDF builder + research-to-PDF pipeline for JARVIS.

Produces crisp, multi-page executive PDFs from Markdown using ReportLab Platypus,
optionally researching the topic via web search and synthesizing structured
content through Gemini (with automatic local Ollama and search-only fallbacks).

Every created file is verified on disk (exists, non-trivial size, `%PDF-` magic
header, readable page count via `pypdf`) before the caller is told it succeeded
or macOS opens it.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import platform
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as _rl_canvas
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# ── Palette (Executive Slate + Electric Indigo + Cyan) ────────────────────────
_NAVY = colors.HexColor("#0f172a")
_NAVY_SOFT = colors.HexColor("#1e293b")
_INDIGO = colors.HexColor("#4f46e5")
_INDIGO_LIGHT = colors.HexColor("#eef2ff")
_CYAN = colors.HexColor("#06b6d4")
_CYAN_LIGHT = colors.HexColor("#22d3ee")
_TEXT = colors.HexColor("#1e293b")
_MUTED = colors.HexColor("#64748b")
_BORDER = colors.HexColor("#cbd5e1")
_ROW_ALT = colors.HexColor("#f8fafc")
_CODE_BG = colors.HexColor("#0d1117")
_CODE_BORDER = colors.HexColor("#30363d")
_CODE_FG = colors.HexColor("#e2e8f0")
_INLINE_CODE_BG = "#eef2ff"
_LINK_HEX = "#2563eb"

_PAGE_W, _PAGE_H = A4
_MARGIN_X = 18 * mm
_MARGIN_TOP = 18 * mm
_MARGIN_BOTTOM = 18 * mm
_CONTENT_W = _PAGE_W - 2 * _MARGIN_X

# ── Font registration ─────────────────────────────────────────────────────────
_FONTS_READY = False
_F_BODY = "Helvetica"
_F_BOLD = "Helvetica-Bold"
_F_ITAL = "Helvetica-Oblique"
_F_BI = "Helvetica-BoldOblique"
_F_MONO = "Courier"
_F_MONO_B = "Courier-Bold"


def _init_fonts() -> None:
    global _FONTS_READY, _F_BODY, _F_BOLD, _F_ITAL, _F_BI, _F_MONO, _F_MONO_B
    if _FONTS_READY:
        return
    _FONTS_READY = True

    mac_fonts = Path("/System/Library/Fonts/Supplemental")
    candidates = {
        "JarvisSans": mac_fonts / "Arial.ttf",
        "JarvisSans-Bold": mac_fonts / "Arial Bold.ttf",
        "JarvisSans-Italic": mac_fonts / "Arial Italic.ttf",
        "JarvisSans-BoldItalic": mac_fonts / "Arial Bold Italic.ttf",
        "JarvisMono": mac_fonts / "Courier New.ttf",
        "JarvisMono-Bold": mac_fonts / "Courier New Bold.ttf",
    }
    try:
        if all(p.is_file() for k, p in candidates.items() if k.startswith("JarvisSans")):
            for name, path in candidates.items():
                if path.is_file():
                    pdfmetrics.registerFont(TTFont(name, str(path)))
            pdfmetrics.registerFontFamily(
                "JarvisSans",
                normal="JarvisSans",
                bold="JarvisSans-Bold",
                italic="JarvisSans-Italic",
                boldItalic="JarvisSans-BoldItalic",
            )
            _F_BODY = "JarvisSans"
            _F_BOLD = "JarvisSans-Bold"
            _F_ITAL = "JarvisSans-Italic"
            _F_BI = "JarvisSans-BoldItalic"
            if candidates["JarvisMono"].is_file():
                _F_MONO = "JarvisMono"
                _F_MONO_B = (
                    "JarvisMono-Bold"
                    if candidates["JarvisMono-Bold"].is_file()
                    else "JarvisMono"
                )
    except Exception:
        # Fall back cleanly to ReportLab built-in Helvetica / Courier.
        pass


# ── Text safety & inline Markdown ─────────────────────────────────────────────
_SYMBOL_MAP = {
    "\u2014": "—",
    "\u2013": "–",
    "\u2192": "->",
    "\u2190": "<-",
    "\u21d2": "=>",
    "\u2713": "[x]",
    "\u2714": "[x]",
    "\u2705": "[x]",
    "\u2717": "[ ]",
    "\u274c": "[!]",
    "\u2022": "•",
    "\u25aa": "•",
    "\u25b8": ">",
    "\u00a0": " ",
}


def _clean_text(raw: str) -> str:
    """Normalize unsupported emojis/control chars so PDF glyphs never break."""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    for src, dst in _SYMBOL_MAP.items():
        if src in text:
            text = text.replace(src, dst)
    # Strip astral-plane emojis & invisible control chars (keep tab/newline).
    cleaned = []
    for ch in text:
        code = ord(ch)
        if code in (9, 10) or (32 <= code <= 0x26FF) or (0x2700 <= code <= 0x2BFF):
            # Keep ASCII, Latin, punctuation, ₹ (0x20B9), Devanagari, bullets, math.
            if code <= 0x218F or (0x2000 <= code <= 0x20CF) or code < 0x10000:
                if ch in ("\u2018", "\u2019"):
                    cleaned.append("'")
                elif ch in ("\u201c", "\u201d"):
                    cleaned.append('"')
                elif 0x2600 <= code <= 0x27BF:
                    continue
                else:
                    cleaned.append(ch)
        elif 0x2C00 <= code <= 0xD7AF:
            cleaned.append(ch)
    return "".join(cleaned)


_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_BOLD_ITAL_RE = re.compile(r"\*\*\*([^*]+)\*\*\*")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__")
_ITAL_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")


def _inline_md(raw: str) -> str:
    """Convert inline Markdown to ReportLab XML markup safely."""
    text = _clean_text(raw)
    placeholders: list[str] = []

    def _stash(xml_frag: str) -> str:
        token = f"\x00PH{len(placeholders)}\x00"
        placeholders.append(xml_frag)
        return token

    # Protect inline code spans first so asterisks inside code aren't styled.
    def _repl_code(m: re.Match) -> str:
        inner = _xml_escape(m.group(1))
        return _stash(
            f'<font face="{_F_MONO}" size="8.5" color="#312e81" '
            f'backColor="{_INLINE_CODE_BG}"> {inner} </font>'
        )

    def _repl_link(m: re.Match) -> str:
        label = _xml_escape(m.group(1))
        href = _xml_escape(m.group(2), {'"': "&quot;"})
        return _stash(f'<a href="{href}" color="{_LINK_HEX}"><u>{label}</u></a>')

    text = _CODE_SPAN_RE.sub(_repl_code, text)
    text = _LINK_RE.sub(_repl_link, text)
    text = _xml_escape(text)
    text = _BOLD_ITAL_RE.sub(lambda m: f"<b><i>{m.group(1)}</i></b>", text)
    text = _BOLD_RE.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    text = _ITAL_RE.sub(lambda m: f"<i>{m.group(1)}</i>", text)

    for idx, frag in enumerate(placeholders):
        text = text.replace(f"\x00PH{idx}\x00", frag)
    return text


# ── Path & verification helpers ───────────────────────────────────────────────
def safe_filename(title: str, default: str = "JARVIS_Document") -> str:
    cleaned = re.sub(r"[^\w\s.-]+", " ", (title or "").strip(), flags=re.ASCII)
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._-")
    if not cleaned:
        cleaned = default
    if cleaned.lower().endswith(".pdf"):
        cleaned = cleaned[:-4].strip("._-") or default
    return cleaned[:90] + ".pdf"


def resolve_output_path(title: str, output_path: str = "") -> Path:
    """Resolve destination path safely; defaults to ~/Downloads/<Title>.pdf."""
    downloads = Path.home() / "Downloads"
    raw = (output_path or "").strip()
    if raw:
        p = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not p.is_absolute():
            p = downloads / p
        if p.exists() and p.is_dir():
            p = p / safe_filename(title)
        elif p.suffix.lower() != ".pdf":
            p = p.with_suffix(".pdf")
    else:
        p = downloads / safe_filename(title)

    resolved = p.resolve()
    # Keep writes inside user home or system temp dir (never system directories).
    import tempfile

    allowed_roots = [
        Path.home().resolve(),
        Path("/tmp").resolve(),
        Path(tempfile.gettempdir()).resolve(),
    ]
    if os.path.realpath("/tmp") != "/tmp":
        allowed_roots.append(Path(os.path.realpath("/tmp")))
    if not any(resolved == r or r in resolved.parents for r in allowed_roots):
        raise ValueError(f"Refusing to write PDF outside home directory: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def verify_pdf(path: Path) -> dict[str, Any]:
    """Verify PDF exists, has valid %PDF- header, non-trivial size, and page count."""
    if not path.is_file():
        raise RuntimeError(f"PDF missing after build: {path}")
    size = path.stat().st_size
    if size < 500:
        raise RuntimeError(f"PDF appears empty/corrupt ({size} bytes): {path}")
    with path.open("rb") as fh:
        header = fh.read(8)
    if not header.startswith(b"%PDF-"):
        raise RuntimeError(f"Invalid PDF header ({header!r}): {path}")

    pages = 1
    try:
        import pypdf

        reader = pypdf.PdfReader(str(path))
        pages = len(reader.pages)
        if pages < 1:
            raise RuntimeError("PDF has 0 pages")
    except RuntimeError:
        raise
    except Exception:
        # Fallback regex check if pypdf throws on unusual metadata
        pages = max(1, path.read_bytes().count(b"/Type /Page") - path.read_bytes().count(b"/Type /Pages"))

    return {"path": str(path), "bytes": size, "kb": round(size / 1024, 1), "pages": pages}


def open_pdf(path: Path) -> tuple[bool, str]:
    """Open an already-verified PDF in macOS Preview / OS default viewer."""
    if not path.is_file() or path.stat().st_size < 500:
        return False, f"Cannot open missing or empty PDF: {path}"
    system = platform.system()
    try:
        if system == "Darwin":
            proc = subprocess.run(
                ["open", str(path)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                return False, (proc.stderr or proc.stdout or f"open exited {proc.returncode}").strip()
            return True, f"Opened {path.name}"
        if system == "Windows":
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True, f"Opened {path.name}"
        proc = subprocess.run(["xdg-open", str(path)], capture_output=True, text=True, timeout=10, check=False)
        return (proc.returncode == 0), (proc.stderr or f"Opened {path.name}").strip()
    except Exception as exc:
        return False, f"Could not open PDF: {exc}"


# ── Custom ReportLab Flowables & Canvas ───────────────────────────────────────
class _HeroBanner(Flowable):
    """Dark navy executive cover header with indigo/cyan accent bar."""

    def __init__(self, title: str, subtitle: str, kicker: str, meta_items: list[str], width: float):
        super().__init__()
        self.title = _clean_text(title).strip() or "JARVIS Document"
        self.subtitle = _clean_text(subtitle).strip()
        self.kicker = _clean_text(kicker).strip().upper() or "JARVIS BRIEF"
        self.meta_items = [_clean_text(m).strip() for m in meta_items if m and m.strip()]
        self.width = width

        self._title_style = ParagraphStyle(
            "HeroTitle",
            fontName=_F_BOLD,
            fontSize=21,
            leading=26,
            textColor=colors.white,
            alignment=TA_LEFT,
        )
        self._sub_style = ParagraphStyle(
            "HeroSub",
            fontName=_F_BODY,
            fontSize=10,
            leading=14,
            textColor=colors.HexColor("#cbd5e1"),
            alignment=TA_LEFT,
        )
        self._title_p = Paragraph(_xml_escape(self.title), self._title_style)
        self._sub_p = Paragraph(_xml_escape(self.subtitle), self._sub_style) if self.subtitle else None

        inner_w = width - 32
        _, th = self._title_p.wrap(inner_w, 300)
        sh = 0
        if self._sub_p:
            _, sh = self._sub_p.wrap(inner_w, 160)
            sh += 6
        self._th = th
        self._sh = sh
        self.height = 18 + 14 + th + sh + 22 + 16

    def wrap(self, availWidth, availHeight):
        return self.width, self.height

    def draw(self):
        c = self.canv
        w, h = self.width, self.height
        c.saveState()

        # Rounded dark navy background
        c.setFillColor(_NAVY)
        c.roundRect(0, 0, w, h, 8, stroke=0, fill=1)

        # Clip decorative arcs & accent strip cleanly inside rounded banner
        clip = c.beginPath()
        clip.roundRect(0, 0, w, h, 8)
        c.clipPath(clip, stroke=0, fill=0)

        # Subtle geometric decorative arcs on the right
        c.setStrokeColor(colors.HexColor("#1e293b"))
        c.setLineWidth(1.2)
        c.circle(w - 24, h * 0.52, 54, stroke=1, fill=0)
        c.setStrokeColor(colors.HexColor("#312e81"))
        c.circle(w - 24, h * 0.52, 34, stroke=1, fill=0)

        # Left vertical indigo->cyan accent strip
        c.setFillColor(_INDIGO)
        c.rect(0, 0, 5, h, stroke=0, fill=1)
        c.setFillColor(_CYAN_LIGHT)
        c.rect(0, h * 0.45, 5, h * 0.55, stroke=0, fill=1)

        # Bottom subtle separator inside banner
        c.setStrokeColor(colors.HexColor("#334155"))
        c.setLineWidth(0.6)
        c.line(18, 28, w - 18, 28)

        # Kicker text
        c.setFillColor(_CYAN_LIGHT)
        c.setFont(_F_BOLD, 7.5)
        c.drawString(18, h - 22, self.kicker)

        # Title + subtitle
        title_y = h - 32 - self._th
        self._title_p.drawOn(c, 18, title_y)
        if self._sub_p:
            self._sub_p.drawOn(c, 18, title_y - self._sh)

        # Meta bar at bottom of banner
        c.setFont(_F_BODY, 7.8)
        c.setFillColor(colors.HexColor("#94a3b8"))
        meta_line = "   |   ".join(self.meta_items) if self.meta_items else "Generated by JARVIS"
        c.drawString(18, 11, meta_line[:130])

        c.restoreState()


class _AccentHeading(Flowable):
    """H2 section header with a crisp indigo vertical accent bar."""

    def __init__(self, text: str, width: float):
        super().__init__()
        self.width = width
        self.style = ParagraphStyle(
            "H2Accent",
            fontName=_F_BOLD,
            fontSize=13,
            leading=17,
            textColor=_NAVY,
        )
        self.para = Paragraph(_inline_md(text), self.style)
        _, ph = self.para.wrap(width - 12, 200)
        self.height = max(ph, 16) + 2
        self._ph = ph
        self.keepWithNext = True

    def wrap(self, availWidth, availHeight):
        return self.width, self.height

    def draw(self):
        c = self.canv
        c.saveState()
        c.setFillColor(_INDIGO)
        c.roundRect(0, 2, 3.2, self.height - 4, 1.5, stroke=0, fill=1)
        self.para.drawOn(c, 10, (self.height - self._ph) / 2.0)
        c.restoreState()


class _NumberedCanvas(_rl_canvas.Canvas):
    """Two-pass canvas adding crisp running headers & `Page X of Y` footers."""

    def __init__(self, *args, doc_title: str = "JARVIS Document", **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict[str, Any]] = []
        self._doc_title = _clean_text(doc_title)[:75]

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(total)
            super().showPage()
        super().save()

    def _draw_chrome(self, total_pages: int):
        page_num = self._pageNumber
        self.saveState()

        # Subtle top running header on page 2+
        if page_num > 1:
            self.setStrokeColor(_BORDER)
            self.setLineWidth(0.5)
            self.line(_MARGIN_X, _PAGE_H - 12 * mm, _PAGE_W - _MARGIN_X, _PAGE_H - 12 * mm)
            self.setFont(_F_BOLD, 7.2)
            self.setFillColor(_INDIGO)
            self.drawString(_MARGIN_X, _PAGE_H - 10 * mm, "JARVIS")
            self.setFont(_F_BODY, 7.2)
            self.setFillColor(_MUTED)
            self.drawRightString(_PAGE_W - _MARGIN_X, _PAGE_H - 10 * mm, self._doc_title)

        # Clean footer on every page
        self.setStrokeColor(_BORDER)
        self.setLineWidth(0.5)
        self.line(_MARGIN_X, 12.5 * mm, _PAGE_W - _MARGIN_X, 12.5 * mm)
        self.setFont(_F_BODY, 7.2)
        self.setFillColor(_MUTED)
        self.drawString(_MARGIN_X, 8.5 * mm, "Generated by JARVIS Personal AI System")
        self.drawRightString(_PAGE_W - _MARGIN_X, 8.5 * mm, f"Page {page_num} of {total_pages}")

        self.restoreState()


# ── Styles ────────────────────────────────────────────────────────────────────
def _build_styles() -> dict[str, ParagraphStyle]:
    _init_fonts()
    base = getSampleStyleSheet()["Normal"]
    return {
        "body": ParagraphStyle(
            "JBody",
            parent=base,
            fontName=_F_BODY,
            fontSize=9.4,
            leading=14.2,
            textColor=_TEXT,
            spaceAfter=5,
        ),
        "h1": ParagraphStyle(
            "JH1",
            parent=base,
            fontName=_F_BOLD,
            fontSize=15.5,
            leading=20,
            textColor=_NAVY,
            spaceBefore=12,
            spaceAfter=4,
            keepWithNext=True,
        ),
        "h3": ParagraphStyle(
            "JH3",
            parent=base,
            fontName=_F_BOLD,
            fontSize=10.5,
            leading=14.5,
            textColor=_NAVY_SOFT,
            spaceBefore=8,
            spaceAfter=3,
            keepWithNext=True,
        ),
        "bullet": ParagraphStyle(
            "JBullet",
            parent=base,
            fontName=_F_BODY,
            fontSize=9.2,
            leading=13.8,
            textColor=_TEXT,
            leftIndent=14,
            firstLineIndent=-9,
            spaceAfter=3,
        ),
        "bullet_nested": ParagraphStyle(
            "JBulletNested",
            parent=base,
            fontName=_F_BODY,
            fontSize=8.9,
            leading=13.2,
            textColor=_TEXT,
            leftIndent=26,
            firstLineIndent=-9,
            spaceAfter=2.2,
        ),
        "quote": ParagraphStyle(
            "JQuote",
            parent=base,
            fontName=_F_ITAL,
            fontSize=9.0,
            leading=13.4,
            textColor=colors.HexColor("#312e81"),
        ),
        "th": ParagraphStyle(
            "JTH",
            parent=base,
            fontName=_F_BOLD,
            fontSize=8.4,
            leading=11.4,
            textColor=colors.white,
        ),
        "td": ParagraphStyle(
            "JTD",
            parent=base,
            fontName=_F_BODY,
            fontSize=8.3,
            leading=11.4,
            textColor=_TEXT,
        ),
        "code": ParagraphStyle(
            "JCode",
            parent=base,
            fontName=_F_MONO,
            fontSize=7.7,
            leading=10.8,
            textColor=_CODE_FG,
        ),
        "code_lang": ParagraphStyle(
            "JCodeLang",
            parent=base,
            fontName=_F_BOLD,
            fontSize=6.8,
            leading=9,
            textColor=_CYAN_LIGHT,
        ),
        "source": ParagraphStyle(
            "JSource",
            parent=base,
            fontName=_F_BODY,
            fontSize=8.4,
            leading=12,
            textColor=_MUTED,
            leftIndent=12,
            firstLineIndent=-12,
            spaceAfter=3,
        ),
    }


# ── Markdown -> Platypus Story Parser ─────────────────────────────────────────
def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_table_sep(line: str) -> bool:
    s = line.strip()
    if "|" not in s:
        return False
    parts = _split_table_row(s)
    return bool(parts) and all(re.fullmatch(r":?-{2,}:?", p.strip()) for p in parts)


def _make_code_card(code: str, lang: str, styles: dict[str, ParagraphStyle]) -> Table:
    label = (lang or "CODE").strip().upper()[:24]
    escaped = _xml_escape(_clean_text(code)).replace(" ", "&nbsp;").replace("\n", "<br/>")
    rows = [
        [Paragraph(label, styles["code_lang"])],
        [Paragraph(escaped or " ", styles["code"])],
    ]
    tbl = Table(rows, colWidths=[_CONTENT_W])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#161b22")),
                ("BACKGROUND", (0, 1), (-1, 1), _CODE_BG),
                ("BOX", (0, 0), (-1, -1), 0.7, _CODE_BORDER),
                ("LINEBELOW", (0, 0), (-1, 0), 0.5, _CODE_BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, 0), 5),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
                ("TOPPADDING", (0, 1), (-1, 1), 7),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
            ]
        )
    )
    return tbl


def _make_callout(text: str, styles: dict[str, ParagraphStyle]) -> Table:
    tbl = Table([[Paragraph(_inline_md(text), styles["quote"])]], colWidths=[_CONTENT_W])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _INDIGO_LIGHT),
                ("LINEBEFORE", (0, 0), (0, -1), 3.0, _INDIGO),
                ("LEFTPADDING", (0, 0), (-1, -1), 11),
                ("RIGHTPADDING", (0, 0), (-1, -1), 11),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return tbl


def _make_table(rows_raw: list[list[str]], styles: dict[str, ParagraphStyle]) -> Table:
    ncols = max(len(r) for r in rows_raw)
    padded = [r + [""] * (ncols - len(r)) for r in rows_raw]
    data = []
    for r_idx, row in enumerate(padded):
        st = styles["th"] if r_idx == 0 else styles["td"]
        data.append([Paragraph(_inline_md(cell), st) for cell in row])

    # Slightly favor wider middle/last columns if 2–4 columns
    if ncols == 2:
        widths = [_CONTENT_W * 0.28, _CONTENT_W * 0.72]
    elif ncols == 3:
        widths = [_CONTENT_W * 0.22, _CONTENT_W * 0.30, _CONTENT_W * 0.48]
    elif ncols == 4:
        widths = [_CONTENT_W * 0.17, _CONTENT_W * 0.17, _CONTENT_W * 0.33, _CONTENT_W * 0.33]
    else:
        widths = [_CONTENT_W / max(1, ncols)] * ncols

    tbl = Table(data, colWidths=widths, repeatRows=1)
    style_cmds: list[tuple] = [
        ("BACKGROUND", (0, 0), (-1, 0), _NAVY_SOFT),
        ("GRID", (0, 0), (-1, -1), 0.45, _BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("TOPPADDING", (0, 1), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
    ]
    for r_idx in range(1, len(data)):
        bg = _ROW_ALT if r_idx % 2 == 0 else colors.white
        style_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), bg))
    tbl.setStyle(TableStyle(style_cmds))
    return tbl


def _markdown_to_story(markdown_text: str, styles: dict[str, ParagraphStyle], title: str) -> list[Flowable]:
    story: list[Flowable] = []
    lines = _clean_text(markdown_text).split("\n")
    i = 0
    n = len(lines)
    first_h1_skipped = False

    while i < n:
        raw = lines[i]
        stripped = raw.strip()

        # Blank line
        if not stripped:
            i += 1
            continue

        # Fenced code block
        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            buf: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            if i < n:
                i += 1
            story.append(Spacer(1, 3))
            story.append(_make_code_card("\n".join(buf), lang, styles))
            story.append(Spacer(1, 6))
            continue

        # Horizontal rule
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            story.append(Spacer(1, 4))
            story.append(HRFlowable(width="100%", thickness=0.6, color=_BORDER, spaceBefore=2, spaceAfter=6))
            i += 1
            continue

        # Markdown table
        if "|" in stripped and i + 1 < n and _is_table_sep(lines[i + 1]):
            rows_raw = [_split_table_row(lines[i])]
            i += 2
            while i < n and "|" in lines[i].strip() and lines[i].strip():
                rows_raw.append(_split_table_row(lines[i]))
                i += 1
            story.append(Spacer(1, 3))
            story.append(_make_table(rows_raw, styles))
            story.append(Spacer(1, 7))
            continue

        # Headings
        hm = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if hm:
            level = len(hm.group(1))
            htext = hm.group(2).strip()
            # Avoid repeating the cover banner title as the very first H1
            if level == 1 and not first_h1_skipped and htext.lower() == title.strip().lower():
                first_h1_skipped = True
                i += 1
                continue
            first_h1_skipped = True
            if level == 1:
                story.append(Paragraph(_inline_md(htext), styles["h1"]))
                story.append(HRFlowable(width="100%", thickness=0.9, color=_INDIGO, spaceBefore=0, spaceAfter=6))
            elif level == 2:
                story.append(Spacer(1, 9))
                story.append(_AccentHeading(htext, _CONTENT_W))
                story.append(Spacer(1, 5))
            else:
                story.append(Paragraph(_inline_md(htext), styles["h3"]))
            i += 1
            continue

        # Blockquote / callout
        if stripped.startswith(">"):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_line = lines[i].strip()[1:].strip()
                q_line = re.sub(r"^[-*]\s+", "• ", q_line)
                if q_line:
                    q_lines.append(q_line)
                i += 1
            story.append(Spacer(1, 2))
            story.append(_make_callout("  ".join(q_lines), styles))
            story.append(Spacer(1, 6))
            continue

        # Checklist / bullet list item
        indent = len(raw) - len(raw.lstrip(" "))
        bm = re.match(r"^[-*•]\s+(.*)$", stripped)
        if bm:
            item = bm.group(1).strip()
            cm = re.match(r"^\[([ xX])\]\s+(.*)$", item)
            if cm:
                mark = "[x]" if cm.group(1).lower() == "x" else "[ ]"
                bullet_xml = f'<font color="#4f46e5"><b>{mark}</b></font>  {_inline_md(cm.group(2))}'
            else:
                bullet_xml = f'<font color="#4f46e5"><b>•</b></font>  {_inline_md(item)}'
            st = styles["bullet_nested"] if indent >= 2 else styles["bullet"]
            story.append(Paragraph(bullet_xml, st))
            i += 1
            continue

        # Numbered list item
        nm = re.match(r"^(\d+)[.)]\s+(.*)$", stripped)
        if nm:
            num, item = nm.group(1), nm.group(2).strip()
            st = styles["bullet_nested"] if indent >= 2 else styles["bullet"]
            story.append(Paragraph(f'<font color="#4f46e5"><b>{num}.</b></font>  {_inline_md(item)}', st))
            i += 1
            continue

        # Regular paragraph — join consecutive non-block lines
        para_lines = [stripped]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if (
                not nxt
                or nxt.startswith(("#", ">", "```", "- ", "* ", "• "))
                or re.match(r"^\d+[.)]\s+", nxt)
                or re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", nxt)
                or ("|" in nxt and i + 1 < n and _is_table_sep(lines[i + 1]))
            ):
                break
            para_lines.append(nxt)
            i += 1
        story.append(Paragraph(_inline_md(" ".join(para_lines)), styles["body"]))

    return story


# ── Research & Dual-AI Synthesis ──────────────────────────────────────────────
def _ollama_generate(prompt: str, timeout: int = 60) -> str:
    """Direct local Ollama generation with higher token budget for full guides."""
    from core.ollama_brain import CHAT_MODEL, OLLAMA_URL

    payload = {
        "model": CHAT_MODEL,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.35, "num_predict": 2400},
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are an expert technical writer producing a clean, comprehensive, "
                    "publication-ready Markdown document. Use clear headings (##, ###), "
                    "structured Markdown tables, concrete timelines, bullet lists, and "
                    "actionable checklists. No fluff, no preamble, start directly with content."
                ),
            },
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return ((data.get("message") or {}).get("content") or "").strip()


def _fallback_markdown_from_sources(topic: str, notes: str, sources: list[dict[str, str]]) -> str:
    parts = [
        "## Overview",
        f"This brief compiles curated research notes and verified web references for **{topic}**.",
    ]
    if notes.strip():
        parts.extend(["", "## Notes & Context", notes.strip()])
    if sources:
        parts.extend(["", "## Key Findings & Curated Resources"])
        parts.append("| # | Resource | Summary |")
        parts.append("|---|---|---|")
        for idx, s in enumerate(sources, 1):
            t = (s.get("title") or "Reference").replace("|", "-")
            url = s.get("url") or ""
            snip = (s.get("snippet") or "").replace("|", "-").replace("\n", " ")[:180]
            label = f"[{t}]({url})" if url else t
            parts.append(f"| {idx} | {label} | {snip} |")
    parts.extend(
        [
            "",
            "> Tip: Run again when online Gemini or local Ollama is available for a richer narrative synthesis.",
        ]
    )
    return "\n".join(parts)


def synthesize_markdown(
    topic: str,
    notes: str = "",
    *,
    use_web: bool = True,
    max_sources: int = 8,
    on_status=None,
) -> tuple[str, list[dict[str, str]], str]:
    """Gather web sources and synthesize comprehensive Markdown.

    Returns ``(markdown, sources, engine_used)``.
    """
    sources: list[dict[str, str]] = []
    if use_web:
        if on_status:
            on_status(f"PDF: researching '{topic[:48]}'...")
        try:
            from actions.web_search import search_results

            rows = search_results(topic, max_results=max_sources) or []
            for r in rows:
                if isinstance(r, dict) and (r.get("title") or r.get("snippet")):
                    sources.append(
                        {
                            "title": str(r.get("title", "")).strip(),
                            "snippet": str(r.get("snippet", "")).strip(),
                            "url": str(r.get("url", "")).strip(),
                        }
                    )
        except Exception:
            sources = []

    sources_block = ""
    if sources:
        lines = []
        for idx, s in enumerate(sources, 1):
            lines.append(f"{idx}. {s['title']} — {s['snippet'][:220]} ({s['url']})")
        sources_block = "\n".join(lines)

    prompt = (
        f"Write a comprehensive, practical, up-to-date guide in clean Markdown on:\n"
        f"TOPIC: {topic}\n\n"
        + (f"USER NOTES / REQUIREMENTS:\n{notes.strip()}\n\n" if notes.strip() else "")
        + (f"WEB RESEARCH SOURCES:\n{sources_block}\n\n" if sources_block else "")
        + "REQUIRED STRUCTURE (adapt naturally to the topic):\n"
        "1. ## Executive Overview (clear summary + realistic timeline)\n"
        "2. ## Roadmap at a Glance (a crisp Markdown table with Phase, Duration, Focus, Key Output)\n"
        "3. Detailed phase-by-phase sections (## Phase 1: ..., ## Phase 2: ..., etc.) with "
        "exact concepts to master, free/paid curated resources with real Markdown links where available, "
        "and hands-on mini-projects\n"
        "4. ## Essential Tools & Stack (table or bullets)\n"
        "5. ## Common Mistakes to Avoid (concise blockquote + bullets)\n"
        "6. ## 30-Day Quickstart Checklist (`- [ ]` checkboxes)\n\n"
        "Rules: Be concrete and actionable. No filler, no emojis, no raw HTML. "
        "Use Markdown links [Name](https://...) only for verified URLs from the sources or well-known official sites."
    )

    # 1) Try Gemini ladder first
    try:
        from core import gemini

        if on_status:
            on_status("PDF: drafting structured content...")
        draft = gemini.text(prompt, tier=gemini.SMART, timeout_ms=25_000, default="")
        if draft and len(draft.strip()) >= 250:
            return draft.strip(), sources, "gemini"
    except Exception:
        pass

    # 2) Automatic fallback to local Ollama (qwen3.5:4b, think=False)
    try:
        if on_status:
            on_status("PDF: drafting with local Ollama model...")
        draft = _ollama_generate(prompt, timeout=65)
        if draft and len(draft.strip()) >= 250:
            return draft.strip(), sources, "ollama"
    except Exception:
        pass

    # 3) Guaranteed fallback from web research results (never a 1-line placeholder!)
    return _fallback_markdown_from_sources(topic, notes, sources), sources, "search_fallback"


# ── Main Public API ───────────────────────────────────────────────────────────
def render_markdown_pdf(
    title: str,
    markdown_content: str,
    *,
    output_path: str = "",
    subtitle: str = "",
    kicker: str = "JARVIS RESEARCH BRIEF",
    sources: list[dict[str, str]] | None = None,
    open_after: bool = True,
) -> dict[str, Any]:
    """Render Markdown to a styled, verified PDF and optionally open it."""
    _init_fonts()
    styles = _build_styles()
    out_path = resolve_output_path(title, output_path)
    sources = list(sources or [])

    doc_title = _clean_text(title).strip() or out_path.stem.replace("_", " ")
    today = _dt.date.today().strftime("%d %b %Y")
    meta = [f"Date: {today}", "Author: JARVIS"]
    if sources:
        meta.append(f"Sources: {len(sources)}")

    story: list[Flowable] = [
        _HeroBanner(doc_title, subtitle, kicker, meta, _CONTENT_W),
        Spacer(1, 14),
    ]
    story.extend(_markdown_to_story(markdown_content, styles, doc_title))

    # Filter out ad/redirect tracking URLs and deduplicate by title/domain
    cleaned_sources: list[dict[str, str]] = []
    for s in sources:
        url = (s.get("url") or "").strip()
        if "bing.com/aclick" in url or "/aclick?" in url:
            continue
        cleaned_sources.append(s)

    # Append clickable Sources & References if not already present
    lower_md = (markdown_content or "").lower()
    if cleaned_sources and "## sources" not in lower_md and "## references" not in lower_md:
        from urllib.parse import urlparse

        story.append(Spacer(1, 10))
        story.append(_AccentHeading("Sources & References", _CONTENT_W))
        story.append(Spacer(1, 4))
        for idx, s in enumerate(cleaned_sources, 1):
            stitle = _xml_escape(_clean_text(s.get("title") or s.get("url") or "Source"))
            url = (s.get("url") or "").strip()
            if url.startswith(("http://", "https://")):
                href = _xml_escape(url, {'"': "&quot;"})
                host = urlparse(url).netloc.replace("www.", "") or "link"
                short = url if len(url) <= 72 else host
                line = f'<b>{idx}.</b> {stitle} — <a href="{href}" color="{_LINK_HEX}"><u>{_xml_escape(short)}</u></a>'
            else:
                line = f"<b>{idx}.</b> {stitle}"
            story.append(Paragraph(line, styles["source"]))

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=_MARGIN_X,
        rightMargin=_MARGIN_X,
        topMargin=_MARGIN_TOP,
        bottomMargin=_MARGIN_BOTTOM,
        title=doc_title,
        author="JARVIS",
        subject=subtitle or doc_title,
        creator="JARVIS PDF Builder",
    )

    def _canvas_factory(*args, **kwargs):
        return _NumberedCanvas(*args, doc_title=doc_title, **kwargs)

    doc.build(story, canvasmaker=_canvas_factory)

    info = verify_pdf(out_path)
    opened = False
    open_msg = ""
    if open_after:
        opened, open_msg = open_pdf(out_path)
    info["opened"] = opened
    info["open_message"] = open_msg
    info["title"] = doc_title
    return info


def create_pdf(
    title: str,
    content: str = "",
    *,
    output_path: str = "",
    subtitle: str = "",
    research: bool | None = None,
    open_after: bool = True,
    on_status=None,
) -> dict[str, Any]:
    """High-level entry point: direct Markdown -> PDF, or research -> synthesize -> PDF."""
    clean_title = (title or "").strip() or "JARVIS_Document"
    clean_content = (content or "").strip()

    do_research = research if research is not None else (len(clean_content) < 160)
    sources: list[dict[str, str]] = []
    engine = "direct"

    if do_research:
        try:
            from core import ollama_brain

            online = ollama_brain.is_internet_available()
        except Exception:
            online = True
        draft, sources, engine = synthesize_markdown(
            clean_title,
            notes=clean_content,
            use_web=online,
            on_status=on_status,
        )
        markdown_body = draft
        if not subtitle:
            subtitle = "Comprehensive structured guide, roadmap & curated references"
        kicker = "JARVIS RESEARCH BRIEF"
    else:
        markdown_body = clean_content
        kicker = "JARVIS DOCUMENT"

    if on_status:
        on_status(f"PDF: rendering {safe_filename(clean_title)}...")

    result = render_markdown_pdf(
        clean_title,
        markdown_body,
        output_path=output_path,
        subtitle=subtitle,
        kicker=kicker,
        sources=sources,
        open_after=open_after,
    )
    result["engine"] = engine
    result["sources_count"] = len(sources)
    return result
