"""Phase 0/1 security regression tests (offline, no secrets read or printed).

Locks in the guard rails and dashboard hardening delivered in Phase 0/1:
- core.self_build protected paths / dangerous command patterns / env scrubbing
- loopback-only passcode-free session + bearer-token auth
- /api/desktop-event control injection blocked; /api/hud-action whitelist
- upload path containment and project-root file sandbox
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import self_build as sb
from dashboard import server as dash


class GuardRailTests(unittest.TestCase):
    def test_safe_path_blocks_secrets_and_escapes(self) -> None:
        for bad in ("config/api_keys.json", ".env", "id_rsa", "id_ed25519",
                    "../outside.txt", "/etc/passwd", "/Users/malikv/STARK/foo.py",
                    "/Users/malikv/jarvis-workspace/Mark-LVIII/main.py"):
            with self.subTest(path=bad):
                with self.assertRaises(sb.SafetyError):
                    sb.safe_path(bad)

    def test_safe_path_allows_project_file(self) -> None:
        p = sb.safe_path("main.py", must_exist=True)
        self.assertEqual(p, ROOT / "main.py")

    def test_check_text_blocks_dangerous_commands(self) -> None:
        for cmd in ("rm -rf /", "sudo shutdown", "dd if=/dev/zero of=/dev/disk0",
                    "cat config/api_keys.json", "open /Users/malikv/STARK"):
            with self.subTest(cmd=cmd):
                with self.assertRaises(sb.SafetyError):
                    sb._check_text(cmd)

    def test_clean_env_drops_secret_env_vars(self) -> None:
        env = sb._clean_env()
        self.assertEqual(env.get("JARVIS_SELF_BUILD"), "1")
        for k in env:
            up = k.upper()
            self.assertFalse(up.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")), k)


class DashboardSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = dash.DashboardServer()
        cls.client = TestClient(cls.srv.app)

    def test_local_session_and_auth(self) -> None:
        r = self.client.get("/api/local-session")
        self.assertEqual(r.status_code, 200)
        tok = r.json().get("token")
        self.assertTrue(tok)
        # Loopback desktop/orb needs no passcode and works with or without bearer.
        self.assertEqual(self.client.get("/api/hud-state").status_code, 200)
        self.assertEqual(
            self.client.get("/api/hud-state", headers={"Authorization": f"Bearer {tok}"}).status_code,
            200,
        )
        # Non-loopback clients must present a paired token.
        remote = TestClient(self.srv.app, client=("198.51.100.10", 54321))
        self.assertEqual(remote.get("/api/local-session").status_code, 403)
        self.assertEqual(remote.get("/api/hud-state").status_code, 401)
        self.assertEqual(
            remote.get("/api/hud-state", headers={"Authorization": f"Bearer {tok}"}).status_code,
            200,
        )

    def test_desktop_event_cannot_inject_control(self) -> None:
        tok = self.client.get("/api/local-session").json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        r = self.client.post("/api/desktop-event", json={"type": "control", "action": "focus"}, headers=h)
        self.assertEqual(r.status_code, 403)
        r2 = self.client.post("/api/desktop-event", json={"type": "status", "state": "IDLE"}, headers=h)
        self.assertEqual(r2.status_code, 200)

    def test_hud_action_whitelist(self) -> None:
        tok = self.client.get("/api/local-session").json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        bad = self.client.post("/api/hud-action", json={"action": "delete_all_files"}, headers=h)
        self.assertIn(bad.status_code, (400, 403))
        ok = self.client.post("/api/hud-action", json={"action": "status"}, headers=h)
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json().get("ok"))

    def test_upload_download_path_containment(self) -> None:
        for probe in ("..%2F..%2Fmain.py", "..%2Fconfig%2Fapi_keys.json", "%2Fetc%2Fpasswd"):
            with self.subTest(probe=probe):
                r = self.client.get(f"/uploads/{probe}")
                self.assertIn(r.status_code, (400, 403, 404))

    def test_files_endpoint_stays_in_project(self) -> None:
        tok = self.client.get("/api/local-session").json()["token"]
        r = self.client.get("/api/files", params={"path": "../../.ssh"},
                            headers={"Authorization": f"Bearer {tok}"})
        self.assertIn(r.status_code, (400, 403))


if __name__ == "__main__":
    unittest.main()
