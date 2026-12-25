"""gui/look.py — Mark 58: how the interface looks, and the pieces that draw it.

  * LOOK: the user's appearance choices (memory/config_manager "ui_look"),
    read once and changed live from the Appearance panel;
  * HudRoot: the window's ground — one cached picture behind everything:
    light, a pattern, guide circles round the core, and the lines that tie
    each panel to the core;
  * Dock / DockButton: the round buttons along the bottom;
  * AppearanceOverlay: the panel where all of this is chosen.

Everything here is paint only: no panel, button or signal elsewhere changes
because of it."""
from __future__ import annotations

import math
import random

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QPolygonF, QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
    QVBoxLayout, QWidget,
)

from gui.style import blend, px_font, with_alpha
from gui.theme import C, DEFAULT_UI_COLOR, qcol

try:
    from memory.config_manager import UI_LOOK_DEFAULTS, get_ui_look, save_ui_look
except Exception:                                    # pragma: no cover
    UI_LOOK_DEFAULTS = {}
    get_ui_look = lambda: {}                         # noqa: E731
    save_ui_look = lambda _d: None                   # noqa: E731


# One-click appearance presets. Each one sets an accent (written through the
# normal ui_color path) plus the ui_look keys that belong to the look.
LOOK_PRESETS = (
    {"id": "mark7", "name": "MARK VII", "accent": "#00d4ff",
     "look": {"panels": "hud", "backdrop": "aurora", "motion": "full",
              "glow": 82, "glass": 52, "parallax": True, "scanlines": True,
              "boot": True, "hud_chrome": True}},
    {"id": "ultron", "name": "ULTRON", "accent": "#ff3b5c",
     "look": {"panels": "hud", "backdrop": "hex", "motion": "full",
              "glow": 92, "glass": 42, "parallax": True, "scanlines": True,
              "boot": True, "hud_chrome": True}},
    {"id": "neural", "name": "NEURAL", "accent": "#a879ff",
     "look": {"panels": "hud", "backdrop": "circuit", "motion": "full",
              "glow": 78, "glass": 48, "parallax": True, "scanlines": True,
              "boot": True, "hud_chrome": True}},
    {"id": "matrix", "name": "MATRIX", "accent": "#00ffa3",
     "look": {"panels": "hud", "backdrop": "matrix", "motion": "full",
              "glow": 76, "glass": 55, "parallax": True, "scanlines": True,
              "boot": True, "hud_chrome": True}},
    {"id": "stealth", "name": "STEALTH", "accent": "#d8e6ee",
     "look": {"panels": "hud", "backdrop": "grid", "motion": "calm",
              "glow": 48, "glass": 82, "parallax": False, "scanlines": True,
              "boot": True, "hud_chrome": True}},
)


def preset_by_id(pid: str) -> dict | None:
    pid = str(pid or "").strip().lower()
    for p in LOOK_PRESETS:
        if p["id"] == pid or p["name"].lower() == pid:
            return p
    return None


class _Look(dict):
    """The appearance choices. A dict, read everywhere at paint time, so a
    change shows on the next frame without anything being rebuilt."""

    def __init__(self):
        super().__init__()
        self._listeners = []
        self.reload()

    def reload(self) -> None:
        try:
            self.update(get_ui_look())
        except Exception:
            self.update(UI_LOOK_DEFAULTS)

    def set(self, key: str, value) -> None:
        self[key] = value
        try:
            save_ui_look(dict(self))
        except Exception as e:                       # cosmetic: never fatal
            print(f"[Look] not saved: {e}")
        for fn in list(self._listeners):
            try:
                fn(key)
            except Exception as e:
                print(f"[Look] listener failed: {e}")

    def apply_many(self, values: dict) -> None:
        """Apply several look keys as one change: one save, then one
        notification per key so every listener repaints once."""
        if not values:
            return
        self.update(values)
        try:
            save_ui_look(dict(self))
        except Exception as e:
            print(f"[Look] not saved: {e}")
        for key in values:
            for fn in list(self._listeners):
                try:
                    fn(key)
                except Exception as e:
                    print(f"[Look] listener failed: {e}")

    def on_change(self, fn) -> None:
        self._listeners.append(fn)

    # read helpers
    @property
    def hud(self) -> bool:
        return self.get("panels", "hud") != "classic"

    @property
    def motion(self) -> float:
        return {"full": 1.0, "calm": 0.4, "off": 0.0}.get(self.get("motion", "full"), 1.0)

    @property
    def glow(self) -> float:
        return max(0.0, min(100, int(self.get("glow", 70)))) / 70.0

    @property
    def glass(self) -> float:
        return max(0.0, min(100, int(self.get("glass", 55)))) / 55.0

    def module_on(self, name: str) -> bool:
        return bool((self.get("modules") or {}).get(name, True))


