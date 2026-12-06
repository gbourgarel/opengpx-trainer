import threading
import time

import pytest

from opengpx_trainer.ant import profiles as pf
from opengpx_trainer.ant.hub import SensorHub
from opengpx_trainer.profile import Profile
from opengpx_trainer.recording import Recorder, Sample
from opengpx_trainer.session import PowerMatch, RideSession, choose_power
from opengpx_trainer.workouts.model import Step, Workout


def test_target_power_page():
    assert pf.encode_target_power(250) == [0x31, 255, 255, 255, 255, 255, 0xE8, 0x03]


def test_track_resistance_page():
    d = pf.encode_track_resistance(0.05, 0.004)
    raw = d[5] | (d[6] << 8)
    assert raw == 20500  # (5 % + 200 %) / 0.01 %
    assert d[7] == 80


def test_user_config_page():
    d = pf.encode_user_configuration(75.0, 8.5, 0.672)
    assert d[1] | (d[2] << 8) == 7500
    assert (d[4] >> 4) | (d[5] << 4) == 170  # 8.5 kg / 0.05
    assert d[6] == 67 and d[4] & 0x0F == 2


def test_decode_fec_trainer_page():
    # event 7, cadence 90, acc power 1000, inst power 0x123 = 291 W, state in_use (3)
    msg = pf.decode_fec([0x19, 7, 90, 0xE8, 0x03, 0x23, 0x01, 0x30])
    assert msg.cadence_rpm == 90 and msg.instantaneous_power_w == 291
    assert msg.fe_state == "in_use"


def test_event_averaged_power_with_rollover():
    e = pf.EventAveragedPower(65536)
    e.update(254, 65000, 200)
    assert e.update(2, (65000 + 4 * 250) % 65536, 0) == pytest.approx(250)


class FakeHub(SensorHub):
    def __init__(self):
        super().__init__()
        self.targets = []

    def start(self): ...
    def stop(self): ...

    def set_target_power(self, w):
        self.targets.append(w)

    def set_basic_resistance(self, p):
        self.targets.append(("res", p))

    def set_slope(self, g):
        self.targets.append(("slope", g))

    def set_user_configuration(self, *a): ...

    def feed(self, trainer=None, pm=None, cad=90, hr=140):
        with self._lock:
            if trainer is not None:
                self._seen("trainer")
                self._s.trainer_power.set(trainer)
                self._s.trainer_cadence.set(cad)
            if pm is not None:
                self._seen("power_meter")
                self._s.pm_power.set(pm)
                self._s.pm_cadence.set(cad)
            self._seen("heart_rate")
            self._s.heart_rate.set(hr)


def test_lost_sensors_only_for_sensors_seen_during_the_ride():
    from types import SimpleNamespace

    from opengpx_trainer.session import LostSensors

    def r(trainer, pm, hr):
        return SimpleNamespace(
            trainer_connected=trainer, power_meter_connected=pm, heart_rate_connected=hr
        )

    w = LostSensors()
    assert w.update(r(True, True, False), 1000.0) == []  # no HR strap at all: never an alert
    assert w.update(r(True, False, False), 1010.0) == [{"role": "power_meter", "since": 1005.0}]
    # still lost: the time it went silent stays (last message ~5 s before it was dropped)
    assert w.update(r(True, False, False), 1030.0) == [{"role": "power_meter", "since": 1005.0}]
    assert w.update(r(False, True, False), 1040.0) == [{"role": "trainer", "since": 1035.0}]
    assert w.update(r(True, True, False), 1041.0) == []  # both back


def test_choose_power_auto_prefers_power_meter():
    h = FakeHub()
    h.feed(trainer=210, pm=200)
    assert choose_power(h.readings(), "auto").source == "power_meter"
    assert choose_power(h.readings(), "trainer").power_w == 210
    h2 = FakeHub()
    h2.feed(trainer=210)
    assert choose_power(h2.readings(), "auto").source == "trainer"
    assert choose_power(h2.readings(), "power_meter").source == "none"


def test_power_match_converges():
    """Trainer holds whatever it is told; PM reads 5 % low. PM should converge to target."""
    pmatch, target, sent = PowerMatch(tau_s=5), 250.0, 250.0
    h = FakeHub()
    for _ in range(400):
        h.feed(trainer=sent, pm=sent * 0.95)
        pmatch.update(h.readings(), target, 0.25)
        sent = pmatch.apply(target)
    assert sent * 0.95 == pytest.approx(target, rel=0.005)


def test_erg_session_flow():
    h = FakeHub()
    prof = Profile(ftp_w=200, power_match=False)
    w = Workout("t", [Step(10, 0.5, 0.5), Step(10, 1.0, 1.0)])
    s = RideSession(h, prof, "erg", workout=w)
    t0 = 1000.0
    s.tick(t0)
    assert s.state == "ready"
    h.feed(trainer=100, pm=98)
    for i in range(1, 37):
        tel = s.tick(t0 + i * 0.25)
    assert s.state == "running"
    assert tel["target_w"] == 100
    assert tel["power_source"] == "power_meter"
    s.adjust(intensity_pct=110)
    for i in range(37, 49):
        tel = s.tick(t0 + i * 0.25)
    assert tel["target_w"] == 220  # second step at 110 %
    assert tel["speed_kmh"] > 0


def test_speed_power_scale_affects_speed_only():
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    route = Route.from_gpx(make_gpx(grade=0.0))
    w = Workout(name="w", steps=[Step(600, 0.8, 0.8)])
    for mode, kw in (("gpx", {"route": route}), ("erg", {"workout": w})):
        res = {}
        for scale in (0.0, 20.0):
            h = FakeHub()
            s = RideSession(h, Profile(ftp_w=250, speed_power_scale_pct=scale), mode, **kw)
            for i in range(200):
                h.feed(trainer=200, pm=200)
                tel = s.tick(1000 + i * 0.25)
            res[scale] = tel
        assert res[20.0]["speed_kmh"] > res[0.0]["speed_kmh"], mode
        assert res[20.0]["target_w"] == res[0.0]["target_w"], mode
        assert res[20.0]["avg_power_w"] == res[0.0]["avg_power_w"], mode  # recorded power unscaled


def test_fit_export_roundtrip(tmp_path):
    from fit_tool.fit_file import FitFile
    from fit_tool.profile.messages.record_message import RecordMessage

    rec = Recorder()
    t = time.time()
    for i in range(120):
        rec.add(Sample(t + i, i, 200 + i % 10, 90, 140, 9.0, 9.0 * i, 100.0, 45.0, 6.0, 0.01))
    path = rec.write_fit(tmp_path / "r.fit")
    ff = FitFile.from_file(str(path))
    recs = [r.message for r in ff.records if isinstance(r.message, RecordMessage)]
    assert len(recs) == 120
    assert recs[10].power == 200
    assert rec.summary()["normalized_power_w"] > 200


