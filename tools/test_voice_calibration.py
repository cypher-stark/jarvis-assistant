"""Unit tests for the upgraded Neural Voice ID + 60s calibration + VoiceGate."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from core import voice_gate, voice_id
from plugins import voice_id as voice_plugin


def _synth_voice(freq: float = 180.0, sec: float = 2.0, sr: int = 16000) -> np.ndarray:
    t = np.linspace(0, sec, int(sr * sec), endpoint=False)
    # Harmonic rich speech-like tone with gentle amplitude modulation
    env = 0.55 + 0.45 * np.sin(2 * np.pi * 4.0 * t)
    sig = (
        0.55 * np.sin(2 * np.pi * freq * t)
        + 0.25 * np.sin(2 * np.pi * (freq * 2.0) * t)
        + 0.12 * np.sin(2 * np.pi * (freq * 3.0) * t)
    ) * env
    return (sig * 12000.0).astype(np.int16)


class TestVoiceCalibration(unittest.TestCase):
    def test_trim_silence_vad_strips_gaps_and_rejects_silence(self):
        silent = np.zeros(16000 * 2, dtype=np.int16)
        trimmed, sec = voice_id.trim_silence_vad(silent)
        self.assertEqual(sec, 0.0)
        self.assertEqual(trimmed.size, 0)

        # 1.5s silence + 2.0s voice + 1.5s silence
        padded = np.concatenate([
            np.zeros(24000, dtype=np.int16),
            _synth_voice(190.0, 2.0),
            np.zeros(24000, dtype=np.int16),
        ])
        speech, active_sec = voice_id.trim_silence_vad(padded)
        self.assertGreater(active_sec, 1.4)
        self.assertLess(active_sec, 2.6)
        self.assertGreater(speech.size, 16000)

    def test_multi_template_bank_and_auto_threshold(self):
        rng = np.random.default_rng(7)
        owner_base = rng.standard_normal(256).astype(np.float32)
        owner_base /= np.linalg.norm(owner_base)

        def _fake_embed(seg, trim=True):
            noisy = owner_base + 0.12 * rng.standard_normal(256).astype(np.float32)
            return noisy / np.linalg.norm(noisy)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p_model = tmp_dir / "model.onnx"
            p_model.write_bytes(b"fake")
            p_owner = tmp_dir / "owner.npy"
            p_bank = tmp_dir / "owner_bank.npy"
            p_prof = tmp_dir / "owner_profile.json"
            p_store = tmp_dir / "voiceprints.json"

            clips = [_synth_voice(180.0 + i * 5, 2.5) for i in range(4)]
            with (
                mock.patch.object(voice_id, "NEURAL_DIR", tmp_dir),
                mock.patch.object(voice_id, "NEURAL_MODEL", p_model),
                mock.patch.object(voice_id, "NEURAL_PRINT", p_owner),
                mock.patch.object(voice_id, "NEURAL_BANK", p_bank),
                mock.patch.object(voice_id, "NEURAL_PROFILE", p_prof),
                mock.patch.object(voice_id, "VOICEPRINT_PATH", p_store),
                mock.patch.object(voice_id, "neural_embed", side_effect=_fake_embed),
            ):
                voice_id.reload_profile()
                info = voice_id.enroll_neural(clips, speaker="owner", session_seconds=58.0)
                self.assertTrue(p_owner.is_file())
                self.assertTrue(p_bank.is_file())
                self.assertTrue(p_prof.is_file())
                self.assertGreaterEqual(info["segments"], 4)
                self.assertGreaterEqual(info["threshold"], 0.28)
                self.assertLessEqual(info["threshold"], 0.54)

                # Owner matches cleanly
                res_ok = voice_id.neural_verify(_synth_voice(185.0, 2.0))
                self.assertTrue(res_ok["verified"])
                self.assertEqual(res_ok["engine"], "neural_bank")

                # Orthogonal impostor rejected
                impostor = np.zeros(256, dtype=np.float32)
                impostor[0] = 1.0
                impostor -= float(np.dot(impostor, owner_base)) * owner_base
                impostor /= np.linalg.norm(impostor)
                with mock.patch.object(voice_id, "neural_embed", return_value=impostor):
                    res_bad = voice_id.neural_verify(_synth_voice(300.0, 2.0))
                    self.assertFalse(res_bad["verified"])
                voice_id.reload_profile()

    def test_calibrate_session_retries_quiet_prompt_and_locks(self):
        events: list[dict] = []
        calls = [0]

        def _fake_record(**kwargs):
            calls[0] += 1
            # First call too quiet -> triggers auto retry cleanly!
            if calls[0] == 1:
                return np.zeros(8000, dtype=np.int16), 0.1
            return _synth_voice(180.0, 2.2), 2.1

        fake_info = {
            "engine": "neural",
            "clips": 8,
            "segments": 10,
            "speech_seconds": 16.8,
            "threshold": 0.36,
            "mean_self_score": 0.72,
            "quality_grade": "STRONG",
            "enabled": True,
        }
        with (
            mock.patch.object(voice_id, "neural_model_ready", return_value=True),
            mock.patch.object(voice_id, "ensure_neural_model", return_value=True),
            mock.patch.object(voice_id, "NEURAL_MODEL", Path(__file__)),
            mock.patch.object(voice_id, "record_speech_segment", side_effect=_fake_record),
            mock.patch.object(voice_id, "enroll_neural", return_value=dict(fake_info)),
            mock.patch.object(voice_id, "enroll_audio", return_value={"speaker": "owner"}),
            mock.patch.object(voice_id, "neural_verify", return_value={"verified": True, "score": 0.74}),
        ):
            res = voice_id.calibrate_voice_session(
                speaker="owner",
                speak_prompts=False,
                on_progress=events.append,
            )
        self.assertTrue(res["ok"])
        self.assertTrue(res["self_check_verified"])
        self.assertEqual(res["quality_grade"], "STRONG")
        self.assertTrue(any(e.get("stage") == "retry" for e in events))
        self.assertTrue(any(e.get("stage") == "done" for e in events))
        self.assertFalse(voice_id.is_calibrating())

    def test_voice_gate_mutes_during_calibration_and_flushes_pending_verified(self):
        gate = voice_gate.VoiceGate(noise_gate_enabled=False, voice_lock_enabled=True, use_silero=False)
        sample = _synth_voice(180.0, 0.064)  # 1024 samples

        # Muted during calibration
        voice_id._calibrating.set()
        try:
            self.assertEqual(gate.process(sample), [])
        finally:
            voice_id._calibrating.clear()

        # Short verified command sitting in _pending_verified gets flushed immediately!
        gate._pending_verified.append(b"\x01\x02" * 100)
        with (
            mock.patch.object(voice_id, "has_any_voiceprint", return_value=False),
        ):
            out = gate.process(sample)
        self.assertGreaterEqual(len(out), 2)
        self.assertEqual(out[0], b"\x01\x02" * 100)

    def test_plugin_status_and_calibration_prompts(self):
        self.assertGreaterEqual(len(voice_id.CALIBRATION_PROMPTS), 6)
        msg = voice_plugin.run({"action": "status"}, player=None)
        self.assertIn("Voice Lock:", msg)
        self.assertIn("Threshold:", msg)

    def test_jarvis_ui_forwards_all_voice_and_operator_callbacks(self):
        import ui

        for attr in (
            "on_voice_lock_toggle",
            "on_noise_gate_toggle",
            "on_voice_enroll",
            "voice_lock_status",
            "on_run_operator",
            "on_owner_lock_toggle",
        ):
            prop = getattr(ui.JarvisUI, attr, None)
            self.assertIsInstance(prop, property, f"JarvisUI.{attr} must forward to MainWindow")
            self.assertIsNotNone(prop.fset, f"JarvisUI.{attr} must have a setter")


if __name__ == "__main__":
    unittest.main()
