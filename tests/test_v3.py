import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from sweatmark import __version__  # noqa: E402
from sweatmark.app import create_app  # noqa: E402
from sweatmark.context import ContextError, TrainingContext, apply_selected  # noqa: E402
from sweatmark.demo import demo_workouts, seed_demo_context  # noqa: E402
from sweatmark.store import BackupProblem, LibraryStore  # noqa: E402
from sweatmark.training import Training  # noqa: E402
from sweatmark.watcher import FolderWatcher  # noqa: E402

TODAY = date(2026, 12, 7)


def D(day):
    """A date of the example data, as it is placed when the example is loaded on TODAY."""
    from sweatmark.demo import _shift
    return _shift(day, 28)


class DemoCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = LibraryStore(self.folder.name)
        self.context = TrainingContext(self.store)
        workouts = demo_workouts(today=TODAY)
        self.store.add(workouts)
        seed_demo_context(self.context, [w["id"] for w in workouts if w["sport"] == "running"], today=TODAY)
        self.training = Training(self.store, self.context, zone=timezone.utc)

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()


class AdherenceTests(DemoCase):
    def test_demo_block_statuses(self):
        result = self.training.adherence(today=TODAY)
        by_date = {s["planned"]["date"]: s for s in result["sessions"]}
        self.assertEqual(by_date[D("2026-11-02")]["status"], "done")
        self.assertEqual(by_date[D("2026-11-05")]["status"], "missed")
        self.assertEqual(by_date[D("2026-11-08")]["status"], "different")
        self.assertEqual(by_date[D("2026-11-08")]["minutes_delta"], 14)
        self.assertIn("Longer than planned by 14 min", by_date[D("2026-11-08")]["note"])
        self.assertEqual(by_date["2026-12-08"]["status"], "upcoming")
        totals = result["totals"]
        self.assertEqual((totals["done"], totals["different"], totals["missed"], totals["upcoming"]), (4, 1, 1, 4))
        self.assertEqual(totals["completion_pct"], 83)
        # The two oldest example workouts are before the plan starts: not listed as unplanned.
        self.assertEqual(result["unplanned"], [])

    def test_workout_counts_once_and_unplanned_listed(self):
        plan = self.context.current("plan")
        sessions = plan["content"]["sessions"] + [{"date": D("2026-11-02"), "sport": "running", "minutes": 30, "description": "Second run"}]
        self.context.save("plan", plan["version"], {"sessions": sessions}, "Two runs on one day")
        result = self.training.adherence(today=TODAY)
        nov2 = [s for s in result["sessions"] if s["planned"]["date"] == D("2026-11-02")]
        self.assertEqual(sorted(s["status"] for s in nov2), ["done", "missed"])
        self.assertEqual(next(s for s in nov2 if s["status"] == "done")["planned"]["minutes"], 80)

    def test_other_sport_matches_unknown(self):
        from sweatmark.training import sport_matches
        self.assertTrue(sport_matches("other", "unknown"))
        self.assertFalse(sport_matches("running", "cycling"))

    def test_no_plan(self):
        empty = TrainingContext(self.store)
        self.store.db.execute("DELETE FROM context_revisions")
        self.assertEqual(Training(self.store, empty).adherence(today=TODAY)["sessions"], [])


class WeeklyTests(DemoCase):
    def test_weeks_and_planned_minutes(self):
        result = self.training.weekly(weeks=6, today=TODAY)
        weeks = {w["week_start"]: w for w in result["weeks"]}
        self.assertEqual(len(result["weeks"]), 6)
        nov2 = weeks[D("2026-11-02")]
        self.assertEqual(nov2["sessions"], 5)
        self.assertEqual(nov2["planned_sessions"], 6)
        self.assertEqual(nov2["planned_minutes"], 340)
        self.assertEqual(nov2["by_sport"]["running"]["sessions"], 3)
        self.assertAlmostEqual(nov2["dist_km"], 75.5, places=1)
        self.assertEqual(weeks["2026-12-07"]["planned_sessions"], 4)
        self.assertEqual(self.training.weekly(weeks=999, today=TODAY)["weeks"].__len__(), 52)


