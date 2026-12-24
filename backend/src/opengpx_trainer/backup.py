"""A copy of the data directory, safe to take while the server runs."""

from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
from pathlib import Path

from .secretbox import KEY_NAME
from .storage import DB_NAME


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
    finally:
        source.close()
        copy.close()
    if (data_dir / "rides").is_dir():
        shutil.copytree(data_dir / "rides", out / "rides")
    if (data_dir / KEY_NAME).is_file():
        shutil.copy2(data_dir / KEY_NAME, out / KEY_NAME)
    return out
