import argparse
import copy
import logging
import os
import socket
import threading
import time
import webbrowser
from pathlib import Path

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


def log_config() -> dict:
    """uvicorn's logging configuration with the time on each line (requests included)."""
    config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    for formatter in config["formatters"].values():
        formatter["fmt"] = "%(asctime)s " + formatter["fmt"]
    return config


def administer(args: argparse.Namespace) -> None:
    """The account commands, on the data directory of the server (running or not)."""
    from .account import delete_user
    from .auth import INVITE_S, Accounts
    from .importer import import_data
    from .storage import Storage

    storage = Storage()
    try:
        accounts = Accounts(storage)
        if args.command == "users":
            for u in accounts.users():
                print(f"{u.name}{' (owner)' if u.is_owner else ''}")
            return
        if args.command == "import":
            user = accounts.find(args.name)
            if user is None:
                raise SystemExit(f"No user named {args.name}")
            library = storage.for_user(user.scope)
            try:
                done = import_data(library, Path(args.folder).expanduser(), args.profile)
            except ValueError as e:
                raise SystemExit(str(e)) from e
            print(done)
            return
        if args.command == "delete-user":
            user = accounts.find(args.name)
            if user is None:
                raise SystemExit(f"No user named {args.name}")
            if input(f"Delete {user.name} and all their data? Type the name: ") != user.name:
                raise SystemExit("Nothing deleted")
            try:
                delete_user(accounts, user)
            except ValueError as e:
                raise SystemExit(str(e)) from e
            print("Deleted")
            return
        user_id = None
        if args.command == "reset-password":
            user = accounts.find(args.name)
            if user is None:
                raise SystemExit(f"No user named {args.name}")
            user_id = user.id
        elif not accounts.users():
            print("No account yet: the one made with this link is the owner's, with the")
            print("library, history and profile already there.")
        token = accounts.create_invite(user_id)
        # after "#": never sent to a server, so not in its logs
        print(f"{args.url.rstrip('/')}/#invite={token}")
        print(f"Usable once, within {INVITE_S // 86400} days.")
    finally:
        storage.close()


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
    ap.add_argument(
        "--accounts",
        action="store_true",
        help="hosted version: sign-in with accounts made by invitation (implies --browser-engine)",
    )
    commands = ap.add_subparsers(dest="command", title="account administration (--accounts)")
    invite = commands.add_parser("invite", help="make an invitation link for a new account")
    reset = commands.add_parser("reset-password", help="make a link to set a new password")
    reset.add_argument("name")
    for p in (invite, reset):
        p.add_argument("--url", default="http://localhost:8000", help="address of the app")
    commands.add_parser("users", help="list the accounts")
    delete = commands.add_parser("delete-user", help="delete an account and all its data")
    delete.add_argument("name")
    take = commands.add_parser(
        "import", help="add the history and library of a local install to an account"
    )
    take.add_argument("name")
    take.add_argument("folder", help="their data folder (.opengpx-trainer), unzipped")
    take.add_argument(
        "--profile", action="store_true", help="also replace a profile already filled in"
    )
    save = commands.add_parser("backup", help="copy the data into a dated folder")
    save.add_argument("destination")
    args = ap.parse_args()
    if args.command == "backup":
        from .backup import backup
        from .storage import default_data_dir

        try:
            print(backup(default_data_dir(), Path(args.destination).expanduser()))
        except (OSError, ValueError) as e:
            raise SystemExit(str(e)) from e
        return
    if args.command:
        administer(args)
        return
    if args.accounts:
        os.environ[PREFIX + "ACCOUNTS"] = "1"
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
        log_config=log_config(),
    )


if __name__ == "__main__":
    main()
