"""All routes of one area drawn on top of each other, from the cached route outlines.

Areas group workouts whose start is within 25 km of each other, so a holiday run does not
shrink your home routes to a dot. The browser draws the lines. A base map is optional and off by
default (routemap.js); route data stays in the dashboard and is never sent to assistants or to the map service.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .formats import _haversine
from .records import cached
from .training import SPORT_ALIASES, local_day

AREA_RADIUS_M = 25_000
MAX_TRACKS = 2000


def heatmap(store, sport: str | None = None, months: int | None = None, area: int = 0, zone=None) -> dict:
    since = None
    if months:
        since = datetime.now(zone).date() - timedelta(days=round(months * 30.44))
    sports = SPORT_ALIASES.get(sport, {sport}) if sport else None
    rows = [row for row in cached(store) if row["bests"].get("track")
            and (sports is None or row["sport"] in sports)
            and (since is None or local_day(row["ts"], zone) >= since)]
    rows.sort(key=lambda row: row["ts"], reverse=True)
    areas: list[dict] = []
    for row in rows:
        start = tuple(row["bests"]["track"][0])
        home = next((a for a in areas if _haversine(a["center"], start) <= AREA_RADIUS_M), None)
        if home is None:
            home = {"center": start, "rows": []}
            areas.append(home)
        home["rows"].append(row)
    areas.sort(key=lambda a: len(a["rows"]), reverse=True)
    summary = [{"index": i, "workouts": len(a["rows"]), "center": [round(a["center"][0], 2), round(a["center"][1], 2)],
                "last": local_day(a["rows"][0]["ts"], zone).isoformat()} for i, a in enumerate(areas)]
    chosen = areas[area]["rows"][:MAX_TRACKS] if 0 <= area < len(areas) else []
    return {"areas": summary, "area": area if chosen else None,
            "tracks": [{"id": row["id"], "sport": row["sport"], "date": local_day(row["ts"], zone).isoformat(),
                        "points": row["bests"]["track"]} for row in chosen],
            "rule": "Routes whose start is within 25 km of each other form one area; up to 2,000 most recent per area, "
                    "200 points each. Drawn in your browser."}
