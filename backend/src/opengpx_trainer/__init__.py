"""OpenGPX Trainer: ride any GPX route or workout on a home trainer."""

import importlib.metadata


def version() -> str | None:
    """The installed version ("1.0.2"), None when the package is not installed."""
    try:
        return importlib.metadata.version("opengpx-trainer")
    except importlib.metadata.PackageNotFoundError:
        return None
