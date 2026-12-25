"""Security hardening regression tests (CSRF/CSWSH, SSRF, Zip Slip, CLI bypasses, auth gates)."""

from __future__ import annotations

import importlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from actions import browser_control, code_helper, desktop, dev_agent, file_controller, file_processor
from core import owner_auth, owner_lock, pty_bridge, security_guard, self_build
from dashboard import server as dash_srv
from plugins import openjarvis_suite
from plugins import security_guard as sg_plugin


class CoreSecurityGuardTests(unittest.TestCase):
    def test_sensitive_path_blocks_secrets_and_symlinks(self) -> None:
        self.assertTrue(security_guard.is_sensitive_path(ROOT / "config" / "api_keys.json"))
        self.assertTrue(security_guard.is_sensitive_path(Path.home() / ".ssh" / "id_ed25519"))
        self.assertTrue(security_guard.is_sensitive_path(Path.home() / ".jarvis" / "owner.key"))
        self.assertTrue(security_guard.is_sensitive_path(ROOT / "config" / "certs" / "jarvis.key"))
        self.assertTrue(security_guard.is_sensitive_path(ROOT / ".env.production"))
        self.assertFalse(security_guard.is_sensitive_path(ROOT / "core" / "security_guard.py"))
        self.assertFalse(security_guard.is_sensitive_path(ROOT / "readme.md"))

        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "innocent.txt"
            secret = Path(tmp) / ".env"
            secret.write_text("SECRET=1", encoding="utf-8")
            try:
                link.symlink_to(secret)
            except (OSError, NotImplementedError):
                return
            self.assertTrue(security_guard.is_sensitive_path(link))

    def test_credential_stripper_covers_modern_tokens(self) -> None:
        sample = (
            "ant=sk-ant-api03-1234567890abcdefghijklmnop "
            "hf=hf_1234567890abcdefghijklmnop "
            "groq=gsk_1234567890abcdefghijklmnop "
            "-----BEGIN RSA PRIVATE KEY-----"
        )
        cleaned = security_guard.strip_credentials(sample)
        self.assertNotIn("sk-ant-", cleaned)
        self.assertNotIn("hf_123456", cleaned)
        self.assertNotIn("gsk_123456", cleaned)
        self.assertIn("[REDACTED:private_key]", cleaned)

    def test_validate_public_url_blocks_private_and_non_http(self) -> None:
        for bad in (
            "http://127.0.0.1:8000/api/hud-state",
            "http://192.168.1.1/admin",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
            "javascript:alert(1)",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    security_guard.validate_public_http_url(bad)


class ConstrainedCLISecurityTests(unittest.TestCase):
    def test_blocks_cat_escape_and_git_exec_flags(self) -> None:
        for tool, args in (
            ("cat", ["/etc/hosts"]),
            ("cat", [str(Path.home() / ".jarvis" / "owner.key")]),
            ("ls", ["../"]),
            ("rm", ["-rf", "../outside"]),
            ("git", ["-c", "core.sshCommand=whoami", "status"]),
            ("git", ["push", "origin", "main"]),
            ("git", ["diff", "--no-index", "a", "b"]),
        ):
            with self.subTest(tool=tool, args=args):
                with self.assertRaises(self_build.SafetyError):
                    self_build.run_cli_constrained(tool, args)

    def test_foundational_file_lock_without_cache_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            key_file = Path(tmp) / "owner.key"
            with mock.patch.object(owner_auth, "KEY_FILE", key_file), \
                 mock.patch.object(owner_lock, "KEY", key_file):
                owner_auth.enable_owner_lock()
                # Security modules must be protected as foundational files.
                self.assertIn("core/security_guard.py", self_build._FOUNDATIONAL_FILES)
                self.assertIn("core/owner_lock.py", self_build._FOUNDATIONAL_FILES)
                out = self_build.write_source(
                    "core/owner_lock.py",
                    (ROOT / "core" / "owner_lock.py").read_text(encoding="utf-8"),
                    reason="test",
                )
                self.assertIn("Owner authorization required", out)

    def test_opencode_uses_end_of_options_separator(self) -> None:
        proc = mock.Mock(returncode=0, stdout="ok", stderr="")
        with mock.patch.object(pty_bridge.subprocess, "run", return_value=proc) as mrun:
            out = pty_bridge.ask_cli("--help", tool="opencode")
            self.assertIn("ok", out)
            argv = mrun.call_args.args[0]
            self.assertIn("--", argv)
            self.assertEqual(argv[-2:], ["--", "--help"])


class ActionSecurityBoundaryTests(unittest.TestCase):
    def test_archive_extraction_blocks_zip_slip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "evil.zip"
            dest = Path(tmp) / "out"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("../../outside.txt", "pwned")
            res = file_processor._process_archive(zpath, "extract", {"destination": str(dest)})
            self.assertIn("failed", res.lower())
            self.assertFalse((Path(tmp).parent / "outside.txt").exists())

    def test_file_controller_blocks_sensitive_paths_and_rename_traversal(self) -> None:
        self.assertFalse(file_controller._is_safe_path(Path.home() / ".ssh" / "id_rsa"))
        self.assertFalse(file_controller._is_safe_path(Path.home() / ".jarvis" / "owner.key"))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.txt"
            p.write_text("hi", encoding="utf-8")
            with mock.patch.object(file_controller, "_SAFE_ROOTS", [Path(tmp)]):
                res = file_controller.rename_file(str(p), new_name="../escape.txt")
                self.assertIn("Invalid filename", res)

    def test_code_helper_and_openjarvis_block_sensitive_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("API_KEY=secret123", encoding="utf-8")
            _, err = code_helper._read_file(str(env_file))
            self.assertIn("Access denied", err)
            res = openjarvis_suite.run({"action": "read_file", "path": str(env_file)})
            self.assertIn("Access refused", res)

        secret = ROOT / "config" / "api_keys.json"
        if secret.exists():
            _, err = code_helper._read_file(str(secret))
            self.assertIn("Access denied", err)
            res = openjarvis_suite.run({"action": "read_file", "path": str(secret)})
            self.assertIn("Access refused", res)

    def test_browser_control_blocks_script_and_flag_urls(self) -> None:
        for bad in ("javascript:alert(1)", "data:text/html,<script>alert(1)</script>", "-aCalculator"):
            with self.subTest(bad=bad):
                res = browser_control._open_native(bad, None)
                self.assertIn("failed", res.lower())

    def test_desktop_wallpaper_blocks_ssrf(self) -> None:
        res = desktop.set_wallpaper_from_url("http://127.0.0.1:8000/secret.png")
        self.assertIn("failed", res.lower())

    def test_dev_agent_rejects_malicious_pip_specs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(dev_agent.subprocess, "run") as mrun:
                out = dev_agent._install_dependencies(
                    ["-e", "git+https://evil.example/repo.git", "--index-url=http://evil.example"],
                    Path(tmp),
                )
                mrun.assert_not_called()
                self.assertIn("already installed", out.lower())

    def test_security_guard_lock_disable_requires_auth_or_confirm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "owner.key"
            with mock.patch.object(owner_lock, "KEY", key_path):
                tok = owner_lock.enable()
                res_denied = sg_plugin.run({"action": "lock_disable"}, player=None)
                self.assertTrue(owner_lock.locked())
                self.assertIn("cannot confirm", res_denied.lower())

                res_ok = sg_plugin.run({"action": "lock_disable", "token": tok}, player=None)
                self.assertFalse(owner_lock.locked())
                self.assertIn("disabled", res_ok.lower())


class ServerSecurityTests(unittest.TestCase):
    def test_dashboard_blocks_cross_site_csrf_and_throttles_device_login(self) -> None:
        srv = dash_srv.DashboardServer()
        client = TestClient(srv.app)

        # Malicious browser origin must be blocked even on loopback.
        for headers in (
            {"Origin": "https://evil.example"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Origin": "null"},
        ):
            r = client.post("/api/cli", json={"tool": "ls", "args": []}, headers=headers)
            self.assertEqual(r.status_code, 403)
            r2 = client.get("/api/local-session", headers=headers)
            self.assertEqual(r2.status_code, 403)

        # Cross-site WebSocket hijacking (CSWSH) must be rejected cleanly.
        from starlette.websockets import WebSocketDisconnect
        with self.assertRaises(WebSocketDisconnect):
            with client.websocket_connect("/ws", headers={"Origin": "https://evil.example"}):
                pass

        # Device login brute-force triggers 429 lockout.
        for _ in range(6):
            client.post("/api/device-login", json={"device_token": "wrong"})
        locked = client.post("/api/device-login", json={"device_token": "wrong"})
        self.assertEqual(locked.status_code, 429)

    def test_personal_server_auth_origin_and_limits(self) -> None:
        with mock.patch.dict(os.environ, {"PERSONAL_SERVER_KEY": "super-secret-test-key"}):
            import personal_server.server as ps
            ps = importlib.reload(ps)
            try:
                c = TestClient(ps.app)
                # Missing auth -> 401; query ?key= no longer accepted -> 401.
                self.assertEqual(c.get("/api/history").status_code, 401)
                self.assertEqual(c.get("/api/history?key=super-secret-test-key").status_code, 401)

                # Valid header works & sets security headers.
                ok = c.get("/api/history", headers={"X-App-Key": "super-secret-test-key"})
                self.assertEqual(ok.status_code, 200)
                self.assertEqual(ok.headers.get("x-content-type-options"), "nosniff")
                self.assertEqual(ok.headers.get("x-frame-options"), "DENY")

                # Cross-origin browser request blocked without wildcard CORS.
                bad = c.post(
                    "/api/assistant/quick",
                    json={"prompt": "hi"},
                    headers={"X-App-Key": "super-secret-test-key", "Origin": "https://evil.example"},
                )
                self.assertEqual(bad.status_code, 403)

                # Oversized prompt rejected (413).
                big = c.post(
                    "/api/assistant/quick",
                    json={"prompt": "x" * (ps.MAX_PROMPT_CHARS + 10)},
                    headers={"X-App-Key": "super-secret-test-key"},
                )
                self.assertEqual(big.status_code, 413)
            finally:
                os.environ.pop("PERSONAL_SERVER_KEY", None)
                importlib.reload(ps)


if __name__ == "__main__":
    unittest.main()
