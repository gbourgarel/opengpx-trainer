/* The browser engine against the server's: the rides played by backend/tests/
 * test_engine_reference.py are replayed here, with the same results to the last digit shown. */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import type { Profile, StartRequest, Workout } from '../src/api'
import { estimateRoute, type Estimate } from '../src/engine/estimate'
import { type Readings, SensorHub } from '../src/engine/hub'
import { type GpxTrack, Route } from '../src/engine/route'
import { RideSession } from '../src/engine/session'

type Input = [number, ...(number | null)[]]
interface Ride {
  ticks: number
  profile: Profile
  start: StartRequest
  workout?: Omit<Workout, 'id' | 'duration_s'>
  inputs: Input[]
  actions: [number, string, unknown][]
  telemetry: Record<string, unknown>[]
}

const ref = JSON.parse(readFileSync(new URL('./fixtures/engine.json', import.meta.url), 'utf8')) as {
  dt: number
  sample_every: number
  track: GpxTrack
  detail: Record<string, unknown>
  profile: Profile
  estimate: number[]
  workout_estimate: number[]
  workout: Workout
  rides: Record<string, Ride>
}

/** Rounded values may fall on either side of a half: one unit of their last digit. */
const TOLERANCE: Record<string, number> = {
  lat: 1e-7, lon: 1e-7, heading_deg: 0.11, latlon: 1.1e-6, command: 1.1e-3,
  elapsed_s: 1e-6, avg_speed_kmh: 0.011, speed_kmh: 0.011, power_wkg: 0.011, target_wkg: 0.011,
  distance_m: 0.11, route_position_m: 0.11, route_distance_m: 0.11, profile_distance_m: 0.11, altitude_m: 0.11, elevation_gain_m: 0.11, elevation_left_m: 0.11,
  ascent_m: 0.11, descent_m: 0.11, min_altitude_m: 0.11, max_altitude_m: 0.11,
  grade: 1.1e-4, max_grade: 1.1e-4, min_grade: 1.1e-4, air_density: 1.1e-4,
  headwind_kmh: 0.11, crosswind_kmh: 0.11, power_match_offset_w: 0.11, sim_grade_pct: 0.11, power_split_w: 0.11,
  target_w: 1, sent_target_w: 1, next_target_w: 1, step_avg_power_w: 1, avg_power_w: 1, np_w: 1, vam_mh: 1, vam_instant_mh: 1, remaining_time_s: 1, remaining_workout_distance_m: 1,
}

function same(got: unknown, want: unknown, path: string, tol = 1e-6): void {
  if (typeof want === 'number') {
    assert.ok(typeof got === 'number' && Math.abs(got - want) <= tol, `${path}: ${String(got)} instead of ${want}`)
  } else if (want !== null && typeof want === 'object') {
    assert.ok(got !== null && typeof got === 'object', `${path}: ${String(got)}`)
    for (const [k, v] of Object.entries(want)) same((got as Record<string, unknown>)[k], v, `${path}.${k}`, TOLERANCE[k] ?? tol)
  } else assert.equal(got ?? null, want, path)
}

class ScriptedHub extends SensorHub {
  private readonly inputs: Input[]
  tickIndex = 0
  command: [string, number] | null = null

  constructor(inputs: Input[]) {
    super()
    this.inputs = inputs
  }
  stop() {}
  poll() {}
  setTargetPower(w: number) {
    this.command = ['power', w]
  }
  setFreeRide() {
    this.command = ['free', 0]
  }
  setSlope(g: number) {
    this.command = ['slope', g]
  }
  override readings(): Readings {
    const [, trainerPower, trainerCadence, pmPower, pmCadence, heartRate] = this.inputs.findLast((x) => x[0] <= this.tickIndex)!
    return {
      trainerPower, trainerCadence, pmPower, pmCadence, heartRate, pmBalance: null,
      connected: { trainer: trainerPower != null, power_meter: pmPower != null, heart_rate: heartRate != null },
    }
  }
}

function replay(name: string, ride: Ride) {
  const hub = new ScriptedHub(ride.inputs)
  const s = new RideSession(hub, ride.profile, {
    request: ride.start,
    route: ride.start.mode === 'gpx' ? new Route(ref.track, !!ride.start.reverse) : null,
    workout: ride.workout ? { ...ride.workout, id: 0, duration_s: ride.workout.steps.reduce((a, x) => a + x.duration_s, 0) } : null,
  })
  let n = 0
  for (let i = 0; i < ride.ticks; i++) {
    hub.tickIndex = i
    for (const [at, action, arg] of ride.actions) {
      if (at !== i) continue
      if (action === 'adjust') s.adjust(arg as Parameters<typeof s.adjust>[0])
      else if (action === 'extend') s.extendStep(arg as number)
      else if (action === 'skip') s.skipStep()
      else if (action === 'pause') s.pause()
      else s.resume()
    }
    const tel = s.tick(i * ref.dt, 1.8e9 + i * ref.dt)
    if (i % ref.sample_every && i !== ride.ticks - 1) continue
    const { workout_id: _w, route_id: _r, route_reversed: _v, ...want } = ride.telemetry[n++]
    same({ ...tel, command: hub.command }, want, `${name}, tick ${i}`)
  }
  assert.equal(n, ride.telemetry.length)
  return s
}

const estimated = (e: Estimate) => [e.durationS, e.distanceM, e.laps]
const conditions = { windKmh: 15, windFromDeg: 90, air: { temperatureC: 5, humidity: 0.9 } }

export const checks: Record<string, () => void> = {
  'a route has the same distance, grades and profile': () => {
    same(new Route(ref.track).detail(1, false, 200), ref.detail, 'route')
  },
  'the time and distance estimates are the same': () => {
    const route = new Route(ref.track)
    same(estimated(estimateRoute(route, ref.profile, conditions, 1000)), ref.estimate, 'route', 1e-3)
    same(estimated(estimateRoute(route, ref.profile, conditions, 7000, ref.workout.steps)), ref.workout_estimate, 'workout', 1e-3)
  },
  ...Object.fromEntries(Object.entries(ref.rides).map(([name, ride]) => [`same ride: ${name}`, () => void replay(name, ride)])),
  'one sample a second is recorded, with the sensors used': () => {
    const s = replay('free ride', ref.rides['free ride'])
    assert.equal(s.recorder.samples.length, 100)
    assert.deepEqual(s.recorder.sensors.map((x) => x.role), ['trainer', 'heart_rate'])
  },
}
