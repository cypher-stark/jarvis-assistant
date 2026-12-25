"""Advanced Dual-Engine Local Speaker Recognition (Voice ID) for JARVIS.

Combines:
1. PRIMARY (Neural): OpenUltron WeSpeaker ResNet34-LM (VoxCeleb, CC BY 4.0)
   running locally on ONNX Runtime CPU — 256-dim speaker embeddings with
   85–7400 Hz bandpass filtering, Silero/energy VAD silence stripping,
   multi-template voice bank (`owner_bank.npy`), mean centroid (`owner.npy`),
   and auto-calibrated personal threshold (`owner_profile.json`).
2. FALLBACK (Acoustic): Pure NumPy/SciPy MFCC + spectral voiceprint stored in
   `memory/voiceprints.json`.

Zero cloud calls. If neither voiceprint exists, returns verified=True (open)
so the owner is never locked out.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np
from scipy.fftpack import dct
from scipy.signal import butter, sosfilt

log = logging.getLogger("jarvis.voice_id")

BASE_DIR = Path(__file__).resolve().parent.parent
VOICEPRINT_PATH = BASE_DIR / "memory" / "voiceprints.json"

NEURAL_DIR = Path.home() / ".jarvis" / "voiceid"
NEURAL_MODEL = NEURAL_DIR / "voxceleb_resnet34_LM.onnx"
NEURAL_PRINT = NEURAL_DIR / "owner.npy"
NEURAL_BANK = NEURAL_DIR / "owner_bank.npy"
NEURAL_PROFILE = NEURAL_DIR / "owner_profile.json"
NEURAL_SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
NEURAL_URL = (
    "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM"
    "/resolve/main/voxceleb_resnet34_LM.onnx"
)

SAMPLE_RATE = 16000
NEURAL_THRESHOLD = float(os.environ.get("JARVIS_NEURAL_VOICE_THRESHOLD", "0.34"))
NEURAL_MIN_SECONDS = 0.60
DEFAULT_THRESHOLD = float(os.environ.get("JARVIS_MFCC_VOICE_THRESHOLD", "0.86"))
MIN_ACTIVE_SECONDS = 0.35

# Band-pass 85 Hz – 7400 Hz matching VoiceGate so enrollment == live mic.
_NYQ = SAMPLE_RATE * 0.5
_BANDPASS_SOS = butter(4, [85.0 / _NYQ, 7400.0 / _NYQ], btype="bandpass", output="sos")

# Short 3-clip legacy prompts (still supported for quick tests)
ENROLL_LINES = [
    "Jarvis, what's the weather like today?",
    "Jarvis, open my calendar and check my schedule.",
    "Jarvis, turn on focus mode and stay quiet until I call you.",
]

# Full ~60-second interactive multi-style calibration script (8 varied prompts)
CALIBRATION_PROMPTS: list[dict[str, Any]] = [
    {
        "label": "Normal English",
        "say": "Step 1. Please introduce yourself and speak normally.",
        "text": "Hey Jarvis, good evening. This is my normal speaking voice — remember how I sound clearly.",
        "target_sec": 6.0,
        "max_sec": 11.0,
    },
    {
        "label": "Hinglish Conversation",
        "say": "Step 2. Speak naturally in Hinglish.",
        "text": "Jarvis, aaj ka weather kaisa hai aur mere aaj ke important tasks batao.",
        "target_sec": 6.0,
        "max_sec": 11.0,
    },
    {
        "label": "App Commands",
        "say": "Step 3. Say a few app commands.",
        "text": "Jarvis, open Safari, launch VS Code, create a PDF roadmap, and check my Downloads folder.",
        "target_sec": 6.0,
        "max_sec": 11.0,
    },
    {
        "label": "Numbers & Clarity",
        "say": "Step 4. Read the numbers clearly.",
        "text": "One two three four five, six seven eight nine zero. Remember my commands precisely.",
        "target_sec": 5.5,
        "max_sec": 10.0,
    },
    {
        "label": "Soft / Quiet Tone",
        "say": "Step 5. Speak a little softer.",
        "text": "Jarvis, lower the volume, turn on dark mode, and stay quiet until I call your name.",
        "target_sec": 5.5,
        "max_sec": 10.0,
    },
    {
        "label": "Fast Short Commands",
        "say": "Step 6. Give quick short commands.",
        "text": "Hey Jarvis. Stop. Pause. Resume. Mute mic. Unmute. Status check.",
        "target_sec": 5.0,
        "max_sec": 10.0,
    },
    {
        "label": "Natural Free Speech",
        "say": "Step 7. Tell me anything freely for a few seconds.",
        "text": "Apne baare mein ya apni pasand ke kisi topic par 6–7 second freely boliye.",
        "target_sec": 7.0,
        "max_sec": 13.0,
    },
    {
        "label": "Final Lock Check",
        "say": "Final step. Speak this sentence to lock and verify your voice.",
        "text": "Jarvis, confirm my identity and lock onto my voice permanently.",
        "target_sec": 5.0,
        "max_sec": 10.0,
    },
]

_lock = threading.RLock()
_calibrating = threading.Event()


def is_calibrating() -> bool:
    return _calibrating.is_set()


# ── Signal conditioning & VAD silence stripping ──────────────────────────────


def _normalize_audio(audio: np.ndarray) -> np.ndarray:
    x = np.asarray(audio)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if np.issubdtype(x.dtype, np.integer):
        x = x.astype(np.float32) / 32768.0
    else:
        x = x.astype(np.float32)
    if x.size:
        x = x - float(np.mean(x))
    return x


def condition_audio(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Apply 85–7400 Hz bandpass matching VoiceGate + gentle DC removal."""
    x = _normalize_audio(audio)
    if x.size < 64:
        return x
    if sample_rate == SAMPLE_RATE:
        return sosfilt(_BANDPASS_SOS, x).astype(np.float32)
    nyq = sample_rate * 0.5
    lo = max(20.0, 85.0) / nyq
    hi = min(nyq - 200.0, 7400.0) / nyq
    if lo < hi:
        sos = butter(4, [lo, hi], btype="bandpass", output="sos")
        return sosfilt(sos, x).astype(np.float32)
    return x


