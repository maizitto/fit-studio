"""Possible duplicate workouts: flagged by a visible rule, never merged or deleted."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.duplicates import possible_duplicates  # noqa: E402

HEADERS = {"X-Fit-Studio": "1"}


def item(id, ts, dist=5000.0, dur=1500.0, sport="running"):
    return {"id": id, "sport": sport, "ts": ts, "session": {"dist_m": dist, "dur_s": dur},
            "provenance": {"file": f"{id}.fit"}, "quality": {"warnings": []}, "v": 1}


class RuleTests(unittest.TestCase):
    def test_rule(self):
        items = [item("watch", "2026-07-25T17:23:54Z", 5059.7, 1500),
                 item("app", "2026-07-25T17:24:30Z", 5022.8, 1530),
                 item("other_sport", "2026-07-25T17:23:55Z", 5050, 1500, sport="cycling"),
                 item("too_late", "2026-07-25T17:27:00Z", 5050, 1500),
                 item("longer", "2026-07-26T08:00:00Z", 5000, 1500), item("much_longer", "2026-07-26T08:00:10Z", 5400, 1500),
                 item("no_distance", "2026-07-27T08:00:00Z", None, 1500), item("with_distance", "2026-07-27T08:00:05Z", 5000, 1500),
                 item("gym", "2026-07-28T08:00:00Z", None, 3600, "training"), item("gym_again", "2026-07-28T08:00:02Z", None, 3500, "training")]
        found = possible_duplicates(items)
        self.assertEqual(found, {"watch": ["app"], "app": ["watch"], "gym": ["gym_again"], "gym_again": ["gym"]})
        self.assertEqual(possible_duplicates(items, {"app|watch"}), {"gym": ["gym_again"], "gym_again": ["gym"]})


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.app = create_app(self.folder.name)
        self.addCleanup(self.app.state.store.close)
        self.client = TestClient(self.app, base_url="http://127.0.0.1")
        self.app.state.store.add([item("a" * 24, "2026-07-25T17:23:54Z", 5059.7), item("b" * 24, "2026-07-25T17:24:10Z", 5022.8),
                                  item("c" * 24, "2026-07-20T07:00:00Z")])

    def test_flagged_in_list_and_detail_until_dismissed(self):
        a, b, c = "a" * 24, "b" * 24, "c" * 24
        listed = {w["id"]: w.get("possible_duplicates") for w in self.client.get("/api/workouts").json()["workouts"]}
        self.assertEqual(listed, {a: [b], b: [a], c: None})
        [twin] = self.client.get(f"/api/workouts/{a}").json()["possible_duplicates"]
        self.assertEqual((twin["id"], twin["start_delta_s"], twin["file"]), (b, 16, f"{b}.fit"))
        url = f"/api/workouts/{a}/not-duplicate"
        self.assertEqual(self.client.post(url, json={"other_id": b}).status_code, 403)
        self.assertEqual(self.client.post(url, json={"other_id": a}, headers=HEADERS).status_code, 400)
        self.assertEqual(self.client.post(url, json={"other_id": "missing"}, headers=HEADERS).status_code, 400)
        self.assertTrue(self.client.post(url, json={"other_id": b}, headers=HEADERS).json()["dismissed"])
        self.assertEqual(self.client.get(f"/api/workouts/{b}").json()["possible_duplicates"], [])
        self.assertFalse(any("possible_duplicates" in w for w in self.client.get("/api/workouts").json()["workouts"]))
        self.assertEqual(len(self.client.get("/api/workouts").json()["workouts"]), 3)  # nothing removed

    def test_assistant_sees_the_flag(self):
        from fit_studio.mcp_server import build_server
        server = build_server(self.folder.name)
        self.addCleanup(server._fit_store.close)

        async def call(name, args):
            result = await server.call_tool(name, args)
            content = result[0] if isinstance(result, tuple) else result
            return json.loads(content[0].text)

        listed = asyncio.run(call("list_workouts", {}))["workouts"]
        self.assertEqual({w["id"]: w.get("possible_duplicate_of") for w in listed},
                         {"a" * 24: ["b" * 24], "b" * 24: ["a" * 24], "c" * 24: None})
        detail = asyncio.run(call("get_workout", {"workout_id": "a" * 24}))
        self.assertEqual(detail["possible_duplicates"][0]["id"], "b" * 24)


if __name__ == "__main__":
    unittest.main()
