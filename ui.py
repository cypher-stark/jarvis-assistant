"""ui.py — the entry point to the HUD.

Mark LVII moved the implementation into the gui/ package. This file keeps
JarvisUI — the object main.py builds and every plugin receives as `player` —
and re-exports every name ui.py has ever defined, so `from ui import X`
written against an older Mark still finds X here.
"""
from __future__ import annotations

import json
import math
import os
import platform
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

# Before any Qt import: Qt's video backend prints signed stream URLs otherwise.
os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.*=false")

from PyQt6.QtCore import Qt as _Qt
from PyQt6.QtWidgets import QApplication

# QtWebEngine (the unified JARVIS Desktop's Three.js orb host) requires this
# attribute before QApplication is constructed.
QApplication.setAttribute(_Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

from gui import hud as _gui_hud
from gui import metrics as _gui_metrics
from gui import overlays as _gui_overlays
from gui import providers_panel as _gui_providers_panel
from gui import theme as _gui_theme
from gui import widgets as _gui_widgets
from gui import window as _gui_window
from gui.window import MainWindow

# Compatibility: every top-level name the old single-file ui.py had.
for _mod in (_gui_theme, _gui_metrics, _gui_hud, _gui_widgets, _gui_overlays,
             _gui_providers_panel, _gui_window):
    for _name, _value in vars(_mod).items():
        if not _name.startswith("__") and _name not in globals():
            globals()[_name] = _value
del _mod, _name, _value


class _RootShim:
    def __init__(self, app: QApplication):
        self._app = app
    def mainloop(self):
        self._app.exec()
    def protocol(self, *_):
        pass


def _auto_ui_scale() -> float:
    """A scale for the interface from the primary screen's usable height.

    The HUD's sizes were laid out on a 1080-pixel-tall screen. Windows only
    enlarges them when the user has raised display scaling, so on a 1440p
    monitor at 100% — and even at 125% — the panels came out small enough to be
    hard to read. Measured against 900 logical pixels rather than 1080 because
    the designed sizes were on the small side even there.

    Windows only, through calls that are not DPI-virtualised — so nothing about
    the process's DPI awareness is touched before Qt sets it. Elsewhere the
    system's own scaling is trusted and this returns 1."""
    if sys.platform != "win32":
        return 1.0
    try:
        import ctypes
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        hdc = user32.GetDC(0)
        try:
            physical_h = gdi32.GetDeviceCaps(hdc, 117)      # DESKTOPVERTRES
        finally:
            user32.ReleaseDC(0, hdc)
        percent = ctypes.windll.shcore.GetScaleFactorForDevice(0) or 100
        logical_h = physical_h * 100.0 / percent
    except Exception:
        return 1.0
    return max(1.0, min(2.0, round(logical_h / 900.0 * 20) / 20))


def _apply_ui_scale() -> None:
    """Set Qt's global scale factor. Must run before QApplication exists.

    `ui_scale` in config/api_keys.json overrides the automatic choice (0.5 to
    3); QT_SCALE_FACTOR set by the user is never overridden."""
    if QApplication.instance() is not None or os.environ.get("QT_SCALE_FACTOR"):
        return              # too late, or the user set it themselves
    try:
        from memory.config_manager import get_ui_scale
        scale = get_ui_scale() or _auto_ui_scale()
    except Exception:
        scale = _auto_ui_scale()
    if abs(scale - 1.0) > 0.01:
        os.environ["QT_SCALE_FACTOR"] = f"{scale:.2f}"


def low_mem_mode() -> bool:
    """True when the user asked for the minimal-RAM native HUD (no Chromium)."""
    return os.environ.get("JARVIS_LOW_MEM", "0") == "1"


def webengine_disabled() -> str:
    """Return the reason WebEngine must be skipped, or '' when enabled."""
    if low_mem_mode():
        return "JARVIS_LOW_MEM=1"
    if os.environ.get("JARVIS_ORB", "1") == "0":
        return "JARVIS_ORB=0"
    return ""


def _apply_webengine_flags() -> None:
    """Keep WebGL available for the unified desktop's Three.js orb while capping
    Chromium's RAM/background work.

    Must run before QApplication / QtWebEngineCore initialises; an explicit
    QTWEBENGINE_CHROMIUM_FLAGS from the user always wins."""
    if not os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS"):
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
            "--enable-webgl --use-gl=angle --use-angle=swiftshader --disable-gpu-sandbox "
            "--use-fake-ui-for-media-stream "
            "--disable-background-networking --disable-component-update --disable-sync "
            "--disable-extensions --disable-translate --no-first-run --no-default-browser-check "
            "--renderer-process-limit=1 --disable-dev-shm-usage "
            "--js-flags=--max-old-space-size=128"
        )


