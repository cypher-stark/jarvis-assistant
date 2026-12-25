"""TDD tests for additive, opt-in Mem0 Platform integration in jarvis-assistant.

Run:
    .venv/bin/python -m unittest tools/test_mem0_integration.py -v
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class Mem0IntegrationTests(unittest.TestCase):
    def test_disabled_by_default_zero_network(self) -> None:
        from memory import mem0_adapter

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MEM0_ENABLED", None)
            self.assertFalse(mem0_adapter.is_enabled())
            self.assertFalse(mem0_adapter.save_fact("preferences", "theme", "dark"))
            self.assertEqual(mem0_adapter.search_facts("theme"), [])
            self.assertEqual(mem0_adapter.list_facts(), [])

    def test_resolves_api_key_from_env_and_cli_config(self) -> None:
        from memory import mem0_adapter

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(
                json.dumps({"api_key": "m0-from-cli", "default_user_id": "cli-user"}),
                encoding="utf-8",
            )
            with patch.object(mem0_adapter, "CLI_CONFIG_PATH", cfg_path):
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("MEM0_API_KEY", None)
                    os.environ.pop("MEM0_USER_ID", None)
                    self.assertEqual(mem0_adapter.get_api_key(), "m0-from-cli")
                    self.assertEqual(mem0_adapter.get_user_id(), "cli-user")

                with patch.dict(os.environ, {"MEM0_API_KEY": "m0-from-env", "MEM0_USER_ID": "env-user"}):
                    self.assertEqual(mem0_adapter.get_api_key(), "m0-from-env")
                    self.assertEqual(mem0_adapter.get_user_id(), "env-user")

            # Nested CLI v2 schema written by `mem0 init`
            cfg_path.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "defaults": {"user_id": "nested-user"},
                        "platform": {"api_key": "m0-nested-key", "default_user_id": "plat-user"},
                    }
                ),
                encoding="utf-8",
            )
            with patch.object(mem0_adapter, "CLI_CONFIG_PATH", cfg_path):
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("MEM0_API_KEY", None)
                    os.environ.pop("MEM0_USER_ID", None)
                    self.assertEqual(mem0_adapter.get_api_key(), "m0-nested-key")
                    self.assertEqual(mem0_adapter.get_user_id(), "nested-user")

    def test_canonical_v2_write_and_read_calls(self) -> None:
        from memory import mem0_adapter

        fake_client = MagicMock()
        fake_client.search.return_value = {
            "results": [
                {"id": "1", "memory": "User prefers dark mode", "score": 0.91},
            ]
        }
        fake_client.get_all.return_value = {
            "results": [
                {"id": "1", "memory": "User prefers dark mode"},
            ]
        }

        with patch.dict(os.environ, {"MEM0_ENABLED": "1", "MEM0_API_KEY": "m0-test", "MEM0_USER_ID": "malikv"}):
            with patch.object(mem0_adapter, "_get_client", return_value=fake_client):
                ok = mem0_adapter.save_fact("preferences", "theme", "dark mode")
                self.assertTrue(ok)
                fake_client.add.assert_called_once()
                add_args, add_kwargs = fake_client.add.call_args
                self.assertIsInstance(add_args[0], list)
                self.assertEqual(add_kwargs["user_id"], "malikv")

                hits = mem0_adapter.search_facts("theme", limit=3)
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["memory"], "User prefers dark mode")
                fake_client.search.assert_called_once_with(
                    "theme",
                    filters={"user_id": "malikv"},
                    top_k=3,
                )

                listed = mem0_adapter.list_facts(limit=5)
                self.assertEqual(len(listed), 1)
                fake_client.get_all.assert_called_once_with(filters={"user_id": "malikv"})

    def test_plugin_contract_and_disabled_behavior(self) -> None:
        from plugins import mem0_memory

        self.assertEqual(mem0_memory.PLUGIN["name"], "mem0_memory")
        self.assertIn("parameters", mem0_memory.PLUGIN)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MEM0_ENABLED", None)
            out = mem0_memory.run({"action": "status"}, player=None)
            self.assertIn("disabled", out.lower())

        fake_client = MagicMock()
        fake_client.search.return_value = {"results": [{"memory": "User likes Python"}]}
        with patch.dict(os.environ, {"MEM0_ENABLED": "1", "MEM0_API_KEY": "m0-test"}):
            with patch("memory.mem0_adapter._get_client", return_value=fake_client):
                out = mem0_memory.run({"action": "search", "query": "language"}, player=None)
                self.assertIn("User likes Python", out)


if __name__ == "__main__":
    unittest.main()
