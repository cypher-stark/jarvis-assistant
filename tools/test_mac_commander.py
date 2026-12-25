"""Tests for macOS app resolution fixes and the mac_commander plugin."""

from __future__ import annotations

import platform
import unittest
from unittest.mock import patch

from core import installed_apps
from plugins import mac_commander


class MacCommanderTests(unittest.TestCase):
    @unittest.skipUnless(platform.system() == "Darwin", "macOS Finder/App test")
    def test_finder_and_vscode_resolve_correctly(self) -> None:
        finder = installed_apps.find("finder")
        self.assertIsNotNone(finder)
        self.assertEqual(finder.name, "Finder")

        vscode = installed_apps.find("vscode")
        if vscode is not None:
            self.assertEqual(vscode.name, "Visual Studio Code")

    def test_plugin_contract_and_list_apps(self) -> None:
        self.assertEqual(mac_commander.PLUGIN["name"], "mac_commander")
        out = mac_commander.run({"action": "list_apps"}, player=None)
        self.assertIn("installed apps", out.lower())

        perms_out = mac_commander.run({"action": "permissions"}, player=None)
        self.assertIn("Accessibility:", perms_out)
        self.assertIn("Screen Recording:", perms_out)

    def test_click_honestly_reports_missing_accessibility(self) -> None:
        with patch.object(mac_commander, "check_permissions", return_value={"accessibility": False, "screen_recording": True}):
            out = mac_commander.run({"action": "click", "x": 100, "y": 200}, player=None)
            self.assertIn("Accessibility permission is OFF", out)
            btn_out = mac_commander.run({"action": "click_button", "target": "Send"}, player=None)
            self.assertIn("Accessibility permission is OFF", btn_out)


if __name__ == "__main__":
    unittest.main()
