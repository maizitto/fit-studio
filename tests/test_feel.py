"""Effort rating (RPE 1-10) and note per workout: stored, validated, summed per week and read by assistants."""
import asyncio
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.context import TrainingContext  # noqa: E402
from fit_studio.demo import demo_workouts  # noqa: E402
from fit_studio.pack import build_pack, to_markdown  # noqa: E402
from fit_studio.diary import Diary  # noqa: E402
from fit_studio.store import FeelProblem, LibraryStore  # noqa: E402
from fit_studio.training import Training  # noqa: E402

TODAY = date(2026, 12, 7)
HEADERS = {"X-Fit-Studio": "1"}


class StoreFeelTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = LibraryStore(self.folder.name)
        self.workouts = demo_workouts(today=TODAY)
        self.store.add(self.workouts)
        self.id = self.workouts[0]["id"]

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def test_save_read_and_clear(self):
        saved = self.store.set_feel(self.id, 7, "  heavy legs  ")
        self.assertEqual((saved["rpe"], saved["note"]), (7, "heavy legs"))
        self.assertEqual(self.store.feel(self.id)["rpe"], 7)
        listed = {w["id"]: w for w in self.store.summaries()}
        self.assertEqual(listed[self.id]["feel"], {"rpe": 7, "note": "heavy legs"})
        self.assertNotIn("feel", listed[self.workouts[1]["id"]])
        self.assertEqual(self.store.set_feel(self.id, None, " "), {})
        self.assertEqual(self.store.feel(self.id), {})

    def test_note_without_rating(self):
        self.store.set_feel(self.id, None, "knee ok")
        self.assertEqual(self.store.feel(self.id)["rpe"], None)

    def test_rejects_bad_values(self):
        for rpe in [0, 11, 5.5, True, "7"]:
            with self.assertRaises(FeelProblem):
                self.store.set_feel(self.id, rpe, "")
        with self.assertRaises(FeelProblem):
            self.store.set_feel(self.id, 5, "x" * 1001)
        with self.assertRaises(FeelProblem):
            self.store.set_feel(self.id, 5, 12)

    def test_unknown_workout(self):
        self.assertIsNone(self.store.set_feel("missing", 5, ""))

    def test_database_enforces_range(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.db.execute("INSERT INTO workout_feel VALUES (?, 12, '', 'now')", (self.id,))

    def test_deleted_with_workout(self):
        self.store.set_feel(self.id, 6, "ok")
        self.store.delete(self.id)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM workout_feel").fetchone()[0], 0)

    def test_weekly_load_counts_rated_sessions_only(self):
        context = TrainingContext(self.store)
        training = Training(self.store, context)
        # Workouts 0 (54 min) and 4 (82 min) are in the same example week; workout 2 (97 min) too.
        self.store.set_feel(self.workouts[0]["id"], 4, "")
        self.store.set_feel(self.workouts[2]["id"], 6, "")
        week = next(w for w in training.weekly(8, today=TODAY)["weeks"] if w["sessions"] >= 4)
        self.assertEqual(week["rated_sessions"], 2)
        self.assertEqual(week["rpe_load"], round(4 * 54 + 6 * 97))
        empty = training.weekly(8, today=TODAY)["weeks"][-1]
        self.assertIsNone(empty["rpe_load"])

    def test_pack_has_effort_and_note(self):
        self.store.set_feel(self.id, 4, "easy | fresh")
        context = TrainingContext(self.store)
        pack = build_pack(self.store, context, Training(self.store, context), Diary(self.store), today=TODAY)
        row = next(r for r in pack["recent_sessions"] if r["id"] == self.id)
        self.assertEqual((row["rpe"], row["note"]), (4, "easy | fresh"))
        text = to_markdown(pack, "it")
        self.assertIn("Fatica 1-10", text)
        self.assertIn("easy / fresh", text)


class ApiFeelTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.client = TestClient(create_app(self.folder.name), base_url="http://127.0.0.1")
        self.client.post("/api/demo", headers=HEADERS)
        self.ids = [w["id"] for w in self.client.get("/api/workouts").json()["workouts"]]

    def tearDown(self):
        self.client.app.state.store.close()
        self.folder.cleanup()

    def test_demo_has_some_ratings(self):
        rated = [w for w in self.client.get("/api/workouts").json()["workouts"] if w.get("feel")]
        self.assertEqual(len(rated), 4)

    def test_put_and_get(self):
        target = self.ids[1]
        response = self.client.put(f"/api/workouts/{target}/feel", headers=HEADERS, json={"rpe": 9, "note": "race"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(f"/api/workouts/{target}").json()["feel"]["rpe"], 9)

    def test_needs_local_header(self):
        response = self.client.put(f"/api/workouts/{self.ids[0]}/feel", json={"rpe": 3})
        self.assertEqual(response.status_code, 403)

    def test_errors(self):
        self.assertEqual(self.client.put(f"/api/workouts/{self.ids[0]}/feel", headers=HEADERS, json={"rpe": 0}).status_code, 422)
        self.assertEqual(self.client.put("/api/workouts/missing/feel", headers=HEADERS, json={"rpe": 3}).status_code, 404)


class McpFeelTests(unittest.TestCase):
    def test_assistant_reads_feel(self):
        from fit_studio.mcp_server import build_server
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        store = LibraryStore(folder.name)
        workouts = demo_workouts(today=TODAY)
        store.add(workouts)
        store.set_feel(workouts[0]["id"], 7, "windy")
        store.close()
        server = build_server(folder.name)

        async def call(name, args):
            result = await server.call_tool(name, args)
            content = result[0] if isinstance(result, tuple) else result
            return json.loads(content[0].text)

        detail = asyncio.run(call("get_workout", {"workout_id": workouts[0]["id"]}))
        self.assertEqual(detail["athlete_feel"]["rpe"], 7)
        self.assertEqual(detail["athlete_feel"]["note"], "windy")
        other = asyncio.run(call("get_workout", {"workout_id": workouts[1]["id"]}))
        self.assertIsNone(other["athlete_feel"])
        listed = asyncio.run(call("list_workouts", {}))
        first = next(w for w in listed["workouts"] if w["id"] == workouts[0]["id"])
        self.assertEqual((first["rpe"], first["note"]), (7, "windy"))
        folder.cleanup()


if __name__ == "__main__":
    unittest.main()
