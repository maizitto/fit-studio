import sys
import tempfile
import unittest
from datetime import date, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.context import TrainingContext  # noqa: E402
from fit_studio.demo import demo_workouts, seed_demo_context  # noqa: E402
from fit_studio.diary import Diary  # noqa: E402
from fit_studio.pack import build_pack, to_markdown  # noqa: E402
from fit_studio.store import LibraryStore  # noqa: E402
from fit_studio.training import Training  # noqa: E402

TODAY = date(2026, 12, 7)


class PackTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = LibraryStore(self.folder.name)
        context = TrainingContext(self.store)
        workouts = demo_workouts(today=TODAY)
        self.store.add(workouts)
        seed_demo_context(context, [w["id"] for w in workouts], today=TODAY)
        self.parts = (self.store, context, Training(self.store, context, zone=timezone.utc), Diary(self.store))

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def test_pack_contents(self):
        pack = build_pack(*self.parts, weeks=1, today=TODAY)
        # Only the last week: the 5 workouts of the finished block.
        self.assertEqual(len(pack["recent_sessions"]), 5)
        self.assertNotIn("samples", str(pack["recent_sessions"]))
        statuses = [s["status"] for s in pack["adherence"]["sessions"]]
        self.assertEqual(statuses.count("upcoming"), 4)
        self.assertEqual(pack["goal"]["content"]["title"], "Run a 10K under 50 minutes")

    def test_markdown_in_two_languages(self):
        pack = build_pack(*self.parts, weeks=8, today=TODAY)
        english = to_markdown(pack, "en")
        self.assertIn("## Plan (version 1) — Plan versus actual", english)
        self.assertIn("| 2026-12-03 | running | 50 min | Tempo 3 x 10 min | missed | — |", english)
        self.assertNotIn("| 2026-10-19 |", english)  # empty weeks before any activity are left out
        italian = to_markdown(pack, "it")
        self.assertIn("| 2026-12-03 | corsa | 50 min | Tempo 3 x 10 min | saltato | — |", italian)
        self.assertIn("Solo riepiloghi", italian)

    def test_cells_cannot_break_the_table(self):
        context = self.parts[1]
        plan = context.current("plan")
        sessions = plan["content"]["sessions"] + [{"date": "2026-12-09", "sport": "running", "minutes": 30, "description": "a | b\nc"}]
        context.save("plan", plan["version"], {"sessions": sessions}, "Pipe")
        text = to_markdown(build_pack(*self.parts, weeks=2, today=TODAY))
        self.assertIn("| a / b c |", text)

    def test_endpoint(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        with TestClient(create_app(folder.name), base_url="http://127.0.0.1") as client:
            client.post("/api/demo", headers={"X-Fit-Studio": "1"})
            response = client.get("/api/context-pack", params={"lang": "it", "download": 1})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith("text/markdown"))
            self.assertIn("attachment", response.headers["content-disposition"])
            self.assertIn("# Il mio contesto", response.text)
            self.assertEqual(client.get("/api/context-pack", params={"format": "json"}).json()["weeks"], 8)
            self.assertEqual(client.get("/api/context-pack", params={"format": "xml"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
