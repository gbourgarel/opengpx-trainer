"""Encryption of the secrets stored in the database (intervals.icu API keys).

The key is outside the database: ``secret.key`` in the data directory, created when accounts
are first used (``create``). Without it (the local app) values are stored as before.
"""

from __future__ import annotations

import contextlib
import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)

KEY_NAME = "secret.key"
PREFIX = "enc:"


class SecretBox:
    def __init__(self, data_dir: Path):
        self.path = data_dir / KEY_NAME

    def create(self) -> None:
        """Make the key if there is none (readable by its owner only)."""
        with contextlib.suppress(FileExistsError):
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())

    def _fernet(self) -> Fernet | None:
        return Fernet(self.path.read_bytes()) if self.path.exists() else None

    def encrypt(self, value: str) -> str:
        f = self._fernet()
        return value if f is None else PREFIX + f.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        """The stored value in clear; empty when its key is lost (to be entered again)."""
        if not value.startswith(PREFIX):
            return value
        f = self._fernet()
        if f is not None:
            with contextlib.suppress(InvalidToken):
                return f.decrypt(value[len(PREFIX) :].encode()).decode()
        log.warning("A stored secret cannot be decrypted: %s is missing or changed", self.path)
        return ""
