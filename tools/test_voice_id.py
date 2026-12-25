"""Unit tests for offline Voice ID speaker recognition and its JARVIS plugin."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core import voice_id
from plugins import voice_id as voice_id_plugin


def _synth_voice(f0: float, formants: tuple[float, float], duration: float = 2.0, seed: int = 0) -> np.ndarray:
    """Create a deterministic synthetic voiced signal with distinct pitch and formant envelope."""
    rng = np.random.default_rng(seed)
    sr = voice_id.SAMPLE_RATE
    t = np.linspace(0, duration, int(sr * duration), endpoint=False)
    sig = np.zeros_like(t, dtype=np.float32)
    f1, f2 = formants
    for k in range(1, 22):
        freq = f0 * k
        if freq >= sr / 2:
            break
        # Simple dual-formant Gaussian spectral envelope
        amp = np.exp(-((freq - f1) ** 2) / (2 * 260**2)) + 0.7 * np.exp(-((freq - f2) ** 2) / (2 * 420**2))
        sig += float(amp) * np.sin(2 * np.pi * freq * t + rng.uniform(0, 2 * np.pi))
    # Subtle amplitude modulation simulating syllables
    env = 0.65 + 0.35 * np.sin(2 * np.pi * 3.5 * t)
    sig = sig * env
    sig = sig / max(1e-6, float(np.max(np.abs(sig)))) * 0.5
    sig += rng.normal(0, 0.004, size=sig.shape).astype(np.float32)
    return sig


class VoiceIDTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Path(self.tmp.name) / "voiceprints.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_silence_rejected(self) -> None:
        silence = np.zeros(voice_id.SAMPLE_RATE * 2, dtype=np.int16)
        with self.assertRaises(ValueError):
            voice_id.extract_voiceprint(silence)

    def test_enroll_and_verify_distinguishes_speakers(self) -> None:
        alice_1 = _synth_voice(210.0, (550.0, 1950.0), seed=1)
        alice_2 = _synth_voice(214.0, (560.0, 1980.0), seed=2)
        bob = _synth_voice(108.0, (320.0, 1180.0), seed=3)

        info = voice_id.enroll_audio("alice", alice_1, store_path=self.store)
        self.assertEqual(info["speaker"], "alice")
        self.assertEqual(info["samples"], 1)

        match = voice_id.verify_audio(alice_2, store_path=self.store)
        self.assertTrue(match["verified"], f"Expected match, got {match}")
        self.assertEqual(match["speaker"], "alice")

        other = voice_id.verify_audio(bob, store_path=self.store)
        self.assertFalse(other["verified"], f"Expected rejection for different speaker, got {other}")
        self.assertLess(other["score"], match["score"])

        # Second enrollment increments sample count
        info2 = voice_id.enroll_audio("alice", alice_2, store_path=self.store)
        self.assertEqual(info2["samples"], 2)

        # Toggle & reset
        st_off = voice_id.set_enabled(False, store_path=self.store)
        self.assertFalse(st_off["enabled"])
        st_reset = voice_id.reset_voiceprints(store_path=self.store)
        self.assertEqual(st_reset["count"], 0)

    def test_plugin_contract_and_status(self) -> None:
        self.assertEqual(voice_id_plugin.PLUGIN["name"], "voice_id")
        with patch.object(voice_id, "VOICEPRINT_PATH", self.store):
            out = voice_id_plugin.run({"action": "status"}, player=None)
            self.assertIn("Voice status:", out)
            self.assertIn("wake word", out.lower())
            self.assertIn("whisper", out.lower())


if __name__ == "__main__":
    unittest.main()
