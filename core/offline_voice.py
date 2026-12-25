"""Offline Voice Engine for JARVIS — local faster-whisper STT + macOS `say` TTS.

Activates automatically in Hybrid Auto-Offline mode when internet is down or
Ollama offline mode is selected, so the user can still talk to JARVIS by voice
with zero cloud dependency.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
from typing import Callable

import numpy as np

from core.child_log import logged_output

_stt_lock = threading.Lock()
_whisper_model = None
_whisper_failed = False

_tts_lock = threading.Lock()
_tts_proc: subprocess.Popen | None = None

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_URL_RE = re.compile(r"https?://\S+")
_MD_SYMBOLS_RE = re.compile(r"[`*_#>~]+")


def _get_whisper():
    """Lazy-load local faster-whisper model once (int8 CPU, Apple Silicon safe)."""
    global _whisper_model, _whisper_failed
    if _whisper_model is not None:
        return _whisper_model
    if _whisper_failed:
        return None
    with _stt_lock:
        if _whisper_model is not None:
            return _whisper_model
        try:
            from faster_whisper import WhisperModel

            for model_name in ("base", "tiny"):
                try:
                    _whisper_model = WhisperModel(model_name, device="cpu", compute_type="int8")
                    print(f"[OfflineVoice] Whisper STT ready ({model_name}, int8)")
                    return _whisper_model
                except Exception as exc:
                    print(f"[OfflineVoice] Whisper '{model_name}' failed: {exc}")
            _whisper_failed = True
        except Exception as exc:
            print(f"[OfflineVoice] faster-whisper unavailable: {exc}")
            _whisper_failed = True
    return None


def transcribe_pcm(pcm_bytes: bytes, sample_rate: int = 16000) -> str:
    """Transcribe mono int16 PCM bytes locally using faster-whisper."""
    if not pcm_bytes or len(pcm_bytes) < int(sample_rate * 0.25) * 2:
        return ""
    model = _get_whisper()
    if model is None:
        return ""
    try:
        audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _info = model.transcribe(
            audio,
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        text = " ".join((seg.text or "").strip() for seg in segments).strip()
        return text
    except Exception as exc:
        print(f"[OfflineVoice] Transcribe error: {exc}")
        return ""


def clean_for_speech(text: str, max_chars: int = 420) -> str:
    """Strip code fences, URLs, and Markdown punctuation for natural TTS."""
    s = (text or "").strip()
    if not s:
        return ""
    had_code = bool(_CODE_BLOCK_RE.search(s))
    s = _CODE_BLOCK_RE.sub(" I have shown the code on your screen. " if had_code else "", s)
    s = _URL_RE.sub("", s)
    s = _MD_SYMBOLS_RE.sub(" ", s)
    s = re.sub(r"\[[^\]]+\]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_chars:
        cut = s[:max_chars].rsplit(" ", 1)[0]
        s = cut + "."
    return s


def stop() -> None:
    """Interrupt any ongoing offline speech immediately."""
    global _tts_proc
    with _tts_lock:
        proc = _tts_proc
        _tts_proc = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


def _build_tts_command(spoken: str, voice: str, rate: int) -> tuple[list[str], dict[str, str] | None] | None:
    """Build an OS-native, non-shell offline TTS command for macOS, Windows, or Linux."""
    system = platform.system()
    if system == "Darwin":
        if not shutil.which("say"):
            return None
        cmd = ["say", "-r", str(int(rate))]
        if voice:
            cmd.extend(["-v", voice])
        cmd.append(spoken)
        return cmd, None

    if system == "Windows":
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            return None
        # Pass text via environment variable to avoid PowerShell quoting/injection.
        sapi_rate = max(-10, min(10, round((int(rate) - 175) / 20)))
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {sapi_rate}; "
            "if ($env:JARVIS_TTS_VOICE) { try { $s.SelectVoice($env:JARVIS_TTS_VOICE) } catch {} }; "
            "$s.Speak($env:JARVIS_TTS_TEXT)"
        )
        env = dict(os.environ)
        env["JARVIS_TTS_TEXT"] = spoken
        if voice:
            env["JARVIS_TTS_VOICE"] = voice
        return [ps, "-NoProfile", "-NonInteractive", "-Command", script], env

    # Linux: espeak-ng, espeak, or speech-dispatcher (spd-say)
    for exe in ("espeak-ng", "espeak"):
        path = shutil.which(exe)
        if path:
            cmd = [path, "-s", str(int(rate))]
            if voice:
                cmd.extend(["-v", voice])
            cmd.append(spoken)
            return cmd, None
    spd = shutil.which("spd-say")
    if spd:
        return [spd, "-w", spoken], None
    return None


def speak(
    text: str,
    *,
    voice: str = "",
    rate: int = 185,
    on_start: Callable[[], None] | None = None,
    on_done: Callable[[], None] | None = None,
) -> bool:
    """Speak text offline using native OS TTS (macOS say, Windows SAPI, Linux espeak)."""
    spoken = clean_for_speech(text)
    if not spoken:
        return False
    built = _build_tts_command(spoken, voice, rate)
    if not built:
        return False
    cmd, extra_env = built

    stop()

    def _run():
        global _tts_proc
        proc = None
        try:
            if on_start:
                on_start()
            with logged_output("offline_voice") as out:
                kwargs = dict(out)
                if extra_env is not None:
                    kwargs["env"] = extra_env
                if platform.system() == "Windows":
                    kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.Popen(cmd, **kwargs)
            with _tts_lock:
                _tts_proc = proc
            proc.wait(timeout=60)
        except Exception as exc:
            print(f"[OfflineVoice] TTS error: {exc}")
        finally:
            with _tts_lock:
                if _tts_proc is proc:
                    _tts_proc = None
            if on_done:
                on_done()

    threading.Thread(target=_run, daemon=True, name="JarvisOfflineTTS").start()
    return True
