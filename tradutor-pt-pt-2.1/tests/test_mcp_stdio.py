"""Integration check for the real MCP stdio server and tool registration."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


class MCPStdioStartupTests(unittest.TestCase):
    def test_server_initializes_and_lists_combined_batch_tool(self):
        package_root = Path(__file__).parents[1]
        server_path = package_root / "server" / "server.py"

        async def exchange(workspace):
            env = os.environ.copy()
            env["TRANSLATOR_WORKSPACE"] = workspace
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                str(server_path),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=package_root,
                env=env,
            )

            async def send(message):
                process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
                await process.stdin.drain()

            async def response(expected_id):
                while True:
                    line = await asyncio.wait_for(process.stdout.readline(), timeout=20)
                    if not line:
                        error = (await process.stderr.read()).decode("utf-8", errors="replace")
                        raise AssertionError(
                            f"Server exited before response {expected_id}; stderr={error!r}"
                        )
                    message = json.loads(line)
                    if message.get("id") == expected_id:
                        return message

            try:
                await send({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "translator-smoke", "version": "1"},
                    },
                })
                initialized = await response(1)
                await send({
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                })
                await send({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/list",
                    "params": {},
                })
                listed = await response(2)
            finally:
                process.stdin.close()
                await process.stdin.wait_closed()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
            stderr = (await process.stderr.read()).decode("utf-8", errors="replace")
            return initialized, listed, process.returncode, stderr

        with tempfile.TemporaryDirectory() as workspace:
            initialized, listed, returncode, stderr = asyncio.run(exchange(workspace))

        self.assertEqual(returncode, 0, stderr)
        self.assertIn("result", initialized)
        self.assertIn("result", listed)
        tool_names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertIn("save_and_get_next_batch", tool_names)
        self.assertIn("create_translation_job", tool_names)


if __name__ == "__main__":
    unittest.main()