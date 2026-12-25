"""Unified Advanced Voice Recognition plugin for JARVIS.

Supports:
- Full ~60-second interactive guided voice calibration (`calibrate`) that
  speaks/shows 8 varied prompts, strips silence with bandpass+VAD, builds a
  multi-template WeSpeaker ResNet34-LM voice bank (`owner_bank.npy`),
  auto-calibrates your personal threshold (`owner_profile.json`), and saves
  your voiceprint permanently.
- Quick speech-aware enrollment (`enroll`)
- Live verification (`verify`), status diagnostics (`status`), enable/disable/reset.
"""

from __future__ import annotations

import threading

import numpy as np

from core import voice_id, wake_word

PLUGIN = {
    "name": "voice_id",
    "local_only": True,  # Local HUD control only — never exposed to the model.
    "description": (
        "Local owner-only voice identity control (HUD settings only, not a model tool). "
        "Actions: 'calibrate', 'status', 'enroll', 'verify', 'enable', 'disable', 'reset'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: calibrate, status, enroll, verify, enable, disable, reset",
            },
            "speaker": {
                "type": "STRING",
                "description": "Speaker name (default: owner).",
            },
            "seconds": {
                "type": "NUMBER",
                "description": "Optional clip duration for verify (default: 3.5).",
            },
        },
        "required": ["action"],
    },
}


def _whisper_installed() -> bool:
    import importlib.util

    return importlib.util.find_spec("faster_whisper") is not None


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {msg}")
        except Exception:
            pass


def _show(player, title: str, body: str) -> None:
    if player:
        try:
            player.show_content(title, body)
        except Exception:
            pass


