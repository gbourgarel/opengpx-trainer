"""Crash-safe checkpoint of the ride in progress (roadmap: ride robustness)."""

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from opengpx_trainer.app import create_app
from opengpx_trainer.checkpoint import RideCheckpoint, load_checkpoint
from opengpx_trainer.recording import Recorder, Sample
from opengpx_trainer.storage import Storage
from tests.test_app import start_erg

HEADER = {
    "session_id": "abcdef123456",
    "mode": "erg",
    "name": "Sweet spot",
    "started_at": "2026-11-03T08:00:00+00:00",
}


def samples(n, t0=1.8e9):
    return [
        Sample(t0 + i, float(i), 200.0, 90.0, 140.0, 9.0, 9.0 * i, target_w=210.0) for i in range(n)
    ]


def test_appends_every_interval_and_holds_back_the_open_second(tmp_path):
    cp = RideCheckpoint(tmp_path / "r.jsonl", every_s=30)
    s = samples(10)
    cp.update(HEADER, s[:5], now=0.0)
    header, got, _ = load_checkpoint(cp.path)
    assert header["name"] == "Sweet spot"
    assert got == s[:4]  # the last sample may still be replaced by a later tick
    cp.update(HEADER, s, now=10.0)  # too early: nothing written
    assert len(load_checkpoint(cp.path)[1]) == 4
    cp.update(HEADER, s, now=31.0)
    assert load_checkpoint(cp.path)[1] == s[:9]
    cp.update(HEADER, s, now=32.0, final=True)
    assert load_checkpoint(cp.path)[1] == s  # header written once, no duplicates
    cp.discard()
    assert not cp.path.exists()


def test_line_cut_short_by_a_crash_is_ignored(tmp_path):
    cp = RideCheckpoint(tmp_path / "r.jsonl")
    cp.update(HEADER, samples(5), now=0.0, final=True)
    with open(cp.path, "a") as f:
        f.write('{"timestamp_s": 1800000005.0, "elaps')
    assert len(load_checkpoint(cp.path)[1]) == 5


def test_unfinished_ride_is_saved_to_history_at_startup(tmp_path):
    storage = Storage(tmp_path)
    cp = RideCheckpoint(storage.checkpoints_dir / "abcdef123456.jsonl")
    cp.update(HEADER, samples(120), now=0.0, final=True)
    (storage.checkpoints_dir / "junk.jsonl").write_text("not json\n")
    storage.close()

    with TestClient(create_app(Storage(tmp_path))) as c:
        rides = c.get("/api/rides").json()
    assert len(rides) == 1
    r = rides[0]
    assert r["name"] == "Sweet spot (recovered)" and r["mode"] == "erg"
    assert r["duration_s"] == 119 and r["avg_power_w"] == 200
    assert dt.datetime.fromisoformat(r["started_at"]).hour == 8
    left = sorted(p.name for p in (tmp_path / "checkpoints").iterdir())
    assert left == ["junk.bad"]  # the recovered file is gone, the unreadable one set aside


def _ride_with_samples(c):
    start_erg(c)
    s = c.st.session
    with c.st.session_lock:
        s.started_at = dt.datetime.now(dt.UTC)
        for smp in samples(60):
            s.recorder.add(smp)
        s.checkpoint_now(0.0, final=True)
    assert s.checkpoint.path.exists()
    return s


def test_checkpoint_removed_once_the_ride_is_saved(tmp_path):
    with TestClient(create_app(Storage(tmp_path))) as c:
        c.st = c.app.state.st
        s = _ride_with_samples(c)
        assert c.post("/api/session/stop").json()["saved"]["ride_id"]
        assert not s.checkpoint.path.exists()


def test_crash_between_save_and_checkpoint_removal_records_the_ride_once(tmp_path, monkeypatch):
    """KNOWN_ISSUES #19: the checkpoint is removed after the FIT file and the DB row; a crash
    in between brought the ride back as "(recovered)" next to the saved one."""
    monkeypatch.setattr(RideCheckpoint, "discard", lambda self: None)  # "crash" before it
    with TestClient(create_app(Storage(tmp_path))) as c:
        c.st = c.app.state.st
        s = _ride_with_samples(c)
        rid = c.post("/api/session/stop").json()["saved"]["ride_id"]
    assert s.checkpoint.path.exists()
    monkeypatch.undo()

    with TestClient(create_app(Storage(tmp_path))) as c:  # next startup
        rides = c.get("/api/rides").json()
    assert [r["id"] for r in rides] == [rid] and "(recovered)" not in rides[0]["name"]
    assert not s.checkpoint.path.exists()


