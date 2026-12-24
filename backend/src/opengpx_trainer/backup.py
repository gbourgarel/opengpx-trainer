"""A copy of the data directory, safe to take while the server runs."""

from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
from pathlib import Path

from .secretbox import KEY_NAME
from .storage import DB_NAME


def _point_to_copies(db: sqlite3.Connection, rides: Path, copies: Path) -> None:
    """The database holds the paths of the FIT files: used where it is, the copy must not read
    nor change the originals."""
    tables = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rides'")
    if not tables.fetchone():
        return
    rows = db.execute("SELECT id, fit_path FROM rides WHERE fit_path IS NOT NULL").fetchall()
    for ride_id, fit_path in rows:
        path = Path(fit_path).resolve()
        if path.is_relative_to(rides.resolve()):
            new = str(copies.resolve() / path.relative_to(rides.resolve()))
            db.execute("UPDATE rides SET fit_path=? WHERE id=?", (new, ride_id))
    db.commit()


def backup(data_dir: Path, destination: Path) -> Path:
    """Copy the database, the FIT files and the secret key into a new dated folder of
    ``destination`` (readable by its owner only), and return it."""
    if not (data_dir / DB_NAME).is_file():
        raise ValueError(f"No database in {data_dir}")
    out = destination / f"opengpx-trainer-{dt.datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, mode=0o700)
    source, copy = sqlite3.connect(data_dir / DB_NAME), sqlite3.connect(out / DB_NAME)
    try:
        source.backup(copy)  # consistent, unlike copying the file
        _point_to_copies(copy, data_dir / "rides", out / "rides")
    finally:
        source.close()
        copy.close()
    if (data_dir / "rides").is_dir():
        shutil.copytree(data_dir / "rides", out / "rides")
    if (data_dir / KEY_NAME).is_file():
        shutil.copy2(data_dir / KEY_NAME, out / KEY_NAME)
    return out
