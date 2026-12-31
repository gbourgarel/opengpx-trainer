"""Add the data folder of a local install to an account of the hosted version.

The folder comes from someone else: it is opened read-only, and only FIT files lying directly
in its ``rides/`` are copied, whatever paths its database holds.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from .profile import Profile
from .storage import DB_NAME, Storage


@dataclass
class Imported:
    rides: int = 0
    routes: int = 0
    workouts: int = 0
    skipped: int = 0  # already in the account
    without_fit: int = 0  # rides whose FIT file is not in the folder
    profile: bool = False

    def __str__(self) -> str:
        lines = [f"Added: {self.rides} rides, {self.routes} routes, {self.workouts} workouts"]
        if self.skipped:
            lines.append(f"Already there, not added again: {self.skipped}")
        if self.without_fit:
            lines.append(f"Rides without their FIT file: {self.without_fit}")
        lines.append("Profile imported" if self.profile else "Profile left as it was")
        return "\n".join(lines)


def _rows(db: sqlite3.Connection, table: str) -> list[dict]:
    """The rows of the local user (a database with accounts also holds other users')."""
    rows = [dict(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY id")]
    return [r for r in rows if r.get("user_id") is None]


def _free_name(folder: Path, name: str) -> Path:
    path, n = folder / name, 1
    while path.exists():
        n += 1
        path = folder / f"{Path(name).stem}-{n}{Path(name).suffix}"
    return path


def import_data(library: Storage, folder: Path, replace_profile: bool = False) -> Imported:
    """Add the rides, routes, workouts and profile found in ``folder`` to ``library`` (all of
    it or nothing). The intervals.icu API key is left out: its owner enters it again."""
    path = folder / DB_NAME
    if not path.is_file():
        raise ValueError(f"No {DB_NAME} in {folder}")
    source = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    copied: list[Path] = []
    try:
        with library._lock:
            try:
                done = _import(source, library, folder / "rides", replace_profile, copied)
                library._db.commit()
            except BaseException:
                library._db.rollback()
                for f in copied:
                    f.unlink(missing_ok=True)
                raise
    except (sqlite3.DatabaseError, KeyError, TypeError, json.JSONDecodeError) as e:
        raise ValueError(f"Cannot read {path}: {e!r}") from e
    finally:
        source.close()
    return done


def _import(
    source: sqlite3.Connection,
    library: Storage,
    rides_dir: Path,
    replace_profile: bool,
    copied: list[Path],
) -> Imported:
    db, scope, done = library._db, library.scope, Imported()

    def add(table: str, row: dict) -> int:
        columns = ", ".join([*row, "user_id"])
        marks = ", ".join("?" * (len(row) + 1))
        cur = db.execute(f"INSERT INTO {table}({columns}) VALUES({marks})", (*row.values(), scope))
        return int(cur.lastrowid or 0)

    def merge(table: str, keys: tuple[str, ...], columns: tuple[str, ...]) -> dict[int, int]:
        """Add the rows the account does not have; their old id -> their id there."""
        ids = {}
        for r in _rows(source, table):
            where = " AND ".join(f"{k} IS ?" for k in (*keys, "user_id"))
            found = db.execute(
                f"SELECT id FROM {table} WHERE {where}", (*(r[k] for k in keys), scope)
            ).fetchone()
            if found:
                done.skipped += 1
                ids[r["id"]] = found[0]
            else:
                ids[r["id"]] = add(table, {c: r[c] for c in columns})
                setattr(done, table, getattr(done, table) + 1)
        return ids

    routes = merge("routes", ("name", "gpx"), ("name", "gpx", "summary", "created_at"))
    workouts = merge("workouts", ("name", "data"), ("name", "source", "data", "created_at"))

    for r in _rows(source, "rides"):
        # to the second: the same ride, however its time was written
        if db.execute(
            "SELECT 1 FROM rides WHERE substr(started_at, 1, 19)=? AND user_id IS ?",
            (r["started_at"][:19], scope),
        ).fetchone():
            done.skipped += 1
            continue
        fit_path = None
        # the name only: the stored path is the other computer's (maybe a Windows one)
        name = PureWindowsPath(r["fit_path"] or "").name
        fit = rides_dir / name
        if name.lower().endswith(".fit") and fit.is_file() and not fit.is_symlink():
            target = _free_name(library.rides_dir, name)
            copied.append(target)
            shutil.copyfile(fit, target)
            fit_path = str(target)
        else:
            done.without_fit += 1
        start = json.loads(r.get("start") or "null")
        if start:  # "ride again": the ids of the library entries have changed
            for key, ids in (("route_id", routes), ("workout_id", workouts)):
                if start.get(key) is not None:
                    start[key] = ids.get(start[key])  # None: deleted before the import
        columns = ("started_at", "mode", "name", "duration_s", "distance_m", "avg_power_w")
        columns += ("summary", "intervals_activity_id", "session_id")
        row = {c: r.get(c) for c in columns}
        add("rides", row | {"fit_path": fit_path, "start": start and json.dumps(start)})
        done.rides += 1

    done.profile = _import_profile(source, library, replace_profile)
    return done


def _import_profile(source: sqlite3.Connection, library: Storage, replace: bool) -> bool:
    theirs = source.execute("SELECT value FROM settings WHERE key='profile'").fetchone()
    key = library._profile_key
    mine = library._db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if theirs is None or (mine is not None and not replace):
        return False
    data = Profile.from_dict(json.loads(theirs["value"]), strict=False).to_dict()
    # the key: theirs is left out, the one entered online (stored encrypted) is kept
    data["intervals_api_key"] = json.loads(mine["value"]).get("intervals_api_key") if mine else ""
    data["intervals_api_key"] = data["intervals_api_key"] or ""
    library._db.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(data)),
    )
    return True
