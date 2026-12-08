"""Goal/plan revisions and assistant proposals that only the owner can apply."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient
from fit_studio.app import create_app
from fit_studio.context import ContextError, TrainingContext
from fit_studio.demo import demo_workouts
from fit_studio.store import LibraryStore

PLAN = {"sessions": [{"date": "2026-12-08", "sport": "running", "minutes": 40, "description": "Easy"},
                     {"date": "2026-12-10", "sport": "running", "minutes": 50, "description": "Tempo 3x8'"}]}


def shorter_tempo():
    plan = json.loads(json.dumps(PLAN))
    plan["sessions"][1]["minutes"] = 40
    return plan


class ContextRules(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.store = LibraryStore(folder.name)
        self.addCleanup(self.store.close)
        self.context = TrainingContext(self.store)
        self.workout = self.store.add(demo_workouts())["added"][0]

    def propose(self, base=1, **extra):
        return self.context.propose("plan", base, shorter_tempo(), "Tempo felt hard on Thursday.", "assistant", **extra)

    def test_owner_edit_creates_versions_and_rejects_a_stale_base(self):
        self.assertEqual(self.context.save("plan", 0, PLAN, "First plan")["version"], 1)
        with self.assertRaises(ContextError) as stale:
            self.context.save("plan", 0, shorter_tempo(), "Second")
        self.assertEqual(stale.exception.code, "stale_base")
        self.assertEqual([r["version"] for r in self.context.history("plan")], [1])

    def test_proposal_applies_only_after_approval_with_author_and_reason(self):
        self.context.save("plan", 0, PLAN, "First plan")
        proposal = self.propose(evidence=[self.workout])
        self.assertEqual(proposal["status"], "pending")
        self.assertEqual(self.context.current("plan")["version"], 1)
        self.assertEqual(proposal["changes"][0]["change"], "changed")
        self.assertEqual(proposal["changes"][0]["after"]["minutes"], 40)
        decided = self.context.decide(proposal["id"], approve=True)
        self.assertEqual(decided["status"], "approved")
        current = self.context.current("plan")
        self.assertEqual((current["version"], current["author"], current["proposal_id"]), (2, "assistant", proposal["id"]))
        with self.assertRaises(ContextError) as again:
            self.context.decide(proposal["id"], approve=True)
        self.assertEqual(again.exception.code, "already_decided")

    def test_owner_change_makes_pending_proposals_stale(self):
        self.context.save("plan", 0, PLAN, "First plan")
        proposal = self.propose()
        self.context.save("plan", 1, {"sessions": []}, "Rest week")
        self.assertEqual(self.context.proposal(proposal["id"])["status"], "stale")
        with self.assertRaises(ContextError) as decided:
            self.context.decide(proposal["id"], approve=True)
        self.assertEqual(decided.exception.code, "already_decided")
        self.assertEqual(self.context.current("plan")["content"], {"sessions": []})

    def test_proposal_against_an_old_version_is_refused(self):
        self.context.save("plan", 0, PLAN, "First plan")
        with self.assertRaises(ContextError) as stale:
            self.propose(base=0)
        self.assertEqual(stale.exception.code, "stale_base")

    def test_request_key_makes_retries_safe(self):
        self.context.save("plan", 0, PLAN, "First plan")
        first = self.propose(request_key="retry-1")
        self.assertEqual(self.propose(request_key="retry-1")["id"], first["id"])
        with self.assertRaises(ContextError) as reused:
            self.context.propose("plan", 1, PLAN | {"sessions": []}, "Other", "assistant", request_key="retry-1")
        self.assertEqual(reused.exception.code, "request_key_reused")
        self.assertEqual(len(self.context.proposals("pending")), 1)

    def test_rejection_expiry_evidence_and_validation(self):
        self.context.save("goal", 0, {"title": "Sub-50 10K", "target_date": "2027-04-12"}, "")
        rejected = self.context.propose("goal", 1, {"title": "Sub-48 10K"}, "Faster recent runs", "assistant")
        self.assertEqual(self.context.decide(rejected["id"], approve=False, note="Too soon")["status"], "rejected")
        old = self.context.propose("goal", 1, {"title": "Half marathon"}, "Longer races", "assistant")
        self.store.db.execute("UPDATE proposals SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (old["id"],))
        self.assertEqual(self.context.proposal(old["id"])["status"], "expired")
        # Reads report the expiry without writing it; the next write records it.
        self.assertEqual(self.context.snapshot()["pending_proposals"], 0)
        self.assertEqual([p["id"] for p in self.context.proposals("expired")], [old["id"]])
        stored = lambda: self.store.db.execute("SELECT status FROM proposals WHERE id=?", (old["id"],)).fetchone()[0]
        self.assertEqual(stored(), "pending")
        with self.assertRaises(ContextError) as late:
            self.context.decide(old["id"], approve=True)
        self.assertEqual(late.exception.code, "already_decided")
        self.context.propose("goal", 1, {"title": "10K in May"}, "New race", "assistant")
        self.assertEqual(stored(), "expired")
        for content, evidence, code in [({"title": ""}, [], "invalid_content"),
                                        ({"title": "X", "pace": "4:00"}, [], "invalid_content"),
                                        ({"title": "X"}, ["missing-workout"], "invalid_evidence"),
                                        ({"title": "Sub-50 10K", "target_date": "2027-04-12"}, [], "no_change")]:
            with self.subTest(code=code), self.assertRaises(ContextError) as error:
                self.context.propose("goal", 1, content, "Why", "assistant", evidence=evidence)
            self.assertEqual(error.exception.code, code)

    def test_pending_suggestions_are_capped_and_reason_must_be_text(self):
        from fit_studio.context import MAX_PENDING
        self.context.save("goal", 0, {"title": "Base"}, "")
        for n in range(MAX_PENDING):
            self.context.propose("goal", 1, {"title": f"Goal {n}"}, "Why", "assistant")
        with self.assertRaises(ContextError) as full:
            self.context.propose("goal", 1, {"title": "One more"}, "Why", "assistant")
        self.assertEqual(full.exception.code, "too_many_pending")
        for reason, base in [(5, 1), ("ok", True)]:
            with self.subTest(reason=reason), self.assertRaises(ContextError):
                self.context.save("goal", base, {"title": "Owner"}, reason)


class ContextApi(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        app = create_app(folder.name)
        self.addCleanup(app.state.store.close)
        self.app = app
        self.client = TestClient(app, base_url="http://127.0.0.1")
        self.headers = {"X-Fit-Studio": "1"}

    def test_dashboard_edit_and_decision_flow(self):
        saved = self.client.put("/api/context/plan", json={"base_version": 0, "content": PLAN, "reason": "Start"},
                                headers=self.headers)
        self.assertEqual(saved.json(), {"target": "plan", "version": 1})
        stale = self.client.put("/api/context/plan", json={"base_version": 0, "content": PLAN}, headers=self.headers)
        self.assertEqual((stale.status_code, stale.json()["code"]), (409, "stale_base"))
        proposal = self.app.state.context.propose("plan", 1, shorter_tempo(), "Shorter tempo", "assistant")
        self.assertEqual(self.client.get("/api/context").json()["pending_proposals"], 1)
        self.assertEqual(self.client.post(f"/api/proposals/{proposal['id']}/decision", json={"approve": True}).status_code, 403)
        decided = self.client.post(f"/api/proposals/{proposal['id']}/decision", json={"approve": True}, headers=self.headers)
        self.assertEqual(decided.json()["status"], "approved")
        context = self.client.get("/api/context").json()
        self.assertEqual((context["plan"]["version"], context["pending_proposals"]), (2, 0))
        self.assertEqual(len(self.client.get("/api/context/plan/history").json()["revisions"]), 2)
        self.assertEqual(self.client.get("/api/proposals/unknown").status_code, 404)

    def test_demo_seeds_an_example_suggestion_only_in_an_empty_library(self):
        first = self.client.post("/api/demo", headers=self.headers).json()
        self.assertTrue(first["example_plan"])
        context = self.client.get("/api/context").json()
        self.assertEqual((context["goal"]["version"], context["plan"]["version"], context["pending_proposals"]), (1, 1, 1))
        proposal = self.client.get("/api/proposals?status=pending").json()["proposals"][0]
        self.assertEqual([c["change"] for c in proposal["changes"]], ["changed", "added"])
        self.assertEqual(len(proposal["evidence"]), 2)
        self.assertFalse(self.client.post("/api/demo", headers=self.headers).json()["example_plan"])


class AssistantView(unittest.TestCase):
    def test_only_allowlisted_fields_reach_the_assistant(self):
        from fit_studio.importers import parse_upload
        from fit_studio.mcp_server import assistant_view

        doc = {"v": 1, "sport": "running", "ts": "2026-03-01T07:00:00Z",
               "session": {"dist_m": 10000, "dur_s": 3000, "fc_avg": 150, "pace_avg": "5:00", "location_city": "Milano"},
               "start_latlng": [45.4642, 9.19], "map": {"summary_polyline": "u{~vFvyys@fS]"}, "location_city": "Milano",
               "device": {"serial": "ABC123"}, "quality": {"device_model": "Secret-1", "warnings": []},
               "lap_fields": ["i", "fc_avg", "start_lat"], "laps": [[1, 150, 45.4642]]}
        workout = parse_upload(json.dumps(doc).encode(), "a.json")[0]
        view = json.dumps(assistant_view(workout))
        for leak in ["45.4642", "summary_polyline", "Milano", "ABC123", "Secret-1", "a.json"]:
            self.assertNotIn(leak, view)
        self.assertEqual(assistant_view(workout)["session"], {"dist_m": 10000, "dur_s": 3000, "fc_avg": 150, "pace_avg": "5:00"})


class McpStdio(unittest.IsolatedAsyncioTestCase):
    """A real MCP client talks to `run.py --mcp` over stdio."""

    async def test_assistant_reads_and_can_only_propose(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        store = LibraryStore(folder.name)
        workout_id = store.add(demo_workouts())["added"][0]
        TrainingContext(store).save("plan", 0, PLAN, "Start")
        store.close()

        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "run.py"), "--mcp", "--data-dir", folder.name])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            self.assertEqual(tools, {"list_workouts", "get_workout", "get_training_context", "get_proposal", "propose_change",
                                     "get_plan_adherence", "get_weekly_summary", "get_splits", "get_records", "get_efficiency_trend",
                                     "get_training_load", "get_recovery", "compare_workouts", "get_gear",
                                     "get_comparable_workouts", "list_diary_questions", "answer_diary_question"})

            async def call(name, **arguments):
                result = await session.call_tool(name, arguments)
                self.assertFalse(result.isError, result.content)
                return json.loads(result.content[0].text)

            listed = await call("list_workouts", sport="running", limit=2)
            self.assertEqual((listed["total"], len(listed["workouts"]), listed["has_more"]), (4, 2, True))
            workout = await call("get_workout", workout_id=workout_id)
            self.assertEqual(workout["workout_id"], workout_id)
            self.assertNotIn("samples", workout)
            context = await call("get_training_context")
            self.assertEqual(context["plan"]["version"], 1)
            proposal = await call("propose_change", target="plan", base_version=1, content=shorter_tempo(),
                                  reason="Tempo felt hard", evidence_workout_ids=[workout_id])
            self.assertEqual(proposal["status"], "pending")
            stale = await call("propose_change", target="plan", base_version=0, content=shorter_tempo(), reason="Old")
            self.assertEqual(stale["error"], "stale_base")

        store = LibraryStore(folder.name)
        self.addCleanup(store.close)
        context = TrainingContext(store)
        self.assertEqual(context.current("plan")["version"], 1)
        self.assertTrue(context.proposal(proposal["id"])["author"].startswith("assistant via MCP"))
        # Each call is recorded for the dashboard: tool and arguments, not results.
        activity = store.activity()
        self.assertEqual([item["tool"] for item in activity["items"]][::-1],
                         ["list_workouts", "get_workout", "get_training_context", "propose_change", "propose_change"])
        self.assertIn("sport=running", activity["items"][-1]["summary"])
        self.assertIn("content=", activity["items"][0]["summary"])
        self.assertNotIn("Tempo 3", json.dumps(activity))
        self.assertEqual(activity["last_seen"], activity["items"][0]["at"])
        self.assertNotIn("unknown client", activity["clients"])

    async def test_training_context_has_the_latest_decisions(self):
        from fit_studio.mcp_server import build_server

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        store = LibraryStore(folder.name)
        context = TrainingContext(store)
        context.save("plan", 0, PLAN, "Start")
        first = context.propose("plan", 1, shorter_tempo(), "Tempo felt hard", "assistant", [])
        context.decide(first["id"], False, "Keep the tempo, my legs were tired from Sunday")
        second = context.propose("plan", 1, shorter_tempo(), "Try again", "assistant", [])
        store.close()
        server = build_server(folder.name)
        self.addCleanup(server._fit_store.close)
        result = await server.call_tool("get_training_context", {})
        content = result[0] if isinstance(result, tuple) else result
        snapshot = json.loads(content[0].text)
        self.assertEqual([p["id"] for p in snapshot["pending"]], [second["id"]])
        [decision] = snapshot["recent_decisions"]
        self.assertEqual((decision["status"], decision["decision_note"]),
                         ("rejected", "Keep the tempo, my legs were tired from Sunday"))

    async def test_read_only_mode_has_no_write_tool(self):
        from fit_studio.mcp_server import build_server

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        tools = {tool.name for tool in await build_server(folder.name, read_only=True).list_tools()}
        self.assertIn("get_training_context", tools)
        self.assertNotIn("propose_change", tools)
        self.assertNotIn("answer_diary_question", tools)


if __name__ == "__main__":
    unittest.main()
