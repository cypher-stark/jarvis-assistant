"""3-Stage Real-Time Live Mic Guard for JARVIS.

Combines:
1. Butterworth Band-Pass Filter (85 Hz - 7400 Hz SOS): kills AC/fan hum,
   desk bumps, laptop whine, and ultrasonic clicks.
2. REAL Silero Neural VAD (silero_vad.onnx, shipped with openwakeword) +
   adaptive SNR room noise floor: rejects keyboard typing, rustling, coughs,
   and ambient noise with neural speech probability.
3. Owner-Only Neural Speaker Lock (OpenUltron WeSpeaker ResNet34-LM ONNX
   with MFCC fallback): blocks TV, YouTube, and OTHER PEOPLE's voices before
   audio ever leaves this Mac.

Zero blocking in process() — speaker verification runs on a worker thread with
a ~0.95 s pre-roll buffer so the owner's opening syllable is never clipped.
"""

from __future__ import annotations

import collections
import logging
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi

from core import voice_id

log = logging.getLogger("jarvis.voice_gate")

SAMPLE_RATE = 16000
CHUNK_SIZE = 1024  # 64 ms at 16 kHz


class _SileroVAD:
    """Lightweight ONNX wrapper around openwakeword's bundled silero_vad.onnx."""

    def __init__(self, sample_rate: int = SAMPLE_RATE) -> None:
        self.sr = np.array(sample_rate, dtype=np.int64)
        self._sess = None
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)
        self.available = False
        self._load()

    def _load(self) -> None:
        try:
            import onnxruntime as ort
            import openwakeword

            model_path = (
                Path(openwakeword.__file__).resolve().parent
                / "resources"
                / "models"
                / "silero_vad.onnx"
            )
            if not model_path.is_file():
                return
            self._sess = ort.InferenceSession(
                str(model_path), providers=["CPUExecutionProvider"]
            )
            self.available = True
        except Exception as exc:
            log.debug("Silero VAD unavailable, falling back to SNR gate: %s", exc)

    def reset(self) -> None:
        self._h.fill(0.0)
        self._c.fill(0.0)

    def speech_prob(self, pcm_i16: np.ndarray) -> float | None:
        if not self.available or self._sess is None:
            return None
        try:
            x = pcm_i16.astype(np.float32) / 32768.0
            if x.size < 512:
                return None
            # Feed 512-sample windows and take the max speech probability.
            best = 0.0
            for start in range(0, x.size - 511, 512):
                win = x[start : start + 512][None, :]
                out, hn, cn = self._sess.run(
                    None,
                    {"input": win, "sr": self.sr, "h": self._h, "c": self._c},
                )
                self._h = hn
                self._c = cn
                best = max(best, float(out[0][0]))
            return best
        except Exception:
            return None


