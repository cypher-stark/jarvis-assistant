"""gui/orb_window.py — native always-on-top 3D Orb HUD for the desktop.

The standalone browser orb at /orb was removed; the 3D orb lives inside the
native desktop HUD (/orb-hud is embedded by the Qt HUD). This is its desktop
companion, living in the same Qt process as the main HUD. It needs no browser,
no passcode and no extra dependency: the sphere is real 3-D geometry projected
with numpy and painted with QPainter, so it re-themes, stays frameless and
always-on-top, and reacts to JARVIS's live state and audio level.

A QWebSocket to the local dashboard keeps it in sync with the browser orb and
with JARVIS's conversation; commands typed here go through the same /api/command
queue as a phone or browser command.
"""
from __future__ import annotations

import json
import math
from urllib.parse import urlencode

import numpy as np
from PyQt6.QtCore import (
    QLineF, QPoint, QPointF, QRectF, Qt, QTimer, QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QMouseEvent, QPainter, QPen, QRadialGradient,
)
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PyQt6.QtWebSockets import QWebSocket
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from gui.style import hud_font, mono_font

_AMBER = QColor("#ffaa30")
_HOT = QColor("#ffcc66")
_DIM = QColor("#884400")
_BG = QColor("#050301")
_GREEN = QColor("#22c55e")


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])


def _rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


