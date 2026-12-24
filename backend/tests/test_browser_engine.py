"""Server started with --browser-engine: the ride runs in the page, the server only stores."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from opengpx_trainer.app import create_app
from opengpx_trainer.storage import Storage

GPX = Path(__file__).resolve().parents[2] / "samples" / "sample_climb.gpx"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENGPX_TRAINER_BROWSER_ENGINE", "1")
    with TestClient(create_app(Storage(tmp_path))) as c:
        yield c


def ride(**changes) -> dict:
    """As posted by frontend/src/engine/local.ts."""
    identity = {"manufacturer": 89, "battery_level": 80, "product_name": "NEO"}
    sample = {
        "power_w": 200.0,
        "cadence_rpm": 90,
        "heart_rate_bpm": None,
        "speed_ms": 9.0,
        "altitude_m": 100.0,
        "lat": 45.0,
        "lon": 5.0,
        "grade": 0.01,
        "target_w": 200.0,
        "step_index": None,
        "lr_balance": 178,
        "rr_s": [0.5],
    }
    return {
        "session_id": "ab" * 16,
        "mode": "gpx",
        "name": "Climb",
        "started_at": "2026-12-20T10:00:00.000Z",
        "workout_name": None,
        "start": {"mode": "gpx", "workout_id": None, "route_id": 1, "reverse": False},
        "sensors": [
            {
                "role": "trainer",
                "transport": "ble",
                "device_number": None,
                "name": "NEO 2T",
                "identity": identity,
                "first_seen_s": 1.8e9,
            }
        ],
        "samples": [
            {**sample, "timestamp_s": 1.8e9 + i, "elapsed_s": i + 1.0, "distance_m": 9.0 * i}
            for i in range(60)
        ],
        **changes,
    }


def test_config_tells_the_engine(client, tmp_path, monkeypatch):
    assert client.get("/api/config").json()["engine"] == "browser"
    monkeypatch.delenv("OPENGPX_TRAINER_BROWSER_ENGINE")
    with TestClient(create_app(Storage(tmp_path / "other"))) as c:
        assert c.get("/api/config").json()["engine"] == "server"


def test_no_ride_nor_estimate_on_the_server(client):
    with GPX.open("rb") as f:
        rid = client.post("/api/routes/import", files={"file": ("climb.gpx", f)}).json()["id"]
    assert client.post("/api/devices/connect", json={"kind": "simulator"}).status_code == 404
    assert client.post("/api/session/start", json={"mode": "erg"}).status_code == 404
    assert client.get(f"/api/routes/{rid}/estimate").status_code == 404
    assert "estimate_s" not in client.get("/api/routes").json()[0]
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
    got = client.get(f"/api/routes/{rid}/gpx").json()
    assert got["gpx"] == GPX.read_text(encoding="utf-8") and got["name"]


def test_a_posted_ride_is_stored_once(client):
    with GPX.open("rb") as f:
        client.post("/api/routes/import", files={"file": ("climb.gpx", f)})
    first = client.post("/api/rides", json=ride())
    assert first.status_code == 200, first.text
    again = client.post("/api/rides", json=ride())
    assert again.json()["ride_id"] == first.json()["ride_id"]
    (r,) = client.get("/api/rides").json()
    assert (r["name"], r["duration_s"], r["avg_power_w"]) == ("Climb", 60, 200)
    assert client.get(f"/api/rides/{r['id']}/fit").content[8:12] == b".FIT"
    assert client.get("/api/rides/again").json()[0]["start"]["route_id"] == 1


@pytest.mark.parametrize(
    "changes", [{"samples": []}, {"session_id": "../../x"}, {"mode": "swim"}, {"start": {}}]
)
def test_an_invalid_ride_is_refused(client, changes):
    assert client.post("/api/rides", json=ride(**changes)).status_code == 422
    assert client.get("/api/rides").json() == []