def _start_calibration_thread(speaker: str, player) -> str:
    if voice_id.is_calibrating():
        return "60-second voice calibration is already running — follow the prompt on screen."

    last_level_t = [0.0]

    def _on_progress(ev: dict) -> None:
        import time

        stage = ev.get("stage", "")
        step = ev.get("step", 0)
        total = ev.get("total", 8)
        sec = ev.get("speech_seconds", 0.0)
        if stage in ("prompt", "listening"):
            label = ev.get("label", "")
            text = ev.get("text", "")
            status = "LISTENING — Speak now" if stage == "listening" else "READY"
            _show(
                player,
                f"VOICE CALIBRATION ({step}/{total}) — {label}",
                f"Status: {status}\n"
                f"Clean speech saved: {sec:.1f}s\n\n"
                f"Say aloud:\n\"{text}\"",
            )
            if stage == "prompt":
                _log(player, f"Calibration ({step}/{total}) [{label}] — Boliye: \"{text}\"")
        elif stage == "level":
            now = time.monotonic()
            if now - last_level_t[0] >= 0.45:
                last_level_t[0] = now
                lvl = float(ev.get("level", 0.0))
                bars = int(round(lvl * 12))
                meter = "#" * bars + "-" * (12 - bars)
                _show(
                    player,
                    f"VOICE CALIBRATION ({step}/{total}) — RECORDING",
                    f"Mic Level: [{meter}]\n"
                    f"Clean speech saved: {sec:.1f}s  |  Elapsed: {ev.get('elapsed_sec', 0):.0f}s\n\n"
                    f"Keep speaking naturally — auto-stops when you pause.",
                )
        elif stage == "retry":
            _log(player, ev.get("message", "Thoda clearly aur mic ke paas boliye."))
        elif stage == "building":
            _show(
                player,
                "VOICE CALIBRATION — BUILDING NEURAL VOICEPRINT",
                f"Processing {sec:.1f}s of clean speech into multi-template WeSpeaker bank…",
            )
        elif stage == "done":
            _show(
                player,
                f"VOICE PRINT LOCKED — {ev.get('quality_grade', 'OK')}",
                f"Speaker: {speaker}\n"
                f"Clean speech: {ev.get('speech_seconds', 0)}s across {ev.get('segments', 0)} neural templates\n"
                f"Self-match avg: {ev.get('mean_self_score', 0):.2f}  |  Auto threshold: {ev.get('threshold', 0):.2f}\n"
                f"Final check score: {ev.get('self_check_score', 0):.2f} "
                f"({'VERIFIED' if ev.get('self_check_verified') else 'REVIEW'})\n\n"
                f"Saved permanently to ~/.jarvis/voiceid/owner_profile.json",
            )

    def _worker() -> None:
        res = voice_id.calibrate_voice_session(
            speaker=speaker,
            speak_prompts=True,
            on_progress=_on_progress,
        )
        if res.get("ok"):
            _log(
                player,
                f"Permanent Voiceprint saved ({res['quality_grade']}): "
                f"{res['speech_seconds']}s clean speech, {res['segments']} templates, "
                f"threshold={res['threshold']:.2f}, self-check={res.get('self_check_score')}. "
                "Ab JARVIS sirf aapki voice par kaam karega.",
            )
        else:
            _log(player, f"Calibration incomplete: {res.get('error', 'unknown error')}")

    threading.Thread(target=_worker, daemon=True, name="JarvisVoiceCalibrate").start()
    return (
        "Starting 60-second guided voice calibration now! "
        "Follow the 8 prompts on screen — I will speak each step and automatically save your voice permanently."
    )


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    action = str(params.get("action", "status")).strip().lower()
    speaker = str(params.get("speaker", "owner")).strip() or "owner"
    seconds = max(1.8, min(7.0, float(params.get("seconds", 3.5) or 3.5)))

    try:
        if action in ("calibrate", "calibrate_60s", "train"):
            return _start_calibration_thread(speaker, player)

        if action == "status":
            st = voice_id.get_status()
            ww = "ready" if wake_word.is_ready() else "not downloaded"
            fw = "installed" if _whisper_installed() else "not installed"
            reply = (
                f"Voice status: Voice Lock: {'ON' if st['enabled'] else 'OFF'} | "
                f"Engine: {st['active_engine'].upper()} | "
                f"Grade: {st.get('quality_grade', 'NONE')} | "
                f"Clean Speech: {st.get('speech_seconds', 0):.1f}s ({st.get('segments', 0)} templates) | "
                f"Threshold: {st['threshold']:.2f} | "
                f"Self-match: {st.get('mean_self_score') or 'N/A'} | "
                f"Wake word ({wake_word.WAKE_PHRASE}): {ww} | Whisper STT: {fw}."
            )
        elif action == "enroll":
            clips = []
            for idx, line in enumerate(voice_id.ENROLL_LINES, start=1):
                _log(player, f"Quick Enroll ({idx}/3) — Boliye: \"{line}\"")
                raw, sec = voice_id.record_speech_segment(target_speech_sec=3.5, max_wait_sec=9.0)
                if sec >= 0.8:
                    clips.append(raw)
            if not clips:
                return "No clear speech detected — try speaking closer to the mic or run action='calibrate'."
            info = voice_id.enroll_neural(clips, speaker=speaker, append=True)
            voice_id.enroll_audio(speaker, np.concatenate(clips), update_neural=False)
            reply = (
                f"Enrolled '{speaker}' ({info['quality_grade']}, {info['speech_seconds']}s clean speech, "
                f"{info['segments']} templates, threshold={info['threshold']:.2f}). "
                "For best accuracy, say 'calibrate my voice' for the full 60-second setup."
            )
        elif action == "verify":
            _log(player, f"Listening for up to {seconds:.0f}s to verify your voice…")
            clip, sec = voice_id.record_speech_segment(target_speech_sec=2.5, max_wait_sec=seconds + 3.0)
            if sec < 0.6:
                reply = f"Too little clear speech detected ({sec:.1f}s). Speak slightly louder and try again."
            else:
                res = voice_id.verify_audio(clip)
                if res.get("speaker"):
                    reply = (
                        f"Voice VERIFIED as {res['speaker']} "
                        f"({res.get('engine')}, score={res['score']:.2f}, "
                        f"centroid={res.get('centroid_score', res['score']):.2f}, "
                        f"topK={res.get('top_k_score', res['score']):.2f}, "
                        f"thr={res['threshold']:.2f})."
                    )
                else:
                    reply = (
                        f"Voice NOT recognized ({res.get('engine')}, "
                        f"score={res.get('score', 0):.2f} < thr={res.get('threshold', 0):.2f})."
                    )
        elif action == "enable":
            voice_id.set_enabled(True)
            reply = "Voice Lock enabled."
        elif action == "disable":
            voice_id.set_enabled(False)
            reply = "Voice Lock disabled."
        elif action == "reset":
            target = str(params.get("speaker", "")).strip()
            voice_id.reset_voiceprints(target)
            reply = f"Cleared voiceprint for {target}." if target else "Cleared all voiceprints (neural bank + profile + MFCC)."
        else:
            reply = "Unknown voice_id action. Use calibrate, status, enroll, verify, enable, disable, or reset."
    except Exception as exc:
        reply = f"Voice recognition failed: {exc}"

    _log(player, reply)
    return reply