class PartialApprovalTests(DemoCase):
    def pending(self):
        return self.context.proposals("pending")[0]

    def test_approve_only_some_changes(self):
        proposal = self.pending()
        self.assertEqual(len(proposal["changes"]), 2)
        added = next(i for i, c in enumerate(proposal["changes"]) if c["change"] == "added")
        result = self.context.decide(proposal["id"], True, "No cycling this week.", accepted=[added])
        self.assertEqual(result["status"], "approved")
        self.assertTrue(result["decision_note"].startswith("Partly approved: 1 of 2 changes."))
        self.assertIn("No cycling", result["decision_note"])
        self.assertFalse(result["applied"]["complete"])
        self.assertEqual(len(result["applied"]["changes_not_applied"]), 1)
        sessions = self.context.current("plan")["content"]["sessions"]
        self.assertTrue(any(s["sport"] == "cycling" for s in sessions))
        self.assertTrue(any(s["description"] == "Tempo 3 x 10 min" and s["date"] > "2026-12" for s in sessions))

    def test_all_selected_is_full_approval(self):
        proposal = self.pending()
        result = self.context.decide(proposal["id"], True, accepted=[0, 1])
        self.assertTrue(result["applied"]["complete"])
        self.assertIsNone(result["decision_note"] or None)

    def test_invalid_selection_changes_nothing(self):
        proposal = self.pending()
        for bad in ([], [5], [True], ["0"]):
            with self.assertRaises(ContextError):
                self.context.decide(proposal["id"], True, accepted=bad)
        self.assertEqual(self.pending()["status"], "pending")
        self.assertEqual(self.context.current("plan")["version"], 1)

    def test_dependent_changes_cannot_be_split(self):
        before = {"sessions": [{"date": "2026-12-20", "sport": "running", "minutes": 30, "description": "Easy"},
                               {"date": "2026-12-20", "sport": "running", "minutes": 45, "description": "Long"}]}
        after = {"sessions": [{"date": "2026-12-20", "sport": "running", "minutes": 45, "description": "Long"}]}
        with self.assertRaises(ContextError):
            apply_selected("plan", before, after, [0])
        self.assertEqual(len(apply_selected("plan", before, after, [1])["sessions"]), 1)
        self.assertEqual(apply_selected("plan", before, after, [0, 1]), after)

    def test_goal_fields(self):
        before = {"title": "10K", "target_date": None, "weekly_hours": 4, "notes": ""}
        after = {"title": "10K under 50", "target_date": "2027-02-01", "weekly_hours": 5, "notes": ""}
        result = apply_selected("goal", before, after, [1])
        self.assertEqual(result["title"], "10K")
        self.assertEqual(result["target_date"], "2027-02-01")

    def test_rejection_note_over_api(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            client = TestClient(create_app(folder), base_url="http://127.0.0.1")
            headers = {"X-Sweatmark": "1"}
            client.post("/api/demo", headers=headers)
            proposal = client.get("/api/proposals?status=pending").json()["proposals"][0]
            response = client.post(f"/api/proposals/{proposal['id']}/decision", headers=headers,
                                   json={"approve": False, "note": "Keep the tempo as it is."})
            self.assertEqual(response.json()["decision_note"], "Keep the tempo as it is.")
            self.assertEqual(client.post(f"/api/proposals/{proposal['id']}/decision", headers=headers,
                                         json={"approve": True, "accepted": "all"}).status_code, 400)
            client.app.state.store.close()


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.client = TestClient(create_app(self.folder.name), base_url="http://127.0.0.1")
        self.headers = {"X-Sweatmark": "1"}
        self.client.post("/api/demo", headers=self.headers)

    def tearDown(self):
        self.client.app.state.store.close()
        self.folder.cleanup()

    def test_round_trip(self):
        backup = self.client.get("/api/backup")
        self.assertEqual(backup.status_code, 200)
        self.assertIn("sweatmark-backup-", backup.headers["content-disposition"])
        workout = self.client.get("/api/workouts").json()["workouts"][0]["id"]
        self.client.delete(f"/api/workouts/{workout}", headers=self.headers)
        self.assertEqual(len(self.client.get("/api/workouts").json()["workouts"]), 6)
        restored = self.client.post("/api/restore", headers=self.headers, content=backup.content)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["workouts"], 7)
        saved = Path(restored.json()["previous_library_saved_to"])
        self.assertTrue(saved.is_file())
        if os.name == "posix":
            self.assertEqual(oct(saved.stat().st_mode & 0o777), "0o600")
        self.assertEqual(len(self.client.get("/api/workouts").json()["workouts"]), 7)
        self.assertEqual(self.client.get("/api/context").json()["plan"]["version"], 1)

    def test_rejects_other_files(self):
        for data in (b"not a database", json.dumps({"a": 1}).encode()):
            self.assertEqual(self.client.post("/api/restore", headers=self.headers, content=data).status_code, 422)
        other = sqlite3.connect(":memory:")
        other.execute("CREATE TABLE workouts (id TEXT)")
        other.execute("CREATE TRIGGER t AFTER INSERT ON workouts BEGIN SELECT 1; END")
        other.execute("PRAGMA user_version=3")
        self.assertEqual(self.client.post("/api/restore", headers=self.headers, content=other.serialize()).status_code, 422)
        newer = sqlite3.connect(":memory:")
        newer.execute("CREATE TABLE workouts (id TEXT)")
        newer.execute("PRAGMA user_version=99")
        response = self.client.post("/api/restore", headers=self.headers, content=newer.serialize())
        self.assertIn("newer", response.json()["detail"])
        self.assertEqual(len(self.client.get("/api/workouts").json()["workouts"]), 7)

    def test_restore_needs_app_header(self):
        self.assertEqual(self.client.post("/api/restore", content=b"x").status_code, 403)

    def test_store_level_problem(self):
        bad = Path(self.folder.name, "bad.sqlite3")
        bad.write_bytes(b"SQLite format 3\x00" + b"\x00" * 200)
        with self.assertRaises(BackupProblem):
            self.client.app.state.store.restore(bad)

    def backup_file(self):
        path = Path(self.folder.name, "copy.sqlite3")
        path.write_bytes(self.client.get("/api/backup").content)
        return path

    def test_older_backup_is_upgraded(self):
        """A backup made by Sweatmark 3.0 (schema 3) restores and gains the new tables."""
        from sweatmark.store import SCHEMA_VERSION
        path = self.backup_file()
        old = sqlite3.connect(path)
        for table in ["workout_gear", "gear", "watched_files"]:
            old.execute(f"DROP TABLE {table}")
        old.execute("DROP TABLE workout_feel")
        old.execute("DROP TABLE workout_bests")
        old.execute("DROP TABLE assistant_activity")
        old.execute("DROP TABLE settings")
        old.execute("DROP TABLE diary_answers")
        old.execute("DROP TABLE daily_health")
        old.execute("PRAGMA user_version=3")
        old.commit()
        old.execute("VACUUM")
        old.close()
        store = self.client.app.state.store
        result = store.restore(path)
        self.assertEqual(result["workouts"], 7)
        self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        store.set_setting("max_hr", 180)
        self.assertEqual(store.setting("max_hr"), 180)

    def test_rejects_trigger_with_sqlite_like_name(self):
        path = self.backup_file()
        db = sqlite3.connect(path)
        db.execute("CREATE TRIGGER sqlitex AFTER INSERT ON workouts BEGIN DELETE FROM sources; END")
        db.commit()
        db.close()
        response = self.client.post("/api/restore", headers=self.headers, content=path.read_bytes())
        self.assertEqual(response.status_code, 422)

    def test_rejects_changed_schema_and_bad_json(self):
        path = self.backup_file()
        db = sqlite3.connect(path)
        db.execute("UPDATE context_revisions SET content='not json' WHERE target='plan'")
        db.commit()
        db.close()
        response = self.client.post("/api/restore", headers=self.headers, content=path.read_bytes())
        self.assertEqual(response.status_code, 422)
        self.assertIn("damaged", response.json()["detail"])
        path = self.backup_file()
        db = sqlite3.connect(path)
        db.execute("ALTER TABLE workouts ADD COLUMN extra TEXT")
        db.commit()
        db.close()
        self.assertEqual(self.client.post("/api/restore", headers=self.headers, content=path.read_bytes()).status_code, 422)
        self.assertEqual(self.client.get("/api/context").json()["plan"]["version"], 1)

    def test_two_restores_keep_both_safety_copies(self):
        data = self.client.get("/api/backup").content
        first = self.client.post("/api/restore", headers=self.headers, content=data).json()
        second = self.client.post("/api/restore", headers=self.headers, content=data).json()
        self.assertNotEqual(first["previous_library_saved_to"], second["previous_library_saved_to"])
        self.assertEqual(len(list(Path(self.folder.name, "backups").iterdir())), 2)
        self.assertEqual([p.name for p in Path(self.folder.name).iterdir() if p.name.startswith(".")], [])


