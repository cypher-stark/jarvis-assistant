"""Unit tests for Hybrid Auto-Offline Mode (ollama_brain + offline_voice + routing)."""

from __future__ import annotations

import py_compile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import chat_history, offline_voice, ollama_brain


class TestHybridOfflineMode(unittest.TestCase):
    def tearDown(self):
        ollama_brain.set_mode("auto")

    def test_mode_cycle_and_effective_mode(self):
        ollama_brain.set_mode("auto")
        self.assertEqual(ollama_brain.get_mode(), "auto")
        self.assertEqual(ollama_brain.toggle_mode(), "ollama")
        self.assertEqual(ollama_brain.toggle_mode(), "live")
        self.assertEqual(ollama_brain.toggle_mode(), "auto")

        # Auto mode switches cleanly based on connectivity + Live session
        with mock.patch("core.ollama_brain.is_internet_available", return_value=True):
            self.assertEqual(ollama_brain.effective_mode(live_connected=True), "live")
            self.assertEqual(ollama_brain.effective_mode(live_connected=False), "ollama")
        with mock.patch("core.ollama_brain.is_internet_available", return_value=False):
            self.assertEqual(ollama_brain.effective_mode(live_connected=True), "ollama")

        # Forced Ollama always stays local
        ollama_brain.set_mode("ollama")
        with mock.patch("core.ollama_brain.is_internet_available", return_value=True):
            self.assertEqual(ollama_brain.effective_mode(live_connected=True), "ollama")

    def test_smart_model_routing_and_shared_history(self):
        self.assertEqual(ollama_brain.pick_model("armstrong code in cpp"), ollama_brain.CODER_MODEL)
        self.assertEqual(ollama_brain.pick_model("good morning jarvis"), ollama_brain.CHAT_MODEL)

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chats.db"
            sid = chat_history.get_or_create_session("History", path=db)
            chat_history.save_message(
                "user", "My favorite language is Python", session_id=sid, path=db
            )
            chat_history.save_message(
                "jarvis", "Noted, sir.", session_id=sid, path=db
            )
            with mock.patch(
                "core.ollama_brain.chat_history.recent_messages",
                return_value=chat_history.recent_messages(limit=4, path=db),
            ):
                ctx = ollama_brain._recent_context(limit=4)
            self.assertEqual(len(ctx), 2)
            self.assertEqual(ctx[0]["role"], "user")
            self.assertEqual(ctx[1]["role"], "assistant")

    def test_local_tool_router_math_and_pdf_and_open_app(self):
        # Exact math runs offline directly
        res = ollama_brain.try_local_tool("calc 12 * 12 + 6")
        self.assertIsNotNone(res)
        self.assertEqual(res["tool"], "calc")
        self.assertIn("150", res["reply"])

        # Open app routed cleanly
        with mock.patch("actions.open_app.open_app", return_value="Opened Safari.") as mock_open:
            res_app = ollama_brain.try_local_tool("Safari kholo")
            self.assertIsNotNone(res_app)
            self.assertEqual(res_app["tool"], "open_app")
            mock_open.assert_called_once()

        # PDF maker routed cleanly in offline mode
        with mock.patch("plugins.pdf_maker.run", return_value="PDF created and verified.") as mock_pdf:
            res_pdf = ollama_brain.try_local_tool("make a pdf for Python DSA roadmap")
            self.assertIsNotNone(res_pdf)
            self.assertEqual(res_pdf["tool"], "pdf_maker")
            mock_pdf.assert_called_once()

        # Regular question falls through to Ollama chat
        self.assertIsNone(ollama_brain.try_local_tool("Explain recursion simply"))

    def test_offline_ask_passes_context_and_auto_starts(self):
        with (
            mock.patch("core.ollama_brain.ensure_ollama_running", return_value=True),
            mock.patch("core.ollama_brain._recent_context", return_value=[{"role": "user", "content": "hi"}]),
            mock.patch("core.ollama_brain._post_chat", return_value="Hello offline, sir.") as mock_post,
            mock.patch("core.ollama_brain.chat_history.save_message"),
        ):
            res = ollama_brain.ask("status check", include_history=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["reply"], "Hello offline, sir.")
            sent_messages = mock_post.call_args[0][0]
            self.assertGreaterEqual(len(sent_messages), 3)

    def test_reconnect_error_classifies_wrapped_socket_and_transient_api_failures(self):
        from core.connection import is_network_error

        self.assertTrue(is_network_error(ConnectionError("connection reset")))
        self.assertTrue(is_network_error(ExceptionGroup(
            "session failed", [RuntimeError("request failed"), TimeoutError("timed out")]
        )))
        unavailable = RuntimeError("request failed")
        unavailable.status_code = 503
        self.assertTrue(is_network_error(unavailable))
        unauthorized = RuntimeError("request failed")
        unauthorized.status_code = 401
        self.assertFalse(is_network_error(unauthorized))

    def test_offline_voice_clean_for_speech(self):
        raw = "Here is the code:\n```cpp\nint main(){}\n```\nVisit https://example.com **now**."
        cleaned = offline_voice.clean_for_speech(raw)
        self.assertNotIn("```", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertIn("shown the code on your screen", cleaned.lower())

    def test_main_and_window_compile_cleanly(self):
        py_compile.compile("/Users/malikv/jarvis-assistant/main.py", doraise=True)
        py_compile.compile("/Users/malikv/jarvis-assistant/gui/window.py", doraise=True)
        py_compile.compile("/Users/malikv/jarvis-assistant/core/ollama_brain.py", doraise=True)
        py_compile.compile("/Users/malikv/jarvis-assistant/core/offline_voice.py", doraise=True)


if __name__ == "__main__":
    unittest.main()
