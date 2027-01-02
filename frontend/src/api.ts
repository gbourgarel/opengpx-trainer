// Typed client for the Python backend. When the server is started with --browser-engine, the
// sensors, the ride and its estimates are handled in this page instead (engine/local.ts).
import type { Role } from './engine/hub'
import type { LocalEngine } from './engine/local'
import type { UnitSystem } from './units'

export type PowerSource = 'auto' | 'trainer' | 'power_meter'

export interface Profile {
  /** display units only: the fields below stay metric/SI */
  units: UnitSystem
  rider_mass_kg: number
  bike_mass_kg: number
  ftp_w: number
  max_hr_bpm: number | null
  /** lactate threshold heart rate: heart-rate zones (zones.ts) */
  threshold_hr_bpm: number | null
  /** a `BikePreset` id, which sets the five fields below, or 'custom' */
  bike_preset: string
  cda_m2: number
  crr: number
  drivetrain_efficiency: number
  wheel_inertia_kg_m2: number
  wheel_diameter_m: number
  max_speed_kmh: number
  /** the speed model is fed with measured power × (1 + x / 100) */
  speed_power_scale_pct: number
  power_source: PowerSource
  power_match: boolean
  trainer_device_number: number | null
  power_meter_device_number: number | null
  heart_rate_device_number: number | null
  trainer_transport: Transport
  power_meter_transport: RoleTransport
  heart_rate_transport: RoleTransport
  trainer_ble_id: string | null
  power_meter_ble_id: string | null
  heart_rate_ble_id: string | null
  trainer_ble_name: string | null
  power_meter_ble_name: string | null
  heart_rate_ble_name: string | null
  grade_curve: [number, number][]
  grade_curve_min_frac: number
  grade_curve_max_frac: number
  grade_lookahead_m: number
  target_ramp_w_per_s: number
  intervals_athlete_id: string
  intervals_api_key: string
  intervals_api_key_set?: boolean
  map_tile_url: string
  map_tile_attribution: string
  imagery_tile_url: string
  imagery_tile_attribution: string
  devices_note?: string
}

/** Speed-model values of a typical bike and position (`GET /api/bike-presets`). */
export interface BikePreset {
  id: string
  label: string
  cda_m2: number
  crr: number
  drivetrain_efficiency: number
  wheel_inertia_kg_m2: number
  wheel_diameter_m: number
}

export interface Step {
  duration_s: number
  start: number | null
  end: number | null
  unit: 'ftp' | 'watts'
  cadence_rpm: number | null
  label: string
}

export interface Workout {
  id: number
  name: string
  description: string
  source: string
  duration_s: number
  steps: Step[]
}

export interface RouteSummary {
  id: number
  name: string
  distance_m: number
  ascent_m: number
  descent_m: number
  max_grade: number
  min_grade: number
  min_altitude_m: number
  max_altitude_m: number
  /** estimated time at 100 % effort, no wind (list only) */
  estimate_s?: number | null
}

/** Estimated time of a route, or with a workout the distance covered during it. */
export interface RouteEstimate {
  duration_s: number
  distance_m: number
  laps: number
}

/** Current weather averaged along a route (Open-Meteo), wind at the rider's height. */
export interface RouteWeather {
  wind_kmh: number
  wind_from_deg: number
  wind_10m_kmh: number
  temperature_c: number
  relative_humidity: number // 0-1
  points: number
}

/** Air of one ride (e.g. today's weather) instead of the profile's values. */
export interface RideAir {
  temperature_c: number
  relative_humidity: number // 0-1
}

export interface RouteDetail extends RouteSummary {
  /** geometry of the route ridden from its end to its start */
  reversed?: boolean
  latlon: [number, number][]
  profile_distance_m: number[]
  altitude_m: number[]
  grade: number[]
}

export interface PlannedWorkout {
  id: number
  name: string
  date: string
  type: string
  moving_time_s: number | null
  load: number | null
  description: string
}

