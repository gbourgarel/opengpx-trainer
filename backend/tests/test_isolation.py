"""Hosted version: nobody reaches the API without signing in, nor another user's data."""

import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from opengpx_trainer.app import ENGINE_PATHS, PUBLIC_PATHS

from .test_auth import app, register  # noqa: F401 (fixture)

GPX = """<?xml version="1.0"?><gpx version="1.1" creator="t"><trk><name>Alice's climb</name><trkseg>
<trkpt lat="45.000" lon="6.0"><ele>100</ele></trkpt>
<trkpt lat="45.010" lon="6.0"><ele>150</ele></trkpt>
</trkseg></trk></gpx>"""
ZWO = (
    "<workout_file><name>A</name><workout>"
    "<SteadyState Duration='60' Power='0.7'/></workout></workout_file>"
)


def ride_body(session_id: str) -> dict:
    return {
        "session_id": session_id,
        "mode": "erg",
        "name": "Ride",
        "started_at": "2026-12-24T10:00:00Z",
        "start": {"mode": "erg", "free_ride_w": 150},
        "samples": [
            {
                "timestamp_s": 1798106400 + i,
                "elapsed_s": i,
                "power_w": 150,
                "cadence_rpm": 90,
                "heart_rate_bpm": None,
                "speed_ms": 8,
                "distance_m": 8 * i,
            }
            for i in range(5)
        ],
    }


def test_every_api_route_needs_a_session(app):  # noqa: F811
    anonymous = TestClient(app)
    checked = 0
    for route in app.routes:
        if not isinstance(route, APIRoute) or route.path.startswith(PUBLIC_PATHS):
            continue
        url = re.sub(r"{\w+}", "1", route.path)
        for method in route.methods:
            r = anonymous.request(method, url)
            expected = 404 if url.startswith(ENGINE_PATHS) else 401
            assert r.status_code == expected, (method, url, r.status_code)
            checked += 1
    assert checked > 30
    for path in ("/docs", "/openapi.json"):
        assert anonymous.get(path).status_code == 404


def test_a_user_cannot_read_change_or_delete_anothers_data(app, tmp_path):  # noqa: F811
    alice, bob = register(app, "alice"), register(app, "bob")
    for c, who in ((alice, "a"), (bob, "b")):
        c.put("/api/profile", json={"ftp_w": 300 if who == "a" else 150}).raise_for_status()
    rid = alice.post("/api/routes/import", files={"file": ("a.gpx", GPX)}).json()["id"]
    wid = alice.post("/api/workouts/import", files={"file": ("a.zwo", ZWO)}).json()["id"]
    ride = alice.post("/api/rides", json=ride_body("a" * 32)).json()["ride_id"]

    assert bob.get("/api/profile").json()["ftp_w"] == 150
    for url in ("/api/routes", "/api/workouts", "/api/rides", "/api/rides/again"):
        assert bob.get(url).json() == [], url
    for url in (
        f"/api/routes/{rid}",
        f"/api/routes/{rid}/gpx",
        f"/api/routes/{rid}/weather",
        f"/api/workouts/{wid}",
        f"/api/rides/{ride}/fit",
    ):
        assert bob.get(url).status_code == 404, url
    assert bob.patch(f"/api/rides/{ride}", json={"name": "x"}).status_code == 404
    assert bob.put(f"/api/rides/{ride}/feedback", json={"rpe": 5}).status_code == 404
    assert bob.post(f"/api/rides/{ride}/upload").status_code == 404
    assert bob.delete(f"/api/rides/{ride}").status_code == 404
    bob.delete(f"/api/routes/{rid}")
    bob.delete(f"/api/workouts/{wid}")

    assert alice.get(f"/api/routes/{rid}").status_code == 200
    assert alice.get(f"/api/workouts/{wid}").status_code == 200
    assert alice.get(f"/api/rides/{ride}/fit").status_code == 200

    # the same ride id from both (it names the FIT file): two rides, two files
    mine = alice.get(f"/api/rides/{ride}/fit").content
    his = bob.post("/api/rides", json=ride_body("a" * 32)).json()["ride_id"]
    assert his != ride
    assert alice.get(f"/api/rides/{ride}/fit").content == mine
    assert len(list(app.state.st.storage.data_dir.glob("rides/**/*.fit"))) == 2
    assert "/" not in alice.get("/api/rides").json()[0]["fit_path"]


@pytest.mark.parametrize("path", ["/api/session/start", "/api/devices/connect", "/api/simulator"])
def test_the_server_engine_is_closed_even_to_users(app, path):  # noqa: F811
    assert register(app, "alice").post(path, json={}).status_code == 404


def test_a_ride_is_not_stored_under_another_account(app):  # noqa: F811
    register(app, "alice")
    bob = register(app, "bob")
    alice_id = app.state.accounts.find("alice").id
    r = bob.post("/api/rides", json=ride_body("b" * 32) | {"user_id": alice_id})
    assert r.status_code == 409
    assert bob.get("/api/rides").json() == []