def test_fit_records_target_power_as_developer_field(tmp_path):
    from fit_tool.fit_file import FitFile
    from fit_tool.profile.messages.record_message import RecordMessage

    rec = Recorder()
    t = time.time()
    for i in range(60):
        target = None if 20 <= i < 30 else 180.0 + i  # 10 s of free ride: no target
        rec.add(Sample(t + i, i, 200, 90, 140, 9.0, 9.0 * i, target_w=target))
    ff = FitFile.from_file(str(rec.write_fit(tmp_path / "t.fit")))
    recs = [r.message for r in ff.records if isinstance(r.message, RecordMessage)]

    def target_of(m):
        f = next((f for f in m.developer_fields if f.name == "target_power"), None)
        return None if f is None else (f.get_value(0), f.units)

    assert target_of(recs[5]) == (185, "watts")
    assert target_of(recs[25]) is None  # free ride
    assert target_of(recs[40]) == (220, "watts")
    assert recs[40].power == 200  # standard fields untouched


def test_fit_has_one_lap_per_workout_step(tmp_path):
    """Roadmap: intervals.icu / Garmin show the interval analysis from the FIT laps."""
    from fit_tool.fit_file import FitFile
    from fit_tool.profile.messages.lap_message import LapMessage
    from fit_tool.profile.messages.session_message import SessionMessage

    rec = Recorder()
    t = time.time()
    plan = [(0, 150.0, 150.0)] * 60 + [(1, 300.0, 290.0)] * 60 + [(None, 200.0, None)] * 20
    for i, (step, watts, target) in enumerate(plan):
        hr = 120 if step == 0 else 160
        rec.add(
            Sample(
                t + i, i + 1, watts, 90, hr, 9.0, 9.0 * (i + 1), target_w=target, step_index=step
            )
        )
    ff = FitFile.from_file(str(rec.write_fit(tmp_path / "laps.fit")))
    msgs = [r.message for r in ff.records]
    laps = [m for m in msgs if isinstance(m, LapMessage)]
    ses = next(m for m in msgs if isinstance(m, SessionMessage))
    assert ses.num_laps == len(laps) == 3
    assert [lap.workout_step_index for lap in laps[:2]] == [0, 1]
    assert [lap.avg_power for lap in laps] == [150, 300, 200]
    assert laps[1].normalized_power == 300 and laps[2].normalized_power is None  # < 30 s
    assert (laps[0].avg_heart_rate, laps[1].max_heart_rate) == (120, 160)
    # laps tile the ride: their timer times and distances add up to the session's
    assert sum(lap.total_timer_time for lap in laps) == pytest.approx(ses.total_timer_time)
    assert sum(lap.total_distance for lap in laps) == pytest.approx(ses.total_distance)
    assert laps[1].total_timer_time == pytest.approx(60)

    def target_of(m):
        f = next((f for f in m.developer_fields if f.name == "target_power"), None)
        return None if f is None else f.get_value(0)

    assert [target_of(lap) for lap in laps] == [150, 290, None]


def test_fit_embeds_the_workout_as_ridden(tmp_path):
    """intervals.icu shows targets from the workout embedded in the activity (as a Garmin
    head unit writes it), not from the target_power developer field. A skipped step is
    absent, a ramp gives a range, a free-ride step has no target."""
    from fit_tool.fit_file import FitFile
    from fit_tool.profile.messages.lap_message import LapMessage
    from fit_tool.profile.messages.workout_message import WorkoutMessage
    from fit_tool.profile.messages.workout_step_message import WorkoutStepMessage

    rec = Recorder()
    t = 1_793_806_952.0
    # step 0 steady 150 W (60 s), step 1 skipped, step 2 ramp 200 -> 259 W (60 s),
    # step 3 free ride (30 s), then the rest of the route (no step)
    plan = (
        [(0, 150.0)] * 60
        + [(2, 200.0 + k) for k in range(60)]
        + [(3, None)] * 30
        + [(None, None)] * 10
    )
    for i, (step, target) in enumerate(plan):
        rec.add(
            Sample(t + i, i + 1.0, 180.0, 90, 140, 9.0, 9.0 * i, target_w=target, step_index=step)
        )
    msgs = [
        r.message
        for r in FitFile.from_file(
            str(rec.write_fit(tmp_path / "w.fit", None, "Sweet spot"))
        ).records
    ]
    wkt = next(m for m in msgs if isinstance(m, WorkoutMessage))
    steps = [m for m in msgs if isinstance(m, WorkoutStepMessage)]
    assert (wkt.workout_name, wkt.num_valid_steps) == ("Sweet spot", 3)
    assert [s.duration_time for s in steps] == [60, 60, 30]
    assert [
        (s.target_type, s.custom_target_power_low, s.custom_target_power_high) for s in steps[:2]
    ] == [
        (4, 1150, 1150),  # 4 = power; watts + 1000
        (4, 1200, 1259),
    ]
    assert steps[2].target_type == 2  # open (free ride)
    laps = [m for m in msgs if isinstance(m, LapMessage)]
    assert [lap.workout_step_index for lap in laps] == [0, 1, 2, None]
    # the embedded workout comes before the records, as on an Edge
    first_record = next(i for i, m in enumerate(msgs) if type(m).__name__ == "RecordMessage")
    assert msgs.index(wkt) < first_record


def test_session_records_the_workout_step_of_each_sample(monkeypatch):
    from opengpx_trainer import session as session_mod
    from opengpx_trainer.recording import split_laps

    h = FakeHub()
    w = Workout("t", [Step(10, 0.5, 0.5), Step(10, 1.0, 1.0)])
    s = RideSession(h, Profile(ftp_w=200, power_match=False), "erg", workout=w)
    t = 1000.0
    monkeypatch.setattr(session_mod.time, "time", lambda: t)  # samples are 1 Hz wall clock
    while s.state != "finished" and t < 1100:
        h.feed(trainer=150, pm=150)
        t += 0.25
        s.tick(t)
    laps = split_laps(s.recorder.samples)
    # two laps, the finishing tick included in the last step (no 1 s lap at the end)
    assert [lap[0].step_index for lap in laps] == [0, 1]
    assert len(laps[1]) >= 9


def _gpx_ride(workout=None):
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    route = Route.from_gpx(make_gpx(n=400, grade=0.03))  # ~4.4 km at 3 %
    h = FakeHub()
    s = RideSession(h, Profile(power_match=False), "gpx", route=route, workout=workout)
    return h, s


def _run(h, s, seconds, t0, watts=None):
    t = t0
    for _ in range(int(seconds * 4)):
        h.feed(
            trainer=watts or s.requested_target_w or 200, pm=watts or s.requested_target_w or 200
        )
        t += 0.25
        s.tick(t)
    return t