export interface StartRequest {
  mode: 'erg' | 'gpx'
  workout_id?: number | null
  route_id?: number | null
  reverse?: boolean
  wind_kmh?: number
  wind_from_deg?: number
  temperature_c?: number | null
  relative_humidity?: number | null
  /** GPX: start this far along the route (m) */
  start_m?: number
  /** ERG without workout: a free ride at this power (W) */
  free_ride_w?: number
}

/** A ride to start again: how it was started, the current names, its last ride. */
export interface RideAgain {
  start: StartRequest
  route_name: string | null
  workout_name: string | null
  last_started_at: string
  last_duration_s: number | null
}

export interface Ride {
  id: number
  started_at: string
  mode: string
  name: string
  duration_s: number
  distance_m: number
  avg_power_w: number | null
  intervals_activity_id: string | null
  summary: Record<string, number | null>
}

export type Transport = 'ant' | 'ble'
/** a sensor role in the profile: 'none' = the rider has no such sensor (not the trainer) */
export type RoleTransport = Transport | 'none'

export interface DeviceStatus {
  connected: boolean
  transport: Transport | 'sim' | null
  device_number: number | null
  ble_id: string | null
  name: string | null
  wanted: number | string | null
  /** false: this engine cannot calibrate it (browser engine) */
  can_calibrate?: boolean
  /** the device itself asks for a calibration (trainer: spin-down) */
  calibration_requested?: boolean
  /** running or last calibration of this sensor (since the sensors were connected) */
  calibration?: CalibrationInfo | null
  /** latest the sensor reported (kept while it is silent); null fields = not reported */
  battery?: BatteryInfo
}

export interface BatteryInfo {
  /** ANT+ / FIT battery status: 1 new, 2 good, 3 ok, 4 low, 5 critical */
  status: number | null
  voltage: number | null
  /** % (Bluetooth Battery Service) */
  level: number | null
}

export type CalibrationRole = 'trainer' | 'power_meter'

export interface CalibrationInfo {
  role: CalibrationRole
  kind: 'spin_down' | 'zero_offset'
  phase: 'requesting' | 'speed_up' | 'coast' | 'zeroing' | 'done' | 'failed' | 'cancelled'
  active: boolean
  message: string
  target_speed_kmh: number | null
  /** spin-down in progress: the trainer's speed now */
  speed_kmh?: number | null
  temperature_c: number | null
  spin_down_ms: number | null
  zero_offset: number | null
  /** unix s */
  started_at: number
  finished_at: number | null
}

export interface ScanDevice {
  transport: Transport
  roles: string[]
  // ANT+
  device_number?: number
  device_type?: number
  label?: string
  note?: string | null
  messages?: number
  // BLE
  ble_id?: string
  name?: string
  rssi?: number
}

export interface ScanResult {
  ant: ScanDevice[]
  ble: ScanDevice[]
  errors: Record<string, string>
}

export interface SimSettings {
  mode: 'follow' | 'manual'
  manual_power_w: number
  cadence_rpm: number
  pedaling: boolean
  noise: boolean
  power_meter: boolean
  heart_rate: boolean
  pm_bias: number
  pm_battery_low: boolean
}

