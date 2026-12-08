"""FIT Studio 3.2: Apple Health import, the inbox folder, structured sessions, data cleaning,
aerobic decoupling, training load, gear, comparison, routes map and new personal bests."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fitparse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.analysis import decoupling, hr_histogram  # noqa: E402
from fit_studio.app import create_app  # noqa: E402
from fit_studio.cleaning import distance_segments, hr_spikes  # noqa: E402
from fit_studio.compare import compare  # noqa: E402
from fit_studio.context import ContextError, TrainingContext, normalize, steps_text  # noqa: E402
from fit_studio.heatmap import heatmap  # noqa: E402
from fit_studio.importers import ImportProblem, from_messages  # noqa: E402
from fit_studio.ingest import import_archive  # noqa: E402
from fit_studio.load import training_load  # noqa: E402
from fit_studio.planexport import plan_calendar, workout_fit  # noqa: E402
from fit_studio.records import METHOD, best_distances, fill_cache, new_records, workout_records  # noqa: E402
from fit_studio.splits import active_intervals  # noqa: E402
from fit_studio.store import GearProblem, LibraryStore  # noqa: E402
from fit_studio.training import SPORT_ALIASES  # noqa: E402
from fit_studio.watcher import FolderWatcher, check_folder  # noqa: E402

HEADERS = {"X-Fit-Studio": "1"}


def run(start: datetime, minutes: int, pace_s_km: float, hr=lambda t: 140, lat0=45.0, lon0=9.0, sport="running",
        gps=True, power=None, name="synthetic"):
    """A synthetic workout through the normal importer: samples every second."""
    records = []
    for t in range(minutes * 60 + 1):
        dist = t / pace_s_km * 1000
        records.append({"timestamp": start + timedelta(seconds=t), "distance": dist, "heart_rate": hr(t),
                        "speed": 1000 / pace_s_km, "power": power(t) if power else None,
                        "position_lat": lat0 + dist / 111_320 if gps else None, "position_long": lon0 if gps else None})
    session = {"sport": sport, "start_time": start, "total_timer_time": minutes * 60, "total_elapsed_time": minutes * 60,
               "total_distance": minutes * 60 / pace_s_km * 1000, "avg_heart_rate": 140}
    return from_messages(session, [], records, [], f"{name}.gpx", "0" * 64, "gpx")


T0 = datetime(2026, 11, 2, 7, 0, tzinfo=timezone.utc)


# -- Apple Health --------------------------------------------------------------------

def apple_time(moment: datetime) -> str:
    return moment.astimezone(timezone(timedelta(hours=1))).strftime("%Y-%m-%d %H:%M:%S %z")


def apple_export(entity: bool = False, route: bool = True) -> bytes:
    start = datetime(2026, 11, 3, 6, 30, tzinfo=timezone.utc)
    end = start + timedelta(minutes=32)
    doctype = """<!DOCTYPE HealthData [
<!ELEMENT HealthData (Record*, Workout*)>
<!ATTLIST HealthData locale CDATA #REQUIRED>
""" + ('<!ENTITY boom "boom">\n' if entity else "") + "]>"
    records = []
    for t in range(0, 32 * 60, 5):  # watch heart rate every 5 s
        moment = apple_time(start + timedelta(seconds=t))
        records.append(f'<Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Watch" unit="count/min" '
                       f'startDate="{moment}" endDate="{moment}" value="{150 if t != 600 else 230}"/>')
    for t in range(0, 30 * 60, 60):  # distance from the watch, and the phone's own (must be ignored)
        a, b = apple_time(start + timedelta(seconds=t)), apple_time(start + timedelta(seconds=t + 60))
        for source in ("Watch", "Phone"):
            records.append(f'<Record type="HKQuantityTypeIdentifierDistanceWalkingRunning" sourceName="{source}" unit="km" '
                           f'startDate="{a}" endDate="{b}" value="0.2"/>')
    records.append(f'<Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Watch" unit="count/min" '
                   f'startDate="{apple_time(start - timedelta(hours=2))}" endDate="{apple_time(start - timedelta(hours=2))}" value="60"/>')
    pause, resume = start + timedelta(minutes=15), start + timedelta(minutes=17)
    workout = f"""<Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="30" durationUnit="min" sourceName="Watch"
 startDate="{apple_time(start)}" endDate="{apple_time(end)}">
  <MetadataEntry key="HKIndoorWorkout" value="0"/>
  <MetadataEntry key="HKElevationAscended" value="4200 cm"/>
  <WorkoutEvent type="HKWorkoutEventTypePause" date="{apple_time(pause)}"/>
  <WorkoutEvent type="HKWorkoutEventTypeResume" date="{apple_time(resume)}"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierHeartRate" startDate="{apple_time(start)}" endDate="{apple_time(end)}"
   average="151" minimum="120" maximum="171" unit="count/min"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" startDate="{apple_time(start)}" endDate="{apple_time(end)}" sum="6.01" unit="km"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierActiveEnergyBurned" startDate="{apple_time(start)}" endDate="{apple_time(end)}" sum="420" unit="kcal"/>
  {'<WorkoutRoute sourceName="Watch"><FileReference path="/workout-routes/route_2026-11-03_7.30am.gpx"/></WorkoutRoute>' if route else ""}
</Workout>"""
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n{doctype}\n<HealthData locale="it_IT">\n' + "\n".join(records) + workout + "\n</HealthData>\n"
    stamps = [(start + timedelta(seconds=i * 60)).strftime("%Y-%m-%dT%H:%M:%SZ") for i in range(33)]
    points = "".join(f'<trkpt lat="{45 + i * 0.0018:.6f}" lon="9.0"><ele>120</ele><time>{stamp}</time></trkpt>' for i, stamp in enumerate(stamps))
    gpx = f'<?xml version="1.0"?><gpx version="1.1" creator="Apple"><trk><trkseg>{points}</trkseg></trk></gpx>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("apple_health_export/export.xml", xml)
        archive.writestr("apple_health_export/export_cda.xml", "<ClinicalDocument/>")
        archive.writestr("apple_health_export/workout-routes/route_2026-11-03_7.30am.gpx", gpx)
    return buffer.getvalue()


class AppleHealthTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = LibraryStore(Path(self.folder.name) / "lib")

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def write(self, data: bytes, name="export.zip") -> Path:
        path = Path(self.folder.name) / name
        path.write_bytes(data)
        return path

    def test_workout_with_samples_pauses_and_route(self):
        result = import_archive(self.store, self.write(apple_export()))
        self.assertEqual((result["kind"], len(result["added"]), result["errors"]), ("apple_health", 1, []))
        workout = self.store.get(result["added"][0])
        session = workout["session"]
        self.assertEqual(workout["sport"], "running")
        self.assertEqual(session["dur_s"], 1800)
        self.assertEqual(session["elapsed_s"], 1920)
        self.assertEqual(session["dist_m"], 6010)
        self.assertEqual((session["fc_avg"], session["fc_max"], session["asc_m"], session["cal"]), (151, 171, 42, 420))
        fields = workout["samples"]["fields"]
        rows = workout["samples"]["rows"]
        heart = [r for r in rows if r[fields.index("fc")] is not None]
        self.assertEqual(len(heart), 32 * 12)  # only the samples inside the workout
        self.assertTrue(any(r[fields.index("lat")] for r in rows))
        # Pauses come from the workout events: active time skips the two minutes.
        self.assertEqual(active_intervals(workout, session["elapsed_s"]), [(0.0, 900.0), (1020.0, 1920.0)])
        self.assertEqual(workout["provenance"]["import_format"], "apple_health")
        # The heart-rate spike (230 bpm) is left out of analysis.
        self.assertEqual(self.store.cached_bests(METHOD)[0]["bests"]["clean"]["hr_spikes"], 1)

    def test_original_reimports_as_the_same_workout(self):
        added = import_archive(self.store, self.write(apple_export()))["added"]
        name, original = self.store.source(added[0])
        self.assertTrue(name.startswith("apple-health-2026-11-03"))
        again = import_archive(self.store, self.write(original, "again.zip"))
        self.assertEqual((again["added"], again["duplicates"]), ([], 1))
        with zipfile.ZipFile(io.BytesIO(original)) as archive:
            self.assertIn("apple_health_export/workout-routes/route_2026-11-03_7.30am.gpx", archive.namelist())

    def test_distance_from_records_without_route(self):
        added = import_archive(self.store, self.write(apple_export(route=False)))["added"]
        workout = self.store.get(added[0])
        fields = workout["samples"]["fields"]
        distances = [r[fields.index("distance_m")] for r in workout["samples"]["rows"] if r[fields.index("distance_m")] is not None]
        self.assertEqual(max(distances), 6000)  # the watch's 30 x 200 m; the phone's records are not added

    def test_entities_are_refused(self):
        with self.assertRaises(ImportProblem):
            import_archive(self.store, self.write(apple_export(entity=True)))

    def test_unzipped_export_in_the_watched_folder(self):
        inbox = Path(self.folder.name) / "inbox"
        with zipfile.ZipFile(io.BytesIO(apple_export())) as archive:
            archive.extractall(inbox)
        watcher = FolderWatcher(self.store, inbox)
        self.assertEqual(watcher.scan(settle=0), 1)
        self.assertEqual(self.store.stats()["workouts"], 1)  # the route GPX is not imported on its own


# -- Watched folder --------------------------------------------------------------------

class InboxTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.folder.name) / "lib"
        self.inbox = Path(self.folder.name) / "inbox"
        self.inbox.mkdir()

    def tearDown(self):
        self.folder.cleanup()

    def gpx(self, name: str, minute: int):
        points = "".join(f'<trkpt lat="{45 + i * 0.001}" lon="9"><time>2026-11-0{minute}T07:{i:02d}:00Z</time></trkpt>' for i in range(20))
        (self.inbox / name).write_text(f'<gpx><trk><type>running</type><trkseg>{points}</trkseg></trk></gpx>')

    def test_files_read_are_remembered_across_restarts(self):
        self.gpx("a.gpx", 1)
        store = LibraryStore(self.data)
        self.assertEqual(FolderWatcher(store, self.inbox).scan(settle=0), 1)
        store.delete(store.summaries()[0]["id"])
        # A new watcher (a restart) does not read the same unchanged file again.
        self.assertEqual(FolderWatcher(store, self.inbox).scan(settle=0), 0)
        self.gpx("a.gpx", 2)  # changed content: read again
        os.utime(self.inbox / "a.gpx", (time.time() - 100, time.time() - 100))
        self.assertEqual(FolderWatcher(store, self.inbox).scan(settle=0), 1)
        store.close()

    def test_failed_files_are_tried_again_after_an_hour(self):
        """A cloud folder can list a file before its content arrives: an unchanged file that failed is
        read again later. A GPX saved under a .fit name is read as GPX."""
        (self.inbox / "late.fit").write_bytes(b"not yet downloaded")
        store = LibraryStore(self.data)
        watcher = FolderWatcher(store, self.inbox)
        self.assertEqual(watcher.scan(settle=0), 0)
        self.assertEqual(watcher.scan(settle=0), 0)  # not again right away
        self.gpx("late.fit", 3)
        stat = (self.inbox / "late.fit").stat()  # the content arrived, but the file looks unchanged:
        store.db.execute("UPDATE watched_files SET size=?, mtime_ns=?", (stat.st_size, stat.st_mtime_ns))
        self.assertEqual(FolderWatcher(store, self.inbox).scan(settle=0), 0)  # failed a minute ago
        store.db.execute("UPDATE watched_files SET seen_at='2026-01-01T00:00:00+00:00'")
        self.assertEqual(FolderWatcher(store, self.inbox).scan(settle=0), 1)
        self.assertEqual(store.db.execute("SELECT outcome FROM watched_files").fetchone()[0], "imported")
        (self.inbox / "late.fit").write_bytes(b"broken for good")
        os.utime(self.inbox / "late.fit", (time.time() - 100, time.time() - 100))
        FolderWatcher(store, self.inbox).scan(settle=0)
        store.db.execute("UPDATE watched_files SET seen_at='2026-01-01T00:00:00+00:00'")
        FolderWatcher(store, self.inbox).scan(settle=0)  # the one retry
        self.assertEqual(store.db.execute("SELECT outcome FROM watched_files").fetchone()[0], "error_final")
        store.db.execute("UPDATE watched_files SET seen_at='2026-01-01T00:00:00+00:00'")
        watcher = FolderWatcher(store, self.inbox)
        watcher.scan(settle=0)
        self.assertEqual(watcher.state["errors"], [])  # not tried again
        store.close()

    def test_zip_in_folder_and_records(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for minute in (1, 2):
                points = "".join(f'<trkpt lat="{45 + i * 0.0012 * minute}" lon="9"><time>2026-11-0{minute}T07:{i:02d}:00Z</time></trkpt>' for i in range(30))
                archive.writestr(f"run{minute}.gpx", f'<gpx><trk><type>running</type><trkseg>{points}</trkseg></trk></gpx>')
        (self.inbox / "strava.zip").write_bytes(buffer.getvalue())
        store = LibraryStore(self.data)
        watcher = FolderWatcher(store, self.inbox)
        self.assertEqual(watcher.scan(settle=0), 2)
        self.assertTrue(watcher.state["records"])  # the faster run set a 1 km best
        store.close()

    def test_folder_checks(self):
        with self.assertRaises(ValueError):
            check_folder("relative/path", self.data)
        with self.assertRaises(ValueError):
            check_folder(str(Path.home()), self.data)
        with self.assertRaises(ValueError):
            check_folder(str(self.inbox / "missing"), self.data)
        self.data.mkdir()
        with self.assertRaises(ValueError):
            check_folder(str(self.data), self.data)
        self.assertEqual(check_folder(str(self.inbox), self.data), self.inbox.resolve())

    def test_api_inbox_setting(self):
        app = create_app(self.data, inbox=True)
        client = TestClient(app, base_url="http://127.0.0.1")
        try:
            info = client.get("/api/watch").json()
            self.assertTrue(info["enabled"])
            self.assertEqual(info["source"], "default")
            self.assertTrue(Path(info["folder"]).is_dir())
            self.assertEqual(client.put("/api/watch", json={"enabled": True, "folder": "/nope/missing"}, headers=HEADERS).status_code, 422)
            changed = client.put("/api/watch", json={"enabled": True, "folder": str(self.inbox)}, headers=HEADERS).json()
            self.assertEqual((changed["source"], changed["folder"]), ("setting", str(self.inbox.resolve())))
            self.gpx("b.gpx", 3)
            self.assertEqual(client.post("/api/watch/scan", headers=HEADERS).json()["added"], 1)
            off = client.put("/api/watch", json={"enabled": False}, headers=HEADERS).json()
            self.assertFalse(off["enabled"])
        finally:
            if app.state.watcher:
                app.state.watcher.stop()
            app.state.store.close()
        # Settings are kept: watching stays off after a restart.
        app = create_app(self.data, inbox=True)
        self.assertIsNone(app.state.watcher)
        app.state.store.close()


# -- Structured sessions ---------------------------------------------------------------

STEPS = [{"kind": "warmup", "minutes": 10},
         {"repeat": 5, "steps": [{"minutes": 3, "target": {"type": "pace", "from": 250, "to": 265}},
                                 {"kind": "recovery", "distance_m": 400, "target": {"type": "hr", "from": 120, "to": 140}}]},
         {"kind": "cooldown"}]


class StructuredSessionTests(unittest.TestCase):
    def plan(self, steps=STEPS):
        return normalize("plan", {"sessions": [{"date": "2026-12-10", "sport": "running", "minutes": 50,
                                                "description": "Intervals", "steps": steps}]})

    def test_text_and_validation(self):
        self.assertEqual(steps_text(self.plan()["sessions"][0]["steps"]),
                         "10 min warm-up · 5 × (3 min @ 4:10–4:25/km + 400 m recovery @ 120–140 bpm) · until lap cool-down")
        for bad in [{"minutes": 3, "distance_m": 400}, {"minutes": 3, "target": {"type": "hr", "from": 180, "to": 150}},
                    {"repeat": 1, "steps": [{"minutes": 1}]}, {"minutes": 3, "pace": 4}]:
            with self.assertRaises(ContextError):
                self.plan([bad])
        with self.assertRaises(ContextError):
            self.plan([{"repeat": 2, "steps": [{"minutes": 1}] * 10}] * 10)  # 110 watch steps

    def test_plan_without_steps_is_unchanged(self):
        plan = normalize("plan", {"sessions": [{"date": "2026-12-10", "sport": "running", "minutes": 40}]})
        self.assertEqual(plan, {"sessions": [{"date": "2026-12-10", "sport": "running", "minutes": 40, "description": ""}]})

    def test_fit_steps_read_back(self):
        data = workout_fit(self.plan()["sessions"][0], datetime(2026, 12, 8, tzinfo=timezone.utc))
        steps = [m.get_values() for m in fitparse.FitFile(io.BytesIO(data), check_crc=True).get_messages("workout_step")]
        self.assertEqual(len(steps), 5)
        self.assertEqual((steps[0]["duration_type"], steps[0]["duration_time"], steps[0]["intensity"]), ("time", 600.0, "warmup"))
        self.assertEqual((steps[1]["target_type"], steps[1]["custom_target_speed_low"], steps[1]["custom_target_speed_high"]),
                         ("speed", 3.774, 4.0))
        self.assertEqual((steps[2]["duration_type"], steps[2]["duration_distance"]), ("distance", 400.0))
        self.assertEqual((steps[2]["custom_target_heart_rate_low"], steps[2]["custom_target_heart_rate_high"]), (220, 240))  # bpm + 100
        self.assertEqual((steps[3]["duration_type"], steps[3]["duration_step"], steps[3]["repeat_steps"]),
                         ("repeat_until_steps_cmplt", 1, 5))
        self.assertEqual(steps[4]["duration_type"], "open")

    def test_calendar_lists_steps(self):
        text = plan_calendar({"version": 3, "content": self.plan()}).replace("\r\n ", "")
        self.assertIn("5 × (3 min @ 4:10–4:25/km", text)

    def test_proposal_with_steps_and_owner_edit_keeps_them(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = LibraryStore(folder)
            context = TrainingContext(store)
            proposal = context.propose("plan", 0, self.plan(), "Add intervals.", "assistant via MCP")
            self.assertEqual(proposal["changes"][0]["after"]["steps"][1]["repeat"], 5)
            context.decide(proposal["id"], True)
            self.assertEqual(context.current("plan")["content"], self.plan())
            store.close()


# -- Cleaning, decoupling, histogram -----------------------------------------------------

class AnalysisTests(unittest.TestCase):
    def test_hr_spikes(self):
        points = [(t, 150) for t in range(0, 60, 2)]
        points[10] = (20, 205)
        points[20] = (40, 20)
        self.assertEqual(hr_spikes(points), {10, 20})

    def test_distance_jump_splits_segments(self):
        points = [(t, t * 3.0) for t in range(100)] + [(t, 300 + 1000 + (t - 100) * 3.0) for t in range(100, 200)]
        segments, jumps = distance_segments(points, "running")
        self.assertEqual((len(segments), jumps), (2, 1))

    def test_best_effort_never_crosses_a_jump(self):
        workout = run(T0, 30, 300)
        fields = workout["samples"]["fields"]
        di = fields.index("distance_m")
        for row in workout["samples"]["rows"]:
            if row[0] >= 600:
                row[di] += 2000  # a 2 km GPS jump at 10 minutes
        self.assertAlmostEqual(best_distances(workout)["1000"], 300, delta=1)

    def test_decoupling(self):
        steady = run(T0, 60, 300, hr=lambda t: 140)
        self.assertAlmostEqual(decoupling(steady)["pct"], 0, delta=0.1)
        drifting = run(T0, 60, 300, hr=lambda t: 140 if t < 2100 else 150)
        result = decoupling(drifting)
        self.assertAlmostEqual(result["pct"], 6.7, delta=0.3)
        self.assertEqual((result["first_half"]["bpm"], result["second_half"]["bpm"], result["analysed_minutes"]), (140, 150, 50))
        self.assertTrue(result["valid"])
        short = decoupling(run(T0, 30, 300))
        self.assertEqual((short["valid"], short["reasons"], short["moving_minutes"]), (False, ["under_40_minutes"], 30))
        self.assertNotIn("pct", short)
        self.assertEqual(decoupling(run(T0, 60, 300, hr=lambda t: None))["reasons"], ["no_heart_rate"])
        self.assertEqual(decoupling(steady, structured=True)["reasons"], ["structured_session"])
        # A tempo finish is not a steady effort: a reason rather than a misleading number.
        tempo = run(T0, 60, 300)
        fields = tempo["samples"]["fields"]
        ti, si = fields.index("t_s"), fields.index("speed_mps")
        for row in tempo["samples"]["rows"]:
            if row[ti] >= 2100:
                row[si] *= 1.25
        unsteady = decoupling(tempo)
        self.assertEqual((unsteady["valid"], unsteady["reasons"]), (False, ["not_steady"]))
        self.assertAlmostEqual(unsteady["output_change_pct"], 25, delta=2)
        self.assertNotIn("pct", unsteady)

    def test_histogram_holds_values_between_sparse_rows(self):
        workout = run(T0, 2, 300, hr=lambda t: 150 if t % 5 == 0 else None)
        self.assertEqual(sum(hr_histogram(workout).values()), 120)


# -- Library features ------------------------------------------------------------------

class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.app = create_app(self.folder.name)
        self.client = TestClient(self.app, base_url="http://127.0.0.1")
        self.store = self.app.state.store

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def test_gear(self):
        shoes = self.client.post("/api/gear", json={"name": "Road shoes", "kind": "shoes", "default_for": "running",
                                                    "limit_km": 10, "start_km": 3}, headers=HEADERS).json()
        added = self.store.add([run(T0, 30, 300, name="a"), run(T0 + timedelta(days=1), 30, 300, sport="cycling", name="b")])["added"]
        self.store.assign_default_gear(added, SPORT_ALIASES)
        gear = self.client.get("/api/gear").json()["gear"][0]
        self.assertEqual((gear["sessions"], gear["km"], gear["limit_pct"]), (1, 9.0, 90))
        self.assertEqual(self.client.get(f"/api/workouts/{added[0]}").json()["gear_id"], shoes["id"])
        self.assertEqual(self.client.put(f"/api/workouts/{added[1]}/gear", json={"gear_id": shoes["id"]}, headers=HEADERS).status_code, 200)
        self.assertEqual(self.client.put(f"/api/workouts/{added[1]}/gear", json={"gear_id": "nope"}, headers=HEADERS).status_code, 404)
        with self.assertRaises(GearProblem):
            self.store.save_gear(None, {"name": " ", "kind": "shoes"})
        self.assertEqual(self.client.post("/api/gear", json={"name": "x", "limit_km": -1}, headers=HEADERS).status_code, 422)
        # A second default for running takes over; deleting gear keeps the workouts.
        other = self.store.save_gear(None, {"name": "Trail", "default_for": "running"})
        self.assertIsNone(next(g for g in self.store.gear_list() if g["id"] == shoes["id"])["default_for"])
        self.assertEqual(self.client.delete(f"/api/gear/{other['id']}", headers=HEADERS).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/gear/{shoes['id']}", headers=HEADERS).status_code, 200)
        self.assertEqual(self.store.stats()["workouts"], 2)
        self.assertNotIn("gear_id", self.store.summaries()[0])

    def test_detail_lists_hidden_spikes(self):
        spiky = run(T0, 30, 300, hr=lambda t: 220 if t == 600 else 140)
        self.store.add([spiky])
        fill_cache(self.store)
        detail = self.client.get(f"/api/workouts/{spiky['id']}").json()
        self.assertEqual(detail["analysis"]["clean"]["hr_spikes"], 1)
        self.assertEqual(detail["analysis"]["hr_spike_times"], [600])
        calm = run(T0 + timedelta(days=1), 30, 300, name="calm")
        self.store.add([calm])
        fill_cache(self.store)
        self.assertNotIn("hr_spike_times", self.client.get(f"/api/workouts/{calm['id']}").json()["analysis"])

    def test_load_and_sharp_rise(self):
        today = date(2026, 12, 6)
        workouts = []
        for week in range(6):
            for day in range(3 if week < 5 else 6):
                start = datetime(2026, 10, 26, 7, tzinfo=timezone.utc) + timedelta(weeks=week, days=day)
                workouts.append(run(start, 40, 300, name=f"w{week}{day}"))
        self.store.add(workouts)
        for workout in workouts:
            self.store.set_feel(workout["id"], 5, "")
        result = training_load(self.store, 2, "effort", today=today, zone=timezone.utc)
        self.assertEqual(result["coverage"]["with_load"], result["coverage"]["workouts"])
        last = result["weeks"][-1]
        self.assertEqual(last["load"], 6 * 200)
        self.assertTrue(last["sharp_rise"])
        self.assertGreater(result["current"]["fatigue"], result["current"]["fitness"])
        self.assertEqual(training_load(self.store, 2, "hr", today=today)["problem"], "no_max_hr")
        self.store.set_setting("max_hr", 200)
        hr = training_load(self.store, 2, "hr", today=today, zone=timezone.utc)
        self.assertEqual(hr["weeks"][-1]["load"], 6 * 40 * 2)  # 140 bpm is zone 2 of 200
        self.assertEqual(self.client.get("/api/trends/load?basis=nope").status_code, 400)

    def test_compare_and_records(self):
        slow = run(T0, 30, 330, name="slow")
        fast = run(T0 + timedelta(days=7), 30, 300, name="fast")
        self.store.add([slow, fast])
        result = self.client.get(f"/api/compare?a={slow['id']}&b={fast['id']}").json()
        self.assertTrue(result["same_route"] is False)  # the faster run ends further north
        self.assertLess(result["points"][-1]["gap_s"], 0)
        self.assertEqual(self.client.get(f"/api/compare?a={slow['id']}&b={slow['id']}").status_code, 404)
        self.assertTrue(compare(slow, slow)["same_route"])
        bests = workout_records(self.store, fast["id"])
        one_km = next(r for r in bests if r["key"] == "1000")
        self.assertEqual((one_km["rank"], one_km["personal_best_when_set"]), (1, True))
        found = new_records(self.store, [fast["id"]])
        self.assertIn("5000", {r["key"] for r in found})
        self.assertEqual(new_records(self.store, [slow["id"]]), [])

    def test_heatmap_areas(self):
        self.store.add([run(T0 + timedelta(days=i), 20, 300, name=f"home{i}") for i in range(3)]
                       + [run(T0 - timedelta(days=1), 20, 300, lat0=41.9, lon0=12.5, name="away")])
        result = heatmap(self.store, "running")
        self.assertEqual([a["workouts"] for a in result["areas"]], [3, 1])
        self.assertEqual(len(result["tracks"]), 3)
        self.assertLessEqual(len(result["tracks"][0]["points"]), 201)
        self.assertEqual(len(heatmap(self.store, "running", area=1)["tracks"]), 1)
        self.assertEqual(heatmap(self.store, "cycling")["tracks"], [])

    def test_import_reports_new_bests_and_detail_analysis(self):
        points = "".join(f'<trkpt lat="{45 + i * 0.0027:.5f}" lon="9"><time>2026-11-01T07:{i:02d}:00Z</time></trkpt>' for i in range(60))
        response = self.client.post("/api/import?filename=run.gpx", content=f'<gpx><trk><type>running</type><trkseg>{points}</trkseg></trk></gpx>',
                                    headers=HEADERS).json()
        self.assertEqual(len(response["added"]), 1)
        self.assertEqual(response["records"], [])  # the first run is not a new best over anything
        detail = self.client.get(f"/api/workouts/{response['added'][0]}").json()
        self.assertEqual(detail["analysis"]["clean"], {"hr_spikes": 0, "distance_jumps": 0})
        self.assertEqual(self.client.get(f"/api/workouts/{response['added'][0]}/records").json()["records"][0]["rank"], 1)
        self.assertEqual(len(self.client.get("/api/heatmap").json()["tracks"]), 1)

    def test_manifest_served(self):
        response = self.client.get("/static/manifest.webmanifest")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.text)["display"], "standalone")
        self.assertEqual(self.client.get("/static/icon-192.png").status_code, 200)


if __name__ == "__main__":
    unittest.main()
