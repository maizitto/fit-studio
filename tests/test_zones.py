import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.demo import demo_workouts  # noqa: E402
from fit_studio.zones import check_max_hr, highest_recorded, time_in_zones, zone_table  # noqa: E402

FIELDS = ["t_s", "fc"]


def workout(rows, elapsed=None):
    end = rows[-1][0]
    return {"sport": "running", "ts": "2026-11-01T08:00:00Z", "session": {"dur_s": elapsed or end, "elapsed_s": elapsed or end},
            "samples": {"fields": FIELDS, "rows": rows}}


class ZoneTests(unittest.TestCase):
    def test_table(self):
        table = zone_table(200)
        self.assertEqual([z["from_bpm"] for z in table], [0, 130, 160, 176, 190])
        self.assertIsNone(table[-1]["to_bpm"])

    def test_time_in_zones(self):
        # 100 s at 120 bpm (Z1), 100 s at 150 (Z2), 100 s at 195 (Z5), samples every 10 s.
        rows = [[t, 120 if t < 100 else 150 if t < 200 else 195] for t in range(0, 310, 10)]
        result = time_in_zones(workout(rows), 200)
        seconds = [z["seconds"] for z in result["zones"]]
        self.assertEqual(seconds, [100, 100, 0, 0, 100])
        self.assertEqual(result["seconds_with_hr"], 300)
        self.assertAlmostEqual(sum(z["pct"] for z in result["zones"]), 100, delta=0.2)
        self.assertEqual(result["basis"], "active time")

    def test_gaps_and_missing_values_do_not_count(self):
        rows = [[0, 150], [10, None], [20, 150], [30, 150], [100, 150], [110, 150]]
        result = time_in_zones(workout(rows), 200)
        # Each value holds until the next heart-rate value, up to 30 s: 0-20 and 20-30 count,
        # 30-100 is a 70 s gap, 100-110 counts.
        self.assertEqual(result["seconds_with_hr"], 40)

    def test_no_samples(self):
        self.assertIsNone(time_in_zones({"session": {}, "samples": {"fields": [], "rows": []}}, 190))
        self.assertIsNone(time_in_zones(workout([[0, None], [10, None]]), 190))

    def test_limits(self):
        self.assertEqual(check_max_hr(185.4), 185)
        self.assertIsNone(check_max_hr(None))
        for bad in [100, 250, "190", True]:
            with self.assertRaises(ValueError):
                check_max_hr(bad)
        self.assertEqual(highest_recorded([{"session": {"fc_max": 168}}, {"session": {"fc_max": 250}}, {"session": {}}]), 168)

    def test_api(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        with TestClient(create_app(folder.name), base_url="http://127.0.0.1") as client:
            headers = {"X-Fit-Studio": "1"}
            client.post("/api/demo", headers=headers)
            run = next(w for w in client.get("/api/workouts").json()["workouts"] if w["sport"] == "running")
            self.assertEqual(client.get(f"/api/workouts/{run['id']}/zones").json()["reason"], "no_max_hr")
            settings = client.get("/api/settings").json()
            self.assertIsNone(settings["max_hr"])
            self.assertEqual(settings["highest_recorded_hr"], 174)
            self.assertEqual(client.put("/api/settings", headers=headers, json={"max_hr": 300}).status_code, 422)
            self.assertEqual(client.put("/api/settings", json={"max_hr": 190}).status_code, 403)
            self.assertEqual(client.put("/api/settings", headers=headers, json={"max_hr": 190}).json()["max_hr"], 190)
            zones = client.get(f"/api/workouts/{run['id']}/zones").json()
            self.assertEqual(zones["max_hr"], 190)
            self.assertGreater(zones["seconds_with_hr"], 0)
            self.assertIsNone(client.put("/api/settings", headers=headers, json={"max_hr": None}).json()["max_hr"])


if __name__ == "__main__":
    unittest.main()


class McpZoneTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_workout_includes_zones_once_max_hr_is_set(self):
        import json
        from fit_studio.mcp_server import build_server
        from fit_studio.store import LibraryStore

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        store = LibraryStore(folder.name)
        workout_id = store.add(demo_workouts())["added"][0]
        server = build_server(folder.name)

        async def get():
            result = await server.call_tool("get_workout", {"workout_id": workout_id})
            content = result[0] if isinstance(result, tuple) else result
            return json.loads(content[0].text)

        self.assertNotIn("hr_zones", await get())
        store.set_setting("max_hr", 185)
        store.close()
        zones = (await get())["hr_zones"]
        self.assertEqual(zones["max_hr"], 185)
        self.assertEqual(len(zones["zones"]), 5)
