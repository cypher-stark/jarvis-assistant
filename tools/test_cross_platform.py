"""Cross-platform parity and report-fix regression tests (macOS, Windows, Linux)."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core import file_lock, mac_auth, offline_voice, plan_board, pty_bridge, self_build

ROOT = Path(__file__).resolve().parents[1]


class CrossPlatformParityTests(unittest.TestCase):
    def test_no_child_output_sent_to_devnull_in_audited_modules(self) -> None:
        flagged = (
            "actions/browser_control.py",
            "actions/send_message.py",
            "actions/open_app.py",
            "actions/dev_agent.py",
            "core/installed_apps.py",
            "core/llm_client.py",
            "core/offline_voice.py",
        )
        pattern = re.compile(r"(?:stdout|stderr)\s*=\s*subprocess\.DEVNULL")
        for rel in flagged:
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(pattern.search(text), f"Child output sent to DEVNULL in {rel}")

    def test_self_build_paths_tools_status_and_restart_surface(self) -> None:
        self.assertEqual(self_build.LOG_PATH.parent, Path(tempfile.gettempdir()))
        out = self_build.run_cli_constrained("ls", ["."])
        self.assertIn("main.py", out)

        # Verify pure-Python fallback works even when external Unix binaries are absent
        with mock.patch.object(self_build, "_resolve_tool", return_value=None):
            fallback_ls = self_build.run_cli_constrained("ls", ["core"])
            self.assertIn("self_build.py", fallback_ls)
            fallback_cat = self_build.run_cli_constrained("cat", ["requirements.txt"])
            self.assertIn("PyQt6", fallback_cat)

        st = self_build.status()
        self.assertIn("port", st)
        self.assertIn("log", st)
        self.assertTrue(callable(self_build.restart_self))

    def test_pty_bridge_runs_on_current_os(self) -> None:
        argv = pty_bridge._pick_shell_argv("echo jarvis_pty_ok")
        self.assertTrue(len(argv) >= 2)
        sess = pty_bridge.PtySession("echo jarvis_pty_ok", cwd=str(ROOT))
        try:
            deadline = time.monotonic() + 5.0
            output = ""
            while time.monotonic() < deadline:
                snap = sess.snapshot()
                output = snap["output"]
                if "jarvis_pty_ok" in output and not snap["alive"]:
                    break
                time.sleep(0.05)
            self.assertIn("jarvis_pty_ok", output)
        finally:
            sess.stop()

    def test_file_lock_and_plan_board_cross_platform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_p = Path(tmp) / "test.lock"
            with file_lock.file_lock(lock_p):
                self.assertTrue(lock_p.exists())
        board = plan_board.PlanBoard()
        state = board.begin_goal("search main.py then open notes")
        self.assertEqual(state["total"], 2)

    def test_offline_voice_builds_commands_for_all_operating_systems(self) -> None:
        with mock.patch.object(offline_voice.platform, "system", return_value="Windows"), \
             mock.patch.object(shutil, "which", side_effect=lambda x: "powershell.exe" if "powershell" in x else None):
            built = offline_voice._build_tts_command("Hello Windows", "", 185)
            self.assertIsNotNone(built)
            cmd, env = built
            self.assertIn("powershell", cmd[0].lower())
            self.assertEqual(env["JARVIS_TTS_TEXT"], "Hello Windows")

        with mock.patch.object(offline_voice.platform, "system", return_value="Linux"), \
             mock.patch.object(shutil, "which", side_effect=lambda x: "/usr/bin/espeak-ng" if x == "espeak-ng" else None):
            built = offline_voice._build_tts_command("Hello Linux", "", 185)
            self.assertIsNotNone(built)
            cmd, _ = built
            self.assertEqual(cmd[0], "/usr/bin/espeak-ng")

    def test_mac_auth_supports_windows_and_linux_paths(self) -> None:
        mac_auth.clear_auth()
        with mock.patch.object(mac_auth.platform, "system", return_value="Windows"), \
             mock.patch.object(mac_auth, "_is_windows_admin", return_value=True):
            self.assertTrue(mac_auth._check_auth())
        mac_auth.clear_auth()
        with mock.patch.object(mac_auth.platform, "system", return_value="Linux"), \
             mock.patch.object(os, "geteuid", return_value=0, create=True):
            self.assertTrue(mac_auth._check_auth())
        mac_auth.clear_auth()


if __name__ == "__main__":
    unittest.main()
