"""gui/style.py — the JARVIS look: type, colour mixing, shapes, button styles.

Everything visual that more than one panel needs lives here, so the HUD has
one voice instead of forty slightly different ones.

Type. No font files ship with the app, and none are downloaded: each role
names a list of families and Qt takes the first one the system has. Windows
has Bahnschrift, a DIN-style face that suits a HUD; macOS and Linux fall
through to their own sans. Numbers use a monospace so they do not jitter
while they change.

Colour. Stylesheets only ever use the palette's own hex values, because the
live re-theme (theme.retheme_all_widgets) works by replacing those exact
strings. Anything mixed or translucent is painted, and painting reads the
palette at paint time, so it re-themes for free.
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QFont, QPolygonF

from gui.theme import C

import sys

if sys.platform == "darwin":
    DISPLAY_FAMILIES = [".AppleSystemUIFont", "Avenir Next", "Helvetica Neue"]
    MONO_FAMILIES = ["Menlo"]
    DISPLAY_CSS = "'.AppleSystemUIFont', 'Avenir Next', 'Helvetica Neue', sans-serif"
    MONO_CSS = "'Menlo', monospace"
elif sys.platform == "win32":
    DISPLAY_FAMILIES = ["Bahnschrift", "Segoe UI", "Helvetica Neue", "Noto Sans"]
    MONO_FAMILIES = ["Cascadia Mono", "Consolas", "DejaVu Sans Mono"]
    DISPLAY_CSS = ("'Bahnschrift', 'Segoe UI', 'Helvetica Neue', "
                   "'Noto Sans', sans-serif")
    MONO_CSS = "'Cascadia Mono', 'Consolas', 'DejaVu Sans Mono', monospace"
else:
    DISPLAY_FAMILIES = ["Noto Sans", "DejaVu Sans", "Helvetica Neue"]
    MONO_FAMILIES = ["DejaVu Sans Mono", "Courier New"]
    DISPLAY_CSS = "'Noto Sans', 'DejaVu Sans', 'Helvetica Neue', sans-serif"
    MONO_CSS = "'DejaVu Sans Mono', 'Courier New', monospace"


def _apply_weight(f: QFont, weight) -> None:
    if weight is None:
        return
    try:
        if int(getattr(weight, "value", weight)) < 0:
            return
    except (TypeError, ValueError):
        return
    f.setWeight(weight)


def hud_font(size: float, weight=None, italic: bool = False) -> QFont:
    """The display face at a point size — the drop-in for the old
    QFont("Courier New", size, weight). One point larger, because Courier
    New's letters are wide and light and the same size reads bigger."""
    f = QFont()
    f.setFamilies(DISPLAY_FAMILIES)
    f.setPointSizeF(float(size) + 1.0)
    _apply_weight(f, weight)
    f.setItalic(bool(italic))
    return f


def mono_font(size: float, weight=None) -> QFont:
    """A monospace at a point size, for keys, codes and columns of figures."""
    f = QFont()
    f.setFamilies(MONO_FAMILIES)
    f.setPointSizeF(float(size))
    _apply_weight(f, weight)
    return f


def px_font(px: float, weight=QFont.Weight.Normal, mono: bool = False,
            spacing: float = 0.0) -> QFont:
    """A face at a pixel size, for painted widgets that lay text out by pixel."""
    f = QFont()
    f.setFamilies(MONO_FAMILIES if mono else DISPLAY_FAMILIES)
    f.setPixelSize(max(1, int(px)))
    _apply_weight(f, weight)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, float(spacing))
    return f


def blend(col, a: float, base=None) -> QColor:
    """`col` mixed onto the background (or `base`) by `a` — opaque, so it is
    drawn on the raster engine's fast path."""
    col, bg = QColor(col), QColor(base if base is not None else C.BG)
    k = max(0.0, min(1.0, float(a)))
    return QColor(int(bg.red() + (col.red() - bg.red()) * k),
                  int(bg.green() + (col.green() - bg.green()) * k),
                  int(bg.blue() + (col.blue() - bg.blue()) * k))


def with_alpha(col, a: float) -> QColor:
    c = QColor(col)
    c.setAlphaF(max(0.0, min(1.0, float(a))))
    return c


def chamfer(r: QRectF, cut: float, corners=("tl", "br")) -> QPolygonF:
    """A rectangle with the named corners cut at 45° — the HUD's panel shape."""
    x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
    pts = [QPointF(x0 + cut, y0)] if "tl" in corners else [QPointF(x0, y0)]
    pts += ([QPointF(x1 - cut, y0), QPointF(x1, y0 + cut)] if "tr" in corners
            else [QPointF(x1, y0)])
    pts += ([QPointF(x1, y1 - cut), QPointF(x1 - cut, y1)] if "br" in corners
            else [QPointF(x1, y1)])
    pts += ([QPointF(x0 + cut, y1), QPointF(x0, y1 - cut)] if "bl" in corners
            else [QPointF(x0, y1)])
    if "tl" in corners:
        pts.append(QPointF(x0, y0 + cut))
    return QPolygonF(pts)


def btn_css(kind: str = "dim", align: str = "left") -> str:
    """Stylesheet for Sweep-inspired macOS tactile pill buttons.

    kind: "primary" (soft periwinkle pill with dark ink), "dim" / "off"
    (elevated charcoal row), "on" (emerald active pill), "choice" (neutral)."""
    pad = "padding: 0 13px;" if align == "left" else "padding: 0 10px;"
    base = f"text-align: {align}; {pad} border-radius: 10px;"
    if kind == "primary":
        return f"""
            QPushButton {{ background: {C.ACC}; color: {C.DARK};
                border: 1px solid {C.ACC2}; font-weight: 600; {base} }}
            QPushButton:hover {{ background: {C.ACC2}; color: {C.DARK};
                border-color: {C.WHITE}; }}
            QPushButton:disabled {{ background: {C.PANEL2}; color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}"""
    if kind == "on":
        return f"""
            QPushButton {{ background: {C.PANEL2}; color: {C.GREEN};
                border: 1px solid {C.GREEN_D}; font-weight: 600; {base} }}
            QPushButton:hover {{ background: {C.BAR_BG}; border-color: {C.GREEN}; color: {C.WHITE}; }}
            QPushButton:disabled {{ color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}"""
    if kind == "choice":
        return f"""
            QPushButton {{ background: {C.PANEL2}; color: {C.TEXT};
                border: 1px solid {C.BORDER_A}; {base} }}
            QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI}; background: {C.BAR_BG}; }}"""
    # "dim" and "off" — tactile elevated charcoal button, always crisp & readable
    return f"""
        QPushButton {{ background: {C.PANEL2}; color: {C.TEXT if kind == 'dim' else C.TEXT_MED};
            border: 1px solid {C.BORDER}; {base} }}
        QPushButton:hover {{ color: {C.WHITE}; border-color: {C.BORDER_A};
            background: {C.BAR_BG}; }}
        QPushButton:disabled {{ color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}"""


def scroll_css() -> str:
    return f"""
        QScrollBar:vertical {{ background: transparent; width: 5px; border: none; margin: 4px 1px; }}
        QScrollBar::handle:vertical {{ background: {C.BORDER_A}; border-radius: 2px; min-height: 24px; }}
        QScrollBar::handle:vertical:hover {{ background: {C.TEXT_DIM}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; border: none; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        QScrollBar:horizontal {{ height: 0; }}"""