LOOK = _Look()


# ── the ground behind everything ─────────────────────────────────────────────
class HudRoot(QWidget):
    """The window's central widget. Paints one cached picture; the panels on
    it are transparent, so it shows through them. Animated parts live in the
    HUD canvas, which copies its piece of this picture under itself."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pm: QPixmap | None = None
        self._key = None
        self._lines: list[list[QPointF]] = []
        self._core: tuple[float, float, float] | None = None

    def set_geometry_hints(self, lines, core) -> None:
        lines = [list(l) for l in (lines or [])]
        key = (tuple(tuple((round(q.x()), round(q.y())) for q in l) for l in lines),
               tuple(round(v) for v in core) if core else None)
        if key != getattr(self, "_hint_key", None):
            self._hint_key = key
            self._lines, self._core = lines, core
            self._key = None
            self.update()

    def picture(self) -> QPixmap:
        W, H = max(1, self.width()), max(1, self.height())
        dpr = self.devicePixelRatioF() or 1.0
        key = (W, H, dpr, C.PRI, C.BG, LOOK.get("backdrop"), LOOK.get("glow"),
               LOOK.hud, getattr(self, "_hint_key", None))
        if self._pm is None or self._key != key:
            self._pm = _render_ground(W, H, dpr, self._lines if LOOK.hud else [],
                                      self._core if LOOK.hud else None)
            self._key = key
        return self._pm

    def paintEvent(self, e):
        p = QPainter(self)
        if not p.isActive():
            return
        pm = self.picture()
        r = QRectF(e.rect())
        dpr = pm.devicePixelRatio()
        p.drawPixmap(r, pm, QRectF(r.x() * dpr, r.y() * dpr, r.width() * dpr, r.height() * dpr))
        p.end()


def _render_ground(W: int, H: int, dpr: float, lines, core) -> QPixmap:
    pm = QPixmap(int(W * dpr), int(H * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(qcol(C.BG))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = LOOK.glow
    ccx, ccy = (core[0], core[1]) if core else (W / 2, H * 0.45)

    # light: a wide, restrained glow where the core is, with a subtle cool
    # titanium sheen at the edges so the dark ground has depth, not flat black.
    lg = QRadialGradient(ccx, ccy, max(W, H) * 0.72)
    lg.setColorAt(0.0, blend(C.PRI, min(0.12, 0.065 * g)))
    lg.setColorAt(0.45, blend(C.PRI, min(0.045, 0.022 * g)))
    lg.setColorAt(1.0, qcol(C.BG))
    p.fillRect(QRectF(0, 0, W, H), QBrush(lg))
    sheen = QLinearGradient(0, 0, W, H)
    sheen.setColorAt(0.0, with_alpha(C.WHITE, 0.012))
    sheen.setColorAt(0.5, with_alpha(C.TEXT_MED, 0.004))
    sheen.setColorAt(1.0, with_alpha(C.PRI, 0.010))
    p.fillRect(QRectF(0, 0, W, H), QBrush(sheen))

    kind = LOOK.get("backdrop", "grid")
    if kind == "grid":
        # Clean velvety Sweep charcoal canvas — soft ambient light with a very
        # faint engineering dot lattice so the dark ground has scale and depth.
        p.setPen(Qt.PenStyle.NoPen)
        soft = QRadialGradient(ccx, ccy, max(W, H) * 0.55)
        soft.setColorAt(0.0, with_alpha(C.PRI, 0.065 * max(0.5, g)))
        soft.setColorAt(0.5, with_alpha(C.PRI, 0.018 * max(0.5, g)))
        soft.setColorAt(1.0, with_alpha(C.BG, 0.0))
        p.fillRect(QRectF(0, 0, W, H), QBrush(soft))
        step = 34.0
        p.setBrush(QBrush(with_alpha(C.PRI, 0.085 * max(0.5, g))))
        y = step * 0.5
        while y < H:
            x = step * 0.5
            while x < W:
                p.drawEllipse(QPointF(x, y), 1.0, 1.0)
                x += step
            y += step
    elif kind == "aurora":
        # Layered light curtains with slow, silky ribbon bands — cool polar
        # aurora in the palette's own accent colours.
        rnd = random.Random(707)
        for (fx, fy, fr, col, a) in ((0.20, 0.28, 0.66, C.PRI, 0.16),
                                     (0.82, 0.22, 0.58, C.ACC, 0.11),
                                     (0.64, 0.84, 0.70, C.PRI, 0.11),
                                     (0.08, 0.86, 0.48, C.ACC, 0.07)):
            ag = QRadialGradient(W * fx, H * fy, max(W, H) * fr)
            ag.setColorAt(0.0, with_alpha(col, a * max(0.45, min(1.4, g))))
            ag.setColorAt(0.55, with_alpha(col, a * 0.35 * max(0.45, min(1.4, g))))
            ag.setColorAt(1.0, with_alpha(col, 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(ag))
            p.drawRect(QRectF(0, 0, W, H))
        for band in range(5):
            base = H * (0.16 + band * 0.16) + rnd.uniform(-18, 18)
            amp = H * (0.045 + band * 0.012)
            ph = rnd.uniform(0, 6.28)
            path = QPainterPath()
            x = -20.0
            first = True
            while x <= W + 20:
                y = base + math.sin(x * 0.0045 + ph + band) * amp \
                    + math.sin(x * 0.011 + ph * 1.7) * amp * 0.35
                (path.moveTo if first else path.lineTo)(QPointF(x, y))
                first = False
                x += 18.0
            lg2 = QLinearGradient(0, base - amp * 2, 0, base + amp * 2)
            lg2.setColorAt(0.0, with_alpha(C.PRI, 0.0))
            lg2.setColorAt(0.5, with_alpha(C.ACC if band % 2 else C.PRI,
                                            (0.16 - band * 0.018) * max(0.5, g)))
            lg2.setColorAt(1.0, with_alpha(C.PRI, 0.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QBrush(lg2), 10.0 + band * 3.0))
            p.drawPath(path)
            p.setPen(QPen(QBrush(lg2), 1.2))
            p.drawPath(path)
    elif kind == "matrix":
        # Cool data-rain columns of glyphs, fading from bright heads into the
        # dark — classic command-centre texture, restrained for readability.
        rnd = random.Random(1337)
        glyphs = "01<>{}[]/|\\=+*#ABCDEFXYZ:._"
        col_step, row_step = 26.0, 19.0
        x = 12.0
        while x < W:
            head = rnd.randint(0, max(1, int(H / row_step)) + 2)
            length = rnd.randint(6, 20)
            col = C.PRI if rnd.random() < 0.35 else C.ACC2
            for k in range(length):
                row = head - k
                if row < 0:
                    continue
                y = row * row_step + 6
                if y > H:
                    continue
                t = 1.0 - k / float(length)
                a = (0.045 + 0.22 * t * t) * max(0.5, g)
                p.setFont(px_font(11, QFont.Weight.DemiBold if k == 0 else QFont.Weight.Normal,
                                  mono=True))
                p.setPen(QPen(with_alpha(col, min(0.62, a * (1.7 if k == 0 else 1.0)))))
                p.drawText(QRectF(x, y, col_step, row_step), Qt.AlignmentFlag.AlignCenter,
                           rnd.choice(glyphs))
            x += col_step * rnd.uniform(0.9, 1.6)
    elif kind == "circuit":
        # Sparse PCB-style traces on a snapped grid — nodes, pins and 45°/90°
        # runs that make the HUD feel like a live schematic.
        rnd = random.Random(9001)
        step = 26.0
        p.setBrush(Qt.BrushStyle.NoBrush)
        for _ in range(max(14, int(W * H / 14000))):
            x = round(rnd.uniform(0, W) / step) * step
            y = round(rnd.uniform(0, H) / step) * step
            pts = [QPointF(x, y)]
            dx, dy = rnd.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))
            for seg in range(rnd.randint(2, 5)):
                ln = rnd.randint(2, 9) * step
                x += dx * ln
                y += dy * ln
                pts.append(QPointF(x, y))
                if rnd.random() < 0.5:
                    dx, dy = 0, rnd.choice((-1, 1))
                else:
                    dx, dy = rnd.choice((-1, 1)), 0
            a = rnd.uniform(0.07, 0.19) * max(0.5, g)
            path = QPainterPath(pts[0])
            for q in pts[1:]:
                path.lineTo(q)
            p.setPen(QPen(with_alpha(C.PRI if rnd.random() < 0.75 else C.ACC, a), 1.0))
            p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(with_alpha(C.PRI, min(0.38, a * 2.8))))
            p.drawEllipse(pts[0], 2.0, 2.0)
            p.drawEllipse(pts[-1], 2.6, 2.6)
            p.setBrush(Qt.BrushStyle.NoBrush)
    elif kind == "hex":
        s = 20.0
        h = s * math.sqrt(3)
        p.setPen(QPen(with_alpha(C.PRI, 0.045), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        row = 0
        y = -h
        while y < H + h:
            x = -s * 1.5 + (s * 1.5 if row % 2 else 0)
            while x < W + s * 3:
                p.drawPolygon(QPolygonF([QPointF(x + s * math.cos(math.radians(a)),
                                                 y + s * math.sin(math.radians(a)))
                                         for a in range(0, 360, 60)]))
                x += s * 3
            y += h / 2
            row += 1
    elif kind == "stars":
        rnd = random.Random(58)
        p.setPen(Qt.PenStyle.NoPen)
        for _ in range(int(W * H / 2200)):
            x, y = rnd.uniform(0, W), rnd.uniform(0, H)
            a = rnd.uniform(0.08, 0.55)
            r = rnd.uniform(0.5, 1.4)
            c = C.WHITE if rnd.random() < 0.35 else C.PRI
            p.setBrush(QBrush(with_alpha(c, a)))
            p.drawEllipse(QPointF(x, y), r, r)

    # vignette: the pattern fades out toward the edges
    vg = QRadialGradient(ccx, ccy, max(W, H) * 0.75)
    vg.setColorAt(0.0, with_alpha(C.BG, 0.0))
    vg.setColorAt(0.55, with_alpha(C.BG, 0.25))
    vg.setColorAt(1.0, with_alpha(C.BG, 0.90))
    p.fillRect(QRectF(0, 0, W, H), QBrush(vg))

    if core:
        cx, cy, r = core
        # guide circles: the core's rings carried out across the screen
        for k, a, dash in ((1.32, 0.07, (2, 8)), (1.62, 0.045, (1, 11)), (2.05, 0.03, (1, 16))):
            pen = QPen(with_alpha(C.PRI, a), 1)
            pen.setDashPattern(list(dash))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), r * k, r * k)
        # cross-hair rules through the core, fading out
        for sgn in (-1, 1):
            hg = QLinearGradient(cx + sgn * r * 1.15, 0, cx + sgn * r * 2.3, 0)
            hg.setColorAt(0.0, with_alpha(C.PRI, 0.11))
            hg.setColorAt(1.0, with_alpha(C.PRI, 0.0))
            p.setPen(QPen(QBrush(hg), 1))
            p.drawLine(QLineF(cx + sgn * r * 1.15, cy, cx + sgn * r * 2.3, cy))

    # the lines from each panel to the core
    for line in lines:
        if len(line) < 2:
            continue
        path = QPainterPath(line[0])
        for q in line[1:]:
            path.lineTo(q)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(with_alpha(C.PRI, 0.07 * max(0.4, g)), 4))
        p.drawPath(path)
        p.setPen(QPen(with_alpha(C.PRI, 0.36), 1))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(C.PRI)))
        p.drawEllipse(line[0], 2.6, 2.6)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(with_alpha(C.PRI, 0.8), 1.2))
        p.drawEllipse(line[-1], 3.2, 3.2)
        # a short tick across every bend
        for q in line[1:-1]:
            p.setPen(QPen(with_alpha(C.PRI, 0.55), 1))
            p.drawEllipse(q, 1.4, 1.4)

    # Clean quiet edge margins (no heavy ruler ticks)
    p.end()
    return pm


def connector(node: QPointF, side: int, cx: float, cy: float, R: float) -> list[QPointF]:
    """The path from a panel's node to the core's outer ring: along the
    panel's header line, then a 45° run, then a short straight into the
    ring. side = -1 for a panel on the left, +1 on the right."""
    dy = max(-0.82 * R, min(0.82 * R, node.y() - cy))
    ex = cx + side * math.sqrt(max(0.0, R * R - dy * dy))
    ey = cy + dy
    p2 = QPointF(ex + side * 22, ey)
    run = abs(node.y() - ey)
    p1x = p2.x() + side * run
    if side < 0:
        p1x = max(node.x() + 6, p1x)
    else:
        p1x = min(node.x() - 6, p1x)
    return [QPointF(node), QPointF(p1x, node.y()), p2, QPointF(ex, ey)]


# ── the dock ─────────────────────────────────────────────────────────────────
class DockButton(QPushButton):
    """A round button with a word under it."""

    def __init__(self, kind: str, label: str, parent=None):
        super().__init__(parent)
        self._kind, self._label = kind, label
        self.setFixedSize(66, 52)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")

    def text(self) -> str:                               # noqa: D401
        return self._label

    def enterEvent(self, e):
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.update()

    def paintEvent(self, _):
        """Authentic macOS Control Center rounded-square dock tile."""
        from gui.widgets import paint_icon
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W = self.width()
        hot = self.underMouse()
        on = self.isChecked() or self.isDown()
        tile = QRectF(W / 2 - 17.0, 4.0, 34.0, 30.0)
        if on:
            p.setBrush(QBrush(qcol(C.PRI)))
            p.setPen(QPen(with_alpha(C.WHITE, 0.25), 1))
        elif hot:
            p.setBrush(QBrush(qcol(C.BAR_BG)))
            p.setPen(QPen(with_alpha(C.WHITE, 0.20), 1))
        else:
            p.setBrush(QBrush(qcol(C.PANEL2)))
            p.setPen(QPen(with_alpha(C.WHITE, 0.09), 1))
        p.drawRoundedRect(tile, 9.0, 9.0)
        icon_col = qcol(C.DARK if on else (C.WHITE if hot else C.TEXT))
        paint_icon(p, self._kind, QRectF(W / 2 - 8.0, 11.0, 16.0, 16.0), icon_col)
        p.setFont(px_font(8.5, QFont.Weight.DemiBold, spacing=0.2))
        p.setPen(QPen(qcol(C.TEXT if (on or hot) else C.TEXT_MED)))
        label = self._label.title() if self._label.isupper() and len(self._label) > 3 else self._label
        p.drawText(QRectF(0, 37, W, 14), Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class Dock(QWidget):
    """The window's foot: status on the left, the round buttons in the
    middle on a raised plate, the shortcuts on the right. Keeps
    StatusStrip's set_items / set_right, so code that fed the old footer
    feeds this one."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(62)
        self._items: list[tuple[str, str]] = []
        self._right = ""
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 8, 0, 2)
        self._row.setSpacing(2)
        self._row.addStretch(1)
        self._buttons: list[DockButton] = []

    def add_button(self, b: DockButton) -> DockButton:
        self._row.insertWidget(self._row.count(), b)
        self._buttons.append(b)
        return b

    def finish(self) -> None:
        self._row.addStretch(1)

    def set_items(self, items) -> None:
        items = [(str(a), str(b)) for a, b in items]
        if items != self._items:
            self._items = items
            self.update()

    def set_right(self, text: str) -> None:
        self._right = str(text or "")
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        if self._buttons:
            x0 = min(b.x() for b in self._buttons) - 14
            x1 = max(b.x() + b.width() for b in self._buttons) + 14
        else:
            x0 = x1 = W / 2
        # Subtle macOS Tahoe rounded dock frame (clean floating shelf)
        pill_rect = QRectF(x0 - 4.0, 3.0, max(48.0, x1 - x0 + 8.0), H - 6.0)
        p.setPen(QPen(with_alpha(C.WHITE, 0.14), 1))
        p.setBrush(QBrush(with_alpha(C.PANEL, 0.96)))
        p.drawRoundedRect(pill_rect, 15.0, 15.0)
        # Subtle top specular gleam
        p.setPen(QPen(with_alpha(C.WHITE, 0.16), 1))
        p.drawLine(QLineF(x0 + 22, 6.0, x1 - 22, 6.0))
        # status on the left, shortcuts on the right
        p.setFont(px_font(9.5, QFont.Weight.DemiBold, spacing=0.5))
        fm = p.fontMetrics()
        ty = H / 2.0
        x = 18.0
        for label, colour in self._items:
            w = fm.horizontalAdvance(label)
            if x + w + 12 > x0 - 20:
                break
            c = getattr(C, colour, None) if not colour.startswith("#") else colour
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(c or C.GREEN)))
            p.drawEllipse(QPointF(x + 3, ty), 2.8, 2.8)
            p.setPen(QPen(qcol(C.TEXT_MED)))
            p.drawText(QRectF(x + 11, ty - 8, w + 4, 16), Qt.AlignmentFlag.AlignVCenter, label)
            x += w + 28
        room = W - (x1 + 24) - 18
        if room > 40:
            p.setPen(QPen(qcol(C.TEXT_DIM)))
            p.drawText(QRectF(x1 + 24, ty - 8, room, 16),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       fm.elidedText(self._right, Qt.TextElideMode.ElideLeft, int(room)))
        p.end()