export interface Telemetry {
  session_id?: string
  workout_id?: number | null
  route_id?: number | null
  /** the route is ridden from its end to its start */
  route_reversed?: boolean
  /** live estimate (GPX rides, current settings): time to the end of the route (lap)... */
  remaining_time_s?: number
  /** ... or, a workout running, the distance before it ends */
  remaining_workout_distance_m?: number
  /** sensors that went silent during the ride, since when (unix s) */
  lost_sensors?: { role: 'trainer' | 'power_meter' | 'heart_rate'; since: number }[]
  state: 'disconnected' | 'idle' | 'ready' | 'running' | 'paused' | 'finished'
  hub?: string | null
  /** the app was started with --simulator: offer the Simulator button */
  simulator_offered?: boolean
  devices?: Record<'trainer' | 'power_meter' | 'heart_rate', DeviceStatus>
  mode?: 'erg' | 'gpx'
  /** ERG without workout: the rider sets the power (manual_target_w) */
  free_ride?: boolean
  name?: string
  elapsed_s?: number
  power_w?: number | null
  power_source?: string
  /** instantaneous power_w / rider mass; next to a 3 s power, use wkg() on that value */
  power_wkg?: number | null
  rider_mass_kg?: number
  avg_speed_kmh?: number | null
  avg_power_w?: number | null
  np_w?: number | null
  target_wkg?: number | null
  route_position_m?: number
  /** a ride started part-way: where on the route (m) */
  route_start_m?: number
  lap?: number
  vam_mh?: number | null
  vam_instant_mh?: number
  elevation_gain_m?: number
  elevation_left_m?: number
  cadence_source?: string
  trainer_power_w?: number | null
  pm_power_w?: number | null
  cadence_rpm?: number | null
  heart_rate_bpm?: number | null
  target_w?: number | null
  sent_target_w?: number | null
  power_match_offset_w?: number
  speed_kmh?: number
  distance_m?: number
  grade?: number
  altitude_m?: number
  air_density?: number
  power_split_w?: { gravity: number; rolling: number; aero: number }
  intensity_pct?: number
  effort_pct?: number
  target_mode?: 'slope' | 'manual' | 'sim'
  manual_target_w?: number | null
  /** Sim: share of the route's grade sent to the trainer (0-100 %) */
  trainer_effect_pct?: number
  /** Sim: the grade sent to the trainer now (%), null otherwise */
  sim_grade_pct?: number | null
  lat?: number
  lon?: number
  heading_deg?: number
  /** GPX: wind set for the ride (blowing FROM wind_from_deg) and its components on the heading */
  wind_kmh?: number
  wind_from_deg?: number
  headwind_kmh?: number // negative = tailwind
  crosswind_kmh?: number // positive = from the right
  route_distance_m?: number
  step_index?: number
  step_remaining_s?: number
  workout_duration_s?: number
  next_target_w?: number | null
  step_avg_power_w?: number | null
  /** bumped when the rider skips / extends a step: reload /api/session/workout */
  workout_rev?: number
  saved?: { ride_id: number } | null
  sim?: SimSettings
  /** client-side: 3 s moving average of power_w */
  power_avg3_w?: number | null
}

/** W/kg of a displayed power (rider mass only, as on the server), formatted, or '—'. */
export function wkg(watts: number | null | undefined, massKg: number | undefined): string {
  if (watts == null || !massKg || massKg <= 0) return '—'
  return (watts / massKg).toFixed(2)
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method }
  if (body instanceof FormData) init.body = body
  else if (body !== undefined) {
    init.body = JSON.stringify(body)
    init.headers = { 'Content-Type': 'application/json' }
  }
  const r = await fetch(url, init)
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try {
      const j = await r.json()
      if (j.detail) msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch {
      /* not JSON */
    }
    throw new Error(msg)
  }
  return r.json() as Promise<T>
}

const upload = <T,>(url: string, file: File) => {
  const fd = new FormData()
  fd.append('file', file)
  return req<T>('POST', url, fd)
}

let engine: LocalEngine | null = null

export interface User {
  id: number
  name: string
  is_owner: boolean
}

let user: User | null = null

/** The signed-in user (hosted version), null without accounts. */
export const currentUser = () => user

/** Ask the server which engine rides: to be awaited before the app is shown. False when the
 * sign-in page is to be shown instead. */
export async function initApi() {
  const c = await req<{ engine: 'server' | 'browser'; simulator_offered: boolean; accounts: boolean; user: User | null }>('GET', '/api/config')
  user = c.user
  if (c.accounts && !user) return false
  if (c.engine === 'browser') engine = new (await import('./engine/local')).LocalEngine(req, c.simulator_offered, user)
  return true
}

