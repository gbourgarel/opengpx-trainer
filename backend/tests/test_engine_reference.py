"""Reference rides shared by the two engines: this one (session.py) and the browser's
(frontend/src/engine). The rides below are played here and written, inputs and results, to
frontend/checks/fixtures/engine.json; `npm run check` replays them in the browser engine.

After a deliberate change of the engine, rewrite the file, then bring the browser engine along:
``uv run python -m tests.test_engine_reference``
"""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import gpxpy
import pytest

from opengpx_trainer.ant.hub import Readings, SensorHub
from opengpx_trainer.gpx.route import Route
from opengpx_trainer.physics.estimate import estimate_route, estimate_workout_on_route
from opengpx_trainer.profile import Profile
from opengpx_trainer.session import RideSession
from opengpx_trainer.workouts.model import Workout

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "frontend" / "checks" / "fixtures" / "engine.json"
SAMPLE_EVERY = 20  # ticks between two compared telemetries
DT = 0.25

WORKOUT = {
    "name": "Mixed",
    "description": "",
    "source": "",
    "steps": [
        {"duration_s": 60, "start": 0.5, "end": 0.8, "unit": "ftp"},
        {"duration_s": 45, "start": None, "end": None, "unit": "ftp"},
        {"duration_s": 90, "start": 210, "end": 210, "unit": "watts"},
        {"duration_s": 30, "start": 1.1, "end": None, "unit": "ftp"},
    ],
}

# inputs: [from tick, trainer W, trainer rpm, power meter W, its rpm, heart rate]; None: silent
RIDES = {
    "route, wind, every target mode": {
        "ticks": 3600,
        "profile": {"speed_power_scale_pct": 5, "bike_preset": "gravel"},
        "start": {
            "mode": "gpx",
            "wind_kmh": 22,
            "wind_from_deg": 250,
            "temperature_c": 27,
            "relative_humidity": 0.8,
            "start_m": 900,
        },
        "inputs": [
            [0, 0, 0, None, None, 80],
            [12, 190, 85, 184, 86, 120],
            [900, 260, 88, 249, 88, 151],
            [1400, 240, 90, None, None, 155],  # the power meter goes silent
            [1700, 230, 91, 222, 90, 150],
            [2300, 0, 0, 0, 0, 140],  # coasting, then paused
            [2800, 300, 95, 291, 95, 160],
        ],
        "actions": [
            [600, "adjust", {"effort_pct": 120}],
            [1000, "adjust", {"target_mode": "manual"}],
            [1100, "adjust", {"manual_target_w": 285}],
            [1500, "adjust", {"target_mode": "slope"}],
            [1900, "adjust", {"target_mode": "sim", "trainer_effect_pct": 70}],
            [3100, "pause", None],
            [3200, "resume", None],
        ],
    },
    "workout on a route, from near its end": {
        "ticks": 3200,
        "profile": {"power_match": False, "ftp_w": 280},
        "start": {"mode": "gpx", "start_m": 7700, "wind_kmh": 10, "wind_from_deg": 20},
        "workout": WORKOUT,
        "inputs": [[0, 220, 90, None, None, None], [1600, 330, 92, None, None, 165]],
        "actions": [
            [300, "extend", 30],
            [500, "adjust", {"intensity_pct": 108}],
            [700, "skip", None],
        ],
    },
    "reversed route, to its end": {
        "ticks": 2400,
        "profile": {"power_source": "trainer"},
        "start": {"mode": "gpx", "reverse": True, "start_m": 6500},
        "inputs": [[0, 280, 90, 270, 90, 150]],
        "actions": [],
    },
    "ERG workout, to its end": {
        "ticks": 1100,
        "profile": {},
        "start": {"mode": "erg"},
        "workout": WORKOUT,
        "inputs": [
            [0, 150, 80, 144, 80, 110],
            [400, 0, 0, 0, 0, 120],
            [440, 215, 90, 205, 90, 140],
        ],
        "actions": [],
    },
    "free ride": {
        "ticks": 400,
        "profile": {},
        "start": {"mode": "erg", "free_ride_w": 150},
        "inputs": [[0, 150, 80, None, None, 110]],
        "actions": [[200, "adjust", {"manual_target_w": 175}]],
    },
}