def test_live_estimate_counts_down_and_follows_the_settings():
    h, s = _gpx_ride()
    job = s.remaining_job()
    assert job is not None and s.remaining_job() is None  # one at a time
    s.set_remaining(job())
    t = _run(h, s, 5, 1000.0)
    first = s.tick(t)["remaining_time_s"]
    assert 0 < first < 3600
    # not due again before 10 s of riding, then recomputed; in between, counted down
    assert s.remaining_job() is None
    t = _run(h, s, 6, t)
    s.set_remaining(s.remaining_job()())
    t = _run(h, s, 1, t)
    a = s.tick(t)["remaining_time_s"]
    t = _run(h, s, 3, t)
    b = s.tick(t)["remaining_time_s"]
    assert s.remaining_job() is None and 2 <= a - b <= 4
    # a higher effort: recomputed at once, and sooner at the end
    s.adjust(effort_pct=130)
    job = s.remaining_job()
    assert job is not None
    s.set_remaining(job())
    assert s.tick(t + 0.25)["remaining_time_s"] < b
    # set by hand: the manual target is used
    s.adjust(manual_target_w=400)
    s.set_remaining(s.remaining_job()())
    fast = s.tick(t + 0.5)["remaining_time_s"]
    s.adjust(manual_target_w=120)
    s.set_remaining(s.remaining_job()())
    assert s.tick(t + 0.75)["remaining_time_s"] > fast


def test_live_estimate_with_a_workout_is_the_distance_before_it_ends():
    w = Workout("w", [Step(60, 0.6, 0.6), Step(60, 1.0, 1.0)])
    h, s = _gpx_ride(w)
    s.set_remaining(s.remaining_job()())
    tel = s.tick(1000.0)
    assert "remaining_time_s" not in tel
    d0 = tel["remaining_workout_distance_m"]
    assert 500 < d0 < 2000  # 2 min at ~150-250 W
    t = _run(h, s, 30, 1000.0)
    d1 = s.tick(t)["remaining_workout_distance_m"]
    assert d1 < d0
    # a harder workout: more distance before it ends
    s.adjust(intensity_pct=130)
    s.set_remaining(s.remaining_job()())
    assert s.tick(t + 0.25)["remaining_workout_distance_m"] > d1
    # workout over: back to the time to the end of the lap
    t = _run(h, s, 95, t)
    assert s.workout_done
    s.set_remaining(s.remaining_job()())
    assert "remaining_time_s" in s.tick(t + 0.25)


def test_simulator_manual_power_and_pm_dropout():
    from opengpx_trainer.ant.simulator import SimulatedHub

    h = SimulatedHub()
    h.update_settings(mode="manual", manual_power_w=320, noise=False, pm_bias=0.0)
    h.set_target_power(150)  # ignored in manual mode
    h.step()
    r = h.readings()
    assert r.trainer_power_w == 320 and r.pm_power_w == 320
    assert choose_power(r, "auto").source == "power_meter"

    h.update_settings(pedaling=False)
    h.step()
    assert h.readings().trainer_power_w == 0 and h.readings().trainer_cadence_rpm == 0

    with pytest.raises(ValueError):
        h.update_settings(bogus=1)


def test_simulator_follow_mode_tracks_target():
    from opengpx_trainer.ant.simulator import SimulatedHub

    h = SimulatedHub()
    h.update_settings(noise=False)
    h.set_target_power(250)
    for _ in range(80):  # 20 s at 4 Hz, tau 1.5 s
        h.step()
    assert h.readings().trainer_power_w == pytest.approx(250, abs=1)


def test_simulator_api(tmp_path):
    from fastapi.testclient import TestClient

    from opengpx_trainer.app import create_app
    from opengpx_trainer.storage import Storage

    with TestClient(create_app(Storage(tmp_path))) as c:
        assert c.get("/api/simulator").status_code == 409
        c.post("/api/devices/connect", json={"kind": "simulator"})
        r = c.put("/api/simulator", json={"mode": "manual", "manual_power_w": 280})
        assert r.json()["manual_power_w"] == 280
        assert c.put("/api/simulator", json={"mode": "turbo"}).status_code == 422


def test_event_averaged_power_drops_to_zero_when_events_stop():
    """Regression: stopping pedalling used to freeze the last average (e.g. 230 W forever)."""
    e = pf.EventAveragedPower(65536, stall_s=3.0)
    e.update(10, 1000, 230, now=0.0)
    assert e.update(11, 1230, 230, now=0.25) == pytest.approx(230)
    # rider stops: sensor repeats the same event count, instantaneous still non-zero
    assert e.update(11, 1230, 180, now=1.0) == pytest.approx(230)  # within stall window
    assert e.update(11, 1230, 180, now=3.5) == 0.0  # stalled > 3 s
    # same, but the sensor reports instantaneous 0 -> zero immediately
    e2 = pf.EventAveragedPower(65536)
    e2.update(10, 1000, 230, now=0.0)
    e2.update(11, 1230, 230, now=0.25)
    assert e2.update(11, 1230, 0, now=0.5) == 0.0
    # pedalling again
    assert e2.update(12, 1430, 200, now=0.75) == pytest.approx(200)


def test_power_channel_ignores_trainer_own_broadcast():
    from opengpx_trainer.ant.ant_hub import AntHub

    h = AntHub()
    trainer_page = [0x19, 1, 90, 0, 0, 200, 0x30, 0x30]
    ext = [0x80, 40688 & 0xFF, 40688 >> 8, 17, 5]
    h._on_fec(trainer_page + ext)
    assert h.devices["trainer"].device_number == 40688
    pm_page = [0x10, 1, 0xFF, 90, 0, 0, 200, 0]
    h._on_power(pm_page + [0x80, 40688 & 0xFF, 40688 >> 8, 11, 5])  # same number -> trainer
    assert h.devices["power_meter"].device_number is None
    assert not h.readings().power_meter_connected
    h._on_power(pm_page + [0x80, 0x39, 0x30, 11, 5])  # a real power meter
    assert h.devices["power_meter"].device_number == 0x3039
    assert h.readings().power_meter_connected


class FakeChannel:
    """Records what the hub does with the power-meter channel (no ANT stick)."""

    def __init__(self):
        self.calls = []

    def close(self):
        self.calls.append("close")

    def open(self):
        self.calls.append("open")

    def set_id(self, num, dtype, ttype):
        self.calls.append(("set_id", num, dtype))


def _late_trainer_hub(monkeypatch):
    from opengpx_trainer.ant.ant_hub import AntHub

    h = AntHub()
    h._running = True
    ch = FakeChannel()
    monkeypatch.setattr(h, "PM_WAIT_FOR_TRAINER_S", 0.0)  # the trainer is "late"
    monkeypatch.setattr(h, "PM_REOPEN_CLOSE_WAIT_S", 0.0)
    monkeypatch.setattr(h, "_open_channel", lambda *a, **k: ch)
    monkeypatch.setattr(
        h, "_set_exclusion", lambda c, dtype, exclude: c.calls.append(("exclude", exclude))
    )
    t = threading.Thread(target=h._open_power_meter, daemon=True)
    t.start()
    return h, ch, t


