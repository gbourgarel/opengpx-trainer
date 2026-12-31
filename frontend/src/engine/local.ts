// The browser engine behind `api`: sensors, ride session and telemetry in this page, the server
// only stores (library, profile, finished rides). Counterpart of `AppState` in backend/app.py.
import type { User, Profile, RideAir, RouteDetail, RouteEstimate, SimSettings, StartRequest, Telemetry, Workout } from '../api'
import { bluetoothAvailable, BleHub } from './bleHub'
import { estimateRoute } from './estimate'
import type { Role } from './hub'
import { pyRound } from './num'
import { STANDARD_HUMIDITY, STANDARD_TEMPERATURE_C } from './physics'
import { maySend } from './rideOwner'
import { type RideHeader, RideStore } from './rideStore'
import { parseGpx, Route } from './route'
import { choosePower, readingsTelemetry, RideSession } from './session'
import { SimulatedHub } from './simulator'

const STORE_EVERY_S = 10
const ROUTE_CACHE_SIZE = 16

type Request = <T>(method: string, url: string, body?: unknown) => Promise<T>
type Saved = { ride_id: number }

export class LocalEngine {
  private readonly request: Request
  private readonly simulatorOffered: boolean
  private readonly user: User | null
  private readonly store = new RideStore()
  private readonly listeners = new Set<(t: Telemetry) => void>()
  private readonly routes = new Map<string, Promise<Route>>()
  private profile: Profile | null = null
  private hub: BleHub | SimulatedHub | null = null
  private session: RideSession | null = null
  /** samples of the session already in the store, and when they were last written */
  private stored = { n: 0, at: 0 }
  private writes: Promise<void> = Promise.resolve()
  private saves = new Map<string, Promise<Saved | null>>()
  /** rides of this tab, held so that another tab does not send them (see recover) */
  private locks = new Map<string, () => void>()

  constructor(request: Request, simulatorOffered: boolean, user: User | null) {
    this.user = user
    this.request = request
    this.simulatorOffered = simulatorOffered
    const ticker = new Worker(new URL('./ticker.worker.ts', import.meta.url), { type: 'module' })
    ticker.onmessage = () => this.tick()
    window.addEventListener('beforeunload', (e) => {
      if (this.riding) e.preventDefault() // "Leave site?": the ride lives in this page
    })
    window.addEventListener('online', () => void this.recover())
    void this.recover()
  }

  subscribe(fn: (t: Telemetry) => void): () => void {
    this.listeners.add(fn)
    return () => this.listeners.delete(fn)
  }

  private get riding() {
    return this.session?.state === 'running' || this.session?.state === 'paused'
  }

  private tick() {
    const now = performance.now() / 1000
    let tel: Telemetry = { state: 'disconnected' }
    this.hub?.poll(now)
    if (this.hub && this.session) {
      const s = this.session
      tel = s.tick(now)
      if (s.state === 'finished') {
        tel.saved = s.saved
        this.save(s).catch(() => undefined) // reported by Stop / Close, retried at next start
      } else if (now - this.stored.at >= STORE_EVERY_S) this.persist(s, now)
    } else if (this.hub && this.profile) {
      const r = this.hub.readings(now)
      tel = { state: 'idle', ...readingsTelemetry(r, choosePower(r, this.profile.power_source), this.profile) }
    }
    tel.devices = this.hub?.status()
    tel.hub = this.hub && (this.hub instanceof SimulatedHub ? 'simulator' : 'devices')
    tel.simulator_offered = this.simulatorOffered
    if (this.hub instanceof SimulatedHub) tel.sim = this.hub.settings
    for (const fn of this.listeners) fn(tel)
  }

  // -- saving --
  private header(s: RideSession, finished: boolean): RideHeader {
    const started = s.startedAt ?? new Date()
    return {
      session_id: s.id,
      user_id: this.user?.id ?? null,
      mode: s.mode,
      name: s.name,
      started_at: started.toISOString(),
      utc_offset_s: -60 * started.getTimezoneOffset(),
      workout_name: s.workout?.name ?? null,
      start: s.startRequest,
      sensors: s.recorder.sensors,
      finished,
    }
  }

