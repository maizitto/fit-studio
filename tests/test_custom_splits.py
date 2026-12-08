import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.demo import demo_workouts  # noqa: E402
from fit_studio.splits import FIELDS, SplitProblem, custom_splits  # noqa: E402

DIST, DUR = FIELDS.index("dist_m"), FIELDS.index("dur_s")


def paused_run():
    """3,600 s recorded, standing still from 1,000 s to 1,300 s: 3,300 s active, 9.9 km."""
    rows = []
    for t in range(0, 3601, 10):
        moving = min(t, 1000) + max(0, t - 1300)
        rows.append([t, 150, None, 3.0, 170, moving * 3.0, None, None, None])
    return {"sport": "running", "ts": "2026-11-01T08:00:00Z",
            "session": {"dist_m": 9900.0, "dur_s": 3300, "elapsed_s": 3600},
            "samples": {"fields": ["t_s", "fc", "power_w", "speed_mps", "cad", "distance_m", "alt_m", "lat", "lon"], "rows": rows},
            "source_data": {"event": [
                {"event": "timer", "event_type": "start", "timestamp": "2026-11-01T08:00:00Z"},
                {"event": "timer", "event_type": "stop_all", "timestamp": "2026-11-01T08:16:40Z"},
                {"event": "timer", "event_type": "start", "timestamp": "2026-11-01T08:21:40Z"}]}}


class CustomSplitTests(unittest.TestCase):
    def test_distance_splits_cover_the_whole_run(self):
        run = demo_workouts()[0]
        before = copy.deepcopy(run)
        result = custom_splits(run, every_m=400)
        self.assertEqual(run, before)  # the workout is not changed
        self.assertEqual(len(result["rows"]), 26)  # 25 x 400 m + 180 m
        self.assertEqual(result["rows"][-1][DIST], 180)
        self.assertAlmostEqual(sum(row[DUR] for row in result["rows"]), run["session"]["dur_s"], delta=1)
        self.assertEqual(result["missing_times"], 0)

    def test_mile_splits(self):
        result = custom_splits(demo_workouts()[0], every_m=1609.344)
        self.assertEqual(len(result["rows"]), 7)
        self.assertAlmostEqual(result["rows"][0][DIST], 1609.3, places=1)

    def test_time_splits_skip_the_pause(self):
        result = custom_splits(paused_run(), every_s=300)
        self.assertEqual(len(result["rows"]), 11)
        self.assertTrue(all(row[DUR] == 300 for row in result["rows"]))
        # The fourth split runs 900-1000 s and 1300-1500 s of the recording: 300 s, 900 m.
        self.assertAlmostEqual(result["rows"][3][DIST], 900, places=0)
        self.assertAlmostEqual(sum(row[DIST] for row in result["rows"]), 9900, delta=1)
        self.assertEqual(result["basis"], "active_time")

    def test_invalid_requests(self):
        run = demo_workouts()[0]
        for kwargs in [{}, {"every_m": 400, "every_s": 60}, {"every_m": 50}, {"every_m": 200_000}, {"every_s": 5}]:
            with self.assertRaises(SplitProblem):
                custom_splits(run, **kwargs)
        swim = next(w for w in demo_workouts() if w["sport"] == "swimming")
        with self.assertRaises(SplitProblem):
            custom_splits(swim, every_m=100)

    def test_time_splits_need_samples(self):
        run = demo_workouts()[0]
        run["samples"] = {"fields": [], "rows": []}
        with self.assertRaises(SplitProblem):
            custom_splits(run, every_s=300)


class SplitApiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.client = TestClient(create_app(self.folder.name), base_url="http://127.0.0.1")
        self.client.__enter__()
        self.client.post("/api/demo", headers={"X-Fit-Studio": "1"})
        self.run_id = next(w["id"] for w in self.client.get("/api/workouts").json()["workouts"] if w["sport"] == "running")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.folder.cleanup()

    def test_endpoint(self):
        before = self.client.get(f"/api/workouts/{self.run_id}").json()
        response = self.client.get(f"/api/workouts/{self.run_id}/splits", params={"every_m": 500})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["every_m"], 500)
        self.assertEqual(self.client.get(f"/api/workouts/{self.run_id}").json()["laps"], before["laps"])
        self.assertEqual(self.client.get(f"/api/workouts/{self.run_id}/splits", params={"every_m": 10}).status_code, 422)
        self.assertEqual(self.client.get("/api/workouts/nope/splits", params={"every_m": 500}).status_code, 404)
        self.assertEqual(json.loads(self.client.get(f"/api/workouts/{self.run_id}/splits").content)["detail"],
                         "Choose a split length in metres or in seconds.")


if __name__ == "__main__":
    unittest.main()
