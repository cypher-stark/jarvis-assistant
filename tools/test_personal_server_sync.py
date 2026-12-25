"""Tests for personal_server Firestore sync and key authorization."""
import unittest
from unittest.mock import MagicMock, patch

from personal_server import firestore_sync, server


class TestPersonalServerSync(unittest.TestCase):
    def test_pull_messages_reverses_descending_query(self):
        mock_resp = MagicMock(ok=True, status_code=200)
        mock_resp.json.return_value = [
            {"document": {"fields": {"role": {"stringValue": "JARVIS"}, "text": {"stringValue": "second"}}}},
            {"document": {"fields": {"role": {"stringValue": "USER"}, "text": {"stringValue": "first"}}}},
            {"readTime": "2026-12-25T00:00:00Z"},
        ]
        with patch.object(firestore_sync, "_collection_url",
                          return_value="https://example/projects/p/databases/(default)/documents/users/u/messages"), \
             patch.object(firestore_sync, "_headers", return_value={}), \
             patch.object(firestore_sync.requests, "post", return_value=mock_resp) as post:
            msgs = firestore_sync.pull_messages(limit=2)
        self.assertEqual(msgs, [
            {"role": "user", "content": "first"},
            {"role": "model", "content": "second"},
        ])
        self.assertTrue(post.call_args.args[0].endswith(":runQuery"))
        self.assertEqual(
            post.call_args.kwargs["json"]["structuredQuery"]["orderBy"][0]["direction"],
            "DESCENDING",
        )

    def test_authorized_uses_constant_time_compare(self):
        old_key = server.APP_KEY
        try:
            server.APP_KEY = "secret123"
            req_ok = MagicMock(headers={"x-app-key": "secret123"}, query_params={})
            req_bad = MagicMock(headers={"x-app-key": "wrong"}, query_params={})
            self.assertTrue(server._authorized(req_ok))
            self.assertFalse(server._authorized(req_bad))
        finally:
            server.APP_KEY = old_key

    def test_quick_honors_skip_firestore_push(self):
        import asyncio
        import json

        async def body():
            return {
                "prompt": "hello",
                "deviceLabel": "Android",
                "skipFirestorePush": True,
            }

        req = MagicMock()
        req.json = body
        req.headers = {}
        req.query_params = {}

        with patch.object(server, "_authorized", return_value=True), \
             patch.object(server.gemini, "text", return_value="hi sir"), \
             patch.object(server.firestore_sync, "enabled", return_value=True), \
             patch.object(server.firestore_sync, "pull_messages", return_value=[]), \
             patch.object(server.firestore_sync, "push_message") as push, \
             patch.object(server, "_save_history"):
            response = asyncio.run(server.assistant_quick(req))
        self.assertEqual(response["reply"], "hi sir")
        push.assert_not_called()


if __name__ == "__main__":
    unittest.main()
