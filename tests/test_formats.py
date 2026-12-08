"""GPX, TCX, gzip and ZIP (Strava export) import."""
import gzip
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.importers import ImportProblem, parse_upload  # noqa: E402
from fit_studio.planexport import workout_fit  # noqa: E402

HEADERS = {"X-Fit-Studio": "1"}


def gpx(points=60, kind="running", hr=True):
    """A straight track north at about 3 m/s, one point every 10 s."""
    rows = []
    for i in range(points):
        lat = 45 + i * 30 / 111_195  # about 30 m per point
        extension = f"<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>{140 + i % 5}</gpxtpx:hr><gpxtpx:cad>85</gpxtpx:cad></gpxtpx:TrackPointExtension></extensions>" if hr else ""
        rows.append(f'<trkpt lat="{lat:.7f}" lon="9.0000000"><ele>{100 + i}</ele><time>2026-11-02T08:{i // 6:02d}:{i % 6 * 10:02d}Z</time>{extension}</trkpt>')
    kind_tag = f"<type>{kind}</type>" if kind else ""
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
<trk><name>Morning run</name>{kind_tag}<trkseg>{"".join(rows)}</trkseg></trk></gpx>'''.encode()


def tcx(sport="Running"):
    points = "".join(f"""<Trackpoint><Time>2026-11-03T07:00:{i * 10:02d}Z</Time><Position><LatitudeDegrees>45.0{i}</LatitudeDegrees><LongitudeDegrees>9.0</LongitudeDegrees></Position>
      <AltitudeMeters>120</AltitudeMeters><DistanceMeters>{i * 35}</DistanceMeters><HeartRateBpm><Value>{150 + i}</Value></HeartRateBpm>
      <Extensions><TPX xmlns="http://www.garmin.com/xmlschemas/ActivityExtension/v2"><Speed>3.5</Speed><RunCadence>88</RunCadence></TPX></Extensions></Trackpoint>""" for i in range(6))
    return f"""<?xml version="1.0"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Activities><Activity Sport="{sport}"><Id>2026-11-03T07:00:00Z</Id>
<Lap StartTime="2026-11-03T07:00:00Z"><TotalTimeSeconds>60</TotalTimeSeconds><DistanceMeters>200</DistanceMeters><Calories>15</Calories>
<AverageHeartRateBpm><Value>152</Value></AverageHeartRateBpm><MaximumHeartRateBpm><Value>156</Value></MaximumHeartRateBpm><Intensity>Active</Intensity><TriggerMethod>Manual</TriggerMethod>
<Track>{points}</Track></Lap></Activity></Activities></TrainingCenterDatabase>""".encode()


def without_hr(points):
    """The gpx() track with heart rate removed from the given point indexes."""
    rows = gpx().decode().split("<trkpt ")
    for i in points:
        rows[i + 1] = rows[i + 1].replace(f"<gpxtpx:hr>{140 + i % 5}</gpxtpx:hr>", "")
    return "<trkpt ".join(rows).encode()


class GpxTests(unittest.TestCase):
    def test_heart_rate_gap_says_how_long_and_where(self):
        # One point every 10 s: no heart rate on points 19-25 leaves 80 s from 3:00.
        [workout] = parse_upload(without_hr(range(19, 26)), "gap.gpx")
        messages = [w["message"] for w in workout["quality"]["warnings"] if w["code"] == "hr_gaps"]
        self.assertEqual(messages, ["The heart rate series has 1 gap of 1 min 20 s without samples, at 3:00 from the start."])
        self.assertEqual((workout["quality"]["hr_longest_gap_s"], workout["quality"]["hr_longest_gap_at_s"]), (80, 180))

    def test_heart_rate_gaps_name_the_longest(self):
        [workout] = parse_upload(without_hr([*range(5, 9), *range(30, 40)]), "gaps.gpx")
        messages = [w["message"] for w in workout["quality"]["warnings"] if w["code"] == "hr_gaps"]
        self.assertEqual(messages, ["The heart rate series has 2 gaps of more than 30 seconds without samples; "
                                    "the longest is 1 min 50 s, at 4:50 from the start."])

    def test_track_without_coordinates_says_so(self):
        points = "".join(f"<trkpt><time>2026-11-02T08:00:{i:02d}Z</time></trkpt>" for i in range(5))
        with self.assertRaisesRegex(ImportProblem, "times but no coordinates"):
            parse_upload(f"<gpx><trk><trkseg>{points}</trkseg></trk></gpx>".encode(), "pool.gpx")

    def test_track_becomes_workout(self):
        [workout] = parse_upload(gpx(), "morning.gpx")
        session = workout["session"]
        self.assertEqual(workout["sport"], "running")
        self.assertEqual(workout["ts"], "2026-11-02T08:00:00Z")
        self.assertAlmostEqual(session["dist_m"], 59 * 30, delta=5)
        self.assertEqual(session["dur_s"], 590)
        self.assertEqual(session["fc_max"], 144)
        fields, rows = workout["samples"]["fields"], workout["samples"]["rows"]
        self.assertAlmostEqual(rows[10][fields.index("lat")], 45 + 10 * 30 / 111_195, places=5)
        self.assertAlmostEqual(rows[10][fields.index("speed_mps")], 3.0, delta=0.05)
        self.assertEqual(rows[0][fields.index("cad")], 170)  # running cadence counted in steps
        self.assertIn("gpx_no_timer", [w["code"] for w in workout["quality"]["warnings"]])
        self.assertEqual(workout["quality"]["duration_basis"], "gpx_elapsed_time")
        self.assertEqual(workout["split_policy"]["distance_m"], 1000)  # 1 km splits from the samples

    def test_sport_hint_when_type_missing_or_numeric(self):
        self.assertEqual(parse_upload(gpx(kind=None), "a.gpx", "Ride")[0]["sport"], "cycling")
        self.assertEqual(parse_upload(gpx(kind="9"), "a.gpx")[0]["sport"], "unknown")

    def test_refuses_entities(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "aaaa">]><gpx><trk></trk></gpx>'
        with self.assertRaises(ImportProblem):
            parse_upload(bomb, "bomb.gpx")

    def test_too_few_points(self):
        with self.assertRaises(ImportProblem):
            parse_upload(gpx(points=1), "short.gpx")

    def test_broken_xml(self):
        with self.assertRaises(ImportProblem):
            parse_upload(b"<gpx><trk>", "broken.gpx")


class TcxTests(unittest.TestCase):
    def test_laps_and_samples(self):
        [workout] = parse_upload(tcx(), "run.tcx")
        self.assertEqual(workout["sport"], "running")
        self.assertEqual(workout["session"]["dur_s"], 60)
        self.assertEqual(workout["session"]["dist_m"], 200)
        self.assertEqual(workout["session"]["fc_avg"], 152)
        fields, rows = workout["samples"]["fields"], workout["samples"]["rows"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[1][fields.index("distance_m")], 35)
        self.assertEqual(rows[1][fields.index("speed_mps")], 3.5)
        self.assertEqual(rows[1][fields.index("cad")], 176)
        self.assertEqual(rows[0][fields.index("lat")], 45.0)

    def test_biking_and_other(self):
        self.assertEqual(parse_upload(tcx("Biking"), "ride.tcx")[0]["sport"], "cycling")
        self.assertEqual(parse_upload(tcx("Other"), "x.tcx", "Hike")[0]["sport"], "hiking")


class GzipTests(unittest.TestCase):
    def test_gz_member(self):
        [workout] = parse_upload(gzip.compress(gpx()), "123.gpx.gz")
        self.assertEqual(workout["provenance"]["file"], "123.gpx.gz")
        self.assertEqual(workout["provenance"]["compressed"], "gzip")

    def test_nested_gz_refused(self):
        with self.assertRaises(ImportProblem):
            parse_upload(gzip.compress(gzip.compress(gpx())), "x.gpx.gz.gz")

    def test_corrupt_gz(self):
        with self.assertRaises(ImportProblem):
            parse_upload(b"not gzip", "x.fit.gz")


class ZipImportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.client = TestClient(create_app(self.folder.name), base_url="http://127.0.0.1")

    def tearDown(self):
        self.client.app.state.store.close()
        self.folder.cleanup()

    def archive(self, members):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        return buffer.getvalue()

    def test_strava_export(self):
        csv = "Activity ID,Activity Date,Activity Name,Activity Type,Filename\n1,x,Ride,Ride,activities/1.gpx.gz\n2,x,Run,Run,activities/2.tcx.gz\n"
        data = self.archive({"activities.csv": csv, "activities/1.gpx.gz": gzip.compress(gpx(kind=None)),
                             "activities/2.tcx.gz": gzip.compress(tcx()), "activities/3.fit": b"broken",
                             "media/photo.jpg": b"\xff\xd8", "profile.csv": "x"})
        response = self.client.post("/api/import?filename=export_123.zip", headers=HEADERS, content=data)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body["added"]), 2)
        self.assertEqual(body["files"], 3)
        self.assertEqual([e["file"] for e in body["errors"]], ["3.fit"])
        sports = sorted(w["sport"] for w in self.client.get("/api/workouts").json()["workouts"])
        self.assertEqual(sports, ["cycling", "running"])
        workout_id = body["added"][0]
        self.assertTrue(self.client.get(f"/api/workouts/{workout_id}/source").content.startswith(b"\x1f\x8b"))
        again = self.client.post("/api/import?filename=export_123.zip", headers=HEADERS, content=data).json()
        self.assertEqual((again["added"], again["duplicates"]), ([], 2))

    def test_fit_inside_zip(self):
        # A FIT workout file has no session: it is reported, not imported.
        data = self.archive({"plan.fit": workout_fit({"date": "2026-12-09", "sport": "running", "minutes": 30})})
        body = self.client.post("/api/import?filename=a.zip", headers=HEADERS, content=data).json()
        self.assertEqual(body["added"], [])
        self.assertEqual(len(body["errors"]), 1)

    def test_not_a_zip(self):
        response = self.client.post("/api/import?filename=a.zip", headers=HEADERS, content=b"PK nope")
        self.assertEqual(response.status_code, 422)

    def test_zip_without_workouts(self):
        response = self.client.post("/api/import?filename=a.zip", headers=HEADERS, content=self.archive({"readme.txt": "hi"}))
        self.assertEqual(response.status_code, 422)

    def test_path_names_are_reduced_to_file_names(self):
        data = self.archive({"../../evil/../x.gpx": gpx()})
        body = self.client.post("/api/import?filename=a.zip", headers=HEADERS, content=data).json()
        self.assertEqual(len(body["added"]), 1)
        workout = self.client.get(f"/api/workouts/{body['added'][0]}").json()
        self.assertEqual(workout["provenance"]["file"], "x.gpx")


if __name__ == "__main__":
    unittest.main()
