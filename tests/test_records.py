"""Personal bests (running distance, cycling power) and the efficiency trend."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.demo import demo_workouts  # noqa: E402
from fit_studio.importers import SAMPLE_FIELDS  # noqa: E402
from fit_studio.records import METHOD, best_distances, best_powers, efficiency, records  # noqa: E402
from fit_studio.store import LibraryStore  # noqa: E402

TODAY = date(2026, 12, 7)


def samples(rows):
    """rows of (t_s, distance_m, power_w)"""
    fields = list(SAMPLE_FIELDS)
    ti, di, pi = fields.index("t_s"), fields.index("distance_m"), fields.index("power_w")
    out = []
    for t, d, p in rows:
        row = [None] * len(fields)
        row[ti], row[di], row[pi] = t, d, p
        out.append(row)
    return {"fields": fields, "rows": out}


class BestDistanceTests(unittest.TestCase):
    def test_finds_fastest_stretch_inside_run(self):
        # 3 km easy at 6:00/km, then 1 km at 4:00/km, then 1 km easy: best 1 km is 240 s.
        rows, t, d = [], 0.0, 0.0
        for pace, km in [(360, 3), (240, 1), (360, 1)]:
            for _ in range(km * 100):
                rows.append((t, d, None))
                t += pace / 100
                d += 10
        rows.append((t, d, None))
        best = best_distances({"samples": samples(rows)})
        self.assertAlmostEqual(best["1000"], 240, delta=1)
        self.assertIn("5000", best)  # exactly 5 km
        self.assertNotIn("10000", best)

    def test_discards_faster_than_world_record(self):
        # A GPS jump: 1 km in 60 s.
        rows = [(0, 0, None), (60, 1000, None), (400, 1100, None)]
        self.assertNotIn("1000", best_distances({"samples": samples(rows)}))

    def test_ignores_distance_going_backwards(self):
        rows = [(0, 0, None), (100, 400, None), (110, 50, None), (300, 1000, None), (360, 1200, None)]
        self.assertAlmostEqual(best_distances({"samples": samples(rows)})["1000"], 300, delta=1)

    def test_no_samples(self):
        self.assertEqual(best_distances({}), {})


class BestPowerTests(unittest.TestCase):
    def test_window_average(self):
        # 1 Hz: 10 min at 200 W with 5 min at 300 W in the middle.
        rows = [(t, None, 300 if 120 <= t < 420 else 200) for t in range(600)]
        best = best_powers({"samples": samples(rows)})
        self.assertEqual(best["300"], 300)
        self.assertEqual(best["5"], 300)
        self.assertNotIn("1200", best)

    def test_gap_counts_as_zero(self):
        rows = [(t, None, 250) for t in range(100)] + [(t, None, 250) for t in range(400, 500)]
        self.assertLess(best_powers({"samples": samples(rows)})["300"], 250 * 200 / 300 + 1)

    def test_coarse_recording_skips_short_windows(self):
        rows = [(t, None, 200) for t in range(0, 4000, 10)]
        best = best_powers({"samples": samples(rows)})
        self.assertNotIn("5", best)
        self.assertEqual(best["60"], 200)


class LibraryRecordsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = LibraryStore(self.folder.name)
        self.workouts = demo_workouts(today=TODAY)
        self.store.add(self.workouts)

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def test_records_rank_and_cache(self):
        result = records(self.store, today=TODAY)
        one_km = result["running"][0]
        self.assertEqual(one_km["label"], "1 km")
        times = [e["seconds"] for e in one_km["efforts"]]
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(times), 3)
        cached = self.store.db.execute("SELECT count(*) FROM workout_bests WHERE method=?", (METHOD,)).fetchone()[0]
        self.assertEqual(cached, len(self.workouts))  # every workout: bests, heart-rate histogram, route
        self.assertEqual(self.store.workouts_without_bests(METHOD), [])

    def test_recent_only(self):
        self.assertEqual(records(self.store, months=1, today=date(2027, 6, 1))["workouts_checked"], 0)

    def test_damaged_cache_is_ignored(self):
        records(self.store, today=TODAY)
        self.store.db.execute("UPDATE workout_bests SET bests = '[1, 2]'")
        self.store.db.execute("UPDATE workout_bests SET bests = '{\"run\": {\"1000\": \"fast\"}}' WHERE rowid = 1")
        result = records(self.store, today=TODAY)
        self.assertTrue(all(not row["efforts"] for row in result["running"]))

    def test_cache_dropped_with_workout(self):
        records(self.store, today=TODAY)
        self.store.delete(self.workouts[0]["id"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM workout_bests").fetchone()[0], len(self.workouts) - 1)

    def test_efficiency(self):
        result = efficiency(self.store, today=TODAY)
        self.assertEqual(len(result["points"]), 2)  # two demo runs are too hilly
        first = result["points"][0]
        self.assertAlmostEqual(first["ef"], first["speed_m_min"] / first["fc_avg"], places=2)
        self.assertIsNone(result["filter"]["easy_below_bpm"])
        self.store.set_setting("max_hr", 180)  # easy limit 144 bpm leaves out the 146 bpm run
        limited = efficiency(self.store, today=TODAY)
        self.assertEqual(limited["filter"]["easy_below_bpm"], 144)
        self.assertEqual(len(limited["points"]), 1)
        self.assertIn("144 bpm", limited["rule"])


class RecordsApiTests(unittest.TestCase):
    def test_endpoints(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        client = TestClient(create_app(folder.name), base_url="http://127.0.0.1")
        client.post("/api/demo", headers={"X-Fit-Studio": "1"})
        body = client.get("/api/records").json()
        self.assertEqual(len(body["running"]), 6)
        self.assertEqual(client.get("/api/records?months=0").status_code, 400)
        self.assertIn("points", client.get("/api/trends/efficiency?months=12").json())
        json.dumps(body)
        client.app.state.store.close()


if __name__ == "__main__":
    unittest.main()
