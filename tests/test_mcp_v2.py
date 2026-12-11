"""mcp 2: clients on the 2026-07-28 protocol are named, and parallel calls are served safely."""
import asyncio
import json
import tempfile
import unittest

from mcp import Client
from mcp.types import Implementation

from sweatmark.context import TrainingContext
from sweatmark.demo import demo_workouts
from sweatmark.mcp_server import build_server
from sweatmark.store import LibraryStore
from test_context import PLAN, shorter_tempo


class ModernClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        store = LibraryStore(self.folder.name)
        store.add(demo_workouts())
        TrainingContext(store).save("plan", 0, PLAN, "Start")
        store.close()
        self.server = build_server(self.folder.name)

    def tearDown(self):
        self.server._fit_store.close()
        self.folder.cleanup()

    async def test_client_name_reaches_activity_and_author_on_2026_07_28(self):
        async with Client(self.server, client_info=Implementation(name="new-client", version="1")) as client:
            self.assertEqual(client.protocol_version, "2026-07-28")
            result = await client.call_tool("propose_change", {"target": "plan", "base_version": 1,
                                                               "content": shorter_tempo(), "reason": "Shorter tempo"})
            self.assertFalse(result.is_error, result.content)
            proposal_id = json.loads(result.content[0].text)["id"]
        store = self.server._fit_store
        self.assertIn("new-client", store.activity()["clients"])
        self.assertIn("new-client", TrainingContext(store).proposal(proposal_id)["author"])

    async def test_parallel_calls_read_and_write_without_errors(self):
        async with Client(self.server, client_info=Implementation(name="busy-client", version="1")) as client:
            calls = [client.call_tool("list_workouts", {"limit": 5}) for _ in range(6)]
            calls += [client.call_tool("get_training_context", {}) for _ in range(3)]
            calls += [client.call_tool("propose_change", {"target": "plan", "base_version": 1, "content": shorter_tempo(),
                                                          "reason": f"Try {i}", "request_key": f"k{i}"})
                      for i in range(4)]
            results = await asyncio.gather(*calls)
        self.assertFalse(any(result.is_error for result in results), [r.content for r in results if r.is_error])
        proposals = [json.loads(r.content[0].text) for r in results[-4:]]
        self.assertEqual(len({p["id"] for p in proposals}), 4)
        self.assertEqual(self.server._fit_store.activity()["clients"], ["busy-client"])
