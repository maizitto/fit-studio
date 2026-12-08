"""The MCP server over HTTP: token required, header or URL, same tools as stdio."""
import asyncio
import json
import os
import socket
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import httpx  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402

from fit_studio.mcp_http import HttpMcp, TOKEN_KEY, rotate_token  # noqa: E402
from fit_studio.store import LibraryStore  # noqa: E402


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class HttpMcpTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.port = free_port()
        self.http = HttpMcp(self.folder.name)
        self.http.start(self.port)
        deadline = time.time() + 10
        while not self.http.running and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.http.running, self.http.error)
        self.store = LibraryStore(self.folder.name)
        self.token = self.store.setting(TOKEN_KEY)

    def tearDown(self):
        self.http.stop()
        self.store.close()
        self.folder.cleanup()

    def tools(self, url, headers=None):
        async def run():
            async with httpx.AsyncClient(headers=headers or {}) as client, \
                    streamable_http_client(url, http_client=client) as (read, write, _), ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                result = await session.call_tool("get_gear", {})
                return {tool.name for tool in listed.tools}, json.loads(result.content[0].text)
        return asyncio.run(run())

    def status(self, url, headers=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
        request = urllib.request.Request(url, body, {"Content-Type": "application/json",
                                                     "Accept": "application/json, text/event-stream", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code

    def test_token_in_header_or_url(self):
        base = f"http://127.0.0.1:{self.port}"
        names, gear = self.tools(f"{base}/mcp", {"Authorization": f"Bearer {self.token}"})
        self.assertIn("propose_change", names)
        self.assertEqual(gear, {"gear": []})
        names, _ = self.tools(f"{base}/{self.token}/mcp")
        self.assertIn("get_training_load", names)

    def test_refused_without_the_token(self):
        base = f"http://127.0.0.1:{self.port}"
        self.assertEqual(self.status(f"{base}/mcp"), 401)
        self.assertEqual(self.status(f"{base}/mcp", {"Authorization": "Bearer nope"}), 401)
        self.assertEqual(self.status(f"{base}/wrong-token/mcp"), 401)
        rotate_token(self.store)  # the old token stops working at once
        self.assertEqual(self.status(f"{base}/{self.token}/mcp"), 401)

    def test_read_only(self):
        self.http.start(self.port, read_only=True)
        deadline = time.time() + 10
        while not self.http.running and time.time() < deadline:
            time.sleep(0.05)
        names, _ = self.tools(f"http://127.0.0.1:{self.port}/{self.token}/mcp")
        self.assertNotIn("propose_change", names)


if __name__ == "__main__":
    unittest.main()
