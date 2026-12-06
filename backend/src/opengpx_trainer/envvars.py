"""Environment variables of the app: ``OPENGPX_TRAINER_<NAME>``."""

from __future__ import annotations

import os

PREFIX = "OPENGPX_TRAINER_"


def env(name: str) -> str | None:
    """``OPENGPX_TRAINER_<name>``, else None (empty = unset)."""
    return os.environ.get(PREFIX + name) or None
