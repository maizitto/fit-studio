"""A practice copy of FIT Studio: its own library, inbox and sample files, never your real data.

    ~/FIT Studio Sandbox/
        library/            the sandbox library (synthetic example workouts, goal, plan, one suggestion, a diary question)
        Inbox/              watched while the sandbox runs
        Try these files/    files to drag into Inbox: a run with new bests and measurement errors,
                            an Apple Health export with cardiac drift, the same run again, a broken file
        README.txt

`fit-studio --sandbox` creates it (or reuses it) and opens the guided tour. `--sandbox --reset`
starts over: only folders that carry the sandbox marker are removed.
"""
from __future__ import annotations

import io
import math
import shutil
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

MARKER = ".fit-studio-sandbox"
SAMPLES = "Try these files"
CENTER = (45.4720, 9.1780)  # a park loop; any place would do

README = """FIT Studio sandbox
==================

A practice library with synthetic data. Nothing here touches your real FIT Studio library.

1. FIT Studio is open in your browser, on the Tour page.
2. Drag the files from "Try these files" into "Inbox": they are imported within seconds.
3. Follow the Tour: workout analysis, training load, the example assistant's suggestion,
   your approval, and the files for your watch and calendar.

To connect a real assistant (Claude, ChatGPT, Codex, OpenCode...) to this sandbox, use the
configuration on the Plan page while the sandbox runs: it points to this library.

Start over:  fit-studio --sandbox --reset   (or sandbox.command --reset)
Delete it:   remove this folder.
"""


class SandboxProblem(ValueError):
    pass


def default_root() -> Path:
    return Path.home() / "FIT Studio Sandbox"


def paths(root: Path) -> dict[str, Path]:
    return {"root": root, "library": root / "library", "inbox": root / "Inbox", "samples": root / SAMPLES}


def prepare(root: Path | None = None, reset: bool = False, today: date | None = None) -> dict[str, Path]:
    """Create (or reuse) the sandbox and return its folders. Refuses a folder that is not a sandbox."""
    root = (root or default_root()).expanduser().resolve()
    if root == Path.home().resolve() or root == Path(root.anchor):
        raise SandboxProblem("Choose a folder of its own for the sandbox.")
    if root.exists() and any(root.iterdir()) and not (root / MARKER).exists():
        raise SandboxProblem(f"{root} already has other files; choose an empty folder for the sandbox.")
    where = paths(root)
    if reset and (root / MARKER).exists():
        for key in ("library", "inbox", "samples"):
            if where[key].exists():
                shutil.rmtree(where[key])
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    (root / MARKER).write_text("FIT Studio sandbox: safe to delete.\n")
    (root / "README.txt").write_text(README)
    where["inbox"].mkdir(exist_ok=True)
    where["samples"].mkdir(exist_ok=True)
    seed_library(where, today or date.today())
    write_samples(where["samples"], today or date.today())
    return where


def seed_library(where: dict[str, Path], today: date) -> None:
    from .context import TrainingContext
    from .diary import Diary
    from .demo import demo_workouts, seed_demo_context, seed_demo_feel
    from .records import fill_cache
    from .store import LibraryStore

    store = LibraryStore(where["library"])
    try:
        store.set_setting("sandbox", True)
        store.set_setting("watch_folder", str(where["inbox"]))
        store.set_setting("watch_enabled", True)
        if store.stats()["workouts"]:
            if not Diary(store).questions():  # sandboxes made before the diary step
                Diary(store).save(None, 0, {"title": "Am I faster at the same heart rate on easy runs?", "sport": "running"})
            return
        workouts = demo_workouts(today)
        store.add(workouts)
        fill_cache(store)
        seed_demo_feel(store, workouts)
        seed_demo_context(TrainingContext(store), [w["id"] for w in workouts if w["sport"] == "running"], today)
        Diary(store).save(None, 0, {"title": "Am I faster at the same heart rate on easy runs?", "sport": "running"})
        store.set_setting("max_hr", 186)
    finally:
        store.close()


# -- Sample files ---------------------------------------------------------------------

def _loop_point(metres: float, radius: float = 450.0) -> tuple[float, float]:
    """A point on a circular loop, so every sample route overlaps on the routes map."""
    angle = metres / radius
    return (CENTER[0] + radius * math.sin(angle) / 111_320,
            CENTER[1] + radius * (1 - math.cos(angle)) / (111_320 * math.cos(math.radians(CENTER[0]))))