# ── the Appearance panel ─────────────────────────────────────────────────────
ACCENTS = (("CYAN", "#00d4ff"), ("ICE", "#8fe3ff"), ("EMERALD", "#00ffa3"),
           ("GOLD", "#ffc233"), ("CRIMSON", "#ff3b5c"), ("VIOLET", "#a879ff"),
           ("WHITE", "#d8e6ee"))


class _Seg(QWidget):
    """A row of equal buttons, one of them chosen."""
    picked = pyqtSignal(str)

    def __init__(self, options, current: str, parent=None):
        super().__init__(parent)
        self._btns = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for value, label in options:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            many = len(options) > 5
            b.setFont(px_font(8 if many else 10, QFont.Weight.Medium,
                              spacing=0.3 if many else 0.8))
            b.clicked.connect(lambda _c=False, v=value: self.choose(v, emit=True))
            row.addWidget(b, 1)
            self._btns[value] = b
        self.choose(current)

    def choose(self, value: str, emit: bool = False) -> None:
        for v, b in self._btns.items():
            on = v == value
            b.setChecked(on)
            b.setStyleSheet(
                f"QPushButton {{ background: {C.PRI_GHO if on else 'transparent'};"
                f" color: {C.WHITE if on else C.TEXT_DIM};"
                f" border: 1px solid {C.PRI if on else C.BORDER_A}; border-radius: 0px; }}"
                f"QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI}; }}")
        if emit:
            self.picked.emit(value)


