"""Sandbox: its own library, inbox and sample files, the guided tour's progress and the example assistant."""
import os
import shutil
import socket
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.example_assistant import plan_change  # noqa: E402
from fit_studio.sandbox import SAMPLE_FILES, SandboxProblem, prepare  # noqa: E402

HEADERS = {"X-Fit-Studio": "1"}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.folder.name) / "Sandbox"
        self.where = prepare(self.root)
        self.app = create_app(self.where["library"], inbox=True)
        self.client = TestClient(self.app, base_url="http://127.0.0.1")

    def tearDown(self):
        if self.app.state.watcher:
            self.app.state.watcher.stop()
        self.app.state.mcp_http.stop()
        self.app.state.store.close()
        self.folder.cleanup()

    def test_folders_example_data_and_samples(self):
        self.assertTrue((self.root / ".fit-studio-sandbox").exists())
        self.assertEqual(sorted(p.name for p in self.where["samples"].iterdir()), sorted(SAMPLE_FILES))
        status = self.client.get("/api/status").json()
        self.assertTrue(status["sandbox"])
        self.assertEqual(status["library"]["workouts"], 7)
        self.assertIn(str(self.where["library"]), status["mcp"]["args"])  # a connected assistant reads the sandbox
        self.assertEqual(self.client.get("/api/watch").json()["folder"], str(self.where["inbox"]))
        tour = self.client.get("/api/sandbox").json()
        self.assertFalse(any(tour["done"].values()))

    def test_refuses_a_folder_that_is_not_a_sandbox(self):
        other = Path(self.folder.name) / "Documents"
        other.mkdir()
        (other / "thesis.txt").write_text("mine")
        with self.assertRaises(SandboxProblem):
            prepare(other, reset=True)
        self.assertTrue((other / "thesis.txt").exists())

    def test_inbox_and_example_assistant_complete_tour_steps(self):
        for name in SAMPLE_FILES:
            shutil.copy(self.where["samples"] / name, self.where["inbox"] / name)
        for path in self.where["inbox"].iterdir():
            os.utime(path, (path.stat().st_mtime - 60, path.stat().st_mtime - 60))
        self.app.state.watcher.scan(settle=0)
        tour = self.client.get("/api/sandbox").json()
        self.assertTrue(tour["done"]["inbox"])
        self.assertTrue(tour["done"]["duplicate_and_error"])
        self.assertEqual(tour["inbox"], {"imported": 2, "duplicate": 1, "error": 1})
        result = self.client.post("/api/sandbox/assistant", headers=HEADERS).json()
        tools = [c["tool"] for c in result["transcript"]]
        self.assertIn("propose_change", tools)
        self.assertEqual(tools[-1], "answer_diary_question")
        [question] = self.client.get("/api/diary").json()["questions"]
        [answer] = question["answers"]
        self.assertEqual((answer["id"], answer["status"]), (result["diary_answer"]["id"], "pending"))
        self.assertIn("no AI", answer["limits"])
        self.assertIn("FIT Studio example assistant", answer["author"])
        pending = self.client.get("/api/proposals?status=pending").json()["proposals"]
        mine = next(p for p in pending if p["id"] == result["proposal"]["id"])
        self.assertIn("FIT Studio example assistant", mine["author"])
        session = next(s for s in mine["content"]["sessions"] if s.get("steps"))
        self.assertEqual(session["steps"][1]["repeat"], 4)
        self.assertTrue(self.client.get("/api/sandbox").json()["done"]["assistant"])

    def test_diary_answer_rule(self):
        from fit_studio.example_assistant import diary_answer
        few = {"since": "2026-09-01", "points": [{"workout_id": "a"}, {"workout_id": "b"}], "change": None}
        self.assertEqual(diary_answer(few), ("Not enough easy runs to compare yet: 2 found since 2026-09-01, 6 needed "
                                              "(the last 5 against the 5 before).", ["a", "b"]))
        points = [{"workout_id": str(i)} for i in range(12)]
        text, cited = diary_answer({"points": points, "change": {"earlier_median": 0.9, "recent_median": 0.95, "pct": 5.6}})
        self.assertIn("(+5.6%): at the same heart rate you ran faster", text)
        self.assertEqual(cited, [str(i) for i in range(2, 12)])

    def test_reset_starts_over(self):
        (self.where["inbox"] / "x.gpx").write_text("x")
        self.app.state.store.close()
        prepare(self.root, reset=True)
        self.assertEqual(list(self.where["inbox"].iterdir()), [])

    def test_not_available_in_a_normal_library(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as other:
            app = create_app(other)
            client = TestClient(app, base_url="http://127.0.0.1")
            self.assertEqual(client.get("/api/sandbox").status_code, 404)
            self.assertEqual(client.post("/api/sandbox/assistant", headers=HEADERS).status_code, 404)
            self.assertFalse(client.get("/api/status").json()["sandbox"])
            app.state.store.close()


class ExampleRulesTests(unittest.TestCase):
    def test_threshold_from_5k_and_shorter_long_run_when_tired(self):
        context = {"plan": {"version": 3, "content": {"sessions": [
            {"date": "2026-12-01", "sport": "running", "minutes": 50, "description": "Tempo 3 x 10 min"},
            {"date": "2026-12-10", "sport": "running", "minutes": 55, "description": "Tempo 3 x 10 min"},
            {"date": "2026-12-12", "sport": "running", "minutes": 80, "description": "Long run"}]}}}
        bests = {"running": [{"distance_m": 5000, "efforts": [{"workout_id": "w1", "date": "2026-12-07", "seconds": 1425, "pace_s_km": 285}]}]}
        tired = {"basis": "hr", "current": {"fitness": 30, "fatigue": 60, "form": -30}}
        content, reason, evidence, _ = plan_change(context, tired, bests, date(2026, 12, 8))
        sessions = content["sessions"]
        self.assertNotIn("steps", sessions[0])  # past sessions are left alone
        target = sessions[1]["steps"][1]["steps"][0]["target"]
        self.assertEqual((target["from"], target["to"]), (295, 305))
        self.assertEqual(sessions[2]["minutes"], 70)
        self.assertEqual(evidence, ["w1"])
        self.assertIn("4:55", reason)
        fresh = {"basis": "hr", "current": {"fitness": 30, "fatigue": 25, "form": 5}}
        self.assertEqual(plan_change(context, fresh, bests, date(2026, 12, 8))[0]["sessions"][2]["minutes"], 80)


class ConnectTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.app = create_app(self.folder.name)
        self.client = TestClient(self.app, base_url="http://127.0.0.1")

    def tearDown(self):
        self.app.state.mcp_http.stop()
        self.app.state.store.close()
        self.folder.cleanup()

    def test_http_server_on_and_off_and_token(self):
        info = self.client.get("/api/connect").json()
        self.assertFalse(info["http"]["running"])
        self.assertIn("--mcp", info["stdio"]["args"])
        port = free_port()
        started = self.client.put("/api/connect/http", json={"enabled": True, "read_only": True, "port": port}, headers=HEADERS).json()
        self.assertTrue(started["http"]["running"])
        self.assertEqual(started["http"]["url_with_token"], f"http://127.0.0.1:{port}/{started['http']['token']}/mcp")
        rotated = self.client.post("/api/connect/token", headers=HEADERS).json()
        self.assertNotEqual(rotated["http"]["token"], started["http"]["token"])
        stopped = self.client.put("/api/connect/http", json={"enabled": False}, headers=HEADERS).json()
        self.assertFalse(stopped["http"]["running"])
        self.assertEqual(self.client.put("/api/connect/http", json={"enabled": "yes"}, headers=HEADERS).status_code, 422)
        self.assertEqual(self.client.put("/api/connect/http", json={"enabled": True, "port": 80}, headers=HEADERS).status_code, 422)


if __name__ == "__main__":
    unittest.main()
