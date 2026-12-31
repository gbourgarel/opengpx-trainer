"""What a user of the hosted version can do with their account: take their data, delete it."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from .auth import Accounts, User
from .storage import Storage


def export_zip(library: Storage) -> bytes:
    """Everything stored for this user: profile (without the API key), library, history, FIT."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:

        def add_json(name: str, data) -> None:
            z.writestr(name, json.dumps(data, indent=2, ensure_ascii=False))

        add_json("profile.json", library.load_profile().to_dict(redact_secrets=True))
        add_json("workouts.json", library.list_workouts())
        for r in library.list_routes():
            z.writestr(f"routes/{r['id']}.gpx", library.get_route_gpx(r["id"]) or "")
        add_json("routes.json", library.list_routes())
        rides = library.list_rides()
        for r in rides:
            path = Path(r.pop("fit_path") or "")
            r.pop("user_id", None)
            if path.is_file():
                r["fit_file"] = f"rides/{r['id']}.fit"
                z.write(path, r["fit_file"])
        add_json("rides.json", rides)
    return out.getvalue()


def delete_user(accounts: Accounts, user: User) -> None:
    """Remove a user, their sessions and all their data. Not the owner: their data is the
    local app's."""
    if user.is_owner:
        raise ValueError("The owner account cannot be deleted")
    accounts.storage.for_user(user.id).delete_all()
    accounts.remove(user.id)
