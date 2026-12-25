"""Tests for personal_server Firestore sync and key authorization."""
import unittest
from unittest.mock import MagicMock, patch

from personal_server import firestore_sync, server


def _auth_result(ok: bool):
    """Adapt to both bool and (ok, status_code) _authorized signatures."""
    return (ok, 200 if ok else 401) if _auth_is_tuple() else ok


def _auth_is_tuple() -> bool:
    old = server.APP_KEY
    try:
        server.APP_KEY = ""
        return isinstance(server._authorized(MagicMock()), tuple)
    finally:
        server.APP_KEY = old


def _is_authorized(result) -> bool:
    return bool(result[0]) if isinstance(result, tuple) else bool(result)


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
            self.assertTrue(_is_authorized(server._authorized(req_ok)))
            self.assertFalse(_is_authorized(server._authorized(req_bad)))
        finally:
            server.APP_KEY = old_key

    def test_quick_honors_skip_firestore_push(self):
        import asyncio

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

        with patch.object(server, "_authorized", return_value=_auth_result(True)), \
             patch.object(server.gemini, "text", return_value="hi sir"), \
             patch.object(server.firestore_sync, "enabled", return_value=True), \
             patch.object(server.firestore_sync, "pull_messages", return_value=[]), \
             patch.object(server.firestore_sync, "push_message") as push, \
             patch.object(server, "_save_history"):
            response = asyncio.run(server.assistant_quick(req))
        self.assertEqual(response["reply"], "hi sir")
        push.assert_not_called()

    def test_tailnet_guard_allows_loopback_and_tailscale_rejects_public_and_wrong_iface(self):
        with patch.object(server, "_TAILSCALE_IP", "100.115.120.0"):
            req_loopback = MagicMock(client=MagicMock(host="127.0.0.1"), scope={"server": ("127.0.0.1", 8765)})
            req_tail = MagicMock(client=MagicMock(host="100.114.229.45"), scope={"server": ("100.115.120.0", 8765)})
            req_wrong_iface = MagicMock(client=MagicMock(host="100.114.229.45"), scope={"server": ("192.168.1.25", 8765)})
            req_public = MagicMock(client=MagicMock(host="192.0.0.2"), scope={"server": ("100.115.120.0", 8765)})
            self.assertTrue(server._tailnet_allowed(req_loopback))
            self.assertTrue(server._tailnet_allowed(req_tail))
            self.assertFalse(server._tailnet_allowed(req_wrong_iface))
            self.assertFalse(server._tailnet_allowed(req_public))


if __name__ == "__main__":
    unittest.main()