TRAINER_EXT = [0x80, 40688 & 0xFF, 40688 >> 8, 17, 5]
PM_PAGE = [0x10, 1, 0xFF, 90, 0, 0, 200, 0]


def test_power_meter_search_reopened_without_the_late_trainer(monkeypatch):
    """KNOWN_ISSUES #6: the trainer not seen within 15 s, the search paired with the
    trainer's own power broadcast and never searched again."""
    h, ch, t = _late_trainer_hub(monkeypatch)
    h._on_power(PM_PAGE + [0x80, 40688 & 0xFF, 40688 >> 8, 11, 5])  # trainer's broadcast
    h._on_fec([0x19, 1, 90, 0, 0, 200, 0x30, 0x30] + TRAINER_EXT)  # the trainer shows up
    t.join(timeout=3)
    assert not t.is_alive()
    assert ch.calls == ["close", ("set_id", 0, 11), ("exclude", [40688]), "open"]


def test_power_meter_search_kept_when_a_real_meter_paired(monkeypatch):
    h, ch, t = _late_trainer_hub(monkeypatch)
    h._on_power(PM_PAGE + [0x80, 0x39, 0x30, 11, 5])  # a real power meter
    h._on_fec([0x19, 1, 90, 0, 0, 200, 0x30, 0x30] + TRAINER_EXT)
    t.join(timeout=3)
    assert not t.is_alive() and ch.calls == []


@pytest.mark.parametrize(
    "trainer,pm,verdict",
    [
        (None, None, "wait"),
        (None, 5, "wait"),
        (7, None, "reopen"),
        (7, 7, "reopen"),
        (7, 5, "keep"),
    ],
)
def test_pm_search_verdict(trainer, pm, verdict):
    from opengpx_trainer.ant.ant_hub import AntHub

    assert AntHub.pm_search_verdict(trainer, pm) == verdict


@pytest.mark.parametrize(
    "last_seen,now,last_reopen,due",
    [
        (0.0, 100.0, None, False),  # never seen: nothing to recover
        (95.0, 100.0, None, False),  # silent 5 s: not yet
        (85.0, 100.0, None, True),  # silent 15 s: reopen
        (85.0, 100.0, 70.0, False),  # reopened 30 s ago: wait
        (20.0, 100.0, 30.0, True),  # still silent, last try 70 s ago: again
    ],
)
def test_watchdog_due(last_seen, now, last_reopen, due):
    from opengpx_trainer.ant.ant_hub import AntHub

    assert AntHub.watchdog_due(last_seen, now, last_reopen) is due


def test_watchdog_reopens_only_the_silent_channels(monkeypatch):
    """KNOWN_ISSUES #14: the power-meter channel stayed deaf 5 min while the meter was
    broadcasting; a paired sensor silent > 10 s gets its channel reopened (not one never
    seen, not twice within a minute)."""
    from opengpx_trainer.ant.ant_hub import AntHub

    h = AntHub()
    h._running = True
    monkeypatch.setattr(h, "WATCHDOG_CLOSE_WAIT_S", 0.0)
    h._fec, h._pm_ch, h._hr_ch = FakeChannel(), FakeChannel(), FakeChannel()
    h.devices["trainer"].last_seen = 1000.0  # silent since 1000
    h.devices["power_meter"].last_seen = 1018.0  # just heard
    # heart rate never seen (last_seen 0): no strap in range, nothing to recover
    h._watchdog_pass(1020.0)
    assert h._fec.calls == ["close", "open"]
    assert h._pm_ch.calls == [] and h._hr_ch.calls == []
    h._watchdog_pass(1050.0)  # still silent, but reopened 30 s ago
    assert h._fec.calls == ["close", "open"]
    h._watchdog_pass(1081.0)  # 61 s later: try again
    assert h._fec.calls == ["close", "open", "close", "open"]


def test_target_power_dead_band():
    """KNOWN_ISSUES #25: power match moves the target by fractions of a watt every tick; page
    49 is only queued again once the target moved by 1 W from the last one queued."""
    from opengpx_trainer.ant import profiles as pf
    from opengpx_trainer.ant.ant_hub import AntHub

    h = AntHub()
    h.set_target_power(200.0)
    assert h._command == pf.encode_target_power(200.0)
    for w in (200.25, 200.5, 199.25, 200.75):  # drift within 1 W: nothing new to send
        h.set_target_power(w)
    assert h._command == pf.encode_target_power(200.0)
    assert h._tx_queue.qsize() == 1
    h.set_target_power(201.0)
    assert h._command == pf.encode_target_power(201.0)
    h.set_basic_resistance(10)  # leaving ERG, then back: always sent
    h.set_target_power(201.0)
    assert h._command == pf.encode_target_power(201.0)
    assert h._tx_queue.qsize() == 4


def test_sent_commands_are_logged(tmp_path):
    from openant.easy.exception import AntException

    from opengpx_trainer.ant.ant_hub import AntHub

    class Ant:
        def __init__(self, fail):
            self.fail = fail

        def send_acknowledged_data(self, ch_id, data):
            pass

    class Ch:
        id = 0

        def __init__(self, fail):
            self._ant = Ant(fail)
            self.tries = 0

        def wait_for_event(self, codes):
            self.tries += 1
            if self.tries <= self._ant.fail:
                raise AntException("timeout")

    h = AntHub()
    h._raw_log = open(tmp_path / "ant.csv", "w")  # noqa: SIM115
    h._fec = Ch(fail=1)
    assert h._send_ack([0x31, 255, 255, 255, 255, 255, 32, 3])
    pm = Ch(fail=9)
    assert not h._send_ack([0x46, 255, 255, 254, 255, 2, 2, 1], ch=pm, retries=2)
    h._raw_log.close()
    rows = [r.split(",")[1:] for r in (tmp_path / "ant.csv").read_text().splitlines()]
    assert rows == [
        ["fec-tx", "2", "49", "255", "255", "255", "255", "255", "32", "3"],
        ["power-tx-failed", "2", "70", "255", "255", "254", "255", "2", "2", "1"],
    ]


