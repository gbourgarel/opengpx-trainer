import argparse
import logging
import os
import socket
import threading
import time
import webbrowser

import uvicorn

from . import version
from .envvars import PREFIX


def open_browser_when_up(host: str, port: int, timeout_s: float = 30.0) -> None:
    """Open the UI in the default browser once the server accepts connections."""
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((connect_host, port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.3)
    else:
        return
    webbrowser.open(f"http://{connect_host}:{port}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="OpenGPX Trainer: ride any GPX route or workout on a home trainer"
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {version() or 'unknown'}")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--reload", action="store_true")
    ap.add_argument(
        "--no-browser", action="store_true", help="do not open the UI in the browser at start"
    )
    ap.add_argument(
        "--simulator",
        action="store_true",
        help="offer the simulator (fake sensors) in the UI, for development or a demo",
    )
    ap.add_argument(
        "--browser-engine",
        action="store_true",
        help="run the ride and the Bluetooth sensors in the browser; this server only stores",
    )
    args = ap.parse_args()
    if args.browser_engine:
        os.environ[PREFIX + "BROWSER_ENGINE"] = "1"
    if args.simulator:  # read by the app (also in the --reload worker): same as the variable
        os.environ[PREFIX + "SIMULATOR"] = "1"
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    if not (args.no_browser or args.reload):
        threading.Thread(
            target=open_browser_when_up, args=(args.host, args.port), daemon=True
        ).start()
    uvicorn.run(
        "opengpx_trainer.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
