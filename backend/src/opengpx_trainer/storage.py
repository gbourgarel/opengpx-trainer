"""SQLite persistence: settings/profile, imported workouts, routes and ride history."""

from __future__ import annotations

import copy
import json
import logging
import shutil
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from .envvars import env
from .profile import Profile, ProfileError
from .secretbox import PREFIX, SecretBox

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    source TEXT,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    gpx TEXT NOT NULL,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    mode TEXT NOT NULL,
    name TEXT NOT NULL,
    duration_s REAL,
    distance_m REAL,
    avg_power_w REAL,
    fit_path TEXT,
    summary TEXT,
    intervals_activity_id TEXT
);
-- accounts (--accounts, see auth.py); unused by the local app
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused: the data of a user is keyed by it
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password TEXT NOT NULL,
    is_owner INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER,  -- set: a password reset link for that account
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at REAL NOT NULL
);
"""


DATA_DIR_NAME = ".opengpx-trainer"
DB_NAME = "opengpx-trainer.db"


def default_data_dir(home: Path | None = None) -> Path:
    """``OPENGPX_TRAINER_DATA``, else ``~/.opengpx-trainer``."""
    custom = env("DATA")
    if custom:
        return Path(custom)
    return (home or Path.home()) / DATA_DIR_NAME


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Storage:
    """The library, the history and the profile of one user.

    ``scope`` is the ``user_id`` of the rows seen and written: None for the local app and for
    the owner (the first account), whose data is the one of the local app; see ``for_user``.
    """

    scope: int | None = None

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir or default_data_dir())
        self.rides_dir = self.data_dir / "rides"
        self.rides_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoints_dir = self.data_dir / "checkpoints"  # rides in progress (crash-safe)
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.secrets = SecretBox(self.data_dir)
        self._db = sqlite3.connect(self.data_dir / DB_NAME, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._migrate()
        self._relocate_fit_files()
        self._db.commit()

    def _migrate(self) -> None:
        """Columns added after the first release (CREATE TABLE IF NOT EXISTS does not add
        them to an existing database)."""
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(rides)")}
        if "session_id" not in cols:
            # the ride session a row comes from: a checkpoint of a ride already saved (crash
            # between the save and the checkpoint removal) is then not saved twice
            self._db.execute("ALTER TABLE rides ADD COLUMN session_id TEXT")
        if "start" not in cols:
            # how the ride was started (JSON, the start request's fields), to ride it again;
            # rides saved before 2026-12-06 have none
            self._db.execute("ALTER TABLE rides ADD COLUMN start TEXT")
        for table in ("workouts", "routes", "rides"):
            cols = {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}
            if "user_id" not in cols:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER")

    def for_user(self, scope: int | None) -> Storage:
        """The same database seen by one user (shared connection and lock)."""
        if scope is None:
            return self
        view = copy.copy(self)
        view.scope = scope
        view.rides_dir = self.rides_dir / str(scope)  # FIT names come from the client
        view.rides_dir.mkdir(exist_ok=True)
        return view

    def delete_all(self) -> None:
        """Every row and FIT file of this user (see ``for_user``; never the owner's)."""
        if self.scope is None:
            raise ValueError("The owner's data is not deleted this way")
        with self._lock:
            for table in ("workouts", "routes", "rides"):
                self._db.execute(f"DELETE FROM {table} WHERE user_id=?", (self.scope,))
            self._db.execute("DELETE FROM settings WHERE key=?", (self._profile_key,))
            self._db.commit()
        shutil.rmtree(self.rides_dir, ignore_errors=True)

    def _relocate_fit_files(self) -> None:
        """Rides store the absolute path of their FIT file: after the data directory was moved
        (moved by hand), point the rows whose file is gone to the file of the
        same name in ``rides/``, when there is one."""
        rows = self._db.execute(
            "SELECT id, fit_path, user_id FROM rides WHERE fit_path IS NOT NULL"
        )
        for r in rows.fetchall():
            old = Path(r["fit_path"])
            folder = self.rides_dir if r["user_id"] is None else self.rides_dir / str(r["user_id"])
            moved = folder / old.name
            if not old.exists() and moved.is_file():
                self._db.execute("UPDATE rides SET fit_path=? WHERE id=?", (str(moved), r["id"]))

    def close(self) -> None:
        self._db.close()

    # One connection shared by the threads (threadpool endpoints, FIT save): every statement
    # runs, and its rows are fetched, under the lock; a cursor never leaves it.
    def _exec(self, sql: str, args: tuple = ()) -> int | None:
        """Run a statement that changes the database; the id of the row inserted, if any."""
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur.lastrowid

    def _query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _query_one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    # -- profile ------------------------------------------------------------------------
    @property
    def _profile_key(self) -> str:
        return "profile" if self.scope is None else f"profile:{self.scope}"

    def load_profile(self) -> Profile:
        row = self._query_one("SELECT value FROM settings WHERE key=?", (self._profile_key,))
        if not row:
            return Profile()
        data = json.loads(row["value"])
        if data.get("intervals_api_key"):
            data["intervals_api_key"] = self.secrets.decrypt(data["intervals_api_key"])
        try:
            return Profile.from_dict(data)
        except ProfileError as e:
            # never refuse to start because of a bad stored value: fall back to defaults
            log.warning("Stored profile has invalid fields, using defaults for: %s", e)
            return Profile.from_dict(data, strict=False)

    def save_profile(self, p: Profile) -> None:
        data = p.to_dict()
        if data["intervals_api_key"]:
            data["intervals_api_key"] = self.secrets.encrypt(data["intervals_api_key"])
        self._exec(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (self._profile_key, json.dumps(data)),
        )

    def encrypt_api_keys(self) -> None:
        """Encrypt the intervals.icu keys still stored in clear (all users)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT key, value FROM settings WHERE key='profile' OR key LIKE 'profile:%'"
            ).fetchall()
            for r in rows:
                data = json.loads(r["value"])
                api_key = data.get("intervals_api_key")
                if api_key and not api_key.startswith(PREFIX):
                    data["intervals_api_key"] = self.secrets.encrypt(api_key)
                    self._db.execute(
                        "UPDATE settings SET value=? WHERE key=?", (json.dumps(data), r["key"])
                    )
            self._db.commit()

    # -- workouts -----------------------------------------------------------------------
    def add_workout(self, data: dict) -> int:
        rid = self._exec(
            "INSERT INTO workouts(name, source, data, created_at, user_id) VALUES(?,?,?,?,?)",
            (data["name"], data.get("source", ""), json.dumps(data), _now(), self.scope),
        )
        return int(rid or 0)

    def list_workouts(self) -> list[dict]:
        rows = self._query(
            "SELECT id, data, created_at FROM workouts WHERE user_id IS ? ORDER BY id DESC",
            (self.scope,),
        )
        out = []
        for r in rows:
            d = json.loads(r["data"])
            out.append({"id": r["id"], "created_at": r["created_at"], **d})
        return out

    def get_workout(self, wid: int) -> dict | None:
        r = self._query_one(
            "SELECT data FROM workouts WHERE id=? AND user_id IS ?", (wid, self.scope)
        )
        return json.loads(r["data"]) if r else None

    def delete_workout(self, wid: int) -> None:
        self._exec("DELETE FROM workouts WHERE id=? AND user_id IS ?", (wid, self.scope))

    # -- routes -------------------------------------------------------------------------
    def add_route(self, name: str, gpx: str, summary: dict) -> int:
        rid = self._exec(
            "INSERT INTO routes(name, gpx, summary, created_at, user_id) VALUES(?,?,?,?,?)",
            (name, gpx, json.dumps(summary), _now(), self.scope),
        )
        return int(rid or 0)

    def list_routes(self) -> list[dict]:
        rows = self._query(
            "SELECT id, name, summary, created_at FROM routes WHERE user_id IS ? ORDER BY id DESC",
            (self.scope,),
        )
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "created_at": r["created_at"],
                **json.loads(r["summary"]),
            }
            for r in rows
        ]

    def get_route_gpx(self, rid: int) -> str | None:
        r = self._query_one("SELECT gpx FROM routes WHERE id=? AND user_id IS ?", (rid, self.scope))
        return r["gpx"] if r else None

    def get_route(self, rid: int) -> tuple[str, str] | None:
        """Name (in the library) and GPX file of a route."""
        r = self._query_one(
            "SELECT name, gpx FROM routes WHERE id=? AND user_id IS ?", (rid, self.scope)
        )
        return (r["name"], r["gpx"]) if r else None

    def delete_route(self, rid: int) -> None:
        self._exec("DELETE FROM routes WHERE id=? AND user_id IS ?", (rid, self.scope))

    # -- rides --------------------------------------------------------------------------
    def add_ride(
        self,
        started_at: str,
        mode: str,
        name: str,
        summary: dict,
        fit_path: str,
        session_id: str | None = None,
        start: dict | None = None,
    ) -> int:
        rid = self._exec(
            "INSERT INTO rides(started_at, mode, name, duration_s, distance_m, avg_power_w, "
            "fit_path, summary, session_id, start, user_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                started_at,
                mode,
                name,
                summary.get("duration_s"),
                summary.get("distance_m"),
                summary.get("avg_power_w"),
                fit_path,
                json.dumps(summary),
                session_id,
                None if start is None else json.dumps(start),
                self.scope,
            ),
        )
        return int(rid or 0)

    def ride_again(self, limit: int = 5) -> list[dict]:
        """The last distinct workout / route rides (same workout, route and direction = same
        ride), newest first, whose workout and route are still in the library: each with its
        ``start`` request, the current names and the date and duration of its last ride.
        Free rides are left out (the Ride tab starts them anyway)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT started_at, duration_s, start FROM rides "
                "WHERE start IS NOT NULL AND user_id IS ? ORDER BY started_at DESC, id DESC",
                (self.scope,),
            ).fetchall()
            mine = (self.scope,)
            workouts = dict(
                self._db.execute("SELECT id, name FROM workouts WHERE user_id IS ?", mine)
            )
            routes = dict(self._db.execute("SELECT id, name FROM routes WHERE user_id IS ?", mine))
        out: list[dict] = []
        seen: set[tuple] = set()
        for r in rows:
            start = json.loads(r["start"])
            wid, rid = start.get("workout_id"), start.get("route_id")
            key = (wid, rid, bool(start.get("reverse")))
            if key in seen or (wid is None and rid is None):
                continue
            seen.add(key)
            if (wid is not None and wid not in workouts) or (rid is not None and rid not in routes):
                continue  # deleted since
            out.append(
                {
                    "start": start,
                    "route_name": routes.get(rid),
                    "workout_name": workouts.get(wid),
                    "last_started_at": r["started_at"],
                    "last_duration_s": r["duration_s"],
                }
            )
            if len(out) >= limit:
                break
        return out

    def ride_for_session(self, session_id: str) -> dict | None:
        r = self._query_one(
            "SELECT * FROM rides WHERE session_id=? AND user_id IS ?", (session_id, self.scope)
        )
        return dict(r) if r else None

    def list_rides(self) -> list[dict]:
        rows = self._query(
            "SELECT * FROM rides WHERE user_id IS ? ORDER BY started_at DESC, id DESC",
            (self.scope,),
        )
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = json.loads(d["summary"] or "{}")
            out.append(d)
        return out

    def get_ride(self, ride_id: int) -> dict | None:
        r = self._query_one(
            "SELECT * FROM rides WHERE id=? AND user_id IS ?", (ride_id, self.scope)
        )
        return dict(r) if r else None

    def set_ride_feedback(
        self,
        ride_id: int,
        rpe: int | None,
        feel: int | None,
        carbs_g: int | None = None,
        water_ml: int | None = None,
    ) -> None:
        """What the rider told after a ride (RPE, feel, carbohydrates, water), kept in its
        summary (shown with the history)."""
        with self._lock:  # read-modify-write: no other change of the summary in between
            r = self._db.execute(
                "SELECT summary FROM rides WHERE id=? AND user_id IS ?", (ride_id, self.scope)
            ).fetchone()
            if r is None:
                return
            summary = json.loads(r["summary"] or "{}")
            summary.update(rpe=rpe, feel=feel, carbs_g=carbs_g, water_ml=water_ml)
            self._db.execute(
                "UPDATE rides SET summary=? WHERE id=?", (json.dumps(summary), ride_id)
            )
            self._db.commit()

    def delete_ride(self, ride_id: int) -> bool:
        """Remove a ride from the history and its FIT file (when it is in ``rides/``; a path
        elsewhere is left alone). False when there is no such ride."""
        r = self.get_ride(ride_id)
        if r is None:
            return False
        self._exec("DELETE FROM rides WHERE id=? AND user_id IS ?", (ride_id, self.scope))
        if r["fit_path"]:
            fit = Path(r["fit_path"])
            if fit.resolve().parent == self.rides_dir.resolve():
                fit.unlink(missing_ok=True)
        return True

    def rename_ride(self, ride_id: int, name: str) -> bool:
        """Rename a ride in the history (the FIT file keeps its path); False if unknown."""
        with self._lock:
            cur = self._db.execute(
                "UPDATE rides SET name=? WHERE id=? AND user_id IS ?", (name, ride_id, self.scope)
            )
            self._db.commit()
            return cur.rowcount > 0

    def set_ride_intervals_id(self, ride_id: int, activity_id: str) -> None:
        self._exec(
            "UPDATE rides SET intervals_activity_id=? WHERE id=? AND user_id IS ?",
            (activity_id, ride_id, self.scope),
        )
