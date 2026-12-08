"""One way in for every import: dashboard uploads, ZIP archives, Apple Health exports and the
watched folder. Each workout is stored with its original file; after an import the analysis
cache is filled, default gear is assigned and new personal bests are reported."""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from typing import Any

from . import applehealth
from .formats import archive_members
from .importers import ImportProblem, parse_upload
from .records import fill_cache, new_records
from .store import LibraryFull, LibraryStore
from .training import SPORT_ALIASES

MAX_ERRORS = 200


def _quietly(function, *args):
    """Cache and gear updates must never fail an import: they are rebuilt on the next read."""
    try:
        return function(*args)
    except Exception:  # noqa: BLE001
        return None


def after_import(store: LibraryStore, added: list[str]) -> list[dict]:
    """Fill the analysis cache, give new workouts their sport's default gear, report new bests."""
    if not added:
        return []
    _quietly(fill_cache, store)
    _quietly(store.assign_default_gear, added, SPORT_ALIASES)
    return _quietly(new_records, store, added) or []


def import_bytes(store: LibraryStore, raw: bytes, filename: str, hint: str | None = None) -> dict:
    parsed = parse_upload(raw, filename, hint)
    result = store.add(parsed, (hashlib.sha256(raw).hexdigest(), Path(filename).name, raw))
    return result


def _collect(store: LibraryStore, items, kind: str) -> dict:
    added: list[str] = []
    duplicates, files = 0, 0
    errors: list[dict] = []
    for name, raw, parsed in items:
        files += 1
        if isinstance(raw, ImportProblem):
            errors.append({"file": name, "message": str(raw)})
            continue
        try:
            result = store.add(parsed if parsed is not None else parse_upload(raw, name, None),
                               (hashlib.sha256(raw).hexdigest(), name, raw))
        except (ImportProblem, LibraryFull) as error:
            errors.append({"file": name, "message": str(error)})
            if isinstance(error, LibraryFull):
                break
            continue
        added += result["added"]
        duplicates += result["duplicates"]
    summary: dict[str, Any] = {"added": added, "duplicates": duplicates, "errors": errors[:MAX_ERRORS],
                               "files": files, "kind": kind}
    summary["records"] = after_import(store, added)
    return summary


def _members(path):
    """ZIP members as (name, bytes or problem, None); the sport hint from Strava's CSV is applied here."""
    for name, raw, hint in archive_members(path):
        if isinstance(raw, ImportProblem):
            yield name, raw, None
            continue
        try:
            yield name, raw, parse_upload(raw, name, hint)
        except ImportProblem as problem:
            yield name, problem, None


def import_archive(store: LibraryStore, path: str | Path) -> dict:
    """A ZIP: an Apple Health export, or any archive of workout files such as a Strava export."""
    try:
        with zipfile.ZipFile(path) as archive:
            if applehealth.is_export(archive):
                days: list[int] = []
                summary = _collect(store, applehealth.zip_items(archive, lambda d: days.append(store.save_daily_health(d))), "apple_health")
                return summary | {"health_days": sum(days)}
    except zipfile.BadZipFile as error:
        raise ImportProblem("This is not a valid ZIP archive.") from error
    return _collect(store, _members(path), "archive")


def import_apple_folder(store: LibraryStore, folder: Path) -> dict:
    days: list[int] = []
    summary = _collect(store, applehealth.folder_items(folder, lambda d: days.append(store.save_daily_health(d))), "apple_health")
    return summary | {"health_days": sum(days)}
