"""Integration check for the real MCP stdio server and tool registration."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class MCPStdioStartupTests(unittest.TestCase):
    def test_server_initializes_and_lists_combined_batch_tool(self):
        package_root = Path(__file__).parents[1]
        server_path = package_root / "server" / "server.py"
        with tempfile.TemporaryDirectory() as workspace:
            env = os.environ.copy()
            env["TRANSLATOR_WORKSPACE"] = workspace
            messages = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "translator-smoke", "version": "1"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                },
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/list",
                    "params": {},
                },
            ]
            payload = "".join(json.dumps(message) + "\n" for message in messages)
            completed = subprocess.run(
                [sys.executable, str(server_path)],
                input=payload,
                text=True,
                capture_output=True,
                cwd=package_root,
                env=env,
                timeout=20,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        responses = [
            json.loads(line)
            for line in completed.stdout.splitlines()
            if line.strip()
        ]
        initialized = next(item for item in responses if item.get("id") == 1)
        listed = next(item for item in responses if item.get("id") == 2)
        self.assertIn("result", initialized)
        self.assertIn("result", listed)
        tool_names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertIn("save_and_get_next_batch", tool_names)
        self.assertIn("create_translation_job", tool_names)


if __name__ == "__main__":
    unittest.main()