class VoiceGate:
    """Real-time bandpass + Silero Neural VAD + owner-only speaker lock."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        *,
        noise_gate_enabled: bool = True,
        voice_lock_enabled: bool = True,
        use_silero: bool = True,
        vad_threshold: float = 0.42,
        on_event: Callable[[str], None] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.noise_gate_enabled = noise_gate_enabled
        self.voice_lock_enabled = voice_lock_enabled
        self.vad_threshold = float(vad_threshold)
        self._on_event = on_event

        # Stage 1: Band-pass 85 Hz – 7400 Hz
        nyq = sample_rate * 0.5
        lo = max(20.0, 85.0) / nyq
        hi = min(nyq - 200.0, 7400.0) / nyq
        self._sos = butter(4, [lo, hi], btype="bandpass", output="sos")
        self._zi = sosfilt_zi(self._sos) * 0.0

        # Stage 2: Silero Neural VAD + adaptive SNR floor
        self._vad = _SileroVAD(sample_rate) if use_silero else None
        self._noise_floor = 95.0
        self._min_speech_rms = 200.0
        self._snr_mult = 2.1
        self._hangover_sec = 0.45
        self._last_speech_t = 0.0
        self.last_vad_prob = 0.0

        # Stage 3: Owner-Only Speaker Lock
        self._state = "idle"
        self._preroll: collections.deque[np.ndarray] = collections.deque(maxlen=36)
        self._pending_verified: list[bytes] = []
        self._verify_buf: list[np.ndarray] = []
        self._verify_samples = 0
        self._needed_samples = int(sample_rate * 0.80)
        self._owner_until = 0.0
        self._owner_hold_sec = 2.0
        self._rejected_at = 0.0
        self._last_log_t = 0.0

        self._lock = threading.Lock()
        self._verify_gen = 0

        # Telemetry
        self.dropped_noise_frames = 0
        self.dropped_non_owner_utterances = 0
        self.accepted_owner_utterances = 0
        self.last_speaker_score: float | None = None
        self.last_speaker_engine = "none"

    @property
    def silero_active(self) -> bool:
        return bool(self._vad is not None and self._vad.available)

    def stats(self) -> dict:
        return {
            "noise_gate": bool(self.noise_gate_enabled),
            "voice_lock": bool(self.voice_lock_enabled),
            "silero_vad": self.silero_active,
            "vad_prob": round(self.last_vad_prob, 3),
            "noise_floor_rms": round(self._noise_floor, 1),
            "dropped_noise_frames": self.dropped_noise_frames,
            "dropped_non_owner": self.dropped_non_owner_utterances,
            "accepted_owner": self.accepted_owner_utterances,
            "last_score": self.last_speaker_score,
            "last_engine": self.last_speaker_engine,
            "state": self._state,
        }

    def set_noise_gate(self, enabled: bool) -> None:
        self.noise_gate_enabled = bool(enabled)

    def set_voice_lock(self, enabled: bool) -> None:
        self.voice_lock_enabled = bool(enabled)
        if not enabled:
            self.reset()

    def reload_profile(self) -> None:
        voice_id.reload_profile()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._state = "idle"
            self._preroll.clear()
            self._pending_verified.clear()
            self._verify_buf.clear()
            self._verify_samples = 0
            self._owner_until = 0.0
            self._rejected_at = 0.0
            self._verify_gen += 1
        if self._vad is not None:
            self._vad.reset()

    def _emit(self, msg: str, cooldown: float = 2.5) -> None:
        now = time.monotonic()
        if now - self._last_log_t < cooldown:
            return
        self._last_log_t = now
        if self._on_event:
            try:
                self._on_event(msg)
            except Exception:
                pass

    def _filter_frame(self, indata: np.ndarray) -> tuple[np.ndarray, float]:
        x = np.asarray(indata, dtype=np.float32)
        if x.ndim > 1:
            x = x[:, 0]
        if x.size == 0:
            return x.astype(np.int16), 0.0
        y, self._zi = sosfilt(self._sos, x, zi=self._zi)
        rms = float(np.sqrt(np.mean(y * y) + 1e-6))
        y_i16 = np.clip(y, -32768.0, 32767.0).astype(np.int16)
        return y_i16, rms

    def _spawn_verify(self, audio_pcm: np.ndarray, gen: int) -> None:
        def _worker() -> None:
            allowed, score, engine = voice_id.is_owner_live(
                audio_pcm, sample_rate=self.sample_rate
            )
            now = time.monotonic()
            with self._lock:
                if gen != self._verify_gen:
                    return
                self.last_speaker_score = round(score, 3) if score is not None else None
                self.last_speaker_engine = engine
                if allowed:
                    self._state = "owner"
                    self._owner_until = now + self._owner_hold_sec
                    self.accepted_owner_utterances += 1
                    # Preserve every buffered syllable from short commands!
                    while self._preroll:
                        self._pending_verified.append(self._preroll.popleft().tobytes())
                    if score is not None:
                        self._emit(
                            f"Owner voice verified ({engine}, score={score:.2f}).",
                            cooldown=6.0,
                        )
                else:
                    self._state = "rejected"
                    self._rejected_at = now
                    self._preroll.clear()
                    self._pending_verified.clear()
                    self.dropped_non_owner_utterances += 1
                    score_txt = f"{score:.2f}" if score is not None else "low"
                    self._emit(
                        f"Blocked non-owner / background voice ({engine}, score={score_txt}).",
                        cooldown=2.0,
                    )

        threading.Thread(target=_worker, daemon=True, name="JarvisVoiceGate").start()

    def process(self, indata: np.ndarray) -> list[bytes]:
        # While 60s guided calibration is running, keep live mic muted from Gemini.
        if voice_id.is_calibrating():
            return []

        filtered, rms = self._filter_frame(indata)
        if filtered.size == 0:
            return []

        now = time.monotonic()

        # Drain any short command that finished verifying just after a pause.
        pending_out: list[bytes] = []
        with self._lock:
            if self._pending_verified:
                pending_out = self._pending_verified[:]
                self._pending_verified.clear()

        # ── Stage 1 + 2: Bandpass + Silero Neural VAD + Adaptive SNR ─────────
        if self.noise_gate_enabled:
            threshold = max(self._min_speech_rms, self._noise_floor * self._snr_mult)
            energy_ok = rms >= threshold

            vad_prob = self._vad.speech_prob(filtered) if self._vad is not None else None
            if vad_prob is not None:
                self.last_vad_prob = vad_prob
                # Accept if Silero detects speech AND energy isn't near silence,
                # OR if energy is very strong (fast onset on plosives).
                is_speech = (vad_prob >= self.vad_threshold and rms >= self._min_speech_rms * 0.72) or (
                    energy_ok and vad_prob >= 0.22
                )
            else:
                is_speech = energy_ok

            if is_speech:
                self._last_speech_t = now
                self._noise_floor = min(380.0, self._noise_floor * 0.998 + rms * 0.002)
            else:
                self._noise_floor = max(45.0, self._noise_floor * 0.96 + rms * 0.04)

            speech_active = is_speech or (now - self._last_speech_t) <= self._hangover_sec
            if not speech_active:
                self.dropped_noise_frames += 1
                with self._lock:
                    if self._state == "buffering" and (now - self._last_speech_t) > 0.90:
                        self._state = "idle"
                        self._preroll.clear()
                        self._verify_buf.clear()
                        self._verify_samples = 0
                    elif self._state == "rejected" and (now - self._last_speech_t) > 0.55:
                        self._state = "idle"
                        self._preroll.clear()
                    elif self._state == "owner" and now > self._owner_until:
                        self._state = "idle"
                        self._preroll.clear()
                    # NOTE: Do NOT wipe _preroll while state == 'checking'!
                    # A crisp 1-second command often finishes right as neural
                    # verification completes — keep it so _pending_verified flushes it.
                return pending_out
        else:
            self._last_speech_t = now

        # ── Stage 3: Owner-Only Speaker Lock ─────────────────────────────────
        if not self.voice_lock_enabled:
            return pending_out + [filtered.tobytes()]

        if not voice_id.has_any_voiceprint() or not voice_id.get_status().get("enabled", False):
            return pending_out + [filtered.tobytes()]

        with self._lock:
            if self._state == "owner":
                self._owner_until = now + self._owner_hold_sec
                out: list[bytes] = pending_out[:]
                while self._preroll:
                    out.append(self._preroll.popleft().tobytes())
                out.append(filtered.tobytes())
                return out

            if self._state == "rejected":
                # Allow a fresh retry after 1.6s so a single noisy burst never locks out the owner.
                if (now - self._rejected_at) < 1.6:
                    return pending_out
                self._state = "idle"

            self._preroll.append(filtered.copy())
            if self._state == "checking":
                return pending_out

            if self._state == "idle":
                self._state = "buffering"
                self._verify_buf.clear()
                self._verify_samples = 0

            self._verify_buf.append(filtered.copy())
            self._verify_samples += filtered.size
            if self._verify_samples >= self._needed_samples:
                clip = np.concatenate(self._verify_buf)
                self._verify_buf.clear()
                self._verify_samples = 0
                self._state = "checking"
                self._verify_gen += 1
                self._spawn_verify(clip, self._verify_gen)
            return pending_out