export const auth = {
  /** The name whose password the link resets, null for a new account. */
  invite: (token: string) => req<{ reset_name: string | null }>('POST', '/api/auth/invite', { token }),
  register: (token: string, name: string, password: string) => req<{ user: User }>('POST', '/api/auth/register', { token, name, password }),
  login: (name: string, password: string) => req<{ user: User }>('POST', '/api/auth/login', { name, password }),
  logout: () => req<{ ok: boolean }>('POST', '/api/auth/logout'),
  deleteAccount: (password: string) => req<{ ok: boolean }>('POST', '/api/account/delete', { password }),
}

/** The engine of this page, null when the server rides. */
export const browserEngine = () => engine

const local = <T,>(fn: (e: LocalEngine) => T | Promise<T>, server: () => Promise<T>): Promise<T> => {
  const e = engine
  return e ? (async () => fn(e))() : server()
}

const tellProfile = (p: Profile) => {
  engine?.setProfile(p)
  return p
}

export const api = {
  getProfile: () => req<Profile>('GET', '/api/profile').then(tellProfile),
  putProfile: (p: Partial<Profile>) => req<Profile>('PUT', '/api/profile', p).then(tellProfile),
  bikePresets: () => req<BikePreset[]>('GET', '/api/bike-presets'),
  routeEstimate: (id: number, o: { reverse: boolean; windKmh: number; windFromDeg: number; workoutId: number | null; air: RideAir; startM?: number }): Promise<RouteEstimate> => {
    if (engine) return engine.routeEstimate(id, o)
    const q = new URLSearchParams({ reverse: String(o.reverse), wind_kmh: String(o.windKmh), wind_from_deg: String(o.windFromDeg) })
    if (o.startM) q.set('start_m', String(o.startM))
    if (o.workoutId != null) q.set('workout_id', String(o.workoutId))
    q.set('temperature_c', String(o.air.temperature_c))
    q.set('relative_humidity', String(o.air.relative_humidity))
    return req<RouteEstimate>('GET', `/api/routes/${id}/estimate?${q}`)
  },
  routeWeather: (id: number) => req<RouteWeather>('GET', `/api/routes/${id}/weather`),
  /** RPE 1-10, feel (0, 25, 50, 75, 100), carbohydrates (g) and water (ml) of a saved ride,
   * written into its FIT file */
  rideFeedback: (rideId: number, body: { rpe: number | null; feel: number | null; carbs_g: number | null; water_ml: number | null }) =>
    req<{ ok: boolean; uploaded: boolean }>('PUT', `/api/rides/${rideId}/feedback`, body),

  connect: (kind: 'devices' | 'simulator') =>
    local<{ hub: string; warnings?: string[] }>((e) => e.connect(kind), () => req('POST', '/api/devices/connect', { kind })),
  /** browser engine: choose the sensor of a role in the browser's dialog (from a click) */
  pair: async (role: Role, allDevices = false) => engine?.pair(role, allDevices),
  unpair: async (role: Role) => engine?.unpair(role),
  scan: (seconds = 6) => req<ScanResult>('POST', `/api/devices/scan?seconds=${seconds}`),
  disconnect: () => local<unknown>((e) => e.disconnect(), () => req('POST', '/api/devices/disconnect')),
  calibrate: (role: CalibrationRole) => req<CalibrationInfo>('POST', '/api/devices/calibrate', { role }),
  cancelCalibration: () => req('POST', '/api/devices/calibrate/cancel'),

  workouts: () => req<Workout[]>('GET', '/api/workouts'),
  importWorkout: (f: File) => upload<Workout>('/api/workouts/import', f),
  deleteWorkout: async (id: number) => {
    engine?.checkUnused('workout', id)
    return req('DELETE', `/api/workouts/${id}`)
  },
  planned: () => req<PlannedWorkout[]>('GET', `/api/intervals/planned?today=${localDate(new Date())}`),
  importPlanned: (id: number) => req<Workout>('POST', `/api/intervals/import/${id}`),

  routes: () => req<RouteSummary[]>('GET', '/api/routes'),
  route: (id: number, reverse = false) => 
    local((e) => e.route(id, reverse), () => req<RouteDetail>('GET', `/api/routes/${id}${reverse ? '?reverse=true' : ''}`)),
  importRoute: (f: File) => upload<RouteSummary>('/api/routes/import', f),
  deleteRoute: async (id: number) => {
    engine?.checkUnused('route', id)
    return req('DELETE', `/api/routes/${id}`)
  },

  start: (body: StartRequest) =>
    local((e) => e.start(body), () => req<{ ok: boolean; name: string; session_id: string }>('POST', '/api/session/start', body)),
  /** the last distinct workout / route rides, to start again ("Ride again") */
  rideAgain: () => req<RideAgain[]>('GET', '/api/rides/again'),
  workout: (id: number) => req<Workout>('GET', `/api/workouts/${id}`),
  pause: () => local<unknown>((e) => e.pause(), () => req('POST', '/api/session/pause')),
  resume: () => local<unknown>((e) => e.resume(), () => req('POST', '/api/session/resume')),
  stop: (save = true) =>
    local((e) => e.stop(save), () => req<{ saved: { ride_id: number } | null }>('POST', `/api/session/stop?save=${save}`)),
  adjust: (a: {
    intensity_pct?: number
    effort_pct?: number
    target_mode?: 'slope' | 'manual' | 'sim'
    manual_target_w?: number
    trainer_effect_pct?: number
  }) =>
    local<unknown>((e) => e.adjust(a), () => req('POST', '/api/session/adjust', a)),
  /** the ride's workout as edited by the rider (skipped / extended steps) */
  sessionWorkout: () => local((e) => e.sessionWorkout(), () => req<Workout & { workout_rev: number }>('GET', '/api/session/workout')),
  skipStep: () => local((e) => e.skipStep(), () => req<Workout & { workout_rev: number }>('POST', '/api/session/step', { action: 'skip' })),
  extendStep: (seconds: number) =>
    local((e) => e.extendStep(seconds), () => req<Workout & { workout_rev: number }>('POST', '/api/session/step', { action: 'extend', seconds })),

  setSim: (s: Partial<SimSettings>) => local((e) => e.setSim(s), () => req<SimSettings>('PUT', '/api/simulator', s)),

  /** the installed version of the app (null when not installed as a package) */
  version: () => req<{ version: string | null }>('GET', '/api/version'),
  rides: () => req<Ride[]>('GET', '/api/rides'),
  /** idempotent: a ride already on intervals.icu is not sent again (already = true) */
  deleteRide: (id: number) => req('DELETE', `/api/rides/${id}`),
  /** history and FIT download name only: a ride already on intervals.icu keeps its name there */
  renameRide: (id: number, name: string) => req<{ ok: boolean; name: string }>('PATCH', `/api/rides/${id}`, { name }),
  uploadRide: (id: number) => req<{ intervals_activity_id: string; already?: boolean }>('POST', `/api/rides/${id}/upload`),
}

/** The date here, YYYY-MM-DD (`toISOString` gives the one in UTC). */
export const localDate = (d: Date) => [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-')

export const fmtTime = (s: number | undefined | null) => {
  if (s == null || !isFinite(s)) return '--:--'
  s = Math.max(0, Math.round(s))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const mm = String(m).padStart(h ? 2 : 1, '0')
  return (h ? `${h}:` : '') + `${mm}:${String(sec).padStart(2, '0')}`
}

export const stepWatts = (s: Step, ftp: number, t: number) => {
  if (s.start == null) return null
  const end = s.end ?? s.start
  const v = s.start + (end - s.start) * Math.min(Math.max(t / s.duration_s, 0), 1)
  return s.unit === 'ftp' ? v * ftp : v
}
