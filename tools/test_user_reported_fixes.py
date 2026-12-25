"""Regressions for voice-ID loop, HUD front-raising and whole-Mac file search."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from core.action_loader import discover_actions
from core.plugin_loader import discover_plugins
from actions import file_controller
from gui import window as gui_window

ROOT = Path(__file__).resolve().parents[1]


class VoiceIdModelIsolationTests(unittest.TestCase):
    def test_voice_id_never_advertised_to_the_model(self):
        actions = discover_actions(actions_dir=ROOT / "actions")
        plugins = discover_plugins(
            plugins_dir=ROOT / "plugins",
            core_tool_names=actions.names(),
        )
        names = [d["name"] for d in plugins.get_tool_declarations()]
        self.assertNotIn("voice_id", names)
        self.assertTrue(plugins.has("voice_id"))
        self.assertTrue(plugins._plugins["voice_id"].local_only)

    def test_model_cannot_reset_voiceprints_through_plugin(self):
        actions = discover_actions(actions_dir=ROOT / "actions")
        plugins = discover_plugins(
            plugins_dir=ROOT / "plugins",
            core_tool_names=actions.names(),
        )
        with mock.patch("plugins.voice_id.voice_id.reset_voiceprints") as reset:
            out = plugins.run("voice_id", {"action": "reset"}, _from_model=True)
            reset.assert_not_called()
            self.assertIn("local HUD control", out)


class WholeMacFileSearchTests(unittest.TestCase):
    def test_find_uses_spotlight_across_whole_mac(self):
        fake_hits = ["📄 invoice.pdf (12.0 KB) — /Volumes/Drive/Docs"]
        with mock.patch.object(file_controller, "_OS", "Darwin"), \
             mock.patch.object(file_controller, "_spotlight_find", return_value=fake_hits) as spot:
            out = file_controller.find_files(name="invoice", path="mac")
            spot.assert_called_once_with("invoice", "", 20)
            self.assertIn("Spotlight", out)
            self.assertIn("invoice.pdf", out)

    def test_spotlight_invokes_mdfind(self):
        real_file = ROOT / "readme.md"
        proc = mock.Mock(returncode=0, stdout=f"{real_file}\n")
        with mock.patch.object(file_controller.subprocess, "run", return_value=proc) as run:
            hits = file_controller._spotlight_find("readme", ".md", 10)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][0], "mdfind")
            self.assertEqual(len(hits), 1)
            self.assertIn("readme.md", hits[0])


class RaiseFocusTests(unittest.TestCase):
    def test_macos_activates_ns_app_and_orders_window_front(self):
        ns_win = mock.Mock()
        ns_win.title.return_value = "JARVIS"
        ns_app = mock.Mock(windows=lambda: [ns_win])
        fake_appkit = mock.Mock(
            NSApp=ns_app,
            NSApplicationActivationPolicyRegular=0,
        )
        fake = mock.Mock()
        fake.isMinimized.return_value = False
        fake.isVisible.return_value = True
        fake.windowTitle.return_value = "JARVIS"

        with mock.patch.object(gui_window, "_OS", "Darwin"), \
             mock.patch.dict("sys.modules", {"AppKit": fake_appkit}):
            gui_window.MainWindow._raise_focus(fake)

        fake.raise_.assert_called_once()
        fake.activateWindow.assert_called_once()
        ns_app.activateIgnoringOtherApps_.assert_called_once_with(True)
        ns_win.makeKeyAndOrderFront_.assert_called_once_with(None)


if __name__ == "__main__":
    unittest.main()
