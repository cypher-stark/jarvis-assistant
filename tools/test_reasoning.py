"""Deliberate reasoning layer: working memory, reflection, loop breaker."""

from __future__ import annotations

import unittest
from unittest import mock

from core import reasoning
from core import ollama_brain
from actions import self_awareness as sa_action

FAKE_KEY = "AIzaSyD" + "z" * 30


class ReasoningTests(unittest.TestCase):
    def setUp(self):
        reasoning.WORKING_MEMORY.reset()

    def test_compound_goal_produces_decomposition_hint(self):
        wm = reasoning.WorkingMemory()
        hint = wm.begin_turn("Open my reports folder aur find the Q4 PDF ke baad summarize it")
        self.assertIsNotNone(hint)
        self.assertIn("[DECOMPOSE]", hint)
        self.assertIsNone(wm.begin_turn("mute karo"))

    def test_failures_produce_concrete_recovery_and_loop_breaker(self):
        wm = reasoning.WorkingMemory()
        wm.begin_turn("check my voice settings")
        first = wm.record("voice_id", {"action": "verify"}, "Blocked: local HUD control only.")
        self.assertEqual(first["status"], "error")
        self.assertIn("local HUD", first["hint"])
        second = wm.record("voice_id", {"action": "verify"}, "Blocked: local HUD control only.")
        self.assertTrue(second["repeat"])
        self.assertIn("Do NOT call", second["hint"])
        block = wm.format_prompt_block()
        self.assertIn("check my voice settings", block)
        self.assertIn("voice_id [repeat]", block)
        self.assertIn("Next:", block)

    def test_empty_result_suggests_spotlight_and_breaks_repeats(self):
        wm = reasoning.WorkingMemory()
        wm.begin_turn("find invoice on my mac")
        r1 = wm.record("file_controller", {"name": "invoice"}, "No results found.")
        self.assertEqual(r1["status"], "empty")
        self.assertIn("Spotlight", r1["hint"])
        r2 = wm.record("file_controller", {"name": "invoice"}, "No results found.")
        self.assertTrue(r2["repeat"])

    def test_ok_result_has_no_recovery_and_prompt_tracks_outcome(self):
        wm = reasoning.WorkingMemory()
        wm.begin_turn("open Finder")
        r = wm.record("mac_commander", {"action": "open_app", "app": "Finder"}, "Opened Finder.")
        self.assertEqual(r["status"], "ok")
        self.assertIsNone(r["hint"])
        self.assertIn("Opened Finder", wm.format_prompt_block())

    def test_secrets_are_scrubbed_from_working_memory(self):
        wm = reasoning.WorkingMemory()
        wm.begin_turn(f"use key {FAKE_KEY}")
        wm.record("run_cli_command", {"cmd": "echo hi"}, f"Error: token {FAKE_KEY} rejected")
        for out in (wm.format_prompt_block(), str(wm.steps)):
            self.assertNotIn(FAKE_KEY, out)

    def test_lesses_and_offline_prompt_grounded(self):
        lessons = reasoning.lessons_block()
        self.assertIn("[OPERATING LESSONS", lessons)
        self.assertIn("local HUD", lessons)
        self.assertIn("Spotlight", lessons)
        self.assertIn("[OPERATING LESSONS", ollama_brain._self_state_block())

    def test_self_awareness_reasoning_action(self):
        with mock.patch.object(sa_action._sa.config_manager, "load_api_keys",
                               return_value={"assistant_name": "JARVIS"}):
            out = sa_action.self_awareness({"action": "reasoning"})
        self.assertIn("Operating lessons", out)


if __name__ == "__main__":
    unittest.main()
