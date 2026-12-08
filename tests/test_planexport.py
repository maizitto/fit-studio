"""Plan to calendar (.ics) and to FIT workout files."""
import io
import sys
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fitparse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.planexport import fit_crc, plan_calendar, workout_fit, workouts_zip  # noqa: E402

CREATED = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)


def messages(data):
    fit = fitparse.FitFile(io.BytesIO(data), check_crc=True)
    return [(m.name, {f.name: f.value for f in m}) for m in fit.get_messages()]


class FitWorkoutTests(unittest.TestCase):
    def test_round_trip(self):
        data = workout_fit({"date": "2026-12-09", "sport": "cycling", "minutes": 75, "description": "Endurance ride"}, CREATED)
        parsed = dict(messages(data))
        self.assertEqual(parsed["file_id"]["type"], "workout")
        self.assertEqual(parsed["workout"]["sport"], "cycling")
        self.assertEqual(parsed["workout"]["wkt_name"], "12-09 Endurance ride")
        step = parsed["workout_step"]
        self.assertEqual((step["duration_type"], step["duration_time"], step["target_type"]), ("time", 4500.0, "open"))
        self.assertEqual(step["notes"], "Endurance ride")

    def test_strength_and_unknown_sport(self):
        strength = dict(messages(workout_fit({"date": "2026-12-09", "sport": "strength", "minutes": 30}, CREATED)))
        self.assertEqual(strength["workout"]["sub_sport"], "strength_training")
        self.assertEqual(strength["workout_step"]["notes"], "Strength 30 min")
        other = dict(messages(workout_fit({"date": "2026-12-09", "sport": "yoga", "minutes": 30}, CREATED)))
        self.assertEqual(other["workout"]["sport"], "generic")

    def test_long_unicode_name_is_cut_on_a_character(self):
        data = workout_fit({"date": "2026-12-09", "sport": "running", "minutes": 40, "description": "è" * 80}, CREATED)
        name = dict(messages(data))["workout"]["wkt_name"]
        self.assertTrue(name.endswith("è"))
        self.assertLessEqual(len(name.encode()), 39)

    def test_crc_of_known_bytes(self):
        self.assertEqual(fit_crc(b""), 0)
        data = workout_fit({"date": "2026-12-09", "sport": "running", "minutes": 40}, CREATED)
        self.assertEqual(fit_crc(data), 0)  # a file followed by its CRC checks to zero

    def test_zip_names_are_unique(self):
        sessions = [{"date": "2026-12-09", "sport": "running", "minutes": 40, "description": "Easy run"}] * 2
        names = zipfile.ZipFile(io.BytesIO(workouts_zip(sessions, CREATED))).namelist()
        self.assertEqual(names, ["2026-12-09-easy-run.fit", "2026-12-09-easy-run-2.fit"])


class CalendarTests(unittest.TestCase):
    def test_events_escaping_and_folding(self):
        plan = {"version": 2, "content": {"sessions": [
            {"date": "2026-12-09", "sport": "running", "minutes": 40, "description": "Easy; slow, " + "x" * 90},
            {"date": "2026-12-09", "sport": "running", "minutes": 20, "description": "Strides"}]}}
        text = plan_calendar(plan, {"running": "Corsa"}, CREATED)
        self.assertTrue(text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n"))
        self.assertEqual(text.count("BEGIN:VEVENT"), 2)
        self.assertIn("DTSTART;VALUE=DATE:20261209", text)
        self.assertIn("DTEND;VALUE=DATE:20261210", text)
        self.assertIn("SUMMARY:Corsa 40 min · Easy\\; slow\\,", text)
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split("\r\n")))
        uids = [line for line in text.split("\r\n") if line.startswith("UID:")]
        self.assertEqual(len(set(uids)), 2)
        self.assertEqual(uids, [line for line in plan_calendar(plan, None, CREATED).split("\r\n") if line.startswith("UID:")])


class ApiTests(unittest.TestCase):
    def test_downloads(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        client = TestClient(create_app(folder.name), base_url="http://127.0.0.1")
        self.assertEqual(client.get("/api/plan/calendar.ics").status_code, 404)
        client.post("/api/demo", headers={"X-Fit-Studio": "1"})
        ics = client.get("/api/plan/calendar.ics?lang=it")
        self.assertEqual(ics.status_code, 200)
        self.assertIn("text/calendar", ics.headers["content-type"])
        self.assertIn("SUMMARY:Corsa", ics.text)
        archive = zipfile.ZipFile(io.BytesIO(client.get("/api/plan/workouts.zip").content))
        upcoming = [n for n in archive.namelist() if n[:10] >= date.today().isoformat()]
        self.assertEqual(len(archive.namelist()), len(upcoming))
        self.assertEqual(len(upcoming), 4)
        everything = zipfile.ZipFile(io.BytesIO(client.get("/api/plan/workouts.zip?all=1").content)).namelist()
        self.assertGreater(len(everything), 4)
        client.app.state.store.close()


if __name__ == "__main__":
    unittest.main()