def trim_silence_vad(
    audio: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    *,
    frame_ms: int = 20,
    min_rms: float = 0.008,
) -> tuple[np.ndarray, float]:
    """Strip silent / room-noise frames so CMN features stay pure speech.

    Returns ``(speech_only_float32, active_seconds)``.
    """
    x = condition_audio(audio, sample_rate=sample_rate)
    frame_len = max(160, int(sample_rate * frame_ms / 1000))
    n = len(x) // frame_len
    if n <= 0:
        return np.zeros(0, dtype=np.float32), 0.0

    frames = x[: n * frame_len].reshape(n, frame_len)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    peak = float(np.max(rms))
    if peak < max(min_rms, 0.007):
        return np.zeros(0, dtype=np.float32), 0.0

    # Adaptive floor from quietest 25% of frames (robust against AC/fan hum).
    noise_floor = float(np.percentile(rms, 25))
    thr = max(min_rms * 0.85, noise_floor * 2.1, peak * 0.14)
    mask = rms >= thr

    # Smooth with a 2-frame dilation so soft consonants / plosives stay intact.
    if mask.any():
        dilated = mask.copy()
        dilated[1:] |= mask[:-1]
        dilated[:-1] |= mask[1:]
        mask = dilated

    if not mask.any():
        return np.zeros(0, dtype=np.float32), 0.0

    speech = frames[mask].reshape(-1).astype(np.float32)
    active_sec = float(mask.sum() * (frame_len / sample_rate))

    # Gentle RMS normalization (helps soft/distant laptop mic consistency).
    s_rms = float(np.sqrt(np.mean(speech * speech) + 1e-12))
    if s_rms > 1e-4:
        gain = min(4.0, 0.085 / s_rms)
        speech = np.clip(speech * gain, -0.98, 0.98).astype(np.float32)

    return speech, active_sec


def _speech_seconds(audio: np.ndarray) -> float:
    _, sec = trim_silence_vad(audio, sample_rate=SAMPLE_RATE)
    return sec


# ── OpenUltron Neural WeSpeaker ResNet34-LM (Kaldi 80-mel fbank) ─────────────


@lru_cache(maxsize=1)
def _kaldi_mel_bank() -> np.ndarray:
    """Kaldi's 80 triangular mel filters over 256 FFT bins (20 Hz to 8 kHz)."""
    def mel(f):
        return 1127.0 * np.log(1.0 + np.asarray(f) / 700.0)

    edges = np.linspace(mel(20.0), mel(SAMPLE_RATE / 2), 82)
    bins = mel(np.arange(256) * SAMPLE_RATE / 512)
    lo, mid, hi = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    up = (bins - lo) / (mid - lo)
    down = (hi - bins) / (hi - mid)
    return np.maximum(0.0, np.minimum(up, down))


def kaldi_fbank(audio: np.ndarray) -> np.ndarray:
    """(frames, 80) mean-normalized log-mel features matching WeSpeaker."""
    x = _normalize_audio(audio).astype(np.float64) * 32768.0
    if len(x) < 400:
        raise ValueError("Audio clip is too short for neural voiceprint.")
    n = 1 + (len(x) - 400) // 160
    frames = x[np.arange(400)[None, :] + 160 * np.arange(n)[:, None]]
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1].copy()
    frames[:, 0] *= 0.03
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
    power = np.abs(np.fft.rfft(frames * window, 512)) ** 2
    feats = np.log(np.maximum(power[:, :256] @ _kaldi_mel_bank().T, 1.19e-7))
    return (feats - feats.mean(axis=0)).astype(np.float32)


def neural_model_ready() -> bool:
    return NEURAL_MODEL.is_file()


