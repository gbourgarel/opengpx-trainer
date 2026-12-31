"""Server started with --browser-engine: the ride runs in the page, the server only stores."""

from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fit_tool.fit_file import FitFile
from fit_tool.profile.messages.activity_message import ActivityMessage
from starlette.websockets import WebSocketDisconnect

from opengpx_trainer.app import create_app
from opengpx_trainer.recording import FIT_EPOCH_S
from opengpx_trainer.storage import Storage
from opengpx_trainer.workouts.intervals_icu import IntervalsIcuClient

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
    # the bytes, not read_text(): it would turn the CRLF of a Windows checkout into LF
    assert got["gpx"] == GPX.read_bytes().decode("utf-8") and got["name"]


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


@pytest.mark.parametrize("offset", [None, -5 * 3600, 19800])
def test_the_fit_has_the_local_time_of_the_rider(client, offset):
    """KNOWN_ISSUES #56: it had the server's."""
    r = client.post("/api/rides", json=ride(utc_offset_s=offset)).json()
    path = Path(client.get("/api/rides").json()[0]["fit_path"])
    assert r["ride_id"] and path.exists()
    (activity,) = [
        m.message
        for m in FitFile.from_file(str(path)).records
        if isinstance(m.message, ActivityMessage)
    ]
    end = 1.8e9 + 59
    if offset is None:  # an older page: the server's local time
        offset = datetime.fromtimestamp(end).astimezone().utcoffset().total_seconds()
    assert activity.local_timestamp + FIT_EPOCH_S == end + offset


def test_planned_workouts_are_those_of_the_user_s_date(client, monkeypatch):
    asked = []

    async def planned(self, oldest, newest):
        asked.append((str(oldest), str(newest)))
        return []

    monkeypatch.setattr(IntervalsIcuClient, "planned_workouts", planned)
    client.put("/api/profile", json={"intervals_api_key": "k", "intervals_athlete_id": "i1"})
    assert client.get("/api/intervals/planned?today=2026-12-31").status_code == 200
    assert asked == [("2026-12-30", "2027-01-07")]
