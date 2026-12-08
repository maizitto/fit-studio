"""Sleep, resting heart rate and HRV from an Apple Health export. Synthetic data only."""
import io
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.importers import ImportProblem  # noqa: E402
from fit_studio.ingest import import_archive  # noqa: E402
from fit_studio.pack import build_pack, to_markdown  # noqa: E402
from fit_studio.recovery import recovery  # noqa: E402
from fit_studio.store import LibraryStore  # noqa: E402

SLEEP = "HKCategoryTypeIdentifierSleepAnalysis"


def sleep(value, start, end, source="Watch"):
    return (f'<Record type="{SLEEP}" sourceName="{source}" startDate="{start} +0100" endDate="{end} +0100" '
            f'value="HKCategoryValueSleepAnalysis{value}"/>')


def quantity(kind, unit, moment, value):
    return (f'<Record type="HKQuantityTypeIdentifier{kind}" sourceName="Watch" unit="{unit}" '
            f'startDate="{moment} +0100" endDate="{moment} +0100" value="{value}"/>')


def export(records: list[str]) -> bytes:
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="it_IT">\n' + "\n".join(records) + "\n</HealthData>\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("apple_health_export/export.xml", xml)
    return buffer.getvalue()


NIGHT = [
    sleep("AsleepCore", "2026-11-02 22:30:00", "2026-11-02 23:20:00"),   # ends before midnight: same night
    sleep("AsleepCore", "2026-11-02 23:30:00", "2026-11-03 03:00:00"),
    sleep("AsleepDeep", "2026-11-03 03:00:00", "2026-11-03 04:00:00"),
    sleep("AsleepREM", "2026-11-03 04:00:00", "2026-11-03 06:30:00"),
    sleep("Asleep", "2026-11-02 23:45:00", "2026-11-03 06:15:00", source="Phone"),  # overlaps: counted once
    sleep("InBed", "2026-11-02 22:00:00", "2026-11-03 07:30:00"),                   # not sleep
    sleep("Awake", "2026-11-03 06:30:00", "2026-11-03 07:00:00"),                   # not sleep
    sleep("AsleepUnspecified", "2026-11-03 18:30:00", "2026-11-03 19:00:00"),       # after 18:00: next day
    quantity("RestingHeartRate", "count/min", "2026-11-03 08:00:00", 50),
    quantity("RestingHeartRate", "count/min", "2026-11-03 20:00:00", 54),
    quantity("HeartRateVariabilitySDNN", "ms", "2026-11-03 03:10:00", 40),
    quantity("HeartRateVariabilitySDNN", "ms", "2026-11-03 05:10:00", 50.5),
]


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.store = LibraryStore(Path(self.folder.name) / "lib")
        self.addCleanup(self.store.close)

    def write(self, data: bytes) -> Path:
        path = Path(self.folder.name) / "export.zip"
        path.write_bytes(data)
        return path

    def test_daily_values_from_an_export_without_workouts(self):
        result = import_archive(self.store, self.write(export(NIGHT)))
        self.assertEqual((result["added"], result["errors"], result["health_days"]), ([], [], 2))
        self.assertEqual(self.store.daily_health(), [
            {"day": "2026-11-03", "sleep_min": 470.0, "resting_hr": 52.0, "hrv_sdnn_ms": 45.2},
            {"day": "2026-11-04", "sleep_min": 30.0, "resting_hr": None, "hrv_sdnn_ms": None}])

    def test_awake_time_is_not_sleep_even_under_another_apps_record(self):
        records = [sleep("Asleep", "2026-11-02 23:00:00", "2026-11-03 06:00:00", source="SleepApp"),
                   sleep("AsleepCore", "2026-11-02 23:10:00", "2026-11-03 02:00:00"),
                   sleep("Awake", "2026-11-03 02:00:00", "2026-11-03 02:20:00"),
                   sleep("AsleepCore", "2026-11-03 02:20:00", "2026-11-03 06:00:00")]
        import_archive(self.store, self.write(export(records)))
        self.assertEqual(self.store.daily_health()[0]["sleep_min"], 7 * 60 - 20)

    def test_import_again_changes_nothing_and_newer_values_replace(self):
        import_archive(self.store, self.write(export(NIGHT)))
        first = self.store.daily_health()
        import_archive(self.store, self.write(export(NIGHT)))
        self.assertEqual(self.store.daily_health(), first)
        import_archive(self.store, self.write(export([quantity("RestingHeartRate", "count/min", "2026-11-03 08:00:00", 48)])))
        day = self.store.daily_health()[0]
        self.assertEqual((day["resting_hr"], day["sleep_min"]), (48.0, None))  # the newer export's day replaces the old one

    def test_export_with_nothing_to_read(self):
        with self.assertRaises(ImportProblem):
            import_archive(self.store, self.write(export([quantity("StepCount", "count", "2026-11-03 08:00:00", 100)])))

    def test_implausible_values_are_left_empty(self):
        self.assertEqual(self.store.save_daily_health([{"day": "2026-11-05", "sleep_min": 3000, "resting_hr": 10, "hrv_sdnn_ms": 30}]), 1)
        self.assertEqual(self.store.daily_health()[0], {"day": "2026-11-05", "sleep_min": None, "resting_hr": None, "hrv_sdnn_ms": 30.0})

    def test_summary_week_and_baseline(self):
        days = [{"day": f"2026-10-{d:02d}", "sleep_min": 420, "resting_hr": 50, "hrv_sdnn_ms": 60} for d in range(10, 32)]
        days += [{"day": f"2026-11-{d:02d}", "sleep_min": 360, "resting_hr": 56, "hrv_sdnn_ms": 45} for d in range(1, 8)]
        self.store.save_daily_health(days)
        result = recovery(self.store, 28, today=date(2026, 11, 7))
        self.assertEqual(result["last_7_days"], {"sleep_min": 360.0, "resting_hr": 56.0, "hrv_sdnn_ms": 45.0, "days_with_data": 7})
        self.assertEqual(result["previous_28_days"]["days_with_data"], 22)
        self.assertEqual(result["previous_28_days"]["resting_hr"], 50.0)
        self.assertEqual(result["weeks"][-1]["week_start"], "2026-11-02")
        self.assertEqual(result["latest_day"], "2026-11-07")
        self.assertIn("not RMSSD", result["rule"])

    def test_api_and_pack(self):
        app = create_app(Path(self.folder.name) / "app")
        self.addCleanup(app.state.store.close)
        client = TestClient(app, base_url="http://127.0.0.1")
        empty = client.get("/api/recovery").json()
        self.assertIsNone(empty["latest_day"])
        self.assertIn("Apple Health export", empty["note"])
        self.assertEqual(client.get("/api/recovery?days=2").status_code, 400)
        today = date.today().isoformat()
        app.state.store.save_daily_health([{"day": today, "sleep_min": 450, "resting_hr": 51, "hrv_sdnn_ms": 48}])
        self.assertEqual(client.get("/api/recovery").json()["days"][-1]["day"], today)
        from fit_studio.context import TrainingContext
        from fit_studio.diary import Diary
        from fit_studio.training import Training
        store = app.state.store
        context = TrainingContext(store)
        text = to_markdown(build_pack(store, context, Training(store, context), Diary(store), weeks=4), "en")
        self.assertIn("## Sleep and recovery (Apple Health)", text)
        self.assertIn("sleep 7.5 vs — h", text)
        self.assertIn(f"Latest day with values: {today}.", text)
        store.db.execute("DELETE FROM daily_health")
        store.save_daily_health([{"day": "2020-01-01", "sleep_min": 450}])  # an old export: nothing in the window
        self.assertNotIn("Sleep and recovery", to_markdown(build_pack(store, context, Training(store, context), Diary(store), weeks=4), "en"))


if __name__ == "__main__":
    unittest.main()