def ensure_neural_model() -> bool:
    """Verify pinned SHA-256 of the local neural model, downloading if missing."""
    try:
        if NEURAL_MODEL.is_file():
            digest = hashlib.sha256(NEURAL_MODEL.read_bytes()).hexdigest()
            if digest == NEURAL_SHA256:
                return True
            log.warning("Neural voice model checksum mismatch; re-downloading.")
            NEURAL_MODEL.unlink()
        import httpx

        NEURAL_DIR.mkdir(parents=True, exist_ok=True)
        tmp = NEURAL_MODEL.with_suffix(".part")
        with httpx.stream("GET", NEURAL_URL, follow_redirects=True, timeout=120) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
        if hashlib.sha256(tmp.read_bytes()).hexdigest() != NEURAL_SHA256:
            tmp.unlink(missing_ok=True)
            return False
        tmp.replace(NEURAL_MODEL)
        return True
    except Exception as exc:
        log.warning("Neural voice model download failed: %s", exc)
        return False


@lru_cache(maxsize=1)
def _neural_session():
    import onnxruntime as ort

    return ort.InferenceSession(str(NEURAL_MODEL), providers=["CPUExecutionProvider"])


def _clear_neural_caches() -> None:
    _neural_owner.cache_clear()
    _neural_bank.cache_clear()
    _neural_profile.cache_clear()


@lru_cache(maxsize=1)
def _neural_owner() -> np.ndarray | None:
    if not NEURAL_PRINT.is_file():
        return None
    try:
        vec = np.load(NEURAL_PRINT).astype(np.float32)
        if vec.ndim != 1:
            return None
        n = float(np.linalg.norm(vec))
        return vec / n if n > 1e-9 else None
    except Exception:
        return None


@lru_cache(maxsize=1)
def _neural_bank() -> np.ndarray | None:
    if not NEURAL_BANK.is_file():
        return None
    try:
        mat = np.load(NEURAL_BANK).astype(np.float32)
        if mat.ndim != 2 or mat.shape[0] == 0:
            return None
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-9)
        return mat / norms
    except Exception:
        return None