class ScriptedHub(SensorHub):
    def __init__(self, inputs):
        super().__init__()
        self.inputs = inputs
        self.now = 0
        self.command = None

    def start(self): ...
    def stop(self): ...
    def set_user_configuration(self, *a): ...

    def set_target_power(self, w):
        self.command = ["power", round(w, 3)]

    def set_basic_resistance(self, p):
        self.command = ["free", 0]

    def set_slope(self, g):
        self.command = ["slope", round(g, 6)]

    def readings(self):
        _, tw, tc, pw, pc, hr = [x for x in self.inputs if x[0] <= self.now][-1]
        for role, v in (("trainer", tw), ("power_meter", pw), ("heart_rate", hr)):
            self.devices[role].connected = v is not None
        return Readings(tw, tc, None, pw, pc, hr, tw is not None, pw is not None, hr is not None)


def gpx_text() -> str:
    return (ROOT / "samples" / "sample_climb.gpx").read_text(encoding="utf-8")


def play(ride: dict) -> list[dict]:
    hub = ScriptedHub(ride["inputs"])
    start = dict(ride["start"])
    reverse = start.pop("reverse", False)
    route = Route.from_gpx(gpx_text(), reverse=reverse) if start["mode"] == "gpx" else None
    workout = Workout.from_dict(ride["workout"]) if "workout" in ride else None
    s = RideSession(hub, Profile.from_dict(ride["profile"]), workout=workout, route=route, **start)
    out = []
    for i in range(ride["ticks"]):
        hub.now = i
        for at, action, arg in ride["actions"]:
            if at == i:
                if action == "adjust":
                    s.adjust(**arg)
                elif action == "extend":
                    s.extend_step(arg)
                else:
                    getattr(s, {"skip": "skip_step"}.get(action, action))()
        # the wall clock too: the samples are recorded by second
        clock = SimpleNamespace(time=lambda t=1.8e9 + i * DT: t)
        with patch("opengpx_trainer.session.time", clock):
            tel = s.tick(i * DT)
        # here at once, as in the browser engine; in the app, in a thread: shown a tick later
        job = s.remaining_job()
        if job is not None:
            s.set_remaining(job())
            tel.update(s._remaining_telemetry())
        if i % SAMPLE_EVERY == 0 or i == ride["ticks"] - 1:
            skip = ("session_id", "lost_sensors")  # random, wall clock
            out.append({**{k: v for k, v in tel.items() if k not in skip}, "command": hub.command})
    return out


def engine_profile(p: Profile) -> dict:
    """The profile as the engine sees it: display units are not an engine input."""
    d = p.to_dict(redact_secrets=True)
    d.pop("units", None)
    return d


def build() -> dict:
    g = gpxpy.parse(gpx_text())
    pts = [p for t in g.tracks for seg in t.segments for p in seg.points]
    route = Route.from_gpx(gpx_text())
    w = Workout.from_dict(WORKOUT)
    profile = Profile()
    air = (5.0, 0.9)
    est = estimate_route(route, profile, 100.0, 15.0, 90.0, air, 1000.0)
    west = estimate_workout_on_route(route, profile, w, 100.0, 100.0, 15.0, 90.0, air, 7000.0)
    return {
        "dt": DT,
        "sample_every": SAMPLE_EVERY,
        "track": {
            "name": route.name,
            "lat": [p.latitude for p in pts],
            "lon": [p.longitude for p in pts],
            "ele": [p.elevation for p in pts],
        },
        "detail": {**route.summary(), **route.geometry(200)},
        "profile": engine_profile(profile),
        "estimate": [est.duration_s, est.distance_m, est.laps],
        "workout_estimate": [west.duration_s, west.distance_m, west.laps],
        "workout": {**w.to_dict(), "id": 1},
        "rides": {
            name: {
                **ride,
                "profile": engine_profile(Profile.from_dict(ride["profile"])),
                "telemetry": play(ride),
            }
            for name, ride in RIDES.items()
        },
    }


def same(a, b, path=""):
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for k in a:
            same(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list | tuple):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            same(x, y, f"{path}[{i}]")
    elif isinstance(a, float):
        assert a == pytest.approx(b, rel=1e-6, abs=1e-6), path
    else:
        assert a == b, path


def test_reference_rides_are_up_to_date():
    same(build(), json.loads(FIXTURE.read_text(encoding="utf-8")))


if __name__ == "__main__":
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(build(), separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{FIXTURE} written ({FIXTURE.stat().st_size // 1024} KB)")