  /** Write the new samples to the store (the last one may still change until the end). */
  private persist(s: RideSession, now: number, finished = false) {
    const n = s.recorder.samples.length - (finished ? 0 : 1)
    this.stored.at = now
    if (n <= 0) return
    const from = this.stored.n
    const samples = s.recorder.samples.slice(from, n)
    this.stored.n = n
    const header = this.header(s, finished)
    // a failed write (disk full, private mode) must not stop the ride, nor lose these samples
    this.writes = this.writes
      .then(() => this.store.append(header, from, samples))
      .catch((e) => {
        console.warn('Ride not written in this browser:', e)
        if (this.session === s) this.stored.n = Math.min(this.stored.n, from)
      })
  }

  private upload(header: RideHeader, samples: unknown[]): Promise<Saved> {
    const { finished: _, ...ride } = header
    return this.request<Saved>('POST', '/api/rides', { ...ride, samples })
  }

  /** Send a finished ride to the server, once; a failed attempt can be repeated. */
  private save(s: RideSession): Promise<Saved | null> {
    const running = this.saves.get(s.id)
    if (running) return running
    const attempt = (async () => {
      if (!s.recorder.samples.length) return null
      this.persist(s, performance.now() / 1000, true)
      await this.writes
      s.saved = await this.upload(this.header(s, true), s.recorder.samples)
      await this.store.remove(s.id).catch(() => undefined)
      return s.saved
    })()
    this.saves.set(s.id, attempt)
    return attempt
  }

  /** Rides of this browser that never reached the server. */
  private async recover() {
    const ids = await this.store.ids().catch(() => [])
    for (const id of ids) {
      try {
        // held by the tab riding it (this one included): not to be sent
        await navigator.locks.request(`ride:${id}`, { ifAvailable: true }, async (lock) => {
          const ride = lock && (await this.store.load(id))
          if (!ride || !maySend(ride.header.user_id, this.user)) return
          const { header, samples } = ride
          if (samples.length) await this.upload(header.finished ? header : { ...header, name: `${header.name} (recovered)` }, samples)
          await this.store.remove(id)
        })
      } catch (e) {
        console.warn(`Ride ${id} kept in this browser, not sent yet:`, e)
      }
    }
  }

  private lock(id: string) {
    void navigator.locks.request(`ride:${id}`, () => new Promise<void>((resolve) => this.locks.set(id, resolve)))
  }

  private unlock(id: string) {
    this.locks.get(id)?.()
    this.locks.delete(id)
  }

  // -- profile and library --
  setProfile(p: Profile) {
    this.profile = p
  }

  private async currentProfile(): Promise<Profile> {
    return (this.profile ??= await this.request<Profile>('GET', '/api/profile'))
  }

  /** The route, downloaded and resampled once (the most recent ones kept). */
  private loadRoute(id: number, reverse: boolean): Promise<Route> {
    const key = `${id}${reverse ? 'r' : ''}`
    let route = this.routes.get(key)
    if (!route) {
      route = this.request<{ name: string; gpx: string }>('GET', `/api/routes/${id}/gpx`).then((r) => new Route({ ...parseGpx(r.gpx), name: r.name }, reverse))
      route.catch(() => this.routes.delete(key)) // so that it can be tried again
    }
    this.routes.delete(key)
    this.routes.set(key, route)
    if (this.routes.size > ROUTE_CACHE_SIZE) this.routes.delete(this.routes.keys().next().value!)
    return route
  }

  async route(id: number, reverse: boolean): Promise<RouteDetail> {
    return (await this.loadRoute(id, reverse)).detail(id, reverse)
  }

  async routeEstimate(id: number, o: { reverse: boolean; windKmh: number; windFromDeg: number; workoutId: number | null; air: RideAir; startM?: number }): Promise<RouteEstimate> {
    const [route, p, w] = await Promise.all([
      this.loadRoute(id, o.reverse),
      this.currentProfile(),
      o.workoutId == null ? null : this.request<Workout>('GET', `/api/workouts/${o.workoutId}`),
    ])
    const air = { temperatureC: o.air.temperature_c ?? STANDARD_TEMPERATURE_C, humidity: o.air.relative_humidity ?? STANDARD_HUMIDITY }
    const startM = Math.min(o.startM ?? 0, Math.max(route.totalM - 100, 0))
    const e = estimateRoute(route, p, { windKmh: o.windKmh, windFromDeg: o.windFromDeg, air }, startM, w?.steps ?? null)
    return { duration_s: pyRound(e.durationS), distance_m: pyRound(e.distanceM), laps: pyRound(e.laps, 2) }
  }