def test_rides_table_from_before_session_ids_is_migrated(tmp_path):
    import sqlite3

    db = sqlite3.connect(tmp_path / "opengpx-trainer.db")
    db.execute(
        "CREATE TABLE rides (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, "
        "mode TEXT NOT NULL, name TEXT NOT NULL, duration_s REAL, distance_m REAL, "
        "avg_power_w REAL, fit_path TEXT, summary TEXT, intervals_activity_id TEXT)"
    )
    db.execute("INSERT INTO rides(started_at, mode, name) VALUES('2026-11-01', 'erg', 'Old')")
    db.commit()
    db.close()
    s = Storage(tmp_path)
    assert s.list_rides()[0]["name"] == "Old" and s.list_rides()[0]["session_id"] is None
    rid = s.add_ride("2026-11-14", "gpx", "New", {}, "x.fit", "abc")
    assert s.ride_for_session("abc")["id"] == rid


def test_checkpoint_removed_when_the_ride_is_discarded(tmp_path):
    with TestClient(create_app(Storage(tmp_path))) as c:
        c.st = c.app.state.st
        s = _ride_with_samples(c)
        assert c.post("/api/session/stop?save=false").json()["saved"] is None
        assert not s.checkpoint.path.exists()
        assert c.get("/api/rides").json() == []


def test_recovered_ride_keeps_its_sensors_in_the_fit(tmp_path):
    from fit_tool.fit_file import FitFile
    from fit_tool.profile.messages.device_info_message import DeviceInfoMessage

    from opengpx_trainer.ant.profiles import SensorIdentity
    from opengpx_trainer.recording import Recorder

    storage = Storage(tmp_path)
    cp = RideCheckpoint(storage.checkpoints_dir / "abcdef123456.jsonl", every_s=30)
    rec = Recorder()
    strap = SensorIdentity()
    rec.sensor_seen("heart_rate", "ble", None, "Polar H10 1234", strap, 1.8e9)
    s = samples(120)
    cp.update(HEADER, s[:60], now=0.0, sensors=rec.sensors)
    strap.manufacturer = 123  # heard later in the ride: written with the next samples
    rec.sensor_seen("trainer", "ant", 40688, None, SensorIdentity(manufacturer=89), 1.8e9 + 30)
    cp.update(HEADER, s, now=31.0, sensors=rec.sensors)
    cp.update(HEADER, s, now=62.0, final=True, sensors=rec.sensors)  # unchanged: not repeated
    assert cp.path.read_text().count('"type": "sensors"') == 2
    _, got, sensors = load_checkpoint(cp.path)
    assert got == s
    assert [(u.role, u.identity.manufacturer) for u in sensors] == [
        ("heart_rate", 123),
        ("trainer", 89),
    ]
    storage.close()

    with TestClient(create_app(Storage(tmp_path))) as c:
        fit = c.get(f"/api/rides/{c.get('/api/rides').json()[0]['id']}/fit").content
    path = tmp_path / "r.fit"
    path.write_bytes(fit)
    infos = [
        r.message
        for r in FitFile.from_file(str(path)).records
        if isinstance(r.message, DeviceInfoMessage)
    ]
    assert [(m.product_name, m.manufacturer) for m in infos[1:]] == [
        ("Polar H10 1234", 123),
        (None, 89),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"cadence_rpm": 602.0},
        {"power_w": 70000.0},
        {"power_w": -5.0},
        {"heart_rate_bpm": 300.0},
        {"power_w": float("nan")},
    ],
)
def test_one_absurd_value_does_not_lose_the_ride(tmp_path, bad):
    """KNOWN_ISSUES #49: a value its FIT field cannot hold made the whole file fail."""
    ride = samples(60)
    for k, v in bad.items():
        setattr(ride[30], k, v)
    added = Recorder()
    for s in ride:
        added.add(s)
    for rec in (added, Recorder.from_samples(ride)):
        assert rec.write_fit(tmp_path / "r.fit").stat().st_size > 0
        assert len(rec.samples) == 60 and rec.summary()["max_power_w"] < 1000