class _Swatch(QPushButton):
    def __init__(self, name: str, hex_: str, parent=None):
        super().__init__(parent)
        self.hex, self.name = hex_, name
        self.setFixedSize(30, 30)
        self.setToolTip(name.title())
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")
        self.on = False

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(self.hex)
        g = QRadialGradient(15, 15, 13)
        g.setColorAt(0.0, c)
        g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 60))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(QPointF(15, 15), 9, 9)
        if self.on or self.underMouse():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(C.WHITE) if self.on else c, 1.5))
            p.drawEllipse(QPointF(15, 15), 13, 13)
        p.end()


class AppearanceOverlay(QFrame):
    """Every choice about the look, applied as it is made and saved."""
    look_changed = pyqtSignal(str)        # a LOOK key
    centre_picked = pyqtSignal(str)       # hud_style
    accent_picked = pyqtSignal(str)       # "#rrggbb"
    custom_colour = pyqtSignal()          # open the colour wheel
    closed = pyqtSignal()

    def __init__(self, centre: str, accent: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AppearanceOverlay")
        self.setStyleSheet(f"#AppearanceOverlay {{ background: {C.BG}; border: 1px solid {C.BORDER_B};"
                           f" border-radius: 0px; }}")
        self.setFixedWidth(540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel("APPEARANCE")
        t.setFont(px_font(14, QFont.Weight.Medium, spacing=2.2))
        t.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        head.addWidget(t)
        head.addStretch()
        x = QPushButton("DONE")
        x.setFixedSize(80, 28)
        x.setCursor(Qt.CursorShape.PointingHandCursor)
        x.setFont(px_font(10, QFont.Weight.DemiBold, spacing=1.4))
        x.setStyleSheet(f"QPushButton {{ color: {C.BG}; background: {C.PRI}; border: none; }}"
                        f"QPushButton:hover {{ background: {C.WHITE}; }}")
        x.clicked.connect(self._close)
        head.addWidget(x)
        lay.addLayout(head)
        sub = QLabel("Changes show at once and are kept.")
        sub.setFont(px_font(10))
        sub.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(sub)

        # Everything below the title scrolls, so the panel fits any window.
        from PyQt6.QtWidgets import QScrollArea
        from gui.style import scroll_css
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 8, 0)
        bl.setSpacing(10)

        # One-click looks: each preset sets the accent plus the backdrop/glow/
        # glass/motion keys so the whole HUD changes character in one tap.
        pre_lbl = QLabel("PRESETS")
        pre_lbl.setFont(px_font(10, QFont.Weight.DemiBold, spacing=1.8))
        pre_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        bl.addWidget(pre_lbl)
        pre_row = QHBoxLayout()
        pre_row.setSpacing(5)
        for pr in LOOK_PRESETS:
            pb = QPushButton(pr["name"])
            pb.setFixedHeight(30)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            pb.setFont(px_font(8, QFont.Weight.DemiBold, spacing=1.0))
            pcol = QColor(pr["accent"])
            act = (str(accent or "").lower() == pr["accent"].lower()
                   and str(LOOK.get("backdrop", "")) == pr["look"].get("backdrop"))
            pb.setStyleSheet(
                f"QPushButton {{ color: {pr['accent'] if not act else C.BG};"
                f" background: {pr['accent'] if act else 'transparent'};"
                f" border: 1px solid {pr['accent']}; padding: 0 4px; }}"
                f"QPushButton:hover {{ background: {pr['accent']}; color: {C.BG}; }}")
            pb.setToolTip(f"{pr['name']} — accent + {pr['look'].get('backdrop', 'grid')} backdrop, "
                          f"glow {pr['look'].get('glow', 70)}%")
            pb.clicked.connect(lambda _c=False, p=pr: self._apply_preset(p))
            pre_row.addWidget(pb, 1)
        bl.addLayout(pre_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        rowi = [0]

        def row(label: str, w: QWidget):
            lb = QLabel(label)
            lb.setFont(px_font(10, QFont.Weight.DemiBold, spacing=1.8))
            lb.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            grid.addWidget(lb, rowi[0], 0, Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(w, rowi[0], 1)
            rowi[0] += 1

        self._centre = _Seg((("orb", "3D ORB"), ("deck", "ARC CORE"),
                             ("core", "REACTOR"), ("face", "FACE")), centre)
        self._centre.picked.connect(self.centre_picked.emit)
        row("CENTRE", self._centre)

        sw_box = QWidget()
        sw = QHBoxLayout(sw_box)
        sw.setContentsMargins(0, 0, 0, 0)
        sw.setSpacing(2)
        self._swatches = []
        for name, hx in ACCENTS:
            s = _Swatch(name, hx)
            s.clicked.connect(lambda _c=False, h=hx: self._pick_accent(h))
            sw.addWidget(s)
            self._swatches.append(s)
        more = QPushButton("CUSTOM…")
        more.setFixedHeight(26)
        more.setCursor(Qt.CursorShape.PointingHandCursor)
        more.setFont(px_font(9, QFont.Weight.DemiBold, spacing=1.2))
        more.setStyleSheet(f"QPushButton {{ color: {C.TEXT_DIM}; background: transparent;"
                           f" border: 1px solid {C.BORDER_A}; padding: 0 8px; }}"
                           f"QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI}; }}")
        more.clicked.connect(self.custom_colour.emit)
        sw.addStretch()
        sw.addWidget(more)
        row("COLOUR", sw_box)
        self._mark_accent(accent)

        def seg(key, options, label):
            s = _Seg(options, LOOK.get(key))
            s.picked.connect(lambda v, k=key: self._set(k, v))
            row(label, s)
            return s

        seg("panels", (("hud", "HUD"), ("classic", "CLASSIC")), "PANELS")
        seg("backdrop", (("grid", "GRID"), ("hex", "HEX"), ("stars", "STARS"),
                         ("aurora", "AURORA"), ("matrix", "MATRIX"),
                         ("circuit", "CIRCUIT"), ("plain", "PLAIN")),
            "BACKGROUND")
        seg("motion", (("full", "FULL"), ("calm", "CALM"), ("off", "STILL")), "MOTION")

        def slider(key, label):
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(0, 100)
            s.setValue(int(LOOK.get(key, 50)))
            s.setStyleSheet(
                f"QSlider::groove:horizontal {{ height: 2px; background: {C.BORDER_A}; }}"
                f"QSlider::sub-page:horizontal {{ background: {C.PRI}; }}"
                f"QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -6px 0;"
                f" background: {C.BG}; border: 2px solid {C.PRI}; border-radius: 7px; }}")
            s.valueChanged.connect(lambda v, k=key: self._set(k, int(v), save=False))
            s.sliderReleased.connect(lambda k=key, w=s: self._set(k, int(w.value())))
            row(label, s)
            return s

        slider("glow", "GLOW")
        slider("glass", "PANEL GLASS")

        def toggles(pairs, label, getter, setter):
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)
            for key, text in pairs:
                b = QPushButton(text)
                b.setCheckable(True)
                b.setChecked(getter(key))
                b.setFixedHeight(28)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                b.setFont(px_font(9, QFont.Weight.DemiBold, spacing=1.0))

                def paint(btn=b):
                    on = btn.isChecked()
                    btn.setStyleSheet(
                        f"QPushButton {{ background: {C.PRI_GHO if on else 'transparent'};"
                        f" color: {C.WHITE if on else C.TEXT_DIM};"
                        f" border: 1px solid {C.PRI if on else C.BORDER_A}; }}"
                        f"QPushButton:hover {{ border-color: {C.PRI}; }}")
                paint()
                b.toggled.connect(lambda on, k=key, fn=paint: (fn(), setter(k, on)))
                h.addWidget(b, 1)
            row(label, box)

        toggles((("parallax", "PARALLAX"), ("scanlines", "SCANLINES"),
                 ("boot", "START-UP"), ("hud_chrome", "HUD FRAME")),
                "EFFECTS", lambda k: bool(LOOK.get(k, True)), self._set)
        toggles((("systems", "SYSTEMS"), ("windows", "APPS"), ("network", "NETWORK"),
                 ("status", "STATUS"), ("tasks", "TASKS")),
                "PANELS SHOWN", LOOK.module_on, self._set_module)
        bl.addLayout(grid)

        foot = QHBoxLayout()
        reset = QPushButton("RESET TO DEFAULT")
        reset.setFixedHeight(26)
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.setFont(px_font(9, QFont.Weight.DemiBold, spacing=1.2))
        reset.setStyleSheet(f"QPushButton {{ color: {C.TEXT_DIM}; background: transparent;"
                            f" border: none; text-align: left; }}"
                            f"QPushButton:hover {{ color: {C.WHITE}; }}")
        reset.clicked.connect(self._reset)
        foot.addWidget(reset)
        foot.addStretch()
        bl.addLayout(foot)
        bl.addStretch()
        sc = QScrollArea()
        sc.setWidget(body)
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setStyleSheet("QScrollArea { background: transparent; border: none; }" + scroll_css())
        sc.viewport().setStyleSheet("background: transparent;")
        lay.addWidget(sc, 1)

    def sizeHint(self):
        from PyQt6.QtCore import QSize
        return QSize(540, 700)

    def _apply_preset(self, preset: dict) -> None:
        """Apply an entire look in one tap, then rebuild the panel so every
        control shows the preset's values."""
        LOOK.apply_many(dict(preset.get("look") or {}))
        self.accent_picked.emit(str(preset.get("accent") or DEFAULT_UI_COLOR))
        self.look_changed.emit("*")
        self._close(rebuild=True)

    def _set(self, key: str, value, save: bool = True) -> None:
        if save:
            LOOK.set(key, value)
        else:
            LOOK[key] = value
            for fn in list(LOOK._listeners):
                try:
                    fn(key)
                except Exception:
                    pass
        self.look_changed.emit(key)

    def _set_module(self, name: str, on: bool) -> None:
        mods = dict(LOOK.get("modules") or {})
        mods[name] = bool(on)
        self._set("modules", mods)

    def _pick_accent(self, hx: str) -> None:
        self._mark_accent(hx)
        self.accent_picked.emit(hx)

    def _mark_accent(self, hx: str) -> None:
        for s in self._swatches:
            s.on = s.hex.lower() == str(hx or "").lower()
            s.update()

    def _reset(self) -> None:
        for k, v in UI_LOOK_DEFAULTS.items():
            LOOK[k] = dict(v) if isinstance(v, dict) else v
        LOOK.set("panels", LOOK["panels"])
        self.centre_picked.emit("orb")
        self.accent_picked.emit(DEFAULT_UI_COLOR)
        self.look_changed.emit("*")
        self._close(rebuild=True)

    def _close(self, rebuild: bool = False) -> None:
        self.setProperty("reopen", bool(rebuild))
        self.hide()
        self.closed.emit()
        self.deleteLater()
