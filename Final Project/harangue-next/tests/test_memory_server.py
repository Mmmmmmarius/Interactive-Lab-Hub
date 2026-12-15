"""Exercise discovery and retrieval through the real SDK, in a subprocess with no account."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import demo
import night


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install the optional MCP adapter")
class MemoryServer(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_reads_updates_but_no_transcript(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as tmp:
            cfg, store = demo.prepare(tmp)
            night.run(cfg, moment=demo.CLOCK, ask=demo.fixture)
            env = {key: os.environ[key] for key in ("PYTHONPATH", "PATH", "SYSTEMROOT") if key in os.environ}
            env["PYTHONIOENCODING"] = "utf-8"
            params = StdioServerParameters(command=sys.executable, env=env, args=[
                "-B", str(ROOT / "memory_server.py"), "--directory", cfg["memory"]["directory"],
                "--harness", "sandbox"])
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    self.assertEqual([tool.name for tool in result.tools], ["recall_highlights"])
                    async def query(text=""):
                        reply = await session.call_tool("recall_highlights", {"query": text})
                        self.assertFalse(reply.isError)
                        return reply.structuredContent["items"]
                    items = await query("birch")
                    self.assertEqual([n["text"] for n in items], ["Birch prototype completed."])
                    self.assertNotIn("quotes", json.dumps(items))
                    self.assertEqual(await query("cable"), [])
                    notes = night.view(store, cfg)["notes"]
                    night.decide(store, cfg, demo.DAY, notes[0]["id"], "undo")
                    self.assertEqual(await query(), [])
                    night.decide(store, cfg, demo.DAY, notes[1]["id"], "keep")
                    self.assertEqual((await query("断网"))[0]["id"], notes[1]["id"])