  // -- sensors --
  async connect(kind: 'devices' | 'simulator'): Promise<{ hub: string; warnings?: string[] }> {
    if (!window.isSecureContext) {
      throw new Error(`The browser only allows sensors over HTTPS or on localhost, not on ${location.origin} (README, "Browser engine")`)
    }
    if (kind === 'devices' && !bluetoothAvailable()) {
      throw new Error('This browser cannot use Bluetooth sensors: open this page in Chrome or Edge (on a computer or Android), or in Bluefy on iPhone and iPad')
    }
    await this.currentProfile()
    this.hub?.stop()
    this.hub = kind === 'simulator' ? new SimulatedHub() : new BleHub()
    if (this.session) this.session.hub = this.hub
    return { hub: kind }
  }

  disconnect() {
    if (this.session && this.session.state !== 'finished') throw new Error('A ride is in progress: stop it first')
    this.hub?.stop()
    this.hub = null
  }

  private ble(): BleHub {
    if (!(this.hub instanceof BleHub)) throw new Error('Connect the sensors first')
    return this.hub
  }

  async pair(role: Role, allDevices = false) {
    await this.ble().pair(role, allDevices)
  }

  unpair(role: Role) {
    this.ble().unpair(role)
  }

  setSim(s: Partial<SimSettings>): SimSettings {
    if (!(this.hub instanceof SimulatedHub)) throw new Error('Simulator is not the connected hub')
    return this.hub.update(s)
  }

  // -- session --
  async start(body: StartRequest): Promise<{ ok: boolean; name: string; session_id: string }> {
    const [profile, workout, route] = await Promise.all([
      this.currentProfile(),
      body.workout_id == null ? null : this.request<Workout>('GET', `/api/workouts/${body.workout_id}`),
      body.mode === 'gpx' ? this.loadRoute(body.route_id ?? -1, !!body.reverse) : null,
    ])
    if (workout && workout.duration_s <= 0) throw new Error('This workout is empty (no steps with a duration)')
    if (!this.hub) throw new Error('Connect sensors first')
    if (this.riding) throw new Error('A session is already in progress')
    const s = new RideSession(this.hub, profile, { request: body, workout, route })
    this.session = s
    this.stored = { n: 0, at: performance.now() / 1000 }
    this.lock(s.id)
    return { ok: true, name: s.name, session_id: s.id }
  }

  /** Refuse to delete what the ride in progress uses (in server mode, the server does). */
  checkUnused(kind: 'workout' | 'route', id: number) {
    const used = this.session?.startRequest[`${kind}_id`]
    if (used === id) throw new Error(`This ${kind} is used by the ride in progress`)
  }

  private current(): RideSession {
    if (!this.session) throw new Error('No session')
    return this.session
  }

  pause() {
    this.current().pause()
  }

  resume() {
    this.current().resume()
  }

  adjust(a: Parameters<RideSession['adjust']>[0]) {
    this.current().adjust(a)
  }

  sessionWorkout(): Workout & { workout_rev: number } {
    const s = this.current()
    if (!s.workout) throw new Error('No workout in this ride')
    return { ...structuredClone(s.workout), workout_rev: s.workoutRev }
  }

  skipStep() {
    this.current().skipStep()
    return this.sessionWorkout()
  }

  extendStep(seconds: number) {
    this.current().extendStep(seconds)
    return this.sessionWorkout()
  }

  async stop(save: boolean): Promise<{ saved: Saved | null }> {
    const s = this.current()
    s.finish()
    this.session = null
    this.hub?.setFreeRide(0)
    try {
      if (!save) {
        await this.writes
        if (!s.saved) await this.store.remove(s.id).catch(() => undefined)
        return { saved: s.saved }
      }
      return {
        saved: await this.save(s).catch(() => {
          // the automatic save of a ride that ended by itself may have failed earlier: once more
          this.saves.delete(s.id)
          return this.save(s)
        }),
      }
    } finally {
      this.unlock(s.id)
    }
  }
}