@lru_cache(maxsize=1)
def _neural_profile() -> dict[str, Any]:
    if not NEURAL_PROFILE.is_file():
        return {}
    try:
        data = json.loads(NEURAL_PROFILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def reload_profile() -> None:
    """Force reload of cached neural profile & bank (called after calibration)."""
    _clear_neural_caches()


def neural_active() -> bool:
    return NEURAL_MODEL.is_file() and _neural_owner() is not None


def _active_neural_threshold(override: float | None = None) -> float:
    if override is not None:
        return float(override)
    prof = _neural_profile()
    val = prof.get("threshold")
    if isinstance(val, (int, float)) and 0.20 <= float(val) <= 0.75:
        return float(val)
    return float(NEURAL_THRESHOLD)


def neural_embed(audio: np.ndarray, *, trim: bool = True) -> np.ndarray:
    """256-dim L2-normalized neural speaker embedding on clean VAD speech."""
    if trim:
        speech, active_sec = trim_silence_vad(audio, sample_rate=SAMPLE_RATE)
        if active_sec >= 0.30 and speech.size >= 4800:
            inp = speech
        else:
            inp = condition_audio(audio, sample_rate=SAMPLE_RATE)
    else:
        inp = _normalize_audio(audio)
    out = _neural_session().run(None, {"feats": kaldi_fbank(inp)[None]})[0][0]
    norm = float(np.linalg.norm(out))
    if norm < 1e-9:
        raise ValueError("Invalid neural embedding.")
    return (out / norm).astype(np.float32)


def _segment_audio_windows(speech: np.ndarray, win_sec: float = 2.8, hop_sec: float = 2.0) -> list[np.ndarray]:
    """Slice long clean speech into rich overlapping ~2.8s segments for bank."""
    win = int(win_sec * SAMPLE_RATE)
    hop = int(hop_sec * SAMPLE_RATE)
    if speech.size <= win:
        return [speech] if speech.size >= int(0.8 * SAMPLE_RATE) else []
    segs = []
    pos = 0
    while pos + int(1.2 * SAMPLE_RATE) <= speech.size:
        chunk = speech[pos : pos + win]
        if chunk.size >= int(1.2 * SAMPLE_RATE):
            segs.append(chunk)
        pos += hop
    return segs


def _quality_grade(mean_self: float, total_sec: float, segs: int) -> str:
    if total_sec >= 24.0 and segs >= 8 and mean_self >= 0.65:
        return "STUDIO"
    if total_sec >= 14.0 and segs >= 5 and mean_self >= 0.55:
        return "STRONG"
    if total_sec >= 6.0 and segs >= 3:
        return "GOOD"
    return "FAIR"


def _compute_bank_stats(embs: np.ndarray) -> dict[str, float]:
    """Leave-one-out self-similarity stats to auto-calibrate owner threshold."""
    n = embs.shape[0]
    if n < 2:
        return {
            "mean_self_score": 0.70,
            "p10_self_score": 0.52,
            "std_self_score": 0.08,
            "threshold": NEURAL_THRESHOLD,
        }
    loo_scores = []
    for i in range(n):
        others = np.delete(embs, i, axis=0)
        c = np.mean(others, axis=0)
        c = c / max(1e-9, float(np.linalg.norm(c)))
        loo_scores.append(float(np.dot(embs[i], c)))
    arr = np.asarray(loo_scores, dtype=np.float32)
    mean_s = float(np.mean(arr))
    p10_s = float(np.percentile(arr, 10))
    std_s = float(np.std(arr))
    # Few templates make leave-one-out p10 noisy; blend toward the mean and cap
    # the ceiling so a lucky 3-clip alignment cannot produce an over-strict
    # threshold that rejects normal short owner commands and triggers re-enroll.
    base = p10_s if n >= 5 else min(p10_s, mean_s - 0.08)
    auto_thr = max(0.28, min(0.44, base - 0.12))
    return {
        "mean_self_score": round(mean_s, 4),
        "p10_self_score": round(p10_s, 4),
        "std_self_score": round(std_s, 4),
        "threshold": round(auto_thr, 4),
    }


def _score_against_profile(emb: np.ndarray, owner: np.ndarray, bank: np.ndarray | None) -> tuple[float, float, float]:
    centroid_score = float(np.dot(emb, owner))
    if bank is not None and bank.shape[0] >= 2:
        sims = np.sort(bank @ emb)[::-1]
        k = min(3, sims.shape[0])
        top_k_score = float(np.mean(sims[:k]))
        combined = 0.55 * top_k_score + 0.45 * centroid_score
        return combined, centroid_score, top_k_score
    return centroid_score, centroid_score, centroid_score


def enroll_neural(
    clips: list[np.ndarray],
    *,
    speaker: str = "owner",
    session_seconds: float = 0.0,
    append: bool = False,
) -> dict[str, Any]:
    """Build a multi-template neural voiceprint + auto-calibrated threshold.

    Trims silence from every clip using bandpass + adaptive VAD, rejects outlier
    noisy segments, saves ``owner.npy``, ``owner_bank.npy``, and
    ``owner_profile.json``.
    """
    if not NEURAL_MODEL.is_file() and not ensure_neural_model():
        raise RuntimeError("Neural voice model unavailable.")

    clean_segments: list[np.ndarray] = []
    total_speech_sec = 0.0
    for clip in clips:
        speech, sec = trim_silence_vad(clip, sample_rate=SAMPLE_RATE)
        if sec < 0.70 or speech.size < int(0.70 * SAMPLE_RATE):
            continue
        total_speech_sec += sec
        windows = _segment_audio_windows(speech)
        clean_segments.extend(windows if windows else [speech])

    if not clean_segments:
        raise ValueError("No clear speech detected — speak closer to the mic and try again.")

    raw_embs = [neural_embed(seg, trim=False) for seg in clean_segments]
    mat = np.stack(raw_embs, axis=0).astype(np.float32)

    # Reject bad/noisy outlier clips if we have plenty of clean segments.
    if mat.shape[0] >= 5:
        prelim = np.mean(mat, axis=0)
        prelim = prelim / max(1e-9, float(np.linalg.norm(prelim)))
        sims = mat @ prelim
        keep = sims >= max(0.25, float(np.percentile(sims, 15)) - 0.05)
        if int(keep.sum()) >= 3:
            mat = mat[keep]

    # Quick enrollment accumulates into the existing bank instead of replacing
    # it, so a short 3-clip run can never wipe out a stronger previous print or
    # swing the calibration threshold wildly between runs.
    if append:
        old = _neural_bank()
        if old is not None and old.shape[0] > 0:
            mat = np.concatenate([old, mat], axis=0)
            if mat.shape[0] > 24:
                mat = mat[-24:]

    mean = np.mean(mat, axis=0)
    mean = (mean / max(1e-9, float(np.linalg.norm(mean)))).astype(np.float32)
    stats = _compute_bank_stats(mat)
    grade = _quality_grade(stats["mean_self_score"], total_speech_sec, int(mat.shape[0]))

    NEURAL_DIR.mkdir(parents=True, exist_ok=True)
    np.save(NEURAL_PRINT, mean)
    np.save(NEURAL_BANK, mat)
    profile = {
        "speaker": (speaker or "owner").strip().lower(),
        "engine": "wespeaker_resnet34_lm_bank",
        "segments": int(mat.shape[0]),
        "clips_input": len(clips),
        "speech_seconds": round(total_speech_sec, 2),
        "session_seconds": round(float(session_seconds or total_speech_sec), 2),
        "quality_grade": grade,
        "calibrated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **stats,
    }
    NEURAL_PROFILE.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    _clear_neural_caches()

    with _lock:
        store = _load_store()
        store["enabled"] = True
        store["engine"] = "neural"
        _save_store(store)

    return {
        "engine": "neural",
        "clips": len(clips),
        "segments": int(mat.shape[0]),
        "speech_seconds": round(total_speech_sec, 2),
        "threshold": stats["threshold"],
        "mean_self_score": stats["mean_self_score"],
        "quality_grade": grade,
        "enabled": True,
        "path": str(NEURAL_PRINT),
        "profile_path": str(NEURAL_PROFILE),
    }


def neural_verify(audio: np.ndarray, threshold: float | None = None) -> dict[str, Any]:
    """Verify audio using multi-template WeSpeaker ResNet34-LM."""
    owner = _neural_owner()
    if owner is None or not NEURAL_MODEL.is_file():
        return {"verified": False, "engine": "neural", "score": None,
                "not_enrolled": True, "reason": "Neural voiceprint not enrolled."}

    speech, active_sec = trim_silence_vad(audio, sample_rate=SAMPLE_RATE)
    if active_sec < NEURAL_MIN_SECONDS or speech.size < int(NEURAL_MIN_SECONDS * SAMPLE_RATE):
        return {
            "verified": None,
            "engine": "neural",
            "score": None,
            "speech_seconds": round(active_sec, 2),
            "reason": "Clip too short to judge.",
        }

    thr = _active_neural_threshold(threshold)
    bank = _neural_bank()
    emb = neural_embed(speech, trim=False)
    score, centroid_s, topk_s = _score_against_profile(emb, owner, bank)
    matched = score >= thr
    return {
        "verified": bool(matched),
        "speaker": (_neural_profile().get("speaker") or "owner") if matched else None,
        "engine": "neural_bank" if (bank is not None and bank.shape[0] >= 2) else "neural",
        "score": round(score, 4),
        "centroid_score": round(centroid_s, 4),
        "top_k_score": round(topk_s, 4),
        "threshold": round(thr, 4),
        "speech_seconds": round(active_sec, 2),
    }


def forget_neural() -> bool:
    had = NEURAL_PRINT.is_file() or NEURAL_BANK.is_file() or NEURAL_PROFILE.is_file()
    NEURAL_PRINT.unlink(missing_ok=True)
    NEURAL_BANK.unlink(missing_ok=True)
    NEURAL_PROFILE.unlink(missing_ok=True)
    _clear_neural_caches()
    return had


# ── Interactive Speech-Aware Recorder & 60s Guided Calibration ────────────────


def record_clip(seconds: float = 3.0, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    import sounddevice as sd

    frames = int(max(1.0, min(12.0, seconds)) * sample_rate)
    rec = sd.rec(frames, samplerate=sample_rate, channels=1, dtype="int16")
    sd.wait()
    return rec.reshape(-1)


def record_speech_segment(
    *,
    target_speech_sec: float = 5.5,
    max_wait_sec: float = 12.0,
    silence_stop_sec: float = 1.25,
    sample_rate: int = SAMPLE_RATE,
    stop_event: threading.Event | None = None,
    on_level: Callable[[float, float], None] | None = None,
) -> tuple[np.ndarray, float]:
    """Capture a natural spoken answer — waits for speech, stops on silence.

    Never blindly records 3 seconds of silence while the user reads the prompt.
    Returns ``(raw_int16_pcm, detected_speech_seconds)``.
    """
    import sounddevice as sd

    chunk = 1024  # 64 ms
    captured: list[np.ndarray] = []
    started = False
    speech_sec = 0.0
    last_voice_t = 0.0
    noise_floor = 0.008
    t0 = time.monotonic()

    with sd.InputStream(samplerate=sample_rate, channels=1, dtype="int16", blocksize=chunk) as stream:
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            now = time.monotonic()
            elapsed = now - t0
            if elapsed >= max_wait_sec:
                break
            data, _overflow = stream.read(chunk)
            pcm = np.asarray(data, dtype=np.int16).reshape(-1)
            captured.append(pcm.copy())

            flt = pcm.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(flt * flt) + 1e-12))
            if rms < noise_floor * 2.0 and not started:
                noise_floor = max(0.004, min(0.04, noise_floor * 0.92 + rms * 0.08))
            is_voice = rms >= max(0.015, noise_floor * 2.5)
            if is_voice:
                started = True
                speech_sec += chunk / sample_rate
                last_voice_t = now
            if on_level:
                try:
                    on_level(min(1.0, rms * 8.0), speech_sec)
                except Exception:
                    pass
            if started and speech_sec >= target_speech_sec and (now - last_voice_t) >= silence_stop_sec:
                break
            if started and speech_sec >= 2.2 and (now - last_voice_t) >= max(silence_stop_sec, 1.8):
                break

    if not captured:
        return np.zeros(0, dtype=np.int16), 0.0
    raw = np.concatenate(captured)
    _, clean_sec = trim_silence_vad(raw, sample_rate=sample_rate)
    return raw, clean_sec


