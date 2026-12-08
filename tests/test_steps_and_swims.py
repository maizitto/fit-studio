"""Structured workouts as run (reps, targets, time in target), why decoupling is not given,
and pool swims with rest laps and SWOLF from active lengths. Synthetic data only."""
import io
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fitparse  # noqa: E402

from fit_studio.importers import message_groups, parse_json_document  # noqa: E402
from fit_studio.planexport import workout_fit  # noqa: E402
from fit_studio.records import METHOD, _clean, fill_cache, upgrade_swims, workout_bests  # noqa: E402
from fit_studio.store import LibraryStore  # noqa: E402
from fit_studio.structured import read_steps, steps_from_fit  # noqa: E402

T0 = datetime(2026, 11, 10, 7, 0, tzinfo=timezone.utc)
PLAN = {"date": "2026-11-10", "sport": "running", "minutes": 27, "steps": [
    {"kind": "warmup", "minutes": 10},
    {"repeat": 2, "steps": [{"kind": "active", "minutes": 5, "target": {"type": "pace", "from": 240, "to": 250}},
                            {"kind": "recovery", "minutes": 2}]},
    {"kind": "cooldown", "minutes": 5}]}
# (start s, end s, FIT step index, lap intensity) as a watch records the plan above.
LAPS = [(0, 600, 0, "warmup"), (600, 900, 1, "active"), (900, 1020, 2, 4), (1020, 1320, 1, "active"), (1320, 1620, 4, "cooldown")]


def speed_at(t):
    if 600 <= t < 900 or 1020 <= t < 1170:
        return 4.1  # inside 4:00-4:10/km
    if 1170 <= t < 1320:
        return 3.8  # second half of the second rep: too slow
    return 2.5 if 900 <= t < 1020 else 3.0


def structured_run():
    steps = fitparse.FitFile(io.BytesIO(workout_fit(PLAN)))
    records, dist = [], 0.0
    for t in range(1621):
        records.append({"timestamp": T0 + timedelta(seconds=t), "distance": dist, "speed": speed_at(t), "heart_rate": 150})
        dist += speed_at(t)
    laps = []
    for start, end, index, intensity in LAPS:
        metres = sum(speed_at(t) for t in range(start, end))
        laps.append({"start_time": T0 + timedelta(seconds=start), "timestamp": T0 + timedelta(seconds=end),
                     "total_timer_time": end - start, "total_elapsed_time": end - start, "total_distance": metres,
                     "wkt_step_index": index, "intensity": intensity, "avg_heart_rate": 150})
    session = {"sport": "running", "start_time": T0, "total_timer_time": 1620, "total_elapsed_time": 1620,
               "total_distance": dist, "avg_heart_rate": 150}
    data = {"session": [session], "lap": laps, "record": records,
            "workout": [{"wkt_name": "2 x 5 min"}], "workout_step": [m.get_values() for m in steps.get_messages("workout_step")]}
    [workout] = message_groups(data, "intervals.fit", "0" * 64, "fit")
    return workout


