"""FastAPI application: REST API + live telemetry WebSocket + 4 Hz engine loop."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import asdict
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import account, auth, limits, version
from .ant.calibration import CalibrationError
from .ant.hub import SensorHub
from .ant.scan import scan_ant
from .ant.simulator import SimulatedHub
from .ble.scan import scan_ble
from .checkpoint import RideCheckpoint, load_checkpoint
from .envvars import env, flag
from .gpx.route import Route
from .physics.estimate import (
    Estimate,
    estimate_route,
    estimate_workout_on_route,
    profile_key,
)
from .profile import (
    BIKE_PRESETS,
    STANDARD_HUMIDITY,
    STANDARD_TEMPERATURE_C,
    Profile,
    ProfileError,
)
from .recording import (
    MAX_CARBS_G,
    MAX_WATER_ML,
    Athlete,
    Recorder,
    Sample,
    UsedSensor,
    write_ride_feedback,
)
from .sensors import MultiHub
from .session import RideSession, choose_power, w_per_kg
from .storage import Storage
from .textfile import decode_text
from .weather import current_weather
from .workouts.intervals_icu import IntervalsIcuClient
from .workouts.model import Workout
from .workouts.parsers import parse_workout

log = logging.getLogger(__name__)
TICK_S = 0.25
MAX_RIDE_SAMPLES = 24 * 3600  # a posted ride: 1 sample per second
# a client that has not taken a message for this long (asleep tablet, dead Wi-Fi) is dropped;
# it reconnects by itself when it wakes up
WS_SEND_TIMEOUT_S = 10.0
ROUTE_CACHE_SIZE = 16  # parsed routes kept for the estimates (~2 MB per 100 km)


def publish_latest(q: asyncio.Queue, msg: dict) -> None:
    """Put ``msg`` in a client's one-slot queue, replacing a message it has not taken yet:
    a slow client gets the latest telemetry, never a backlog, and never slows the engine."""
    with contextlib.suppress(asyncio.QueueEmpty):
        q.get_nowait()
    q.put_nowait(msg)


class HubBusy(RuntimeError):
    pass


class AppState:
    def __init__(self, storage: Storage):
        self.storage = storage
        self.profile = storage.load_profile()
        self.hub: SensorHub | None = None
        self.hub_kind: str | None = None
        self.session: RideSession | None = None
        # live telemetry: one slot per WebSocket client holding the latest message not sent yet
        # (see live()); the engine never waits for a client
        self.clients: dict[WebSocket, asyncio.Queue] = {}
        self.last_ride_id: int | None = None
        # route time estimates, by (route, options, the profile values they use): a long
        # route takes ~0.3 s; and the parsed routes they were computed on (parsing and
        # resampling the GPX is part of that cost; a Route is not changed once built and
        # route ids are never reused)
        self._estimates: dict[tuple, Estimate] = {}
        self._routes: OrderedDict[tuple[int, bool], Route] = OrderedDict()
        self._estimates_lock = threading.Lock()
        self._hub_lock = threading.Lock()
        # Last calibration results by hub kind, kept across reconnections while the app runs:
        # the Ride tab no longer nudges for a spin-down done earlier (the Tacx raises its
        # "calibration required" flag at every power-up and after a reboot)
        self._last_calibrations: dict[str | None, dict] = {}
        # Serialises everything that touches the current session: the engine tick (event
        # loop thread) and the sync endpoints (threadpool) used to race, e.g. a ride finishing
        # on its own while "Stop & save" was clicked got saved twice.
        self.session_lock = threading.RLock()
        self._save_lock = threading.Lock()  # one FIT write at a time (see save_session)

    def route_estimate(
        self,
        rid: int,
        reverse: bool = False,
        wind_kmh: float = 0.0,
        wind_from_deg: float = 0.0,
        workout_id: int | None = None,
        temperature_c: float | None = None,
        relative_humidity: float | None = None,
        start_m: float = 0.0,
    ) -> Estimate | None:
        """Estimated time of a route (or distance covered during a workout on it), memoised
        for the current profile (air: the given one, else standard air). None when the route
        (or workout) does not exist."""
        p = self.profile
        air = (
            STANDARD_TEMPERATURE_C if temperature_c is None else temperature_c,
            STANDARD_HUMIDITY if relative_humidity is None else relative_humidity,
        )
        key = (
            rid,
            reverse,
            wind_kmh,
            wind_from_deg,
            workout_id,
            air,
            round(start_m),
            profile_key(p, air),
        )
        with self._estimates_lock:
            if key in self._estimates:
                return self._estimates[key]
        route = self.parsed_route(rid, reverse)
        if route is None:
            return None
        start_m = min(start_m, max(route.total_distance_m - 100.0, 0.0))  # as the ride does
        if workout_id is None:
            est = estimate_route(route, p, 100.0, wind_kmh, wind_from_deg, air, start_m)
        else:
            d = self.storage.get_workout(workout_id)
            if d is None:
                return None
            w = Workout.from_dict(d)
            est = estimate_workout_on_route(
                route, p, w, 100.0, 100.0, wind_kmh, wind_from_deg, air, start_m
            )
        with self._estimates_lock:
            if len(self._estimates) > 500:
                self._estimates.clear()
            self._estimates[key] = est
        return est

    def parsed_route(self, rid: int, reverse: bool = False) -> Route | None:
        """The route as the estimates use it, parsed once (the most recent ones kept)."""
        with self._estimates_lock:
            route = self._routes.get((rid, reverse))
            if route is not None:
                self._routes.move_to_end((rid, reverse))
                return route
        stored = self.storage.get_route(rid)
        if stored is None:
            return None
        name, gpx = stored
        route = Route.from_gpx(gpx, reverse=reverse, name=name)
        with self._estimates_lock:
            self._routes[(rid, reverse)] = route
            while len(self._routes) > ROUTE_CACHE_SIZE:
                self._routes.popitem(last=False)
        return route

    def forget_route(self, rid: int) -> None:
        with self._estimates_lock:
            for reverse in (False, True):
                self._routes.pop((rid, reverse), None)
            self._estimates = {k: e for k, e in self._estimates.items() if k[0] != rid}

    def connect(self, kind: str) -> None:
        # One connection attempt at a time: two concurrent requests (double click) used to
        # open two ANT nodes on the same USB stick and leak a reader thread spinning on errors.
        if not self._hub_lock.acquire(blocking=False):
            raise HubBusy("A connection is already in progress")
        try:
            self._disconnect_locked()
            if kind == "simulator":
                hub: SensorHub = SimulatedHub()
            else:
                # real sensors: each role on ANT+ or Bluetooth, as chosen in the profile
                kind = "devices"
                hub = MultiHub(self.profile)
            try:
                hub.start()
            except Exception:
                hub.stop()  # release the USB device if start failed half-way
                raise
            for role, cal in self._last_calibrations.get(kind, {}).items():
                hub.devices[role].calibration = cal
            # the swap only (hub.start() above is slow): never in the middle of a tick
            with self.session_lock:
                self.hub, self.hub_kind = hub, kind
                if self.session is not None:
                    # keep an existing ride driving the trainer through the *new* hub;
                    # otherwise it would keep reading/commanding the stopped one
                    self.session.attach_hub(hub)
        finally:
            self._hub_lock.release()

    def disconnect(self) -> None:
        with self._hub_lock:
            self._disconnect_locked()

    def scan_ant_devices(self, seconds: float) -> list[dict]:
        """ANT+ scan without interrupting anything: on the connected hub's own node when ANT+
        is in use, otherwise stand-alone on the free stick (holding the hub lock so a
        concurrent connect cannot grab the stick mid-scan)."""
        ant = getattr(self.hub, "ant", None)
        if ant is not None and getattr(ant, "_running", False):
            return ant.scan(seconds)
        if not self._hub_lock.acquire(blocking=False):
            raise HubBusy("A connection is in progress, try again")
        try:
            return scan_ant(seconds)
        finally:
            self._hub_lock.release()

    def _disconnect_locked(self) -> None:
        # unhooked under the session lock (the engine and the endpoints read self.hub), then
        # stopped outside it: stopping the ANT+ node / BLE clients takes a while
        with self.session_lock:
            old, kind = self.hub, self.hub_kind
            self.hub, self.hub_kind = None, None
            if old is not None:
                self._last_calibrations[kind] = {
                    role: d.calibration
                    for role, d in old.devices.items()
                    if d.calibration is not None and not d.calibration.active
                }
        if old is not None:
            old.stop()

    def save_session(self, s: RideSession) -> dict | None:
        """Write a finished ride's FIT file and history row, at most once per session.

        Blocking (~5 s for a 2 h ride): call it from a worker thread, never the event loop.
        It holds its own save lock, not ``session_lock``, so engine ticks and the other
        endpoints keep running while the file is written. A finished ride records no more
        samples, so it is safe to read them outside the session lock.
        """
        with self._save_lock:
            if s.saved is not None:
                return s.saved
            with self.session_lock:
                s.finish()  # no-op when already finished; guarantees the samples are final
                rec = s.recorder.snapshot()
                # the last seconds too, in case we die during the (long) FIT write
                s.checkpoint_now(time.monotonic(), final=True)
            if not rec.samples:
                return None
            started = s.started_at or dt.datetime.now(dt.UTC)
            wname = s.workout.name if s.workout is not None else None
            s.saved = self._store_ride(
                self.storage,
                self.profile,
                rec,
                started,
                s.mode,
                s.name,
                s.id,
                wname,
                s.start_request,
            )
            if s.checkpoint is not None:
                s.checkpoint.discard()
            return s.saved

    def _store_ride(
        self,
        storage: Storage,
        p: Profile,
        rec: Recorder,
        started: dt.datetime,
        mode: str,
        name: str,
        ride_key: str,
        workout_name: str | None = None,
        start: dict | None = None,
        utc_offset_s: int | None = None,
    ) -> dict:
        fname = f"{started:%Y%m%d-%H%M%S}-{mode}-{ride_key[:6]}.fit"
        athlete = Athlete(
            ftp_w=p.ftp_w,
            weight_kg=p.rider_mass_kg,
            max_hr_bpm=p.max_hr_bpm,
            threshold_hr_bpm=p.threshold_hr_bpm,
        )
        path = rec.write_fit(storage.rides_dir / fname, athlete, workout_name or name, utc_offset_s)
        summary = rec.summary()
        rid = storage.add_ride(
            started.isoformat(timespec="seconds"), mode, name, summary, str(path), ride_key, start
        )
        self.last_ride_id = rid
        return {"ride_id": rid, **summary}

    def recover_rides(self) -> list[dict]:
        """Save the rides left unfinished by a crash (checkpoint files) into the history."""
        out = []
        for path in sorted(self.storage.checkpoints_dir.glob("*.jsonl")):
            try:
                header, samples, sensors = load_checkpoint(path)
                done = self.storage.ride_for_session(header.get("session_id") or path.stem)
                if done is not None:
                    # saved, then the app stopped before removing the checkpoint
                    log.info("Checkpoint %s already saved as #%s", path.name, done["id"])
                elif samples:
                    started = (
                        dt.datetime.fromisoformat(header["started_at"])
                        if header.get("started_at")
                        else dt.datetime.fromtimestamp(samples[0].timestamp_s, dt.UTC)
                    )
                    saved = self._store_ride(
                        self.storage,
                        self.profile,
                        Recorder.from_samples(samples, sensors),
                        started,
                        header.get("mode", "ride"),
                        f"{header.get('name', 'Ride')} (recovered)",
                        header.get("session_id") or path.stem,
                        start=header.get("start"),
                    )
                    log.info("Recovered unfinished ride %s as #%s", path.name, saved["ride_id"])
                    out.append(saved)
                path.unlink()
            except Exception:
                log.exception("Cannot recover %s, renamed to .bad", path.name)
                path.replace(path.with_suffix(".bad"))
        return out

    def idle_telemetry(self) -> dict:
        if self.hub is None:
            return {"state": "disconnected"}
        r = self.hub.readings()
        pc = choose_power(r, self.profile.power_source)
        return {
            "state": "idle",
            "power_w": pc.power_w and round(pc.power_w),
            "power_wkg": w_per_kg(pc.power_w, self.profile.rider_mass_kg),
            "rider_mass_kg": self.profile.rider_mass_kg,
            "power_source": pc.source,
            "cadence_source": pc.cadence_source,
            "trainer_power_w": r.trainer_power_w and round(r.trainer_power_w),
            "pm_power_w": r.pm_power_w and round(r.pm_power_w),
            "cadence_rpm": pc.cadence_rpm and round(pc.cadence_rpm),
            "heart_rate_bpm": r.heart_rate_bpm and round(r.heart_rate_bpm),
        }


# --------------------------------------------------------------------------------------
# request bodies
class ConnectBody(BaseModel):
    # "devices": the real sensors from the profile (ANT+ and/or BLE); "ant" kept as an alias
    kind: Literal["devices", "ant", "simulator"] = "devices"


class CalibrateBody(BaseModel):
    role: Literal["trainer", "power_meter"]


class StartBody(BaseModel):
    mode: Literal["erg", "gpx"]
    workout_id: int | None = None
    route_id: int | None = None
    # GPX rides: wind speed and the direction it blows from (deg, 0 = north); ignored in ERG
    wind_kmh: float = Field(0.0, ge=0.0, le=150.0)
    wind_from_deg: float = Field(0.0, ge=0.0, le=360.0)
    # GPX rides: ride the route from its end to its start
    reverse: bool = False
    # GPX rides: air of the ride (conditions chosen at start, e.g. today's weather); not
    # given, and ERG rides: standard air (15 degC, 50 %)
    temperature_c: float | None = Field(None, ge=-30.0, le=50.0)
    relative_humidity: float | None = Field(None, ge=0.0, le=1.0)
    # GPX rides: start this far along the route (in the direction ridden), up to its end
    start_m: float = Field(0.0, ge=0.0)
    # ERG without workout_id: a free ride at this power (W), changed during the ride
    free_ride_w: float | None = Field(None, ge=0.0, le=2000.0)


class FeedbackBody(BaseModel):
    rpe: int | None = Field(None, ge=1, le=10)
    feel: int | None = None  # 0, 25, 50, 75 or 100 (checked by write_ride_feedback)
    carbs_g: int | None = Field(None, ge=0, le=MAX_CARBS_G)  # carbohydrates eaten
    water_ml: int | None = Field(None, ge=0, le=MAX_WATER_ML)  # water drunk


class RideBody(BaseModel):
    """A ride recorded by the browser engine (frontend/src/engine), to store."""

    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    user_id: int | None = None  # --accounts: who rode it
    mode: Literal["erg", "gpx"]
    name: str = Field(max_length=300)
    started_at: dt.datetime
    # the rider's local time: the server may be in another time zone
    utc_offset_s: int | None = Field(None, ge=-14 * 3600, le=14 * 3600)
    workout_name: str | None = Field(None, max_length=300)
    start: StartBody
    samples: list[Sample] = Field(min_length=1, max_length=MAX_RIDE_SAMPLES)
    sensors: list[UsedSensor] = Field(default_factory=list, max_length=20)


class DeleteAccountBody(BaseModel):
    password: str = Field(max_length=auth.PASSWORD_MAX)


class RenameBody(BaseModel):
    name: str = Field(max_length=100)


# characters a file name cannot hold on Windows / macOS / Linux, and control characters
_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')


def fit_download_name(ride: dict) -> str:
    """File name of a ride's FIT download: its date and name ("2026-12-06 Sweet Spot.fit"),
    so a file uploaded by hand (Strava, Garmin Connect…) is easy to recognise."""
    name = _UNSAFE_FILENAME.sub(" ", ride.get("name") or "").strip(" .")
    name = re.sub(r"\s+", " ", name)[:80].strip()
    date = (ride.get("started_at") or "")[:10]
    stem = " ".join(p for p in (date, name) if p) or Path(ride["fit_path"]).stem
    return f"{stem}.fit"


class AdjustBody(BaseModel):
    intensity_pct: float | None = None
    effort_pct: float | None = None
    target_mode: Literal["slope", "manual", "sim"] | None = None
    manual_target_w: float | None = None
    trainer_effect_pct: float | None = None  # Sim: share of the grade sent to the trainer


class StepBody(BaseModel):
    action: Literal["skip", "extend"]
    seconds: float = 60.0  # extend only


def require_steps(w: Workout) -> None:
    """A workout with nothing to ride (no steps, or only zero-length ones) is refused: the
    ride would finish, and save a one-sample activity, on the first pedal stroke."""
    if w.duration_s <= 0:
        raise HTTPException(422, "This workout is empty (no steps with a duration)")


# served by the page itself with --browser-engine
ENGINE_PATHS = ("/api/session/", "/api/devices", "/api/simulator")
# with --accounts, the only API paths open to someone not signed in
PUBLIC_PATHS = ("/api/auth/", "/api/config", "/api/version")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def same_origin(origin: str | None, host: str | None) -> bool:
    """Whether a request may act on the app: no ``Origin`` (curl, scripts, same-origin GETs)
    or the app's own address (scheme://host[:port] matching the ``Host`` header).

    Any page open in the same browser can send "simple" requests (a POST without a body, a
    multipart form) to the app and open its WebSocket; CORS only hides the answer. Browsers
    always send ``Origin`` on those, so refusing a foreign one blocks them. DNS rebinding
    (a foreign name resolving to this machine) is not covered: it would need a list of
    allowed host names, judged not worth it for an app on a private network (README)."""
    if origin is None:
        return True
    parts = urlsplit(origin)  # "null" (sandboxed frame, file://) -> no netloc: refused
    return (
        host is not None
        and parts.scheme in ("http", "https")
        and parts.netloc.lower() == host.lower()
    )


class FrontendFiles(StaticFiles):
    """The built UI. Only the files of ``assets/`` have a content hash in their name; the others
    (``index.html`` first) are revalidated at each use: a browser keeping an old page would ask
    for scripts that an update has removed."""

    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        if not scope["path"].startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache"
        return response


def frontend_dir() -> Path | None:
    """The built UI to serve: ``OPENGPX_TRAINER_FRONTEND``, else the copy packaged in the wheel
    (``opengpx_trainer/web``, see ``hatch_build.py``), else ``frontend/dist`` of the
    repository."""
    custom = env("FRONTEND")
    here = Path(__file__).resolve().parent
    candidates = [Path(custom)] if custom else [here / "web", here.parents[2] / "frontend" / "dist"]
    return next((d for d in candidates if d.is_dir()), None)


def create_app(storage: Storage | None = None) -> FastAPI:
    st = AppState(storage or Storage())
    # the Simulator button only with --simulator / OPENGPX_TRAINER_SIMULATOR=1 (development,
    # demos); the API itself stays available (end-to-end checks connect it directly)
    simulator_offered = flag("SIMULATOR")
    # --browser-engine: sensors, ride and estimates run in the page (frontend/src/engine); this
    # server only stores, and has no engine loop
    browser_engine = flag("BROWSER_ENGINE")
    # --accounts: the hosted version, each user with their own library, history and profile
    accounts = auth.Accounts(st.storage) if flag("ACCOUNTS") else None
    if accounts is not None:
        browser_engine = True  # the server holds one ride: it cannot ride for several users

    saving: set[asyncio.Task] = set()  # strong refs to the background FIT writes
    upload_lock = asyncio.Lock()  # one intervals.icu upload at a time: never the same ride twice

    def save_in_background(s: RideSession) -> None:
        # once per session; the write runs in a worker thread so ticks keep coming
        if s.save_started:
            return
        s.save_started = True
        task = asyncio.create_task(asyncio.to_thread(st.save_session, s))
        saving.add(task)

        def done(t: asyncio.Task) -> None:
            saving.discard(t)
            if not t.cancelled() and t.exception() is not None:
                log.error("saving the ride failed", exc_info=t.exception())

        task.add_done_callback(done)

    estimates_running: set[asyncio.Task] = set()  # keep a reference until done

    async def run_remaining(s: RideSession, job) -> None:
        """Live estimate of a GPX ride, in the threadpool (~2 ms per km left)."""
        try:
            rem = await asyncio.to_thread(job)
        except Exception:
            log.exception("live estimate failed")
            rem = None
        with st.session_lock:
            s.set_remaining(rem)

    async def engine_loop():
        while True:
            try:
                job = None
                with st.session_lock:
                    s = st.session  # read once: stop() may clear it from another thread
                    if s is not None and st.hub is not None:
                        tel = s.tick()
                        s.checkpoint_now(time.monotonic())
                        if tel["state"] == "finished":
                            tel["saved"] = s.saved  # None while the FIT is being written
                            save_in_background(s)
                        job = s.remaining_job()
                    else:
                        tel = st.idle_telemetry()
                if job is not None:
                    task = asyncio.create_task(run_remaining(s, job))
                    estimates_running.add(task)
                    task.add_done_callback(estimates_running.discard)
                tel["devices"] = st.hub.status() if st.hub else {}
                tel["hub"] = st.hub_kind
                tel["simulator_offered"] = simulator_offered
                if isinstance(st.hub, SimulatedHub):
                    tel["sim"] = asdict(st.hub.settings)
                for q in list(st.clients.values()):
                    publish_latest(q, tel)
            except Exception:
                log.exception("engine tick failed")
            await asyncio.sleep(TICK_S)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            await asyncio.to_thread(st.recover_rides)  # rides left by a crash -> history
        except Exception:
            log.exception("recovering unfinished rides failed")
        task = None if browser_engine else asyncio.create_task(engine_loop())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
            st.disconnect()
            st.storage.close()

    # no API description on a public server
    docs = {} if accounts is None else {"docs_url": None, "redoc_url": None, "openapi_url": None}
    app = FastAPI(title="OpenGPX Trainer", lifespan=lifespan, **docs)
    app.state.st = st
    app.state.accounts = accounts
    if accounts is not None:
        app.include_router(auth.router(accounts))

    if accounts is not None:

        @app.middleware("http")
        async def hosted_protections(request: Request, call_next):
            if request.method not in SAFE_METHODS:
                # a body of unknown length could be of any size; browsers always declare it
                length = request.headers.get("content-length", "0")
                if "transfer-encoding" in request.headers or not length.isdigit():
                    return JSONResponse({"detail": "Content-Length required"}, status_code=411)
                if int(length) > limits.body_limit(request.url.path):
                    return JSONResponse({"detail": "Too large"}, status_code=413)
            response = await call_next(request)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            if request.url.scheme == "https":
                response.headers["Strict-Transport-Security"] = "max-age=31536000"
            return response

    @app.middleware("http")
    async def refuse_cross_site(request: Request, call_next):
        # reads are already protected by CORS (no CORS headers: the page cannot see them)
        if request.method not in SAFE_METHODS and not same_origin(
            request.headers.get("origin"), request.headers.get("host")
        ):
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
        if browser_engine and request.url.path.startswith(ENGINE_PATHS):
            return JSONResponse({"detail": "The ride engine runs in the browser"}, status_code=404)
        path = request.url.path
        if accounts is not None and path.startswith("/api/") and not path.startswith(PUBLIC_PATHS):
            user = accounts.session_user(request.cookies.get(auth.COOKIE))
            if user is None:
                return JSONResponse({"detail": "Not signed in"}, status_code=401)
            request.state.user = user
        return await call_next(request)

    # every endpoint reads and writes through these two: the signed-in user's library, history
    # and profile (without accounts, the only ones)
    def library(request: Request) -> Storage:
        if accounts is None:
            return st.storage
        return st.storage.for_user(request.state.user.scope)

    def profile_of(request: Request) -> Profile:
        return st.profile if accounts is None else library(request).load_profile()

    @app.get("/api/config")
    def get_config(request: Request):
        user = accounts and accounts.session_user(request.cookies.get(auth.COOKIE))
        return {
            "engine": "browser" if browser_engine else "server",
            "simulator_offered": simulator_offered,
            "accounts": accounts is not None,
            "user": auth.user_info(user),
        }

    @app.get("/api/version")
    def get_version():
        """The installed version (Help tab), None when the package is not installed."""
        return {"version": version()}

    # -- account (--accounts) ------------------------------------------------------------
    if accounts is not None:

        @app.get("/api/account/export")
        def export_account(request: Request):
            return Response(
                account.export_zip(library(request)),
                media_type="application/zip",
                headers={"Content-Disposition": 'attachment; filename="opengpx-trainer.zip"'},
            )

        @app.post("/api/account/delete")
        def delete_account(body: DeleteAccountBody, request: Request, response: Response):
            user = request.state.user
            try:
                # a session left open is not enough
                accounts.limited_login(user.name, body.password, auth.client_address(request))
                account.delete_user(accounts, user)
            except auth.TooManyAttempts as e:
                raise HTTPException(429, str(e)) from e
            except auth.AuthError as e:
                raise HTTPException(403, str(e)) from e
            except ValueError as e:
                raise HTTPException(409, str(e)) from e
            response.delete_cookie(auth.COOKIE)
            return {"ok": True}

    # -- profile ------------------------------------------------------------------------
    @app.get("/api/profile")
    def get_profile(request: Request):
        return profile_of(request).to_dict(redact_secrets=True)

    @app.get("/api/bike-presets")
    def get_bike_presets():
        return [{"id": key, **asdict(p)} for key, p in BIKE_PRESETS.items()]

    @app.put("/api/profile")
    def put_profile(body: dict, request: Request):
        previous = profile_of(request)
        current = previous.to_dict()
        if not body.get("intervals_api_key"):
            body.pop("intervals_api_key", None)  # keep stored key unless a new one is sent
        current.update(body)
        dev_keys = tuple(
            f"{role}_{what}"
            for role in ("trainer", "power_meter", "heart_rate")
            for what in ("transport", "device_number", "ble_id")
        )
        try:
            p = Profile.from_dict(current)  # validates types and bounds of every field
        except ProfileError as e:
            raise HTTPException(422, f"Invalid profile: {e}") from e
        devices_changed = any(getattr(p, k) != getattr(previous, k) for k in dev_keys)
        if accounts is None:
            st.profile = p
        library(request).save_profile(p)
        out = p.to_dict(redact_secrets=True)
        # apply the new device choice right away when connected and no ride is in progress; one
        # ready to start counts: a failed reconnection would leave it without sensors, hidden
        riding = st.session is not None and st.session.state != "finished"
        if devices_changed and st.hub_kind == "devices":
            if riding:
                out["devices_note"] = "Devices saved; reconnect after the ride to apply."
            else:
                try:
                    st.connect("devices")
                    out["devices_note"] = "Sensors reconnected with the new devices."
                except Exception as e:
                    out["devices_note"] = f"Saved, but reconnecting failed: {e}"
        return out

    # -- devices ------------------------------------------------------------------------
    @app.post("/api/devices/connect")
    def connect(body: ConnectBody):
        try:
            st.connect(body.kind)
        except HubBusy as e:
            raise HTTPException(409, str(e)) from e
        except Exception as e:
            log.exception("Connecting %s failed", body.kind)
            raise HTTPException(503, str(e)) from e
        return {"hub": st.hub_kind, "warnings": getattr(st.hub, "warnings", [])}

    @app.post("/api/devices/scan")
    async def scan(seconds: float = 6.0):
        """List ANT+ and BLE sensors in range, without disconnecting the current sensors."""
        seconds = max(2.0, min(seconds, 20.0))
        with st.session_lock:
            if st.session is not None and st.session.state in ("running", "paused"):
                raise HTTPException(409, "Not during a ride")
        result: dict = {"ant": [], "ble": [], "errors": {}}

        async def ant_part():
            try:
                result["ant"] = await asyncio.to_thread(st.scan_ant_devices, seconds)
            except Exception as e:
                result["errors"]["ant"] = str(e)

        async def ble_part():
            try:
                result["ble"] = await scan_ble(seconds)
            except Exception as e:
                result["errors"]["ble"] = str(e)

        await asyncio.gather(ant_part(), ble_part())
        return result

    @app.post("/api/devices/disconnect")
    def disconnect():
        # Not during a ride: without a hub the engine no longer ticks the session, so the ride
        # vanished from the screen (no Stop button), stopped recording and the trainer was no
        # longer driven. Stop the ride first (it is saved), then disconnect.
        with st.session_lock:
            if st.session is not None and st.session.state in ("ready", "running", "paused"):
                raise HTTPException(409, "A ride is in progress: stop it first")
        st.disconnect()  # outside the lock: stopping the hub can take seconds (BLE)
        return {"hub": None}

    @app.post("/api/devices/calibrate")
    def calibrate(body: CalibrateBody):
        """Start a spin-down (trainer) or zero offset (power meter); progress and result are
        in the devices status (``devices[role].calibration``, also in the telemetry).

        During a ride, only while it is paused (the Tacx wants a warm-up first): the ride
        stays paused meanwhile and resumes on the next pedal stroke once it is over."""
        with st.session_lock:
            if st.session is not None and st.session.state == "running":
                raise HTTPException(409, "Pause the ride first")
            if st.hub is None:
                raise HTTPException(409, "No sensors connected")
            try:
                status = st.hub.start_calibration(body.role)
            except CalibrationError as e:
                raise HTTPException(409, str(e)) from e
            if st.session is not None and st.session.state == "paused":
                st.session.resume_on_pedalling()
        log.info("Calibration of the %s started", body.role)
        return status.to_dict()

    @app.post("/api/devices/calibrate/cancel")
    def cancel_calibration():
        if st.hub is not None:
            st.hub.cancel_calibration()
        return {"ok": True}

    @app.get("/api/devices")
    def devices():
        return {"hub": st.hub_kind, "devices": st.hub.status() if st.hub else {}}

    # -- simulator (fake power input) -----------------------------------------------------
    def require_sim() -> SimulatedHub:
        if not isinstance(st.hub, SimulatedHub):
            raise HTTPException(409, "Simulator is not the connected hub")
        return st.hub

    @app.get("/api/simulator")
    def get_sim():
        return asdict(require_sim().settings)

    @app.put("/api/simulator")
    def put_sim(body: dict):
        try:
            return asdict(require_sim().update_settings(**body))
        except (TypeError, ValueError) as e:
            raise HTTPException(422, str(e)) from e

    # -- workouts -----------------------------------------------------------------------
    @app.get("/api/workouts")
    def list_workouts(request: Request):
        return library(request).list_workouts()

    @app.post("/api/workouts/import")
    async def import_workout(request: Request, file: UploadFile = File(...)):
        text = decode_text(await file.read())
        # off the event loop, like the route import (the storage may wait for its lock)
        try:
            w = await asyncio.to_thread(parse_workout, text, file.filename or "workout.zwo")
        except Exception as e:
            raise HTTPException(422, f"Cannot parse workout: {e}") from e
        require_steps(w)
        wid = await asyncio.to_thread(library(request).add_workout, w.to_dict())
        return {"id": wid, **w.to_dict()}

    @app.get("/api/workouts/{wid}")
    def get_workout(wid: int, request: Request):
        d = library(request).get_workout(wid)
        if d is None:
            raise HTTPException(404, "Workout not found")
        return {"id": wid, **d}

    @app.delete("/api/workouts/{wid}")
    def delete_workout(wid: int, request: Request):
        # under the lock: a ride cannot start on this workout between the check and the delete
        with st.session_lock:
            if st.session is not None and st.session.workout_id == wid:
                raise HTTPException(409, "This workout is used by the ride in progress")
            library(request).delete_workout(wid)
        return {"ok": True}

    def intervals_client(request: Request) -> IntervalsIcuClient:
        p = profile_of(request)
        try:
            return IntervalsIcuClient(p.intervals_api_key, p.intervals_athlete_id)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/intervals/planned")
    async def intervals_planned(
        request: Request, days_back: int = 1, days_ahead: int = 7, today: dt.date | None = None
    ):
        """``today``: the user's date (the server may be in another time zone)."""
        c = intervals_client(request)
        today = today or dt.date.today()
        try:
            return await c.planned_workouts(
                today - dt.timedelta(days=days_back), today + dt.timedelta(days=days_ahead)
            )
        except Exception as e:
            raise HTTPException(502, f"intervals.icu error: {e}") from e
        finally:
            await c.aclose()

    @app.post("/api/intervals/import/{event_id}")
    async def intervals_import(event_id: str, request: Request):
        c = intervals_client(request)
        try:
            w = await c.download_workout(event_id)
        except Exception as e:
            raise HTTPException(502, f"intervals.icu error: {e}") from e
        finally:
            await c.aclose()
        require_steps(w)
        wid = await asyncio.to_thread(library(request).add_workout, w.to_dict())
        return {"id": wid, **w.to_dict()}

    # -- routes -------------------------------------------------------------------------
    @app.get("/api/routes")
    def list_routes(request: Request):
        # with the estimated time at 100 % effort, no wind (memoised; sync: threadpool)
        if browser_engine:  # estimates are computed in the page, when a route is opened
            return library(request).list_routes()
        out = []
        for r in st.storage.list_routes():
            try:
                est = st.route_estimate(r["id"])
            except Exception:
                log.exception("Cannot estimate route %s", r["id"])
                est = None
            out.append({**r, "estimate_s": None if est is None else round(est.duration_s)})
        return out

    @app.get("/api/routes/{rid}/estimate")
    def route_estimate(
        rid: int,
        reverse: bool = False,
        wind_kmh: float = Query(0.0, ge=0.0, le=150.0),
        wind_from_deg: float = Query(0.0, ge=0.0, le=360.0),
        workout_id: int | None = None,
        temperature_c: float | None = Query(None, ge=-30.0, le=50.0),
        relative_humidity: float | None = Query(None, ge=0.0, le=1.0),
        start_m: float = Query(0.0, ge=0.0),
    ):
        """Estimated time to ride the route (100 % effort), or with ``workout_id`` the
        distance covered during that workout on it (the route loops); from ``start_m``."""
        if browser_engine:
            raise HTTPException(404, "Estimates are computed in the browser")
        est = st.route_estimate(
            rid,
            reverse,
            wind_kmh,
            wind_from_deg,
            workout_id,
            temperature_c,
            relative_humidity,
            start_m,
        )
        if est is None:
            raise HTTPException(404, "Route or workout not found")
        return {
            "duration_s": round(est.duration_s),
            "distance_m": round(est.distance_m),
            "laps": round(est.laps, 2),
        }

    @app.get("/api/routes/{rid}/weather")
    def route_weather(rid: int, request: Request):
        """Current weather averaged along the route (Open-Meteo), wind at rider height. A sync
        endpoint: the request runs in the threadpool, never on the event loop."""
        gpx = library(request).get_route_gpx(rid)
        if gpx is None:
            raise HTTPException(404, "Route not found")
        try:
            w = current_weather(Route.from_gpx(gpx))
        except Exception as e:
            raise HTTPException(502, f"Open-Meteo error: {e}") from e
        return asdict(w)

    @app.post("/api/routes/import")
    async def import_route(request: Request, file: UploadFile = File(...)):
        text = decode_text(await file.read())
        # parsing + resampling a long GPX takes a while: off the event loop (engine ticks)
        try:
            route = await asyncio.to_thread(Route.from_gpx, text)
        except Exception as e:
            raise HTTPException(422, f"Cannot parse GPX: {e}") from e
        if route.name == "Route" and file.filename:
            route.name = Path(file.filename).stem
        add = library(request).add_route
        rid = await asyncio.to_thread(add, route.name, text, route.summary())
        return {"id": rid, **route.summary()}

    def load_route(db: Storage, rid: int, reverse: bool = False) -> Route:
        stored = db.get_route(rid)
        if stored is None:
            raise HTTPException(404, "Route not found")
        name, gpx = stored
        return Route.from_gpx(gpx, reverse=reverse, name=name)

    @app.get("/api/routes/{rid}")
    def get_route(rid: int, request: Request, reverse: bool = False):
        r = load_route(library(request), rid, reverse)
        return {"id": rid, "reversed": reverse, **r.summary(), **r.geometry()}

    @app.get("/api/routes/{rid}/gpx")
    def get_route_gpx(rid: int, request: Request):
        """The file as imported, for the browser engine (which resamples it itself)."""
        stored = library(request).get_route(rid)
        if stored is None:
            raise HTTPException(404, "Route not found")
        name, gpx = stored
        return {"name": name, "gpx": gpx}

    @app.delete("/api/routes/{rid}")
    def delete_route(rid: int, request: Request):
        # the other devices rebuild the ride view from this route: keep it while it is ridden
        with st.session_lock:
            if st.session is not None and st.session.route_id == rid:
                raise HTTPException(409, "This route is used by the ride in progress")
            library(request).delete_route(rid)
        st.forget_route(rid)
        return {"ok": True}

    # -- session ------------------------------------------------------------------------
    # Every endpoint below holds st.session_lock while it reads or changes the session, so it
    # never interleaves with an engine tick (which runs on the event loop thread).
    @app.post("/api/session/start")
    def start_session(body: StartBody):
        workout = route = None
        # ERG needs a workout (or is a free ride); GPX needs a route and may also follow a
        # workout (mixed mode)
        free_ride = body.mode == "erg" and body.workout_id is None and body.free_ride_w is not None
        if (body.mode == "erg" and not free_ride) or body.workout_id is not None:
            d = st.storage.get_workout(body.workout_id or -1)
            if d is None:
                raise HTTPException(404, "Workout not found")
            workout = Workout.from_dict(d)
            require_steps(workout)  # one stored before imports checked it
        if body.mode == "gpx":
            # parsing a GPX: done outside the lock
            route = load_route(st.storage, body.route_id or -1, body.reverse)
        with st.session_lock:
            if st.hub is None:
                raise HTTPException(409, "Connect sensors first")
            if st.session is not None and st.session.state in ("running", "paused"):
                raise HTTPException(409, "A session is already in progress")
            gpx = route is not None  # the conditions of the ride: GPX only (ERG: standard air)
            st.session = RideSession(
                st.hub,
                st.profile,
                body.mode,
                workout=workout,
                route=route,
                workout_id=body.workout_id if workout else None,
                route_id=body.route_id if route else None,
                route_reversed=body.reverse and route is not None,
                wind_kmh=body.wind_kmh,
                wind_from_deg=body.wind_from_deg,
                temperature_c=body.temperature_c if gpx else None,
                relative_humidity=body.relative_humidity if gpx else None,
                start_m=body.start_m if gpx else 0.0,
                free_ride_w=body.free_ride_w if free_ride else None,
            )
            st.session.checkpoint = RideCheckpoint(
                st.storage.checkpoints_dir / f"{st.session.id}.jsonl"
            )
            return {"ok": True, "name": st.session.name, "session_id": st.session.id}

    def require_session() -> RideSession:
        if st.session is None:
            raise HTTPException(409, "No session")
        return st.session

    @app.post("/api/session/pause")
    def pause():
        with st.session_lock:
            require_session().pause()
        return {"ok": True}

    @app.post("/api/session/resume")
    def resume():
        with st.session_lock:
            require_session().resume()
        return {"ok": True}

    @app.post("/api/session/adjust")
    def adjust(body: AdjustBody):
        with st.session_lock:
            s = require_session()
            try:
                s.adjust(
                    body.intensity_pct,
                    body.effort_pct,
                    body.target_mode,
                    body.manual_target_w,
                    body.trainer_effect_pct,
                )
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
            return {
                "intensity_pct": s.intensity_pct,
                "effort_pct": s.effort_pct,
                "target_mode": s.target_mode,
                "manual_target_w": s.manual_target_w,
                "trainer_effect_pct": s.trainer_effect_pct,
            }

    @app.post("/api/session/step")
    def workout_step(body: StepBody):
        """Skip the current workout step, or extend it by ``seconds``."""
        with st.session_lock:
            s = require_session()
            try:
                if body.action == "skip":
                    s.skip_step()
                else:
                    s.extend_step(body.seconds)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
            return session_workout_locked(s)

    def session_workout_locked(s: RideSession) -> dict:
        if s.workout is None:
            raise HTTPException(404, "No workout in this ride")
        return {"id": s.workout_id, "workout_rev": s.workout_rev, **s.workout.to_dict()}

    @app.get("/api/session/workout")
    def session_workout():
        """The ride's workout as edited by the rider (skipped / extended steps)."""
        with st.session_lock:
            return session_workout_locked(require_session())

    @app.post("/api/session/stop")
    def stop(save: bool = True):
        with st.session_lock:
            s = require_session()
            s.finish()
            st.session = None
            if st.hub:
                st.hub.set_basic_resistance(0)
        # Written outside the session lock (this sync endpoint runs in the threadpool, not on
        # the event loop). save_session is idempotent: a ride that finished on its own and is
        # being / was saved by the engine waits for that save and is not written twice.
        if save:
            saved = st.save_session(s)
        else:
            saved = s.saved
            if s.checkpoint is not None and saved is None:
                s.checkpoint.discard()  # discarded on purpose: nothing to recover
        return {"saved": saved}

    # -- rides --------------------------------------------------------------------------
    @app.get("/api/rides")
    def rides(request: Request):
        out = library(request).list_rides()
        if accounts is not None:  # no server paths on a public server
            for r in out:
                r.pop("user_id", None)
                r["fit_path"] = r["fit_path"] and Path(r["fit_path"]).name
        return out

    @app.post("/api/rides")
    def add_ride(body: RideBody, request: Request):
        """Store a ride recorded by the browser engine: FIT file and history. Sent again (lost
        answer, recovery at the next start), it is not stored twice."""
        # another account was signed in (another tab) during the ride: keep it in the browser
        if accounts is not None and body.user_id not in (None, request.state.user.id):
            raise HTTPException(409, "This ride was recorded by another account: sign in with it")
        with st._save_lock:
            db = library(request)
            done = db.ride_for_session(body.session_id)
            if done is not None:
                return {"ride_id": done["id"]}
            return st._store_ride(
                db,
                profile_of(request),
                Recorder.from_samples(body.samples, body.sensors),
                body.started_at,
                body.mode,
                body.name,
                body.session_id,
                body.workout_name,
                body.start.model_dump(exclude_unset=True),
                body.utc_offset_s,
            )

    @app.get("/api/rides/again")
    def rides_again(request: Request, limit: int = 5):
        """The last distinct workout / route rides, each with the start request that rides it
        again (``POST /api/session/start``): "Ride again" on the Ride tab."""
        return library(request).ride_again(max(1, min(limit, 20)))

    @app.get("/api/rides/{ride_id}/fit")
    def ride_fit(ride_id: int, request: Request):
        r = library(request).get_ride(ride_id)
        if not r or not r["fit_path"] or not Path(r["fit_path"]).exists():
            raise HTTPException(404, "FIT file not found")
        return FileResponse(
            r["fit_path"], media_type="application/octet-stream", filename=fit_download_name(r)
        )

    @app.patch("/api/rides/{ride_id}")
    def rename_ride(ride_id: int, body: RenameBody, request: Request):
        """Rename a ride: the history and the name of the FIT file downloaded from now on.
        Not sent to intervals.icu: a ride already uploaded keeps its name there."""
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "The name cannot be empty")
        if not library(request).rename_ride(ride_id, name):
            raise HTTPException(404, "Ride not found")
        return {"ok": True, "name": name}

    @app.delete("/api/rides/{ride_id}")
    async def delete_ride(ride_id: int, request: Request):
        """Remove a ride (history row and FIT file). Never touches intervals.icu: an uploaded
        copy stays there. Under the upload lock, so an upload in flight is not cut off."""
        async with upload_lock:
            if not await asyncio.to_thread(library(request).delete_ride, ride_id):
                raise HTTPException(404, "Ride not found")
        return {"ok": True}

    @app.put("/api/rides/{ride_id}/feedback")
    def ride_feedback(ride_id: int, body: FeedbackBody, request: Request):
        """RPE and feel of a saved ride, written into its FIT file (asked after the ride,
        before the upload). A sync endpoint: the FIT rewrite runs in the threadpool."""
        db = library(request)
        r = db.get_ride(ride_id)
        if not r or not r["fit_path"] or not Path(r["fit_path"]).exists():
            raise HTTPException(404, "Ride not found")
        try:
            write_ride_feedback(
                Path(r["fit_path"]), body.rpe, body.feel, body.carbs_g, body.water_ml
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        db.set_ride_feedback(ride_id, body.rpe, body.feel, body.carbs_g, body.water_ml)
        return {"ok": True, "uploaded": bool(r["intervals_activity_id"])}

    @app.post("/api/rides/{ride_id}/upload")
    async def ride_upload(ride_id: int, request: Request):
        """Send the ride's FIT file to intervals.icu, once: a ride already uploaded (another
        click, another device) returns its activity id without sending it again."""
        db = library(request)
        async with upload_lock:
            r = db.get_ride(ride_id)
            if not r or not r["fit_path"] or not Path(r["fit_path"]).exists():
                raise HTTPException(404, "Ride not found")
            if r["intervals_activity_id"]:
                return {"intervals_activity_id": r["intervals_activity_id"], "already": True}
            c = intervals_client(request)
            try:
                res = await c.upload_activity(
                    Path(r["fit_path"]).read_bytes(), Path(r["fit_path"]).name, r["name"]
                )
            except Exception as e:
                raise HTTPException(502, f"intervals.icu error: {e}") from e
            finally:
                await c.aclose()
            aid = str(res.get("id", ""))
            db.set_ride_intervals_id(ride_id, aid)
            return {"intervals_activity_id": aid, "already": False}

    # -- live telemetry -----------------------------------------------------------------
    @app.websocket("/ws/live")
    async def live(ws: WebSocket):
        # not covered by CORS: any page could otherwise read the telemetry
        if browser_engine or not same_origin(ws.headers.get("origin"), ws.headers.get("host")):
            await ws.close(code=1008)  # policy violation
            return
        await ws.accept()
        q: asyncio.Queue = asyncio.Queue(maxsize=1)
        st.clients[ws] = q

        async def receive():
            while True:
                await ws.receive_text()  # keep-alive; client messages are ignored

        async def send():
            # A sleeping client stops reading: its send blocks once the TCP buffer is full.
            # Only this task waits (the engine just replaces the queued message), and the
            # client is dropped after WS_SEND_TIMEOUT_S.
            while True:
                msg = await q.get()
                await asyncio.wait_for(ws.send_json(msg), WS_SEND_TIMEOUT_S)

        receiver, sender = asyncio.create_task(receive()), asyncio.create_task(send())
        try:
            # the first task to end (disconnect, send error or timeout) ends the connection
            await asyncio.wait((receiver, sender), return_when=asyncio.FIRST_COMPLETED)
            if sender.done():
                # stalled or failed client: close our side; it reconnects when it wakes up
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(ws.close(), 1.0)
        finally:
            st.clients.pop(ws, None)
            receiver.cancel()
            sender.cancel()

    # -- built frontend (production) ----------------------------------------------------
    dist = frontend_dir()
    if dist is not None:
        app.mount("/", FrontendFiles(directory=dist, html=True), name="frontend")

    return app
