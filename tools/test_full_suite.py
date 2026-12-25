"""End-to-end tests for the full unified JARVIS (OpenJarvis + OpenUltron + Live UI)."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ultron_voice_fx, wake_word
from core.voice_gate import VoiceGate
from plugins import jarvis_operators, openjarvis_suite


class SileroAndWakeWordTests(unittest.TestCase):
    def test_voice_gate_baseline_always_works(self) -> None:
        gate = VoiceGate(noise_gate_enabled=True, voice_lock_enabled=False, use_silero=False)
        silence = np.zeros(1024, dtype=np.int16)
        self.assertEqual(gate.process(silence), [])

    @unittest.skipUnless(wake_word.is_installed(), "Optional openwakeword package not installed")
    def test_silero_vad_active_in_voice_gate(self) -> None:
        gate = VoiceGate(noise_gate_enabled=True, voice_lock_enabled=False, use_silero=True)
        self.assertTrue(gate.silero_active, "Silero VAD ONNX model should be active")
        silence = np.zeros(1024, dtype=np.int16)
        self.assertEqual(gate.process(silence), [])
        st = gate.stats()
        self.assertIn("silero_vad", st)
        self.assertTrue(st["silero_vad"])

    @unittest.skipUnless(wake_word.is_ready(), "Optional openwakeword models not downloaded")
    def test_wake_word_onnx_model_loads(self) -> None:
        self.assertTrue(wake_word.is_ready())
        det = wake_word.WakeWordDetector(on_detect=lambda: None)
        ok = det.start()
        try:
            self.assertTrue(ok, "hey_jarvis_v0.1.onnx must load cleanly")
        finally:
            det.stop()


class OpenJarvisSuiteTests(unittest.TestCase):
    def test_calc_git_sqlite_read_file(self) -> None:
        self.assertIn("268", openjarvis_suite.run({"action": "calc", "expression": "sqrt(144) + 2**8"}))
        git_out = openjarvis_suite.run({"action": "git", "path": str(ROOT), "subcommand": "status"})
        self.assertIsInstance(git_out, str)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            c = sqlite3.connect(str(db))
            c.execute("CREATE TABLE items (name TEXT)")
            c.execute("INSERT INTO items VALUES ('jarvis')")
            c.commit()
            c.close()
            res = openjarvis_suite.run({"action": "sqlite", "path": str(db), "query": "SELECT name FROM items"})
            self.assertIn("jarvis", res)
            refused = openjarvis_suite.run({"action": "sqlite", "path": str(db), "query": "DROP TABLE items"})
            self.assertIn("read-only", refused.lower())

            sec = Path(tmp) / "sec.txt"
            sec.write_text("key=sk-1234567890abcdefghijklmnop", encoding="utf-8")
            rf = openjarvis_suite.run({"action": "read_file", "path": str(sec)})
            self.assertNotIn("sk-1234567890", rf)
            self.assertIn("[REDACTED:api_key]", rf)


class OpenUltronFeaturesTests(unittest.TestCase):
    def test_operators_list_and_run(self) -> None:
        lst = jarvis_operators.run({"action": "list"})
        for op in ("system_monitor", "knowledge_curator", "researcher", "news_digest"):
            self.assertIn(op, lst)
        sm = jarvis_operators.run({"action": "run", "operator": "system_monitor"})
        self.assertIn("System Monitor Operator", sm)
        kc = jarvis_operators.run({"action": "run", "operator": "knowledge_curator"})
        self.assertIn("Knowledge Curator Operator", kc)

    def test_voice_fx_and_hinglish_detector(self) -> None:
        self.assertTrue(ultron_voice_fx.is_hindi_or_hinglish("bhai yeh sab sahi hai"))
        self.assertFalse(ultron_voice_fx.is_hindi_or_hinglish("open the browser window"))
        t = np.arange(16000, dtype=np.float32) / 16000.0
        tone = 0.4 * np.sin(2 * np.pi * 220.0 * t)
        y = ultron_voice_fx.apply_jarvis_fx(tone, 16000, amount=0.65)
        self.assertEqual(y.shape, tone.shape)
        self.assertLessEqual(float(np.max(np.abs(y))), 0.91)

    def test_ultron_orb_assets_copied(self) -> None:
        orb_dir = ROOT / "dashboard" / "static" / "ultron_orb"
        for name in ("idle.webp", "hearing.webp", "speaking.webp", "thinking.webp", "error.webp"):
            self.assertTrue((orb_dir / name).is_file(), f"Missing {name}")


class BackendRouteTests(unittest.TestCase):
    def test_server_routes_no_duplicate_api_files(self) -> None:
        src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
        self.assertEqual(src.count('@app.get("/api/files")'), 1)
        for act in ("toggle_classic_hud", "toggle_voice_lock", "toggle_noise_gate", "operator_system", "brain_audit"):
            self.assertIn(f'"{act}"', src)


class AllNativeButtonsTests(unittest.TestCase):
    def test_controls_and_dock_buttons_click_cleanly(self) -> None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from gui.window import MainWindow

        app = QApplication.instance() or QApplication([])
        ui = MainWindow(str(ROOT / "models" / "face.glb"))
        ui.resize(1100, 740)
        ui.show()
        app.processEvents()
        try:
            ui._ctrl_btn.click()
            app.processEvents()
            self.assertTrue(ui._ctrl_drawer.isVisible())
            # Must stay inside the viewport!
            self.assertGreaterEqual(ui._ctrl_drawer.geometry().top(), 0)
            self.assertLessEqual(ui._ctrl_drawer.geometry().bottom(), ui.centralWidget().height())
            for btn in (ui._vlock_btn, ui._ngate_btn, ui._olock_btn, ui._mute_btn, ui._interrupt_btn):
                self.assertTrue(btn.isEnabled())
            ui._close_controls()
            app.processEvents()
        finally:
            ui.close()


if __name__ == "__main__":
    unittest.main()