class JarvisUI:
    def __init__(self, face_path: str, size=None):
        _apply_ui_scale()
        _apply_webengine_flags()
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setStyle("Fusion")
        # Verify QtWebEngine is available — if not, or if the user chose low-RAM
        # mode, use the native painted HUD instead of Chromium (saves 300-900 MB).
        self._webengine_available = False
        _reason = webengine_disabled()
        if _reason:
            self._webengine_reason = _reason
        else:
            try:
                from PyQt6.QtWebEngineWidgets import QWebEngineView
                from PyQt6.QtWebEngineCore import QWebEnginePage
                self._webengine_available = True
            except Exception:
                pass
            self._webengine_reason = ""
        self._win = MainWindow(
            face_path,
            webengine_available=self._webengine_available,
            webengine_reason=self._webengine_reason,
        )
        self.root = _RootShim(self._app)
        self._win.show()

    @property
    def muted(self) -> bool:
        return self._win._muted

    @muted.setter
    def muted(self, v: bool):
        self.set_muted(v)

    def set_muted(self, v: bool) -> None:
        """Thread-safe: set the mute state explicitly from any thread."""
        self._win._mute_set_sig.emit(bool(v))

    @property
    def current_file(self) -> str | None:
        return self._win._drop_zone.current_file()

    @property
    def on_text_command(self):
        return self._win.on_text_command

    @on_text_command.setter
    def on_text_command(self, cb):
        self._win.on_text_command = cb

    @property
    def on_remote_clicked(self):
        return self._win.on_remote_clicked

    @on_remote_clicked.setter
    def on_remote_clicked(self, cb):
        self._win.on_remote_clicked = cb

    @property
    def on_orb_url(self):
        return self._win.on_orb_url

    @on_orb_url.setter
    def on_orb_url(self, cb):
        self._win.on_orb_url = cb

    @property
    def orb_session(self):
        return self._win.orb_session

    @orb_session.setter
    def orb_session(self, cb):
        self._win.orb_session = cb

    @property
    def on_desktop_event(self):
        return self._win.on_desktop_event

    @on_desktop_event.setter
    def on_desktop_event(self, cb):
        self._win.on_desktop_event = cb

    def activate(self) -> None:
        """Thread-safe: raise/focus the desktop HUD."""
        self._win._focus_sig.emit()

    def orb_ptt(self, held: bool) -> None:
        """Thread-safe: hold/release the desktop mic from the 3D Orb."""
        self._win._orb_ptt_sig.emit(bool(held))

    def orb_toggle_wake_word(self) -> None:
        """Thread-safe: toggle the desktop wake word from the 3D Orb."""
        self._win._orb_wake_toggle_sig.emit()

    def orb_open(self) -> None:
        """Thread-safe: show the desktop-native 3D Orb window."""
        self._win._orb_autostart_sig.emit()

    def toggle_unified_desktop(self) -> None:
        """Thread-safe: switch between the unified web desktop and classic HUD."""
        self._win._unified_sig.emit(not getattr(self._win, "_unified_on", False))

    def open_orb_web(self) -> None:
        """Thread-safe is not required here (called from Qt thread), but keep
        the facade consistent for callers holding JarvisUI."""
        self._win._open_orb_web()

    @property
    def on_interrupt(self):
        return self._win.on_interrupt

    @on_interrupt.setter
    def on_interrupt(self, cb):
        self._win.on_interrupt = cb

    @property
    def on_voice_change(self):
        return self._win.on_voice_change

    @on_voice_change.setter
    def on_voice_change(self, cb):
        self._win.on_voice_change = cb

    @property
    def on_audio_device_change(self):
        return self._win.on_audio_device_change

    @on_audio_device_change.setter
    def on_audio_device_change(self, cb):
        self._win.on_audio_device_change = cb

    def show_confirm(self, title: str, detail: str) -> None:
        """Thread-safe: raise the irreversible-action gate. Called from action
        handlers running in executor threads, so it goes through a signal."""
        self._win._confirm_sig.emit(str(title)[:120], str(detail)[:300])

    def hide_confirm(self) -> None:
        """Thread-safe: take the gate down."""
        self._win._confirm_hide_sig.emit()

    @property
    def get_plugins(self):
        return self._win.get_plugins

    @get_plugins.setter
    def get_plugins(self, cb):
        self._win.get_plugins = cb

    @property
    def get_plugin_settings(self):
        return self._win.get_plugin_settings

    @get_plugin_settings.setter
    def get_plugin_settings(self, cb):
        self._win.get_plugin_settings = cb

    @property
    def on_wake_toggle(self):
        return self._win.on_wake_toggle

    @on_wake_toggle.setter
    def on_wake_toggle(self, cb):
        self._win.on_wake_toggle = cb

    @property
    def on_wake_manual(self):
        return self._win.on_wake_manual

    @on_wake_manual.setter
    def on_wake_manual(self, cb):
        self._win.on_wake_manual = cb

    @property
    def wake_get_state(self):
        return self._win.wake_get_state

    @wake_get_state.setter
    def wake_get_state(self, cb):
        self._win.wake_get_state = cb

    @property
    def on_voice_lock_toggle(self):
        return self._win.on_voice_lock_toggle

    @on_voice_lock_toggle.setter
    def on_voice_lock_toggle(self, cb):
        self._win.on_voice_lock_toggle = cb

    @property
    def on_noise_gate_toggle(self):
        return self._win.on_noise_gate_toggle

    @on_noise_gate_toggle.setter
    def on_noise_gate_toggle(self, cb):
        self._win.on_noise_gate_toggle = cb

    @property
    def on_voice_enroll(self):
        return self._win.on_voice_enroll

    @on_voice_enroll.setter
    def on_voice_enroll(self, cb):
        self._win.on_voice_enroll = cb

    @property
    def voice_lock_status(self):
        return self._win.voice_lock_status

    @voice_lock_status.setter
    def voice_lock_status(self, cb):
        self._win.voice_lock_status = cb

    @property
    def on_run_operator(self):
        return self._win.on_run_operator

    @on_run_operator.setter
    def on_run_operator(self, cb):
        self._win.on_run_operator = cb

    @property
    def on_owner_lock_toggle(self):
        return self._win.on_owner_lock_toggle

    @on_owner_lock_toggle.setter
    def on_owner_lock_toggle(self, cb):
        self._win.on_owner_lock_toggle = cb

    def set_audio_level(self, level: float) -> None:
        """Thread-safe: feed a 0.0–1.0 live audio level to the HUD waveform.
        Called from the audio threads; a plain float store is atomic under the
        GIL, so no signal/lock is needed for this cosmetic value."""
        try:
            self._win.hud.set_audio_level(level)
            self._win._orb_audio_sig.emit(float(level))
        except Exception:
            pass

    def clear_transcription(self) -> None:
        """Thread-safe: clear transcription feedback text on the Qt main thread."""
        try:
            if hasattr(self._win, "_clear_transcription_sig") and self._win._clear_transcription_sig is not None:
                self._win._clear_transcription_sig.emit()
            elif hasattr(self._win.hud, "clear_transcription"):
                self._win.hud.clear_transcription()
        except Exception:
            pass

    def glance(self, dx: float, dy: float, hold: float = 1.1) -> None:
        """Ask the avatar to look somewhere for a moment (see HoloAvatar.glance)."""
        try:
            self._win.hud.glance(dx, dy, hold)
        except Exception:
            pass

    @property
    def ptt_hold(self):
        return self._win.ptt_hold

    @ptt_hold.setter
    def ptt_hold(self, cb):
        self._win.ptt_hold = cb

    @property
    def on_push_to_talk(self):
        return self._win.on_push_to_talk

    @on_push_to_talk.setter
    def on_push_to_talk(self, cb):
        self._win.on_push_to_talk = cb

    def push_visemes(self, frames, hop: float, at: float) -> None:
        """Thread-safe: post a schedule of (level, openness, width) mouth frames
        for JARVIS's own speech. `at` is the wall-clock time the batch begins to
        sound, not the time of the call. See HudCanvas.push_visemes()."""
        try:
            self._win.hud.push_visemes(frames, hop, at)
        except Exception:
            pass

    def notify_phone_connected(self) -> None:
        self._win.notify_phone_connected()

    def set_state(self, state: str):
        self._win._state_sig.emit(state)

    def write_log(self, text: str):
        self._win._log_sig.emit(text)

    def emit_desktop_event(self, evt: dict):
        """Forward a structured HUD event (e.g. live plan) to connected Orbs."""
        self._win._emit_desktop_event(evt)

    def wait_for_api_key(self):
        while not self._win._ready:
            time.sleep(0.1)

    def show_content(self, title: str, text: str):
        """Thread-safe: display content in the panel below the HUD."""
        self._win._content_sig.emit(title[:48], text[:4000])

    def show_code_job(self, job: dict) -> None:
        """Thread-safe: draw the coding agent's live progress in the panel."""
        self._win._codejob_sig.emit(dict(job))

    def show_quiz(self, topic: str, questions, grade=None) -> None:
        """Thread-safe: put an interactive quiz on the board.

        `grade(question, given)` decides each answer — the plugin supplies it so
        the marking rules live with the questions rather than being duplicated
        here. Returning None from it means "JARVIS should judge this one", which
        is how open answers and near-miss gap-fills are handled.

        Returns immediately: the user answers at their own pace and the finished
        result is delivered back through on_text_command.
        """
        self._win._quiz_sig.emit(str(topic or ""), list(questions or []), grade)

    def hide_quiz(self) -> None:
        """Thread-safe: clear any quiz currently on the board."""
        self._win._quiz_hide_sig.emit()

    def show_review(self, title: str, summary: str, findings, unclear=None) -> None:
        """Thread-safe: lay a document review into the panel below the HUD.

        `findings` is a list of {heading, detail, severity, quote, suggestion};
        severity is one of 'serious' / 'caution' / 'note' and decides colour and
        order here, so the caller supplies no styling of its own.
        """
        self._win._review_sig.emit(str(title or ""), str(summary or ""),
                                   list(findings or []), list(unclear or []))

    def prompt_reconfig(self):
        """Thread-safe: show the API key setup overlay (e.g. after an auth error)."""
        self._win._ready = False
        self._win._reconfig_sig.emit()

    def show_camera_frame(self, img_bytes: bytes):
        """Thread-safe: show a webcam frame in the small overlay (screen captures)."""
        self._win._camera_sig.emit(img_bytes)

    def show_video(self, source: str, title: str = "", muted: bool = True,
                   audio_source: str = "") -> None:
        """Thread-safe: play a video where the avatar normally is.

        `source` is a local path or a direct media URL. `audio_source` is for
        the case where the sound arrives as its own stream — YouTube serves no
        combined format any more — and when it is given the two are played
        together and kept in step.

        Muted by default, and that is a decision rather than a default: a
        soundtrack talking over JARVIS is the one way this could make the
        assistant worse. The user turns sound on from the header button or by
        asking, and closes it the same two ways.
        """
        self._win._video_open_sig.emit(str(source or ""), str(title or ""),
                                       bool(muted), str(audio_source or ""))

    def show_image(self, path: str, title: str = "") -> None:
        """Thread-safe: put a still picture where the avatar normally is.

        The same surface the video uses, so a picture, a video and the live
        camera can never be on screen at once — and `stop_video()` closes a
        picture too, which is why "close it" needed nothing new.

        `generate_image` has been calling this method by name since it was
        written, against the possibility that it would one day exist. It does
        now, so a picture JARVIS draws appears on the HUD instead of only in a
        folder.
        """
        self._win._image_open_sig.emit(str(path or ""), str(title or ""))

    def stop_video(self) -> None:
        """Thread-safe: close the video and give the HUD back to the avatar."""
        self._win._video_close_sig.emit()

    def set_video_muted(self, muted: bool) -> None:
        """Thread-safe: silence or unsilence whatever is playing."""
        self._win._video_mute_sig.emit(bool(muted))

    def video_is_playing(self) -> bool:
        return bool(self._win.video_is_playing())

    def seek_video(self, seconds: float, relative: bool = True) -> None:
        """Thread-safe: move the video on the display — by `seconds` (negative is
        back) when relative, or to `seconds` from the start."""
        self._win._video_seek_sig.emit(float(seconds), bool(relative))

    def pause_video(self, paused: bool = True) -> None:
        """Thread-safe: pause or resume the video on the display."""
        self._win._video_pause_sig.emit(bool(paused))

    def video_state(self) -> dict:
        """kind ('video' | 'image' | ''), position, duration (seconds), paused."""
        try:
            return dict(self._win.video_state())
        except Exception:
            return {}

    def start_camera_stream(self) -> None:
        """Thread-safe: start live camera feed in the full HUD area."""
        self._win.start_camera_stream()

    def stop_camera_stream(self) -> None:
        """Thread-safe: stop the live camera feed."""
        self._win.stop_camera_stream()

    @property
    def assistant_name(self) -> str:
        return self._win._assistant_name

    def start_speaking(self):
        self.set_state("SPEAKING")

    def stop_speaking(self):
        if not self.muted:
            self.set_state("LISTENING")


# Primary UI facade class is JarvisUI; plugins/tools import it directly.