def test_concurrent_connect_is_rejected():
    import threading

    from opengpx_trainer.app import AppState, HubBusy

    class SlowHub(FakeHub):
        started = 0

        def start(self):
            SlowHub.started += 1
            time.sleep(0.3)

    st = AppState.__new__(AppState)
    st.hub, st.hub_kind, st._hub_lock = None, None, threading.Lock()
    st.session, st.session_lock = None, threading.RLock()
    st._last_calibrations = {}
    import opengpx_trainer.app as appmod

    orig = appmod.SimulatedHub
    appmod.SimulatedHub = SlowHub
    try:
        errors = []

        def go():
            try:
                st.connect("simulator")
            except HubBusy as e:
                errors.append(e)

        ts = [threading.Thread(target=go) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        appmod.SimulatedHub = orig
    assert SlowHub.started == 1 and len(errors) == 1


def test_power_meter_pinned_to_configured_device():
    from opengpx_trainer.ant.ant_hub import AntHub

    h = AntHub(power_meter_id=63426)
    pm_page = [0x10, 1, 0xFF, 90, 0, 0, 200, 0]
    h._on_power(pm_page + [0x80, 0x39, 0x30, 11, 5])  # some other power meter in range
    assert h.devices["power_meter"].device_number is None
    h._on_power(pm_page + [0x80, 63426 & 0xFF, 63426 >> 8, 11, 5])
    assert h.devices["power_meter"].device_number == 63426
    assert h.status()["power_meter"]["wanted"] == 63426


def test_profile_device_numbers_validation(tmp_path):
    from fastapi.testclient import TestClient

    from opengpx_trainer.app import create_app
    from opengpx_trainer.storage import Storage

    with TestClient(create_app(Storage(tmp_path))) as c:
        r = c.put("/api/profile", json={"power_meter_device_number": 63426})
        assert r.json()["power_meter_device_number"] == 63426
        assert c.put("/api/profile", json={"trainer_device_number": 70000}).status_code == 422
        r = c.put("/api/profile", json={"power_meter_device_number": None})
        assert r.json()["power_meter_device_number"] is None


def test_ant_start_releases_stick_and_retries_on_timeout(monkeypatch):
    """Regression: a timeout during setup left openant's reader thread holding the USB stick."""
    import openant.easy.node as node_mod
    from openant.easy.exception import AntException

    from opengpx_trainer.ant import ant_hub
    from opengpx_trainer.ant.ant_hub import AntHub, AntUnavailable

    created, stopped = [], []

    class FlakyNode:
        def __init__(self):
            created.append(self)

        def set_network_key(self, *_):
            raise AntException("Timed out while waiting for message")

        def stop(self):
            stopped.append(self)

    monkeypatch.setattr(node_mod, "Node", FlakyNode)
    monkeypatch.setattr(ant_hub.time, "sleep", lambda _s: None)
    h = AntHub()
    with pytest.raises(AntUnavailable, match="Unplug it"):
        h.start()
    assert len(created) == AntHub.START_ATTEMPTS
    assert stopped == created  # every node released, none leaked
    assert h._node is None


def test_cadence_comes_from_power_meter_even_at_zero():
    """Regression: `pm_cadence or trainer_cadence` switched to the trainer whenever PM said 0."""
    h = FakeHub()
    with h._lock:
        h._seen("trainer")
        h._s.trainer_power.set(150)
        h._s.trainer_cadence.set(64)
        h._seen("power_meter")
        h._s.pm_power.set(0)
        h._s.pm_cadence.set(0)
    pc = choose_power(h.readings(), "auto")
    assert (pc.source, pc.cadence_rpm, pc.cadence_source) == ("power_meter", 0, "power_meter")
    # PM without cadence field -> fall back to trainer cadence, and say so
    with h._lock:
        h._s.pm_cadence.set(None)
    pc = choose_power(h.readings(), "auto")
    assert (pc.cadence_rpm, pc.cadence_source) == (64, "trainer")


def test_stalled_power_meter_reports_zero_cadence():
    """Real log (PM 63426): stopped rider, PM repeats cadence 61 / event 62 / 99 W for 90 s."""
    from opengpx_trainer.ant.ant_hub import AntHub

    h = AntHub(power_meter_id=63426)
    ext = [0x80, 63426 & 0xFF, 63426 >> 8, 11, 5]
    page = lambda ev, acc, cad, w: [0x10, ev, 0xFF, cad, acc & 0xFF, acc >> 8, w, 0] + ext  # noqa: E731
    t = [100.0]
    import opengpx_trainer.ant.profiles as prof

    monkey_time = prof.time.monotonic
    prof.time.monotonic = lambda: t[0]
    try:
        h._on_power(page(61, 6000, 61, 99))
        t[0] += 0.25
        h._on_power(page(62, 6099, 61, 99))
        assert h._s.pm_cadence.value == 61
        for _ in range(20):  # 5 s of identical repeats
            t[0] += 0.25
            h._on_power(page(62, 6099, 61, 99))
        assert h._s.pm_cadence.value == 0 and h._s.pm_power.value == 0
    finally:
        prof.time.monotonic = monkey_time


def _gpx_session(grade=0.06):
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    h = FakeHub()
    s = RideSession(
        h, Profile(ftp_w=250, power_match=False), "gpx", route=Route.from_gpx(make_gpx(grade=grade))
    )
    return h, s


def test_gpx_manual_target_overrides_slope_and_is_immediate():
    h, s = _gpx_session(grade=0.06)
    t = 1000.0
    for _ in range(80):  # 20 s on a 6 % climb: slope target ~ 92 % FTP
        h.feed(trainer=220, pm=220)
        tel = s.tick(t := t + 0.25)
    slope_target = tel["target_w"]
    assert slope_target == pytest.approx(0.92 * 250, abs=3)

    s.adjust(target_mode="manual")  # starts from the current target, rounded to 5 W
    tel = s.tick(t := t + 0.25)
    assert tel["target_mode"] == "manual" and tel["target_w"] % 5 == 0
    assert abs(tel["target_w"] - slope_target) <= 2.5

    s.adjust(manual_target_w=150)  # immediate, no 15 W/s ramp
    tel = s.tick(t := t + 0.25)
    assert tel["target_w"] == 150 and h.targets[-1] == 150

    speed_before = tel["speed_kmh"]
    s.adjust(target_mode="slope")  # back to the curve: ramps from 150 W at 15 W/s
    tel = s.tick(t := t + 1.0)
    assert tel["target_mode"] == "slope"
    assert tel["target_w"] == pytest.approx(150 + 15, abs=1)
    assert speed_before > 0  # speed model unaffected by the target mode


def test_manual_target_rejected_in_erg_mode():
    h = FakeHub()
    s = RideSession(h, Profile(), "erg", workout=Workout("w", [Step(60, 0.5, 0.5)]))
    with pytest.raises(ValueError):
        s.adjust(manual_target_w=200)


def test_power_to_weight_uses_rider_mass_only():
    h = FakeHub()
    prof = Profile(rider_mass_kg=70, bike_mass_kg=8, ftp_w=280, power_match=False)
    s = RideSession(h, prof, "erg", workout=Workout("w", [Step(600, 1.0, 1.0)]))
    t = 1000.0
    for _ in range(8):
        h.feed(trainer=210, pm=210)
        tel = s.tick(t := t + 0.25)
    assert tel["power_wkg"] == pytest.approx(3.0)  # 210 W / 70 kg
    assert tel["target_wkg"] == pytest.approx(4.0)  # 280 W / 70 kg
    assert tel["rider_mass_kg"] == 70  # the client's W/kg of its 3 s power


def test_climb_tracker_vam_and_gain():
    from opengpx_trainer.session import ClimbTracker

    c = ClimbTracker(window_s=30, min_span_s=5)
    c.update(0, 100.0)
    c.update(2, 101.0)
    assert c.vam_mh is None  # not enough data yet
    for t in range(3, 61):  # steady 0.5 m/s rise
        c.update(t, 100.0 + 0.5 * t)
    assert c.vam_mh == pytest.approx(1800)  # 0.5 m/s * 3600
    c.update(61, 50.0)  # a descent does not reduce the gain
    assert c.elevation_gain_m == pytest.approx(30.0)


def test_gpx_session_reports_vam_consistent_with_model():
    h, s = _gpx_session(grade=0.06)
    t = 1000.0
    for _ in range(4 * 90):  # 90 s at constant power on a constant 6 % climb
        h.feed(trainer=250, pm=250)
        tel = s.tick(t := t + 0.25)
    assert tel["vam_mh"] > 500
    # in steady state the 30 s VAM equals the model's instantaneous v·sinθ
    assert tel["vam_mh"] == pytest.approx(tel["vam_instant_mh"], rel=0.03)
    assert tel["elevation_gain_m"] > 0
    # ERG rides have no route, hence no VAM
    h2 = FakeHub()
    s2 = RideSession(h2, Profile(), "erg", workout=Workout("w", [Step(60, 0.5, 0.5)]))
    h2.feed(trainer=150, pm=150)
    assert "vam_mh" not in s2.tick(1.0)


def test_gpx_elevation_done_plus_left_equals_route_ascent():
    h, s = _gpx_session(grade=0.06)
    total = s.route.ascent_m
    tel = s.tick(1000.0)
    assert tel["elevation_left_m"] == pytest.approx(total, abs=0.5)
    t = 1000.0
    for _ in range(4 * 120):
        h.feed(trainer=250, pm=250)
        tel = s.tick(t := t + 0.25)
    # constant climb: what is done plus what is left is the whole ascent
    assert tel["elevation_gain_m"] + tel["elevation_left_m"] == pytest.approx(total, abs=1.5)
    assert 0 < tel["elevation_left_m"] < total


# --- GPX + workout (mixed mode) ----------------------------------------------------------
def _mixed_session(steps, n_points=40, grade=0.0):
    """Short route (~430 m for 40 points) so laps happen quickly."""
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    h = FakeHub()
    route = Route.from_gpx(make_gpx(n=n_points, grade=grade))
    s = RideSession(
        h, Profile(ftp_w=250, power_match=False), "gpx", route=route, workout=Workout("W", steps)
    )
    return h, s, route


def _ride(h, s, seconds, t0=1000.0, watts=250):
    t, tel = t0, None
    for _ in range(int(seconds * 4)):
        h.feed(trainer=watts, pm=watts)
        tel = s.tick(t := t + 0.25)
    return t, tel


def test_mixed_target_follows_workout_not_slope():
    h, s, _ = _mixed_session([Step(600, 0.5, 0.5)], grade=0.06)
    s.adjust(intensity_pct=110)
    _, tel = _ride(h, s, 10)
    assert tel["target_w"] == round(0.5 * 250 * 1.1)  # workout x intensity, slope ignored
    assert tel["name"] == "Test climb · W"
    assert tel["step_remaining_s"] > 0 and "vam_mh" in tel


def test_mixed_free_ride_step_uses_slope_curve():
    h, s, _ = _mixed_session([Step(5, 0.5, 0.5), Step(600, None, None)], grade=0.06)
    _, tel = _ride(h, s, 20)
    assert tel["target_w"] > 0.5 * 250 + 20  # ramping towards the 6 % slope target
    assert h.targets[-1] != ("res", 20.0)  # ERG kept, no free-ride basic resistance


def test_mixed_route_loops_then_finishes_at_end_of_lap_after_workout():
    h, s, route = _mixed_session([Step(80, 0.8, 0.8)])
    lap_m = route.total_distance_m
    t, tel = _ride(h, s, 70)
    assert s.state == "running" and tel["lap"] >= 2  # looped while the workout lasts
    assert tel["distance_m"] > lap_m and tel["route_position_m"] < lap_m
    # workout ends at 80 s: carry on (slope target) until the end of the current lap
    t, tel = _ride(h, s, 12, t0=t)
    assert s.workout_done and s.state == "running"
    end_lap = tel["lap"]
    t, tel = _ride(h, s, 120, t0=t)
    assert s.state == "finished"
    assert tel["distance_m"] == pytest.approx(end_lap * lap_m, abs=15)


def test_mixed_lap_wrap_does_not_count_as_climbing():
    h, s, route = _mixed_session([Step(600, 1.0, 1.0)], grade=0.06)
    _, tel = _ride(h, s, 240, watts=300)
    assert tel["lap"] >= 2
    # gain ~ horizontal distance x grade; the drop back to the start is not counted as gain
    assert tel["elevation_gain_m"] == pytest.approx(tel["distance_m"] * 0.06, rel=0.1)


def test_plain_gpx_ride_still_ends_at_route_end():
    h, s = _gpx_session(grade=0.0)
    t, tel = 1000.0, None
    while s.state != "finished" and t < 1000 + 600:
        h.feed(trainer=300, pm=300)
        tel = s.tick(t := t + 0.25)
    assert s.state == "finished"  # no workout: one pass, no loop
    assert tel["distance_m"] == pytest.approx(s.route.total_distance_m, abs=5)


def test_finished_ride_hands_the_trainer_back_to_free_ride():
    """Roadmap: after an automatic finish the ANT sender kept re-sending the last target."""
    from opengpx_trainer.session import FREE_RIDE_RESISTANCE_PCT

    h, s = _gpx_session(grade=0.0)
    t, tel = 1000.0, None
    while s.state != "finished" and t < 1000 + 600:
        h.feed(trainer=300, pm=300)
        tel = s.tick(t := t + 0.25)
    assert s.state == "finished"
    assert h.targets[-1] == ("res", FREE_RIDE_RESISTANCE_PCT)
    assert tel["target_w"] is None
    n = len(h.targets)
    s.tick(t + 0.25)
    assert len(h.targets) == n  # nothing more is commanded once finished


def test_erg_auto_pauses_on_pedalling_alone():
    """Roadmap: in ERG the virtual coast-down (~2 min) delayed the auto-pause."""
    h = FakeHub()
    w = Workout("t", [Step(600, 1.0, 1.0)])
    s = RideSession(h, Profile(ftp_w=250, power_match=False), "erg", workout=w)
    t = 1000.0
    for _ in range(240):  # 60 s at 250 W: well above 0.5 m/s
        h.feed(trainer=250, pm=250)
        s.tick(t := t + 0.25)
    assert s.state == "running"
    h.feed(trainer=0, pm=0, cad=0)
    for _ in range(16):  # 4 s without pedalling
        tel = s.tick(t := t + 0.25)
    assert s.state == "paused" and tel["speed_kmh"] > 10
    elapsed = s.elapsed_s
    for _ in range(40):
        s.tick(t := t + 0.25)
    assert s.elapsed_s == elapsed  # the workout clock stopped
    h.feed(trainer=200, pm=200)
    s.tick(t := t + 0.25)
    assert s.state == "running"  # auto-resume


def _coast(h, s, seconds, t, feed=True):
    for _ in range(int(seconds * 4)):
        if feed:
            h.feed(trainer=0, pm=0, cad=0)
        s.tick(t := t + 0.25)
    return t


def _ride_gpx_then_coast(grade, seconds):
    h, s = _gpx_session(grade=grade)
    t = 1000.0
    for _ in range(120):
        h.feed(trainer=250, pm=250)
        s.tick(t := t + 0.25)
    return h, s, _coast(h, s, seconds, t)


def test_gpx_coasting_pauses_after_15_s_without_pedalling():
    """KNOWN_ISSUES #27: the virtual bike coasted on for 70 s at the end of a ride."""
    from opengpx_trainer.session import COAST_PAUSE_AFTER_S

    h, s, t = _ride_gpx_then_coast(0.0, COAST_PAUSE_AFTER_S - 1)
    assert s.state == "running"  # a short coast does not pause
    t = _coast(h, s, 1.5, t)
    assert s.state == "paused" and s.bike.state.speed_ms > 3  # well before the virtual stop
    elapsed, dist = s.elapsed_s, s.bike.state.distance_m
    t = _coast(h, s, 10, t)
    assert (s.elapsed_s, s.bike.state.distance_m) == (elapsed, dist)
    h.feed(trainer=200, pm=200)
    s.tick(t + 0.25)
    assert s.state == "running"  # auto-resume on the next pedal stroke


def test_gpx_coasting_down_a_real_descent_does_not_pause():
    _, s, _ = _ride_gpx_then_coast(-0.05, 60)
    assert s.state == "running" and s.bike.state.speed_ms > 8


def test_gpx_coasting_pause_ignores_a_power_source_that_went_silent(monkeypatch):
    """No power reading at all is a dropout, not the rider stopping."""
    import opengpx_trainer.ant.hub as hub_mod

    h, s, t = _ride_gpx_then_coast(0.0, 2)
    now = hub_mod.time.monotonic()
    monkeypatch.setattr(hub_mod.time, "monotonic", lambda: now + 10)  # every sensor stale
    _coast(h, s, 20, t, feed=False)
    assert s.state == "running"


def test_gpx_manual_resume_while_coasting_counts_again():
    from opengpx_trainer.session import COAST_PAUSE_AFTER_S

    h, s, t = _ride_gpx_then_coast(0.0, COAST_PAUSE_AFTER_S + 1)
    assert s.state == "paused"
    s.resume()
    t = _coast(h, s, 2, t)
    assert s.state == "running"


def _erg_session(steps):
    h = FakeHub()
    s = RideSession(h, Profile(ftp_w=200, power_match=False), "erg", workout=Workout("W", steps))
    return h, s


def test_skip_step_starts_the_next_one_now():
    h, s = _erg_session([Step(60, 0.5, 0.5), Step(60, 1.0, 1.0), Step(60, 0.6, 0.6)])
    t, _ = _ride(h, s, 20)
    s.skip_step()
    assert s.workout_rev == 1
    assert s.workout.steps[0].duration_s == pytest.approx(s.elapsed_s)
    t, tel = _ride(h, s, 1, t0=t)
    assert (tel["step_index"], tel["target_w"], tel["workout_rev"]) == (1, 200, 1)
    assert tel["step_remaining_s"] == pytest.approx(59, abs=0.5)
    assert tel["workout_duration_s"] == pytest.approx(140, abs=0.5)  # 40 s skipped


def test_skipping_the_last_erg_step_finishes_the_ride():
    h, s = _erg_session([Step(60, 0.5, 0.5)])
    t, _ = _ride(h, s, 10)
    s.skip_step()
    _ride(h, s, 1, t0=t)
    assert s.state == "finished"
    with pytest.raises(ValueError):
        s.skip_step()  # nothing left to skip


def test_extend_step_keeps_its_target_longer():
    h, s = _erg_session([Step(60, 0.5, 0.5), Step(60, 1.0, 1.0)])
    t, _ = _ride(h, s, 50)
    s.extend_step(30)
    t, tel = _ride(h, s, 30, t0=t)  # 80 s: still in the first step
    assert (tel["step_index"], tel["target_w"]) == (0, 100)
    assert tel["step_remaining_s"] == pytest.approx(10, abs=0.5)
    with pytest.raises(ValueError):
        s.extend_step(0)


def test_gpx_wind_slows_or_pushes_the_rider_and_is_reported():
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    route = Route.from_gpx(make_gpx(grade=0.0))  # heading north
    tel = {}
    for name, wind_from in (("calm", None), ("head", 0), ("tail", 180), ("cross", 90)):
        h = FakeHub()
        kw = {} if wind_from is None else {"wind_kmh": 20, "wind_from_deg": wind_from}
        s = RideSession(h, Profile(), "gpx", route=route, **kw)
        _, tel[name] = _ride(h, s, 60, watts=250)
    assert tel["tail"]["speed_kmh"] > tel["calm"]["speed_kmh"] > tel["cross"]["speed_kmh"]
    assert tel["cross"]["speed_kmh"] > tel["head"]["speed_kmh"]
    assert (tel["head"]["wind_kmh"], tel["head"]["wind_from_deg"]) == (20, 0)
    assert tel["head"]["headwind_kmh"] == pytest.approx(20, abs=0.2)
    assert tel["tail"]["headwind_kmh"] == pytest.approx(-20, abs=0.2)
    assert tel["cross"]["crosswind_kmh"] == pytest.approx(20, abs=0.2)
    assert tel["calm"]["wind_kmh"] == 0 and tel["calm"]["headwind_kmh"] == 0


def test_erg_ride_ignores_the_wind():
    w = Workout("W", [Step(600, 0.8, 0.8)])
    res = {}
    for kmh in (0, 30):
        h = FakeHub()
        s = RideSession(h, Profile(), "erg", workout=w, wind_kmh=kmh, wind_from_deg=0)
        _, res[kmh] = _ride(h, s, 60, watts=200)
    assert res[30]["speed_kmh"] == res[0]["speed_kmh"]
    assert s.wind_kmh == 0


def test_step_edits_need_a_workout():
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    s = RideSession(FakeHub(), Profile(), "gpx", route=Route.from_gpx(make_gpx()))
    for edit in (s.skip_step, lambda: s.extend_step(30)):
        with pytest.raises(ValueError):
            edit()


# -- Sim mode (classic trainer simulation) ------------------------------------------------
def _slopes(h):
    return [g for x in h.targets if isinstance(x, tuple) and x[0] == "slope" for g in [x[1]]]


def test_sim_mode_sends_the_grade_times_the_trainer_effect():
    """ROADMAP 17b: the trainer simulates the road; the rider shifts and chooses the power."""
    h, s = _gpx_session(grade=0.06)
    s.adjust(target_mode="sim")
    _, tel = _ride(h, s, 10, watts=230)
    assert tel["target_w"] is None and tel["sent_target_w"] is None
    assert tel["trainer_effect_pct"] == 50 and tel["sim_grade_pct"] == pytest.approx(3.0)
    assert _slopes(h)[-1] == pytest.approx(0.03)
    assert not [x for x in h.targets[-20:] if not isinstance(x, tuple)]  # no ERG target
    assert s.recorder.samples[-1].target_w is None  # no target_power in the FIT
    assert tel["speed_kmh"] > 10  # the measured power drives the virtual bike as before


def test_sim_grade_changes_at_most_1_pct_per_second_in_0_1_pct_steps():
    h, s = _gpx_session(grade=0.06)
    s.adjust(target_mode="sim")
    t, _ = _ride(h, s, 4)
    n = len(_slopes(h))
    t, _ = _ride(h, s, 4, t0=t)
    assert len(set(_slopes(h)[n:])) == 1  # steady grade: always the same value
    s.adjust(trainer_effect_pct=100)  # 3 % -> 6 %: over 3 s, not at once
    t, tel = _ride(h, s, 1, t0=t)
    assert tel["sim_grade_pct"] == pytest.approx(4.0, abs=0.15)
    _, tel = _ride(h, s, 3, t0=t)
    assert tel["sim_grade_pct"] == pytest.approx(6.0)
    for g in _slopes(h):
        assert round(g * 1000) == pytest.approx(g * 1000, abs=1e-6)
    s.adjust(trainer_effect_pct=150)
    assert s.trainer_effect_pct == 100  # 0-100 %


def test_sim_mode_back_to_slope_erg():
    h, s = _gpx_session(grade=0.06)
    s.adjust(target_mode="sim")
    t, _ = _ride(h, s, 2)
    s.adjust(target_mode="slope")
    _, tel = _ride(h, s, 1, t0=t)
    assert tel["target_w"] is not None and tel["sim_grade_pct"] is None
    assert not isinstance(h.targets[-1], tuple)


def test_sim_mode_keeps_the_workout_targets_while_it_lasts():
    h, s, _ = _mixed_session([Step(20, 0.5, 0.5)], grade=0.06)
    s.adjust(target_mode="sim")
    t, tel = _ride(h, s, 10)
    assert tel["target_w"] == 125 and tel["sim_grade_pct"] is None  # the workout's
    _, tel = _ride(h, s, 15, t0=t)  # workout over: the trainer simulates the road
    assert tel["target_w"] is None and tel["sim_grade_pct"] == pytest.approx(3.0)


def test_sim_mode_only_on_gpx_rides():
    h = FakeHub()
    s = RideSession(h, Profile(), "erg", workout=Workout("w", [Step(60, 0.5, 0.5)]))
    with pytest.raises(ValueError):
        s.adjust(target_mode="sim")


def test_track_resistance_page_for_the_grade_only():
    from opengpx_trainer.ant import profiles as pf

    page = pf.encode_track_resistance(0.03)
    assert page[0] == 0x33 and page[7] == 0xFF  # trainer's default Crr
    assert page[5] | (page[6] << 8) == 20300  # (3 % + 200 %) / 0.01 %


# -- GPX route started part-way --------------------------------------------------------------
def test_gpx_ride_started_part_way_ends_at_the_route_end():
    """ROADMAP 20: start at km X, recorded distance from 0, the ride ends at the route's end."""
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    route = Route.from_gpx(make_gpx(grade=0.0))  # ~2.2 km
    total = route.total_distance_m
    h = FakeHub()
    s = RideSession(h, Profile(ftp_w=250, power_match=False), "gpx", route=route, start_m=1500)
    t, tel = 1000.0, s.tick(1000.0)
    assert tel["route_position_m"] == pytest.approx(1500) and tel["route_start_m"] == 1500
    assert tel["distance_m"] == 0
    assert tel["altitude_m"] == pytest.approx(route.point_at(1500).altitude_m, abs=0.5)
    while s.state != "finished" and t < 1000 + 600:
        h.feed(trainer=300, pm=300)
        tel = s.tick(t := t + 0.25)
    assert s.state == "finished"
    assert tel["distance_m"] == pytest.approx(total - 1500, abs=5)  # recorded from 0


def test_part_way_start_is_clamped_before_the_end():
    from opengpx_trainer.gpx.route import Route
    from tests.test_gpx_workouts import make_gpx

    route = Route.from_gpx(make_gpx(grade=0.0))
    s = RideSession(FakeHub(), Profile(), "gpx", route=route, start_m=1e6)
    assert s.start_m == pytest.approx(route.total_distance_m - 100)


def test_part_way_start_with_a_workout_loops_back_through_the_start():
    h, s, route = _mixed_session([Step(120, 0.8, 0.8)])
    s2 = RideSession(
        h, Profile(ftp_w=250, power_match=False), "gpx", route=route,
        workout=s.workout, start_m=300,
    )  # fmt: skip
    t, tel = _ride(h, s2, 60, watts=300)
    assert tel["lap"] >= 2  # went past the route's end and on from its start
    assert tel["route_position_m"] < route.total_distance_m


def test_free_ride_holds_the_riders_power_until_stopped():
    h = FakeHub()
    s = RideSession(h, Profile(ftp_w=250, power_match=False), "erg", free_ride_w=150)
    assert s.name == "Free ride" and s.free_ride
    t = 1000.0
    for _ in range(40):
        h.feed(trainer=150, pm=150)
        tel = s.tick(t := t + 0.25)
    assert s.state == "running" and tel["free_ride"] and tel["target_mode"] == "manual"
    assert tel["target_w"] == 150 and h.targets[-1] == 150
    assert tel["speed_kmh"] > 0  # virtual speed on the flat
    s.adjust(manual_target_w=175)  # +/- and arrows during the ride
    tel = s.tick(t := t + 0.25)
    assert tel["target_w"] == 175
    for _ in range(4 * 600):  # 10 min: a free ride has no end of its own
        h.feed(trainer=175, pm=175)
        s.tick(t := t + 0.25)
    assert s.state == "running"
    with pytest.raises(ValueError):
        s.adjust(target_mode="slope")  # no route
    with pytest.raises(ValueError):
        RideSession(h, Profile(), "erg")  # ERG still needs a workout or a power
