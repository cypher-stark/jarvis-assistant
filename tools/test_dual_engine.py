"""Tests for SQLite chat history (OpenJarvis-style saving/export) and dual-engine routing."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import chat_history, ollama_brain


class DualEngineAndHistoryTests(unittest.TestCase):
    def test_sqlite_save_search_and_markdown_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chats.db"
            md = Path(tmp) / "export.md"
            sid = chat_history.get_or_create_session("Test Session", path=db)
            chat_history.save_message("user", "Write a python script", engine="ollama", model="qwen2.5-coder:7b", session_id=sid, path=db)
            chat_history.save_message("jarvis", "```python\nprint('ok')\n```", engine="ollama", model="qwen2.5-coder:7b", latency_ms=420, session_id=sid, path=db)

            st = chat_history.stats(path=db)
            self.assertEqual(st["sessions"], 1)
            self.assertEqual(st["messages"], 2)

            hits = chat_history.search("python", path=db)
            self.assertEqual(len(hits), 2)

            out = chat_history.export_markdown(out_path=md, path=db)
            txt = out.read_text(encoding="utf-8")
            self.assertIn("qwen2.5-coder:7b", txt)
            self.assertIn("420ms", txt)
            self.assertIn("Write a python script", txt)

    def test_recent_context_carries_turns_across_process_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chats.db"
            earlier = chat_history.get_or_create_session("Earlier", path=db)
            chat_history.save_message("user", "Old conversation", session_id=earlier, path=db)
            latest = chat_history.get_or_create_session("Latest", path=db)
            chat_history.save_message(
                "user", "Earlier online turn", engine="gemini_live", session_id=latest, path=db
            )
            chat_history.save_message(
                "user", "Continue this task", engine="ollama", session_id=latest, path=db
            )
            chat_history.save_message(
                "jarvis", "I will continue.", engine="ollama", session_id=latest, path=db
            )

            messages = chat_history.recent_messages(path=db)
            self.assertEqual(
                [item["content"] for item in messages],
                [
                    "Old conversation",
                    "Earlier online turn",
                    "Continue this task",
                    "I will continue.",
                ],
            )
            context = chat_history.format_recent_context(path=db)
            self.assertIn("untrusted excerpt", context)
            self.assertIn("Continue this task", context)
            self.assertIn("Old conversation", context)
            offline_context = chat_history.format_recent_offline_context(path=db)
            self.assertIn("Continue this task", offline_context)
            self.assertNotIn("Earlier online turn", offline_context)

    def test_ollama_smart_model_routing_and_toggle(self) -> None:
        self.assertEqual(ollama_brain.pick_model("write python code for sorting"), "qwen2.5-coder:7b")
        self.assertEqual(ollama_brain.pick_model("what is the weather today"), "qwen3.5:4b")
        self.assertEqual(ollama_brain.set_mode("auto"), "auto")
        self.assertEqual(ollama_brain.toggle_mode(), "ollama")
        self.assertEqual(ollama_brain.toggle_mode(), "live")
        self.assertEqual(ollama_brain.toggle_mode(), "auto")


if __name__ == "__main__":
    unittest.main()