def tempo_run_gpx(start: datetime) -> bytes:
    """2 km easy, 5 km at 4:45/km (new bests against the examples), 1 km easy. One heart-rate
    spike (a strap losing contact) and one GPS jump, both left out of analysis."""
    parts = [(2000, 340, 132, 140), (5000, 285, 160, 170), (1000, 360, 150, 140)]
    points, t, metres = [], 0.0, 0.0
    for distance, pace, hr_from, hr_to in parts:
        seconds = distance / 1000 * pace
        steps = int(seconds // 2)
        for step in range(steps):
            fraction = step / steps
            points.append((t, metres, round(hr_from + (hr_to - hr_from) * min(1, fraction * 3))))
            t += 2
            metres += 2 * 1000 / pace
    rows = []
    for i, (t, metres, hr) in enumerate(points):
        lat, lon = _loop_point(metres)
        if i == 700:
            hr = 228  # contact lost for one sample
        if i == 1120:
            lat += 0.004  # a 450 m GPS jump for one sample
        moment = (start + timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{122 + math.sin(metres / 700) * 4:.1f}</ele><time>{moment}</time>'
                    f'<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>{hr}</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions></trkpt>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="FIT Studio sandbox" '
            'xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">'
            f'<trk><name>Tempo run (synthetic)</name><type>running</type><trkseg>{"".join(rows)}</trkseg></trk></gpx>').encode()


def _apple_time(moment: datetime) -> str:
    return moment.astimezone(timezone(timedelta(hours=1))).strftime("%Y-%m-%d %H:%M:%S %z")


def easy_run_apple_export(start: datetime) -> bytes:
    """An Apple Health export with one 50-minute easy run at an even pace whose heart rate
    creeps up (about 7% cardiac drift), with a GPS route."""
    minutes, pace = 50, 350
    end = start + timedelta(minutes=minutes)
    records = []
    for t in range(0, minutes * 60, 5):
        hr = round(134 + 20 * t / (minutes * 60) + math.sin(t / 40) * 2)
        moment = _apple_time(start + timedelta(seconds=t))
        records.append(f'<Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Apple Watch" unit="count/min" '
                       f'startDate="{moment}" endDate="{moment}" value="{hr}"/>')
    for t in range(0, minutes * 60, 60):
        a, b = _apple_time(start + timedelta(seconds=t)), _apple_time(start + timedelta(seconds=t + 60))
        records.append(f'<Record type="HKQuantityTypeIdentifierDistanceWalkingRunning" sourceName="Apple Watch" unit="km" '
                       f'startDate="{a}" endDate="{b}" value="{60 / pace:.4f}"/>')
    km = minutes * 60 / pace
    route_name = f"route_{start:%Y-%m-%d}_easy.gpx"
    span = f'startDate="{_apple_time(start)}" endDate="{_apple_time(end)}"'
    workout = f"""<Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="{minutes}" durationUnit="min" sourceName="Apple Watch"
 startDate="{_apple_time(start)}" endDate="{_apple_time(end)}">
  <MetadataEntry key="HKIndoorWorkout" value="0"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierHeartRate" {span} average="144" minimum="128" maximum="156" unit="count/min"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" {span} sum="{km:.2f}" unit="km"/>
  <WorkoutRoute sourceName="Apple Watch"><FileReference path="/workout-routes/{route_name}"/></WorkoutRoute>
</Workout>"""
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_GB">\n' + "\n".join(records) + workout + "\n</HealthData>\n")
    points = []
    for t in range(0, minutes * 60 + 1, 10):
        lat, lon = _loop_point(t * 1000 / pace)
        stamp = (start + timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%SZ")
        points.append(f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>121</ele><time>{stamp}</time></trkpt>')
    gpx = f'<?xml version="1.0"?><gpx version="1.1" creator="Apple Health"><trk><trkseg>{"".join(points)}</trkseg></trk></gpx>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("apple_health_export/export.xml", xml)
        archive.writestr(f"apple_health_export/workout-routes/{route_name}", gpx)
    return buffer.getvalue()


SAMPLE_FILES = {
    "1 - tempo run with new bests.gpx": "tempo",
    "2 - easy run, Apple Health export.zip": "apple",
    "3 - the same tempo run again.gpx": "tempo",
    "4 - a broken file.fit": "broken",
}


def write_samples(folder: Path, today: date) -> None:
    yesterday = datetime.combine(today - timedelta(days=1), datetime.min.time(), timezone.utc) + timedelta(hours=6, minutes=30)
    before = yesterday - timedelta(days=1, hours=-11)
    data = {"tempo": tempo_run_gpx(yesterday), "apple": easy_run_apple_export(before),
            "broken": b".FIT this file was cut short on purpose"}
    for name, kind in SAMPLE_FILES.items():
        path = folder / name
        if not path.exists():
            path.write_bytes(data[kind])


# -- Tour progress ---------------------------------------------------------------------

EXAMPLE_CLIENT = "FIT Studio example assistant"


def tour(store, context) -> dict:
    """Which tour steps are done, read from the library (the rest are ticked in the browser)."""
    with store.lock, store.reading():
        outcomes = dict(store.db.execute("SELECT outcome, count(*) FROM watched_files GROUP BY outcome").fetchall())
        errors = outcomes.pop("error", 0) + outcomes.pop("error_final", 0)
        outcomes["error"] = errors
        clients = {row[0] for row in store.db.execute("SELECT DISTINCT client FROM assistant_activity").fetchall()}
        feel = store.db.execute("SELECT count(*) FROM workout_feel").fetchone()[0]
        gear = store.db.execute("SELECT count(*) FROM gear").fetchone()[0]
    decided = [p for p in context.proposals(limit=200) if p.get("status") in {"approved", "partially_approved", "rejected"}]
    return {"sandbox": True,
            "done": {"inbox": outcomes.get("imported", 0) > 0,
                     "duplicate_and_error": outcomes.get("duplicate", 0) > 0 and errors > 0,
                     "feel": feel > 4,
                     "gear": gear > 0,
                     "assistant": EXAMPLE_CLIENT in clients,
                     "decision": bool(decided),
                     "own_assistant": bool(clients - {EXAMPLE_CLIENT})},
            "inbox": outcomes}
