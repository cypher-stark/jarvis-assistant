"""OpenUltron voice utilities — Hindi/Hinglish detector + subtle metallic DSP FX.

Ported cleanly from OpenUltron (src/ultron/ultron_voice.py) with zero extra deps.
"""

from __future__ import annotations

import os
import re

import numpy as np

_HINGLISH_WORDS = {
    "aap", "abhi", "accha", "aur", "baat", "batao", "bhai", "bhi", "bol",
    "chalo", "dekho", "dikhao", "hai", "hain", "haan", "hoon", "hua", "hui",
    "iska", "iske", "isko", "jao", "kar", "karna", "karo", "kholo", "kya",
    "kyu", "liye", "main", "mera", "mere", "meri", "mujhe", "nahi", "nhi",
    "paas", "pehle", "raha", "rahi", "sab", "sahi", "samajh", "se", "sir",
    "suno", "thik", "toh", "tum", "woh", "yaar", "yeh", "zara",
}


def is_hindi_or_hinglish(text: str) -> bool:
    """Detect Devanagari script or Latin-script Hinglish sentences."""
    if not text:
        return False
    if re.search(r"[\u0900-\u097F]", text):
        return True
    words = re.findall(r"[a-z]+", text.lower())
    if not words:
        return False
    hits = sum(1 for w in words if w in _HINGLISH_WORDS)
    return hits >= 2 and hits >= 0.25 * len(words)


def apply_jarvis_fx(audio: np.ndarray, sr: int, amount: float | None = None) -> np.ndarray:
    """Apply subtle metallic resonance + low-end warmth inspired by OpenUltron."""
    from scipy.signal import butter, lfilter

    k = float(os.environ.get("JARVIS_VOICE_FX", "0.65")) if amount is None else float(amount)
    x = audio.mean(axis=1) if audio.ndim > 1 else audio
    x = x.astype(np.float32)
    if k <= 0 or x.size == 0:
        return x
    d = max(1, int(sr * 0.0085))
    a = np.zeros(d + 1, dtype=np.float32)
    a[0], a[d] = 1.0, -0.45
    comb = lfilter([1.0], a, x)
    late = np.concatenate([np.zeros(min(x.size, int(sr * 0.018)), np.float32), x])[: x.size]
    b, a2 = butter(2, min(0.95, 260.0 / (sr / 2.0)))
    low = lfilter(b, a2, x)
    t = np.arange(x.size, dtype=np.float32) / float(sr)
    ring = x * np.sin(2.0 * np.pi * 46.0 * t)
    y = x + k * (0.28 * comb + 0.22 * late + 0.45 * low + 0.08 * ring)
    peak = float(np.max(np.abs(y))) or 1.0
    return (y / peak * 0.9).astype(np.float32)
