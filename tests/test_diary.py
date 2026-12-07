"""Diary questions with workout evidence, and explainable comparable sessions."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from fit_studio.app import create_app
from fit_studio.context import ContextError
from fit_studio.demo import demo_workouts
from fit_studio.diary import Diary
from fit_studio.store import LibraryStore


class DiaryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = LibraryStore(folder.name)
        self.addCleanup(self.store.close)
        self.store.add(demo_workouts())
        self.diary = Diary(self.store)
        self.runs = {w["session"]["dist_m"]: w["id"] for w in self.store.summaries() if w["sport"] == "running"}

    def test_comparable_sessions_are_earlier_same_sport_and_within_fifteen_percent(self):
        # Demo runs: 10.18 km (8 Nov), 6.42 km (4 Nov), 14.5 km (2 Nov), 9.6 km (25 Oct).
        demo = self.diary.comparable(self.runs[10180])["matches"]
        self.assertEqual([m["id"] for m in demo], [self.runs[9600]])
        self.assertEqual(self.diary.comparable(self.runs[14500])["matches"], [])  # 10.18 km is later, others too short
        extra = dict(demo_workouts()[4], id="extra", ts="2026-10-20T08:00:00Z")
        extra["session"] = dict(extra["session"], dist_m=9500, dur_s=3100, fc_avg=150)
        self.store.add([extra])
        result = self.diary.comparable(self.runs[10180])
        self.assertEqual([m["id"] for m in result["matches"]], [self.runs[9600], "extra"])  # closest distance first
        match = result["matches"][1]
        self.assertEqual(match["distance_delta_pct"], -6.7)
        self.assertEqual(match["hr_delta"], 4)
        self.assertIn("distance -6.7%", match["reason"])
        self.assertEqual(self.diary.comparable("extra")["matches"], [])  # nothing earlier

    def test_questions_are_versioned_and_evidence_must_exist(self):
        created = self.diary.save(None, 0, {"title": "Does HR drift less on long runs?", "sport": "running"})
        self.assertEqual(created["version"], 1)
        updated = self.diary.save(created["id"], 1, {**{k: created[k] for k in ("title", "sport", "notes")},
                                                     "evidence": [self.runs[14500]], "conclusion": "Not yet clear."})
        self.assertEqual((updated["version"], updated["evidence"]), (2, [self.runs[14500]]))
        with self.assertRaises(ContextError) as stale:
            self.diary.save(created["id"], 1, {"title": "Old edit"})
        self.assertEqual(stale.exception.code, "stale_question")
        with self.assertRaises(ContextError) as missing:
            self.diary.save(None, 0, {"title": "X", "evidence": ["missing"]})
        self.assertEqual(missing.exception.code, "invalid_evidence")

    def test_deleted_evidence_drops_out_but_unknown_ids_are_refused(self):
        question = self.diary.save(None, 0, {"title": "Q", "evidence": [self.runs[9600], self.runs[6420]]})
        self.store.delete(self.runs[6420])
        saved = self.diary.save(question["id"], 1, {"title": "Q", "evidence": question["evidence"], "conclusion": "Done"})
        self.assertEqual(saved["evidence"], [self.runs[9600]])
        with self.assertRaises(ContextError) as unknown:
            self.diary.save(question["id"], 2, {"title": "Q", "evidence": [self.runs[9600], "never-existed"]})
        self.assertEqual(unknown.exception.code, "invalid_evidence")

    def test_api(self):
        app = create_app(self.store.data_dir)
        self.addCleanup(app.state.store.close)
        client = TestClient(app, base_url="http://127.0.0.1")
        headers = {"X-Fit-Studio": "1"}
        created = client.post("/api/diary", json={"title": "Is my easy pace improving?"}, headers=headers).json()
        self.assertEqual(client.put(f"/api/diary/{created['id']}", json={"title": "X"}, headers=headers).status_code, 400)
        closed = client.put(f"/api/diary/{created['id']}", json={"expected_version": 1, "title": created["title"],
                                                                  "closed": True}, headers=headers).json()
        self.assertTrue(closed["closed"])
        self.assertEqual(len(client.get("/api/diary").json()["questions"]), 1)
        match = client.get(f"/api/workouts/{self.runs[10180]}/comparable").json()["matches"][0]
        self.assertEqual((match["id"], match["distance_delta_pct"], match["hr_delta"]), (self.runs[9600], -5.7, 6))
        self.assertEqual(client.get("/api/workouts/missing/comparable").status_code, 404)


if __name__ == "__main__":
    unittest.main()
