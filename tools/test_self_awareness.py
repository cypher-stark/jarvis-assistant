"""Grounded self-awareness: real state, secret-free settings, live introspection."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from core import self_awareness
from actions import self_awareness as self_awareness_action
from core.action_loader import discover_actions
from core.plugin_loader import discover_plugins

ROOT = Path(__file__).resolve().parents[1]
FAKE_SECRET = "AIzaSyD" + "x" * 30
FAKE_SK = "sk-" + "y" * 32


class SelfAwarenessTests(unittest.TestCase):
    def test_settings_whitelist_redacts_secrets(self):
        fake_cfg = {
            "assistant_name": "JARVIS",
            "ui_color": "#ffaa30",
            "gemini_api_key": FAKE_SECRET,
            "openai_api_key": FAKE_SK,
            "remote_key": "12345678",
            "auth_token": "secret-token-value",
            "freeform_note": f"my key is {FAKE_SK}",
        }
        with mock.patch.object(self_awareness.config_manager, "load_api_keys", return_value=fake_cfg):
            settings = self_awareness.safe_settings()
            self.assertEqual(settings, {"assistant_name": "JARVIS", "ui_color": "#ffaa30"})
            snap = self_awareness.snapshot(runtime={"muted": True, "awake": True})
            block = self_awareness.format_for_prompt(snap=snap)
            for text in (str(settings), str(snap), block):
                self.assertNotIn(FAKE_SECRET, text)
                self.assertNotIn(FAKE_SK, text)
                self.assertNotIn("12345678", text)
            self.assertIn("muted=True", block)
            self.assertIn("[SELF STATE", block)

    def test_describe_actions_are_grounded(self):
        with mock.patch.object(self_awareness.config_manager, "load_api_keys",
                               return_value={"assistant_name": "JARVIS", "ui_scale": 1.0}):
            out = {a: self_awareness.describe(a) for a in
                   ("status", "settings", "capabilities", "diagnostics", "memory")}
        self.assertIn("JARVIS", out["status"])
        self.assertIn("Voice Lock", out["status"])
        self.assertIn("ui_scale", out["settings"])
        self.assertIn("whole-Mac file search", out["capabilities"])
        self.assertIn("Accessibility", out["diagnostics"])
        self.assertIn("trusted facts", out["memory"])

    def test_action_is_discovered_and_callable(self):
        acts = discover_actions(actions_dir=ROOT / "actions")
        self.assertTrue(acts.has("self_awareness"))
        self.assertIn("self_awareness", [d["name"] for d in acts.get_tool_declarations()])
        with mock.patch.object(self_awareness_action._sa.config_manager, "load_api_keys",
                               return_value={"assistant_name": "JARVIS"}):
            reply = self_awareness_action.self_awareness({"action": "status"})
        self.assertIn("JARVIS", reply)

    def test_offline_brain_routes_self_questions(self):
        from core import ollama_brain
        with mock.patch.object(self_awareness.config_manager, "load_api_keys",
                               return_value={"assistant_name": "JARVIS", "ui_scale": 1.0}):
            res = ollama_brain.try_local_tool("what are your settings?")
            self.assertIsNotNone(res)
            self.assertEqual(res["tool"], "self_awareness")
            self.assertIn("ui_scale", res["reply"])
            block = ollama_brain._self_state_block()
        self.assertIn("[SELF STATE", block)

    def test_voice_id_still_hidden_from_model(self):
        acts = discover_actions(actions_dir=ROOT / "actions")
        plugins = discover_plugins(plugins_dir=ROOT / "plugins", core_tool_names=acts.names())
        self.assertNotIn("voice_id", [d["name"] for d in plugins.get_tool_declarations()])


if __name__ == "__main__":
    unittest.main()
