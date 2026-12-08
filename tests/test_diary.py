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
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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



class DiaryAnswerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.store = LibraryStore(folder.name)
        self.addCleanup(self.store.close)
        self.store.add(demo_workouts())
        self.diary = Diary(self.store)
        self.run_id = next(w["id"] for w in self.store.summaries() if w["sport"] == "running")
        self.question = self.diary.save(None, 0, {"title": "Is my easy pace improving?", "sport": "running"})

    def propose(self, request_key=None, **fields):
        return self.diary.propose_answer(self.question["id"], {"answer": "Pace 5:40 → 5:28 at 142 bpm.", **fields},
                                         "assistant via MCP (test)", request_key)

    def test_answer_waits_and_is_kept_without_touching_the_question(self):
        answer = self.propose(limits="Only 3 comparable runs.", evidence=[self.run_id, self.run_id])
        self.assertEqual((answer["status"], answer["evidence"], answer["question_version"]), ("pending", [self.run_id], 1))
        self.assertEqual(self.diary.pending_answers(), 1)
        kept = self.diary.decide_answer(answer["id"], keep=True)
        self.assertEqual(kept["status"], "kept")
        question = self.diary.question(self.question["id"])
        self.assertEqual((question["version"], question["conclusion"], question["evidence"]), (1, "", []))
        with self.assertRaises(ContextError) as again:
            self.diary.decide_answer(answer["id"], keep=False)
        self.assertEqual(again.exception.code, "already_decided")
        self.assertEqual(self.diary.pending_answers(), 0)

    def test_dismissed_answers_are_hidden_from_the_page_but_not_from_the_assistant(self):
        first, second = self.propose(), self.propose(answer="Second try")
        self.diary.decide_answer(first["id"], keep=False)
        self.assertEqual([a["id"] for a in self.diary.questions()[0]["answers"]], [second["id"]])
        everything = self.diary.questions(answers=("pending", "kept", "dismissed"))[0]["answers"]
        self.assertEqual([a["status"] for a in everything], ["dismissed", "pending"])
        self.assertEqual(self.diary.questions(answers=("kept",))[0]["answers"], [])

    def test_limits_on_answers(self):
        for code, call in [
            ("invalid_answer", lambda: self.propose(answer="")),
            ("invalid_evidence", lambda: self.propose(evidence=["missing"])),
        ]:
            with self.assertRaises(ContextError) as problem:
                call()
            self.assertEqual(problem.exception.code, code)
        retry = self.propose(request_key="k1")
        self.assertEqual(self.propose(request_key="k1")["id"], retry["id"])
        self.propose(), self.propose()
        with self.assertRaises(ContextError) as full:
            self.propose()
        self.assertEqual(full.exception.code, "too_many_answers")
        self.diary.save(self.question["id"], 1, {"title": self.question["title"], "closed": True})
        self.diary.decide_answer(retry["id"], keep=False)
        with self.assertRaises(ContextError) as closed:
            self.propose()
        self.assertEqual(closed.exception.code, "question_closed")

    def test_api_and_pack(self):
        from fit_studio.context import TrainingContext
        from fit_studio.pack import build_pack, to_markdown
        from fit_studio.training import Training
        kept, pending = self.propose(limits="Sleep is not recorded."), self.propose(answer="Still pending text")
        app = create_app(self.store.data_dir)
        self.addCleanup(app.state.store.close)
        client = TestClient(app, base_url="http://127.0.0.1")
        url = f"/api/diary/answers/{kept['id']}"
        self.assertEqual(client.post(url, json={"decision": "keep"}).status_code, 403)
        self.assertEqual(client.post(url, json={"decision": "maybe"}, headers={"X-Fit-Studio": "1"}).status_code, 400)
        self.assertEqual(client.get("/api/context").json()["pending_diary_answers"], 2)
        self.assertEqual(client.post(url, json={"decision": "keep"}, headers={"X-Fit-Studio": "1"}).json()["status"], "kept")
        self.assertEqual(client.post("/api/diary/answers/missing", json={"decision": "keep"},
                                     headers={"X-Fit-Studio": "1"}).status_code, 404)
        answers = client.get("/api/diary").json()["questions"][0]["answers"]
        self.assertEqual([a["status"] for a in answers], ["kept", "pending"])
        context = TrainingContext(self.store)
        markdown = to_markdown(build_pack(self.store, context, Training(self.store, context), self.diary), "en")
        self.assertIn("Pace 5:40", markdown)
        self.assertIn("Sleep is not recorded.", markdown)
        self.assertNotIn(pending["answer"], markdown)

    def test_assistant_answers_over_mcp(self):
        import asyncio
        import json
        from fit_studio.mcp_server import build_server
        server = build_server(self.folder)
        self.addCleanup(server._fit_store.close)

        async def call(name, args):
            result = await server.call_tool(name, args)
            content = result[0] if isinstance(result, tuple) else result
            return json.loads(content[0].text)

        saved = asyncio.run(call("answer_diary_question", {"question_id": self.question["id"], "answer": "Yes, by 12 s/km.",
                                                           "limits": "Two runs only.", "evidence_workout_ids": [self.run_id]}))
        self.assertEqual(saved["status"], "pending")
        listed = asyncio.run(call("list_diary_questions", {}))
        self.assertEqual(listed["questions"][0]["answers"][0]["limits"], "Two runs only.")
        missing = asyncio.run(call("answer_diary_question", {"question_id": "nope", "answer": "x"}))
        self.assertEqual(missing["error"], "not_found")
        self.assertTrue(self.diary.questions()[0]["answers"][0]["author"].startswith("assistant via MCP"))


if __name__ == "__main__":
    unittest.main()