class StructuredTests(unittest.TestCase):
    def test_steps_read_back_from_a_fit_file(self):
        steps = read_steps(steps_from_fit(workout_fit({**PLAN, "steps": [
            {"kind": "active", "minutes": 5, "target": {"type": "pace", "from": 240, "to": 250}},
            {"kind": "recovery", "minutes": 2, "target": {"type": "hr", "from": 120, "to": 130}},
            {"kind": "active", "minutes": 5, "target": {"type": "power", "from": 250, "to": 280}}]}))["workout_step"])
        self.assertEqual([(s["i"], s["intensity"]) for s in steps], [(1, "active"), (2, "recovery"), (3, "active")])
        self.assertEqual(steps[0]["target"], {"type": "speed", "low": 4.0, "high": 4.167})
        self.assertEqual(steps[1]["target"], {"type": "hr", "low": 120, "high": 130})
        self.assertEqual(steps[2]["target"], {"type": "power", "low": 250, "high": 280})
        self.assertEqual(steps_from_fit(b"not a fit file"), {})

    def test_reps_with_time_in_target(self):
        workout = structured_run()
        self.assertEqual(len(workout["source_data"]["workout_step"]), 5)  # kept on import
        bests = _clean(workout_bests(workout))
        reps = bests["reps"]
        self.assertEqual((reps["source"], reps["name"]), ("workout_steps", "2 x 5 min"))
        self.assertEqual([(r["rep"], r["lap"], r["step"], r["in_target_pct"]) for r in reps["reps"]], [(1, 2, 2, 100), (2, 4, 2, 50)])
        self.assertEqual(reps["reps"][0]["target"], {"type": "speed", "low": 4.0, "high": 4.167})
        self.assertEqual(bests["drift"]["reasons"], ["under_40_minutes"])

    def test_reps_without_steps_use_lap_intensity_and_no_target(self):
        workout = structured_run()
        del workout["source_data"]["workout_step"]
        reps = workout_bests(workout)["reps"]
        self.assertEqual(reps["source"], "lap_step_numbers")
        self.assertEqual([(r["lap"], r["target"], r["in_target_pct"]) for r in reps["reps"]], [(2, None, None), (4, None, None)])

    def test_earlier_imports_read_steps_from_the_original_file(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        store = LibraryStore(folder.name)
        self.addCleanup(store.close)
        workout = structured_run()
        del workout["source_data"]["workout_step"]  # as stored before steps were kept
        store.add([workout], ("2" * 64, "intervals.fit", workout_fit(PLAN)))
        fill_cache(store)
        [cached] = store.cached_bests(METHOD, [workout["id"]])
        self.assertEqual([r["in_target_pct"] for r in cached["bests"]["reps"]["reps"]], [100, 50])
        self.assertNotIn("workout_step", store.get(workout["id"])["source_data"])  # nothing written back

    def test_cached_values_are_checked(self):
        self.assertNotIn("reps", _clean({"reps": {"reps": "nope"}}))
        self.assertEqual(_clean({"drift": {"valid": False, "reasons": ["not_steady", 3], "basis": "speed", "pct": 9}})["drift"],
                         {"valid": False, "reasons": ["not_steady"], "basis": "speed"})


class PlanRepsTests(unittest.TestCase):
    def setUp(self):
        from fit_studio.context import TrainingContext
        from fit_studio.training import Training
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.store = LibraryStore(folder.name)
        self.addCleanup(self.store.close)
        self.context = TrainingContext(self.store)
        self.training = Training(self.store, self.context, zone=timezone.utc)

    def test_planned_work_steps_expand_repeats(self):
        from fit_studio.repcompare import planned_work
        self.assertEqual(len(planned_work(PLAN["steps"])), 2)
        self.assertEqual(planned_work([]), [])

    def test_each_planned_rep_against_the_recorded_one(self):
        from datetime import date
        self.store.add([structured_run()])
        self.context.save("plan", 0, {"sessions": [PLAN]}, "Intervals")
        [entry] = self.training.adherence(today=date(2026, 11, 11))["sessions"]
        reps = entry["reps"]
        self.assertEqual((reps["planned_reps"], reps["recorded_reps"], reps["with_target"], reps["on_target"]), (2, 2, 2, 1))
        first, second = reps["reps"]
        self.assertEqual((first["planned"], first["lap"], first["length_delta_pct"], first["on_target"]), ("5 min @ 4:00–4:10/km", 2, 0.0, True))
        self.assertAlmostEqual(second["actual"], 253.2, places=1)  # half at 4.1 m/s, half at 3.8 m/s
        self.assertFalse(second["on_target"])
        self.assertEqual(second["in_target_pct"], 50)

    def test_free_run_against_a_structured_plan(self):
        from datetime import date
        workout = structured_run()
        for lap in workout["source_data"]["lap"]:
            del lap["wkt_step_index"]
        self.store.add([workout])
        self.context.save("plan", 0, {"sessions": [PLAN]}, "Intervals")
        [entry] = self.training.adherence(today=date(2026, 11, 11))["sessions"]
        self.assertEqual((entry["reps"]["reason"], entry["reps"]["reps"]), ("no_structured_laps", []))

    def test_session_without_steps_has_no_comparison(self):
        from datetime import date
        self.store.add([structured_run()])
        self.context.save("plan", 0, {"sessions": [{"date": "2026-11-10", "sport": "running", "minutes": 27}]}, "Easy")
        [entry] = self.training.adherence(today=date(2026, 11, 11))["sessions"]
        self.assertIsNone(entry["reps"])


def swim_document(old=False):
    def at(seconds):
        return (T0 + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    laps = [{"start_time": at(0), "timestamp": at(100), "total_timer_time": 100, "total_elapsed_time": 100, "total_distance": 100,
             "num_lengths": 4, "num_active_lengths": 4, "first_length_index": 0, "total_cycles": 40, "swim_stroke": "freestyle"},
            {"start_time": at(100), "timestamp": at(130), "total_timer_time": 5, "total_elapsed_time": 30, "total_distance": 0,
             "num_lengths": 1, "num_active_lengths": 0, "first_length_index": 4, "total_cycles": 0},
            {"start_time": at(130), "timestamp": at(235), "total_timer_time": 105, "total_elapsed_time": 105, "total_distance": 100,
             "num_lengths": 4, "num_active_lengths": 4, "first_length_index": 5, "total_cycles": 44, "swim_stroke": "freestyle"}]
    lengths = [{"message_index": i, "length_type": "active", "total_timer_time": 25, "total_strokes": 10} for i in range(4)]
    lengths.append({"message_index": 4, "length_type": "idle", "total_timer_time": 30})
    lengths += [{"message_index": i, "length_type": "active", "total_timer_time": 26.25, "total_strokes": 11} for i in range(5, 9)]
    session = {"sport": "swimming", "start_time": at(0), "total_timer_time": 205, "total_elapsed_time": 235,
               "total_distance": 200, "pool_length": 25}
    return {"session": [session], "lap": laps, "length": lengths}


class SwimTests(unittest.TestCase):
    EXPECTED = [[1, 100.0, 4, "freestyle", 100.0, "1:40", None, 40, 35.0, None, 30.0],
                [2, 100.0, 4, "freestyle", 105.0, "1:45", None, 44, 37.0, None, None]]

    def test_rest_laps_are_rest_and_swolf_uses_active_lengths(self):
        [swim] = parse_json_document(swim_document(), "pool.json", "1" * 64)
        self.assertEqual(swim["swim_sets"], self.EXPECTED)

    def test_stored_swims_are_rebuilt_once(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        store = LibraryStore(folder.name)
        self.addCleanup(store.close)
        [swim] = parse_json_document(swim_document(), "pool.json", "1" * 64)
        swim["swim_sets"] = [[1, 100.0, 4, "freestyle", 100.0, "1:40", None, 40, 38.0, None, 0],
                             [2, 0.0, 0, None, 5.0, None, None, 0, None, None, 0]]  # as an earlier version stored it
        store.add([swim])
        self.assertEqual(upgrade_swims(store), 1)
        self.assertEqual(store.get(swim["id"])["swim_sets"], self.EXPECTED)
        self.assertEqual(upgrade_swims(store), 0)


if __name__ == "__main__":
    unittest.main()