def _speak_cue_sync(text: str) -> None:
    """Short offline prompt cue via macOS `say` so JARVIS talks during calibration."""
    try:
        import platform
        import subprocess

        if platform.system() != "Darwin":
            return
        subprocess.run(
            ["say", "-r", "190", text],
            capture_output=True,
            timeout=15,
            check=False,
        )
        time.sleep(0.25)  # Tiny tail so mic never records speaker echo
    except Exception:
        pass


def calibrate_voice_session(
    speaker: str = "owner",
    *,
    speak_prompts: bool = True,
    stop_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run an interactive ~60-second guided voice calibration session.

    Speaks/displays 8 varied prompts (English, Hinglish, commands, numbers,
    soft tone, fast commands, free speech, final lock check), strips silence
    with VAD, auto-retries quiet prompts once, builds the multi-template
    WeSpeaker ResNet34-LM voice bank + auto-calibrated threshold, and runs a
    self-verification check on the final clip.
    """
    if _calibrating.is_set():
        return {"ok": False, "error": "Voice calibration is already running."}

    _calibrating.set()
    t_start = time.monotonic()
    clips: list[np.ndarray] = []
    total_clean_sec = 0.0

    def _emit(payload: dict[str, Any]) -> None:
        if on_progress:
            try:
                on_progress(payload)
            except Exception:
                pass

    try:
        if not NEURAL_MODEL.is_file() and not ensure_neural_model():
            return {"ok": False, "error": "Neural voice model unavailable."}

        total_steps = len(CALIBRATION_PROMPTS)
        for idx, step in enumerate(CALIBRATION_PROMPTS, start=1):
            if stop_event is not None and stop_event.is_set():
                return {"ok": False, "error": "Calibration cancelled."}

            _emit({
                "stage": "prompt",
                "step": idx,
                "total": total_steps,
                "label": step["label"],
                "text": step["text"],
                "speech_seconds": round(total_clean_sec, 1),
                "elapsed_sec": round(time.monotonic() - t_start, 1),
            })

            if speak_prompts:
                _speak_cue_sync(step["say"])

            got_clip: np.ndarray | None = None
            got_sec = 0.0
            for attempt in range(2):
                if stop_event is not None and stop_event.is_set():
                    return {"ok": False, "error": "Calibration cancelled."}
                _emit({
                    "stage": "listening",
                    "step": idx,
                    "total": total_steps,
                    "label": step["label"],
                    "text": step["text"],
                    "attempt": attempt + 1,
                    "speech_seconds": round(total_clean_sec, 1),
                    "elapsed_sec": round(time.monotonic() - t_start, 1),
                })
                raw, clean_sec = record_speech_segment(
                    target_speech_sec=float(step["target_sec"]),
                    max_wait_sec=float(step["max_sec"]),
                    stop_event=stop_event,
                    on_level=lambda lvl, sec, i=idx: _emit({
                        "stage": "level",
                        "step": i,
                        "total": total_steps,
                        "level": round(lvl, 3),
                        "clip_sec": round(sec, 1),
                        "speech_seconds": round(total_clean_sec + sec, 1),
                        "elapsed_sec": round(time.monotonic() - t_start, 1),
                    }),
                )
                if clean_sec >= 1.2:
                    got_clip = raw
                    got_sec = clean_sec
                    break
                _emit({
                    "stage": "retry",
                    "step": idx,
                    "total": total_steps,
                    "message": f"Step {idx}: thoda aur clearly aur mic ke paas boliye (retry).",
                })
                if speak_prompts and attempt == 0:
                    _speak_cue_sync("Too quiet. Please speak that line again.")

            if got_clip is not None:
                clips.append(got_clip)
                total_clean_sec += got_sec

        if len(clips) < 2 or total_clean_sec < 4.0:
            return {
                "ok": False,
                "error": (
                    f"Not enough clear speech captured ({total_clean_sec:.1f}s). "
                    "Check mic permission/input level and try again."
                ),
            }

        _emit({"stage": "building", "step": total_steps, "total": total_steps, "speech_seconds": round(total_clean_sec, 1)})
        session_sec = time.monotonic() - t_start
        # Train on all captured clips except run a verification check against the final one.
        info = enroll_neural(clips, speaker=speaker, session_seconds=session_sec)
        # Update MFCC acoustic fallback cleanly WITHOUT touching neural owner.npy.
        try:
            enroll_audio(speaker, np.concatenate(clips), update_neural=False)
        except Exception as exc:
            log.debug("MFCC fallback enroll skipped: %s", exc)

        # Self-verification check on the final prompt clip.
        verify_res = neural_verify(clips[-1])
        info["self_check_score"] = verify_res.get("score")
        info["self_check_verified"] = bool(verify_res.get("verified"))
        info["session_seconds"] = round(session_sec, 1)
        info["ok"] = True

        if speak_prompts:
            _speak_cue_sync(
                f"Voice calibration complete. Saved permanently with {info['quality_grade']} quality."
            )

        _emit({"stage": "done", **info})
        return info
    except Exception as exc:
        return {"ok": False, "error": f"Voice calibration failed: {exc}"}
    finally:
        _calibrating.clear()


# ── Pure NumPy/SciPy Acoustic Fallback (memory/voiceprints.json) ─────────────


def _mel_filterbank(n_filters: int = 26, n_fft: int = 512, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    def hz_to_mel(hz: float) -> float:
        return 2595.0 * math.log10(1.0 + hz / 700.0)

    def mel_to_hz(mel: float) -> float:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    low_mel = hz_to_mel(60.0)
    high_mel = hz_to_mel(sample_rate / 2.0)
    mel_pts = np.linspace(low_mel, high_mel, n_filters + 2)
    hz_pts = np.array([mel_to_hz(m) for m in mel_pts])
    bins = np.floor((n_fft + 1) * hz_pts / sample_rate).astype(int)

    fbank = np.zeros((n_filters, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_filters + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center > left:
            for k in range(left, min(center, fbank.shape[1])):
                fbank[m - 1, k] = (k - left) / (center - left)
        if right > center:
            for k in range(max(0, center), min(right, fbank.shape[1])):
                fbank[m - 1, k] = (right - k) / (right - center)
    return fbank


_FBANK_CACHE = _mel_filterbank()


def extract_voiceprint(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Extract an L2-normalized MFCC + spectral voiceprint vector."""
    x = _normalize_audio(audio)
    if x.size < int(sample_rate * MIN_ACTIVE_SECONDS):
        raise ValueError("Audio clip is too short — speak for at least 1–2 seconds.")

    x = np.append(x[0], x[1:] - 0.97 * x[:-1])
    frame_len = 512
    hop = 160
    if x.size < frame_len:
        raise ValueError("Audio clip is too short for analysis.")

    n_frames = 1 + (x.size - frame_len) // hop
    idx = np.arange(frame_len)[None, :] + np.arange(n_frames)[:, None] * hop
    frames = x[idx]

    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    peak = float(np.max(rms))
    if peak < 0.008:
        raise ValueError("Audio is too quiet — no speech detected.")
    active_mask = rms >= max(0.006, peak * 0.16)
    active_frames = frames[active_mask]
    if active_frames.shape[0] < max(10, int(MIN_ACTIVE_SECONDS * sample_rate / hop)):
        raise ValueError("Not enough spoken audio detected — try speaking closer to the mic.")

    window = np.hanning(frame_len).astype(np.float32)
    mag = np.abs(np.fft.rfft(active_frames * window, n=frame_len))
    power = (mag * mag) / frame_len

    fbank = _FBANK_CACHE if sample_rate == SAMPLE_RATE else _mel_filterbank(sample_rate=sample_rate)
    mel_e = np.dot(power, fbank.T)
    log_mel = np.log(np.maximum(mel_e, 1e-10))
    mfcc = dct(log_mel, type=2, axis=1, norm="ortho")[:, 1:17]

    mfcc_mean = np.mean(mfcc, axis=0)
    mfcc_std = np.std(mfcc, axis=0)
    mel_norm = log_mel - np.mean(log_mel, axis=1, keepdims=True)
    mel_shape = np.mean(mel_norm, axis=0)[:16]

    freqs = np.fft.rfftfreq(frame_len, 1.0 / sample_rate)
    mag_sum = np.sum(mag, axis=1) + 1e-10
    centroid = np.sum(mag * freqs[None, :], axis=1) / mag_sum
    bandwidth = np.sqrt(np.sum(mag * ((freqs[None, :] - centroid[:, None]) ** 2), axis=1) / mag_sum)
    zcr = np.mean(np.abs(np.diff(np.signbit(active_frames), axis=1)), axis=1)

    extra = np.array(
        [
            float(np.mean(centroid)) / 4000.0,
            float(np.std(centroid)) / 2000.0,
            float(np.mean(bandwidth)) / 3000.0,
            float(np.mean(zcr)) * 5.0,
        ],
        dtype=np.float32,
    )

    vec = np.concatenate([mfcc_mean, mfcc_std * 0.45, mel_shape * 0.35, extra]).astype(np.float32)
    norm = float(np.linalg.norm(vec))
    if norm < 1e-9:
        raise ValueError("Could not compute a valid voiceprint.")
    return vec / norm


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom < 1e-9:
        return 0.0
    return float(np.dot(va, vb) / denom)


def _load_store(store_path: Path | None = None) -> dict[str, Any]:
    path = Path(store_path or VOICEPRINT_PATH)
    if not path.is_file():
        return {"enabled": False, "threshold": DEFAULT_THRESHOLD, "speakers": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("enabled", False)
            data.setdefault("threshold", DEFAULT_THRESHOLD)
            data.setdefault("speakers", {})
            return data
    except Exception:
        pass
    return {"enabled": False, "threshold": DEFAULT_THRESHOLD, "speakers": {}}


def _save_store(data: dict[str, Any], store_path: Path | None = None) -> None:
    path = Path(store_path or VOICEPRINT_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def enroll_audio(
    speaker: str,
    audio: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    store_path: Path | None = None,
    *,
    update_neural: bool = False,
) -> dict[str, Any]:
    """Enroll (or refine) MFCC fallback voiceprint (never pollutes neural owner.npy by default)."""
    name = (speaker or "primary").strip().lower()
    emb = extract_voiceprint(audio, sample_rate=sample_rate)
    with _lock:
        store = _load_store(store_path)
        existing = store["speakers"].get(name)
        if existing and isinstance(existing.get("embedding"), list):
            old_emb = np.asarray(existing["embedding"], dtype=np.float32)
            n = int(existing.get("samples", 1))
            if old_emb.shape == emb.shape:
                merged = (old_emb * n + emb) / float(n + 1)
                merged = merged / max(1e-9, float(np.linalg.norm(merged)))
                samples = n + 1
            else:
                merged, samples = emb, 1
        else:
            merged, samples = emb, 1
        store["speakers"][name] = {
            "embedding": [round(float(v), 6) for v in merged.tolist()],
            "samples": samples,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        store["enabled"] = True
        _save_store(store, store_path)

    neural_updated = False
    if update_neural and store_path is None and sample_rate == SAMPLE_RATE and NEURAL_MODEL.is_file():
        try:
            enroll_neural([audio], speaker=name)
            neural_updated = True
        except Exception as exc:
            log.debug("Neural enroll skipped: %s", exc)

    return {
        "speaker": name,
        "samples": samples,
        "enabled": True,
        "neural_updated": neural_updated,
    }


def verify_audio(
    audio: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    threshold: float | None = None,
    store_path: Path | None = None,
) -> dict[str, Any]:
    """Verify audio against enrolled voiceprints (prefers Neural WeSpeaker bank)."""
    if store_path is None and sample_rate == SAMPLE_RATE and neural_active():
        try:
            res = neural_verify(audio, threshold=threshold)
            if res.get("verified") is not None:
                return res
        except Exception as exc:
            log.warning("Neural verify failed, falling back to MFCC: %s", exc)

    with _lock:
        store = _load_store(store_path)
    speakers = store.get("speakers") or {}
    if not speakers:
        return {"verified": True, "speaker": None, "engine": "none", "score": 0.0, "reason": "No voiceprints enrolled yet."}

    thr = float(threshold if threshold is not None else store.get("threshold", DEFAULT_THRESHOLD))
    emb = extract_voiceprint(audio, sample_rate=sample_rate)
    best_name = ""
    best_score = -1.0
    for name, info in speakers.items():
        ref = np.asarray(info.get("embedding") or [], dtype=np.float32)
        if ref.shape != emb.shape:
            continue
        score = cosine_similarity(emb, ref)
        if score > best_score:
            best_score = score
            best_name = name

    matched = best_score >= thr
    return {
        "verified": bool(matched),
        "speaker": best_name if matched else None,
        "best_candidate": best_name,
        "engine": "mfcc",
        "score": round(best_score, 4),
        "threshold": thr,
    }


def is_owner_live(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> tuple[bool, float | None, str]:
    """Fast fail-safe check for live mic gating.

    Returns (allowed, score, engine). Never raises — if the model fails or
    nothing is enrolled, returns (True, None, 'open').
    """
    try:
        if _calibrating.is_set():
            return False, None, "calibrating"
        store = _load_store()
        if not store.get("enabled", False):
            return True, None, "disabled"
        if sample_rate == SAMPLE_RATE and neural_active():
            res = neural_verify(audio)
            if res.get("verified") is None:
                return True, None, "neural_short"
            return bool(res["verified"]), res.get("score"), res.get("engine", "neural")
        if not (store.get("speakers") or {}):
            return True, None, "unenrolled"
        res = verify_audio(audio, sample_rate=sample_rate)
        return bool(res["verified"]), res.get("score"), "mfcc"
    except Exception as exc:
        log.debug("is_owner_live fallback open: %s", exc)
        return True, None, "error"


def set_enabled(enabled: bool, store_path: Path | None = None) -> dict[str, Any]:
    with _lock:
        store = _load_store(store_path)
        store["enabled"] = bool(enabled)
        _save_store(store, store_path)
    return get_status(store_path)


def reset_voiceprints(speaker: str = "", store_path: Path | None = None) -> dict[str, Any]:
    with _lock:
        store = _load_store(store_path)
        if speaker.strip():
            store["speakers"].pop(speaker.strip().lower(), None)
        else:
            store["speakers"] = {}
            store["enabled"] = False
            if store_path is None:
                forget_neural()
        _save_store(store, store_path)
    return get_status(store_path)


def has_any_voiceprint() -> bool:
    if neural_active():
        return True
    store = _load_store()
    return bool(store.get("speakers"))


def get_status(store_path: Path | None = None) -> dict[str, Any]:
    with _lock:
        store = _load_store(store_path)
    speakers = store.get("speakers") or {}
    prof = _neural_profile() if store_path is None else {}
    n_active = store_path is None and neural_active()
    return {
        "enabled": bool(store.get("enabled", False)),
        "threshold": _active_neural_threshold() if n_active else float(store.get("threshold", DEFAULT_THRESHOLD)),
        "neural_model_ready": neural_model_ready(),
        "neural_enrolled": n_active,
        "calibrating": _calibrating.is_set(),
        "active_engine": ("neural_bank" if (_neural_bank() is not None) else "neural") if n_active else ("mfcc" if speakers else "none"),
        "profile": prof,
        "quality_grade": prof.get("quality_grade", "LEGACY" if n_active else "NONE"),
        "speech_seconds": prof.get("speech_seconds", 0.0),
        "segments": prof.get("segments", 0),
        "mean_self_score": prof.get("mean_self_score"),
        "speakers": {k: {"samples": v.get("samples", 1), "updated_at": v.get("updated_at", "")} for k, v in speakers.items()},
        "count": len(speakers) + (1 if n_active else 0),
        "path": str(Path(store_path or VOICEPRINT_PATH)),
    }
