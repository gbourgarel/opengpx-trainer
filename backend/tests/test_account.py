import io
import json
import zipfile

from .test_auth import PASSWORD, app, register, signed_in  # noqa: F401 (fixture)
from .test_isolation import GPX, ride_body


def test_export_holds_the_users_data_only(app):  # noqa: F811
    alice, bob = register(app, "alice"), register(app, "bob")
    alice.post("/api/routes/import", files={"file": ("a.gpx", GPX)}).raise_for_status()
    bob.put("/api/profile", json={"intervals_api_key": "s3cret"}).raise_for_status()
    bob.post("/api/rides", json=ride_body("c" * 32)).raise_for_status()

    r = bob.get("/api/account/export")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert json.loads(z.read("routes.json")) == []
    rides = json.loads(z.read("rides.json"))
    assert z.read(rides[0]["fit_file"]) and "fit_path" not in rides[0]
    assert b"s3cret" not in b"".join(z.read(n) for n in z.namelist())


def test_deleting_an_account_removes_its_data_and_nothing_else(app):  # noqa: F811
    alice, bob = register(app, "alice"), register(app, "bob")
    for c, sid in ((alice, "a"), (bob, "b")):
        c.post("/api/rides", json=ride_body(sid * 32)).raise_for_status()
    data = app.state.st.storage.data_dir

    r = bob.post("/api/account/delete", json={"password": "wrong password"})
    assert r.status_code == 403
    bob.post("/api/account/delete", json={"password": PASSWORD}).raise_for_status()
    assert signed_in(bob) is None and app.state.accounts.find("bob") is None
    assert len(list(data.glob("rides/**/*.fit"))) == 1
    assert len(alice.get("/api/rides").json()) == 1

    # the owner keeps theirs: it is the local app's data
    r = alice.post("/api/account/delete", json={"password": PASSWORD})
    assert r.status_code == 409 and signed_in(alice) == "alice"