class WatcherTests(unittest.TestCase):
    def test_imports_new_files_once(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as inbox:
            store = LibraryStore(data)
            doc = {"v": 1, "sport": "running", "ts": "2026-03-01T07:00:00Z", "session": {"dist_m": 5000, "dur_s": 1500}}
            Path(inbox, "run.json").write_text(json.dumps(doc))
            Path(inbox, "notes.txt").write_text("ignored")
            Path(inbox, "broken.json").write_text("{")
            watcher = FolderWatcher(store, inbox)
            self.assertEqual(watcher.scan(settle=0), 1)
            self.assertEqual(watcher.scan(settle=0), 0)
            self.assertEqual(store.stats()["workouts"], 1)
            self.assertEqual(watcher.state["errors"][0]["file"], "broken.json")
            fresh = Path(inbox, "fresh.json")
            fresh.write_text(json.dumps(dict(doc, ts="2026-03-02T07:00:00Z")))
            self.assertEqual(watcher.scan(settle=60), 0)  # still being written
            os.utime(fresh, (time.time() - 120, time.time() - 120))
            self.assertEqual(watcher.scan(settle=60), 1)
            store.close()

    def test_missing_folder(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data:
            with self.assertRaises(ValueError):
                create_app(data, watch=Path(data) / "nope")


class PackagingTests(unittest.TestCase):
    def test_cli_version_and_module(self):
        out = subprocess.run([sys.executable, "-m", "sweatmark", "--version"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), f"Sweatmark {__version__}")
        out = subprocess.run([sys.executable, str(ROOT / "run.py"), "--version"], cwd="/",
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), f"Sweatmark {__version__}")

    def test_status_shows_mcp_command(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            client = TestClient(create_app(folder), base_url="http://127.0.0.1")
            status = client.get("/api/status").json()
            self.assertEqual(status["mcp"]["args"][:2], [str(ROOT / "run.py"), "--mcp"])
            self.assertIsNone(status["watch"])
            client.app.state.store.close()


if __name__ == "__main__":
    unittest.main()


class RestoreTests(DemoCase):
    def test_restore_writes_a_new_version(self):
        first = self.context.current("plan")
        changed = {"sessions": first["content"]["sessions"][:2]}
        self.context.save("plan", first["version"], changed, "Shorter plan")
        result = self.context.restore("plan", first["version"], first["version"] + 1)
        self.assertEqual(result["version"], first["version"] + 2)
        current = self.context.current("plan")
        self.assertEqual(current["content"], first["content"])
        self.assertEqual(current["reason"], f"Restored version {first['version']}")
        self.assertEqual(len(self.context.history("plan")), 3)

    def test_restore_rules(self):
        plan = self.context.current("plan")
        with self.assertRaises(ContextError) as same:
            self.context.restore("plan", plan["version"], plan["version"])
        self.assertEqual(same.exception.code, "no_change")
        self.context.save("plan", plan["version"], {"sessions": []}, "Cleared")
        with self.assertRaises(ContextError) as stale:
            self.context.restore("plan", 1, plan["version"])
        self.assertEqual(stale.exception.code, "stale_base")
        with self.assertRaises(ContextError) as missing:
            self.context.restore("plan", 9, plan["version"] + 1)
        self.assertEqual(missing.exception.code, "not_found")
        with self.assertRaises(ContextError):
            self.context.restore("diet", 1, 0)

    def test_restore_marks_pending_suggestion_stale(self):
        plan = self.context.current("plan")
        self.context.save("plan", plan["version"], {"sessions": []}, "Cleared")
        self.assertEqual(self.context.proposals("pending"), [])
        self.context.restore("plan", plan["version"], plan["version"] + 1)
        self.assertEqual(self.context.current("plan")["content"], plan["content"])

    def test_restore_api(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        with TestClient(create_app(folder.name), base_url="http://127.0.0.1") as client:
            headers = {"X-Sweatmark": "1"}
            client.post("/api/demo", headers=headers)
            plan = client.get("/api/context").json()["plan"]
            client.put("/api/context/plan", headers=headers, json={"base_version": plan["version"], "content": {"sessions": []}, "reason": "x"})
            response = client.post("/api/context/plan/restore", headers=headers, json={"version": plan["version"], "base_version": plan["version"] + 1})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(client.get("/api/context").json()["plan"]["content"], plan["content"])
            self.assertEqual(client.post("/api/context/plan/restore", json={"version": 1, "base_version": 0}).status_code, 403)


class BoundedQueryTests(DemoCase):
    def test_summaries_between_days(self):
        everything = self.store.summaries()
        week = self.store.summaries(date(2026, 12, 3), date(2026, 12, 4))
        # One day of margin each side: 2 Dec to 5 Dec (exclusive of 6 Dec).
        self.assertEqual(sorted(w["ts"][:10] for w in week), ["2026-12-02", "2026-12-04", "2026-12-05"])
        self.assertEqual(len(self.store.summaries(since=date(2026, 12, 1))), 5)  # 30 Nov to 6 Dec, with the margin
        self.assertEqual(len(self.store.summaries(until=date(2030, 1, 1))), len(everything))
        self.assertEqual(self.store.highest_heart_rate(120, 230), 174)
