"""How FIT Studio behaves with a large library.

Builds a library of synthetic runs and rides in a temporary folder (nothing personal), then
times the import and the main reads. Example:

    python scripts/benchmark.py --workouts 5000 --samples 720

--samples is the number of time-series rows per workout (720 = one hour every 5 s).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fit_studio.context import TrainingContext  # noqa: E402
from fit_studio.diary import Diary  # noqa: E402
from fit_studio.importers import SAMPLE_FIELDS, parse_upload  # noqa: E402
from fit_studio.pack import build_pack, to_markdown  # noqa: E402
from fit_studio.records import efficiency, records  # noqa: E402
from fit_studio.store import LibraryStore  # noqa: E402
from fit_studio.training import Training  # noqa: E402


def synthetic(index: int, samples: int, rng: random.Random) -> bytes:
    ride = index % 4 == 3
    start = datetime(2026, 12, 1, 7, tzinfo=timezone.utc) - timedelta(days=index * 0.7, minutes=rng.randint(0, 600))
    step = 5
    speed = rng.uniform(6.5, 9.5) if ride else rng.uniform(2.6, 3.8)
    rows, distance = [], 0.0
    for i in range(samples):
        current = speed * (1 + 0.08 * math.sin(i / 40))
        distance += current * step
        rows.append([i * step, round(130 + 20 * math.sin(i / 90) + rng.uniform(-3, 3)), round(200 + 40 * math.sin(i / 30)) if ride else None,
                     round(current, 3), 88 if ride else 172, round(distance, 1), round(200 + 30 * math.sin(i / 200), 1), None, None])
    duration = samples * step
    workout = {"sport": "cycling" if ride else "running", "ts": start.isoformat().replace("+00:00", "Z"),
               "session": {"dist_m": round(distance, 1), "dur_s": duration, "elapsed_s": duration, "fc_avg": 140,
                           "fc_max": 165 + index % 15, "asc_m": 80, "power_avg": 200 if ride else None},
               "metric_units": {"session_pace": "min/km"}, "samples": {"fields": list(SAMPLE_FIELDS), "rows": rows}}
    return json.dumps(workout).encode()


def timed(label: str, function, results: list):
    started = time.perf_counter()
    value = function()
    elapsed = time.perf_counter() - started
    results.append((label, elapsed))
    print(f"{label:<44} {elapsed * 1000:>9.0f} ms", flush=True)
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workouts", type=int, default=5000)
    parser.add_argument("--samples", type=int, default=720)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    results: list = []
    with tempfile.TemporaryDirectory() as folder:
        store = LibraryStore(folder)
        started = time.perf_counter()
        for index in range(args.workouts):
            raw = synthetic(index, args.samples, rng)
            store.add(parse_upload(raw, f"bench-{index}.json"))
            if (index + 1) % 1000 == 0:
                print(f"  imported {index + 1:,} workouts ({time.perf_counter() - started:.0f} s)", flush=True)
        total = time.perf_counter() - started
        results.append(("import (parse + store), all workouts", total))
        print(f"{'import, per workout':<44} {total / args.workouts * 1000:>9.1f} ms")
        size = sum(path.stat().st_size for path in Path(folder).glob("library.sqlite3*")) / 1024 / 1024
        print(f"{'library size':<44} {size:>9.0f} MB")
        store.close()
        store = timed("open library (startup)", lambda: LibraryStore(folder), results)
        context = TrainingContext(store)
        training = Training(store, context)
        diary = Diary(store)
        today = date(2026, 12, 1)
        timed("list all workouts (library page)", store.summaries, results)
        workout_id = store.summaries()[len(store.summaries()) // 2]["id"]
        timed("open one workout", lambda: store.get(workout_id), results)
        timed("weekly totals, 8 weeks", lambda: training.weekly(8, today=today), results)
        timed("plan versus actual (no plan)", lambda: training.adherence(today=today), results)
        timed("personal bests, empty cache (older library)", lambda: records(store, today=today), results)
        timed("personal bests, cached", lambda: records(store, today=today), results)
        timed("efficiency trend, 12 months", lambda: efficiency(store, today=today), results)
        timed("context pack, 8 weeks (markdown)", lambda: to_markdown(build_pack(store, context, training, diary, 8, today=today)), results)
        store.close()


if __name__ == "__main__":
    main()