class OrbCanvas(QWidget):
    """Molten-orange wireframe sphere, projected from real 3-D points."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(280, 280)
        self.state = "ACTIVE"
        self.level = 0.0
        self._t = 0.0
        self._drag_dx = 0.0
        self._drag_dy = 0.0

        # Precompute the wireframe once — only rotations happen per frame.
        self._lat_lines = []
        n = 72
        ang = np.linspace(0.0, 2 * math.pi, n, endpoint=False)
        for k in range(-7, 8):
            lat = (k / 7.5) * (math.pi / 2) * 0.96
            r = math.cos(lat)
            pts = np.vstack([r * np.cos(ang), np.full(n, math.sin(lat)), r * np.sin(ang)])
            self._lat_lines.append(pts)
        self._mer_lines = []
        lat_a = np.linspace(-math.pi / 2, math.pi / 2, 48)
        for k in range(12):
            lon = (k / 12) * math.pi
            pts = np.vstack([
                np.cos(lat_a) * math.cos(lon),
                np.sin(lat_a),
                np.cos(lat_a) * np.sin(lon),
            ])
            self._mer_lines.append(pts)

        rng = np.random.default_rng(58)
        self._debris = np.column_stack([
            rng.uniform(1.25, 2.5, 64),            # radius
            rng.uniform(0.0, 2 * math.pi, 64),     # phase
            rng.uniform(-1.1, 1.1, 64),            # height
            rng.uniform(0.25, 1.1, 64),            # speed
            rng.uniform(0.6, 2.4, 64),             # size
        ])

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._step)
        self._timer.start()

    def _step(self):
        self._t += 0.033
        self.update()

    def nudge(self, dx: float, dy: float) -> None:
        self._drag_dx += dx * 0.008
        self._drag_dy += dy * 0.008

    def reset_view(self) -> None:
        self._drag_dx = self._drag_dy = 0.0

    def _project(self, pts: np.ndarray, cx: float, cy: float, r: float):
        """Rotate, then project with mild perspective; returns (x, y, depth)."""
        ry = _rot_y(self._t * 0.28 + self._drag_dx)
        rx = _rot_x(0.32 + math.sin(self._t * 0.13) * 0.12 + self._drag_dy)
        P = rx @ ry @ pts
        d = 4.4 / (4.4 - P[2])
        return cx + P[0] * r * d, cy + P[1] * r * d, P[2]

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(QRectF(0, 0, W, H), _BG)

        cx, cy = W / 2.0, H / 2.0
        r = min(W, H) * 0.28
        s = str(self.state).upper()
        boost = 2.2 if s in ("THINKING", "PROCESSING") else 1.5 if s == "SPEAKING" else 0.35 if s in ("SLEEPING", "LOCKED") else 1.0
        lvl = max(0.0, min(1.0, self.level))
        pulse = 1.0 + lvl * 0.55 + 0.04 * math.sin(self._t * 4.0)

        # Ambient glow
        glow_r = r * (2.2 + lvl * 0.7)
        g = QRadialGradient(cx, cy, glow_r)
        g.setColorAt(0.0, QColor(255, 145, 20, int(58 + lvl * 55)))
        g.setColorAt(0.45, QColor(255, 90, 0, int(18 + lvl * 22)))
        g.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(QPointF(cx, cy), glow_r, glow_r)

        # Core sphere
        core_r = r * 0.42 * pulse
        cg = QRadialGradient(cx, cy, core_r)
        cg.setColorAt(0.0, QColor(255, 225, 150, int(160 + lvl * 80)))
        cg.setColorAt(0.35, QColor(255, 140, 25, int(70 + lvl * 55)))
        cg.setColorAt(1.0, QColor(255, 90, 0, 0))
        p.setBrush(QBrush(cg))
        p.drawEllipse(QPointF(cx, cy), core_r, core_r)

        def draw_lines(lines, base_alpha, width):
            for pts in lines:
                X, Y, Z = self._project(pts, cx, cy, r)
                for i in range(len(X) - 1):
                    depth = (Z[i] + Z[i + 1]) * 0.5
                    front = depth >= 0
                    a = base_alpha * (1.0 if front else 0.34)
                    col = QColor(_HOT if front else _DIM)
                    col.setAlphaF(min(1.0, a + (lvl * 0.18 if front else 0.0)))
                    p.setPen(QPen(col, width * (1.25 if front else 0.8)))
                    p.drawLine(QLineF(float(X[i]), float(Y[i]), float(X[i + 1]), float(Y[i + 1])))

        # Outer wireframe shell
        draw_lines(self._lat_lines, 0.52 * boost, 0.95)
        draw_lines(self._mer_lines, 0.34 * boost, 0.8)

        # Inner counter-rotating shell
        self._t *= 1.0  # keep phase; inner drawn via scaled radii
        inner = [pts * 0.72 for pts in self._lat_lines[::2]]
        draw_lines(inner, 0.26 * boost, 0.7)

        # Sweeping equator scan ring
        sy = math.sin(self._t * 0.9) * r
        sw = math.sqrt(max(0.0, r * r - sy * sy))
        if sw > 2:
            col = QColor(_AMBER)
            col.setAlphaF(0.24)
            p.setPen(QPen(col, 1.2))
            p.drawEllipse(QPointF(cx, cy + sy), sw, sw * 0.16)

        # Orbiting debris motes
        phase = self._t * boost
        for rad, ph, y, sp, sz in self._debris:
            a = phase * sp + ph
            x = cx + math.cos(a) * rad * r * 0.62
            yy = cy + (y + math.sin(a * 0.7) * 0.25) * r * 0.9
            depth = math.sin(a)
            col = QColor(_HOT if depth >= 0 else _AMBER)
            col.setAlphaF(0.25 + 0.55 * max(0.0, depth))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(col))
            p.drawEllipse(QPointF(x, yy), sz * (0.8 + lvl), sz * (0.8 + lvl))

        # Outer reticle ticks
        p.setPen(QPen(QColor(255, 170, 48, 80), 1.0))
        for k in range(36):
            a = k * math.pi / 18.0
            r0 = r * 1.48
            r1 = r0 + (5 if k % 3 == 0 else 2)
            p.drawLine(QLineF(
                cx + math.cos(a) * r0, cy + math.sin(a) * r0,
                cx + math.cos(a) * r1, cy + math.sin(a) * r1,
            ))
        p.end()


class FloatingOrbWindow(QWidget):
    """Frameless, always-on-top desktop 3D Orb with command bar and live sync."""

    orb_command = pyqtSignal(str)

    def __init__(self, token: str = "", base_url: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("J.A.R.V.I.S. · 3D ORB")
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(420, 540)
        self._drag_pos: QPoint | None = None
        self._token = token
        self._base_url = (base_url or "http://127.0.0.1:8000").rstrip("/")
        self._ws: QWebSocket | None = None
        self._net = QNetworkAccessManager(self)
        self._retries = 0
        self._closed = False
        self._muted = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(0)

        # Header (drag handle)
        hdr = QWidget(self)
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(10, 6, 10, 6)
        title = QLabel("J.A.R.V.I.S.  ·  3D ORB")
        title.setFont(hud_font(9, QFont.Weight.Bold))
        title.setStyleSheet("color: #ffaa30; background: transparent;")
        self._status = QLabel("LINKING")
        self._status.setFont(mono_font(8))
        self._status.setStyleSheet("color: rgba(255,170,48,0.65); background: transparent;")
        hl.addWidget(title)
        hl.addStretch()
        hl.addWidget(self._status)
        for label, tip, cb in (
            ("WEB", "Open full WebGL orb in browser", self._open_web),
            ("RESET", "Reset orb view", self._reset_view),
            ("✕", "Close", self.close),
        ):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.setFixedHeight(20)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { color:#ffaa30; background:transparent; "
                "border:1px solid rgba(255,170,48,0.35); font:8px 'SF Mono',Menlo,monospace; "
                "padding:1px 6px; } QPushButton:hover { border-color:#ffaa30; }"
            )
            b.clicked.connect(cb)
            hl.addWidget(b)
        lay.addWidget(hdr)

        self.canvas = OrbCanvas(self)
        lay.addWidget(self.canvas, stretch=1)

        self._feed = QLabel("J.A.R.V.I.S. 3D Core ready.")
        self._feed.setFont(mono_font(8))
        self._feed.setWordWrap(True)
        self._feed.setStyleSheet("color: rgba(255,222,160,0.82); background: transparent; padding:2px 6px;")
        lay.addWidget(self._feed)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 4, 0, 0)
        bar.setSpacing(4)
        self._input = QLineEdit(self)
        self._input.setPlaceholderText("COMMAND JARVIS…")
        self._input.setFont(mono_font(9))
        self._input.setStyleSheet(
            "QLineEdit { color:#ffe5b2; background:rgba(255,140,20,0.06); "
            "border:1px solid rgba(255,170,48,0.35); padding:6px 8px; }"
        )
        self._input.returnPressed.connect(self._send)
        bar.addWidget(self._input, stretch=1)
        btn_style = (
            "QPushButton { color:#ffaa30; background:rgba(255,140,20,0.06); "
            "border:1px solid rgba(255,170,48,0.35); padding:0 6px; } "
            "QPushButton:hover, QPushButton:pressed { border-color:#ffaa30; "
            "background:rgba(255,140,20,0.18); }"
        )
        self._ptt_btn = QPushButton("● PTT")
        self._ptt_btn.setToolTip("Hold to talk through JARVIS's desktop microphone")
        self._ptt_btn.setFixedHeight(28)
        self._ptt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ptt_btn.setFont(mono_font(8))
        self._ptt_btn.setStyleSheet(btn_style)
        self._ptt_btn.pressed.connect(lambda: self._hud_action("ptt_start"))
        self._ptt_btn.released.connect(lambda: self._hud_action("ptt_end"))
        bar.addWidget(self._ptt_btn)
        for label, action, tip in (
            ("WAKE", "wake", "Wake JARVIS (same as desktop WAKE NOW)"),
            ("STOP", "interrupt", "Interrupt speech"),
            ("MUTE", "toggle_mute", "Mute / unmute desktop microphone"),
            ("FOCUS", "focus", "Raise the desktop HUD"),
        ):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(mono_font(8))
            b.setStyleSheet(btn_style)
            b.clicked.connect(lambda _c=False, a=action: self._hud_action(a))
            bar.addWidget(b)
        lay.addLayout(bar)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 4, 0, 0)
        controls.setSpacing(4)
        self._wake_word_btn = QPushButton("WAKE WORD: --")
        self._wake_word_btn.setToolTip("Toggle desktop wake word ('Hey Jarvis')")
        self._wake_word_btn.setFixedHeight(22)
        self._wake_word_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._wake_word_btn.setFont(mono_font(8))
        self._wake_word_btn.setStyleSheet(btn_style)
        self._wake_word_btn.clicked.connect(lambda: self._hud_action("toggle_wake_word"))
        controls.addWidget(self._wake_word_btn, stretch=1)
        self._link_label = QLabel("DESKTOP LINK")
        self._link_label.setFont(mono_font(8))
        self._link_label.setStyleSheet("color: rgba(255,170,48,0.55); background: transparent;")
        controls.addWidget(self._link_label)
        lay.addLayout(controls)

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._connect_ws)
        self._connect_ws()

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QBrush(QColor(7, 4, 2, 240)))
        p.setPen(QPen(QColor(255, 170, 48, 120), 1.2))
        p.drawRoundedRect(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0), 10, 10)
        p.end()

    # ── dragging ────────────────────────────────────────────────────────────
    def mousePressEvent(self, e: QMouseEvent):
        if e.button() == Qt.MouseButton.LeftButton and e.position().y() < 40:
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e: QMouseEvent):
        if self._drag_pos is not None:
            self.move(e.globalPosition().toPoint() - self._drag_pos)
            e.accept()
        elif e.position().y() > 40:
            self.canvas.nudge(e.position().x() - self.width() / 2, 0.0)

    def mouseReleaseEvent(self, e: QMouseEvent):
        self._drag_pos = None

    # ── live sync ───────────────────────────────────────────────────────────
    def set_session(self, token: str, base_url: str) -> None:
        self._token = token
        self._base_url = (base_url or self._base_url).rstrip("/")
        self._connect_ws()

    def set_audio_level(self, level: float) -> None:
        self.canvas.level = float(level)

    def set_state(self, state: str) -> None:
        self.canvas.state = str(state or "ACTIVE").upper()
        self._status.setText(self.canvas.state)

    def push_log(self, text: str) -> None:
        if text:
            self._feed.setText(str(text)[:180])

    def _connect_ws(self) -> None:
        if self._closed:
            return
        if self._ws is not None:
            try:
                self._ws.close()
                self._ws.deleteLater()
            except RuntimeError:
                pass
            self._ws = None
        ws_proto = "wss" if self._base_url.startswith("https") else "ws"
        host = self._base_url.split("://", 1)[-1]
        qs = urlencode({"token": self._token})
        url = QUrl(f"{ws_proto}://{host}/ws?{qs}")
        self._ws = QWebSocket()
        self._ws.connected.connect(self._on_ws_open)
        self._ws.disconnected.connect(self._on_ws_close)
        self._ws.textMessageReceived.connect(self._on_ws_msg)
        self._ws.errorOccurred.connect(self._on_ws_err)
        self._ws.open(url)

    def _on_ws_open(self):
        self._retries = 0
        self._status.setText("LINKED")
        self._feed.setText("J.A.R.V.I.S. 3D Core linked to desktop.")

    def _on_ws_close(self):
        self._status.setText("RETRYING")
        if not self._closed:
            delay = min(12000, 1200 * (2 ** min(self._retries, 4)))
            self._retries += 1
            self._retry_timer.start(delay)

    def _on_ws_err(self, _err):
        self._status.setText("RETRYING")

    def _on_ws_msg(self, msg: str):
        try:
            m = json.loads(msg)
        except Exception:
            return
        t = m.get("type")
        if t == "status" and m.get("state"):
            self.set_state(m["state"])
        elif t == "audio":
            self.set_audio_level(float(m.get("level") or 0.0))
        elif t == "telemetry":
            muted = m.get("muted")
            if muted is not None:
                self._muted = bool(muted)
                self._status.setText("MUTED" if muted else "LINKED")
                self._mute_btn_label()
            if m.get("wake_enabled") is not None:
                self._wake_word_btn.setText(
                    "WAKE WORD: ON" if m["wake_enabled"] else "WAKE WORD: OFF")
            if m.get("awake") is not None:
                self._link_label.setText(
                    "DESKTOP · AWAKE" if m["awake"] else "DESKTOP · ASLEEP")
            if m.get("ptt_held"):
                self._ptt_btn.setText("● TALKING")
            elif hasattr(self, "_ptt_btn"):
                self._ptt_btn.setText("● PTT")
        elif t == "log" and m.get("text"):
            speaker = str(m.get("speaker", "")).lower()
            who = "YOU" if speaker == "user" else "SYS" if speaker == "sys" else "JARVIS"
            self.push_log(f"{who}: {m['text']}")
        elif t == "sys" and m.get("text"):
            self.push_log(m["text"])

    def _mute_btn_label(self):
        want = "UNMUTE" if getattr(self, "_muted", False) else "MUTE"
        for b in self.findChildren(QPushButton):
            if b.text() in ("MUTE", "UNMUTE"):
                b.setText(want)
                break

    # ── commands ────────────────────────────────────────────────────────────
    def _send(self):
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self.push_log(f"YOU: {text}")
        self.orb_command.emit(text)
        self._post("/api/command", {"text": text})

    def _hud_action(self, action: str):
        self._post("/api/hud-action", {"action": action})

    def _post(self, path: str, payload: dict):
        req = QNetworkRequest(QUrl(self._base_url + path))
        req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        if self._token:
            req.setRawHeader(b"Authorization", ("Bearer " + self._token).encode())
        self._net.post(req, json.dumps(payload).encode("utf-8"))

    def _open_web(self):
        # Standalone browser orb removed; the orb is native to the desktop HUD.
        self._post("/api/hud-action", {"action": "focus"})

    def _reset_view(self):
        self.canvas.reset_view()

    def closeEvent(self, e):
        self._closed = True
        self._retry_timer.stop()
        if self._ws is not None:
            try:
                self._ws.close()
            except RuntimeError:
                pass
        e.accept()

    def dispose(self):
        self._closed = True
        self.close()
        self.deleteLater()
