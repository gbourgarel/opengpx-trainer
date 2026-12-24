// Estimated time (or distance) of a GPX ride: port of backend/physics/estimate.py, integrated
// along the distance (see there for the method).
import type { Profile, Step } from '../api'
import type { Route } from './route'
import { type Air, GradeCurve, RateLimiter, SpeedModel, STANDARD_AIR } from './physics'
import { clip } from './num'
import { workoutDuration, workoutTarget } from './workout'

const STEP_M = 10
const V_FLOOR = 0.5
const MAX_LAPS = 50

export interface Estimate {
  durationS: number
  distanceM: number
  laps: number
}

/** (time, position on the lap) -> [watts, through the ramp limiter?] */
type Target = (t: number, pos: number) => [number, boolean]

export interface Conditions {
  windKmh: number
  windFromDeg: number
  air: Air
}

export const CALM: Conditions = { windKmh: 0, windFromDeg: 0, air: STANDARD_AIR }

interface From {
  startM?: number
  speedMs?: number
  targetW?: number
}

function ride(route: Route, p: Profile, target: Target, c: Conditions, durationS: number | null, from: From): Estimate {
  const model = new SpeedModel(p, c.air)
  const scale = 1 + p.speed_power_scale_pct / 100
  const windMs = c.windKmh / 3.6
  const limiter = new RateLimiter(p.target_ramp_w_per_s)
  const total = route.totalM
  const start = clip(from.startM ?? 0, 0, total)
  let t = 0
  let pos = start
  let v = Math.max(from.speedMs ?? 0, 0)
  let laps = 0
  let lastDt = 0
  limiter.value = from.targetW ?? target(0, pos)[0]
  if (pos >= total - 1e-6) {
    laps = 1
    pos = 0
  }
  while (durationS == null ? laps < 1 : t < durationS && laps < MAX_LAPS) {
    const dx = Math.min(STEP_M, total - pos) // never crosses the end of a lap
    const mid = pos + dx / 2
    const grade = route.gradeAt(mid)
    const rho = model.rho(route.altitudeAt(mid))
    const wind = route.windComponents(mid, windMs, c.windFromDeg)
    const [goal, ramped] = target(t, pos)
    let watts = goal
    if (ramped) watts = limiter.next(goal, lastDt)
    else limiter.value = goal
    const power = watts * scale
    const road = dx * Math.hypot(1, grade)
    const a1 = model.accel(v, power, grade, rho, wind)
    const vMid = Math.sqrt(Math.max(v * v + a1 * road, V_FLOOR ** 2))
    const a2 = model.accel(vMid, power, grade, rho, wind)
    // the speed reaches its equilibrium within the step: take it instead of overshooting
    const vOut = Math.min(a1 * a2 < 0 ? model.steadySpeed(power, grade, rho, wind) : Math.sqrt(Math.max(v * v + 2 * a2 * road, V_FLOOR ** 2)), model.maxSpeedMs)
    const dt = road / (0.5 * (v + vOut))
    if (durationS != null && t + dt > durationS) {
      pos += (dx * (durationS - t)) / dt
      t = durationS
      break
    }
    t += dt
    pos += dx
    if (pos >= total - 1e-6) {
      laps += 1
      pos = 0
    }
    v = vOut
    lastDt = dt
  }
  const covered = laps * total + pos - start
  return { durationS: t, distanceM: covered, laps: covered / total }
}

function slopeTarget(route: Route, p: Profile, effortPct: number) {
  const curve = new GradeCurve(p)
  return (pos: number): [number, boolean] => [curve.watts(route.meanGrade(pos, curve.lookaheadM), effortPct / 100), true]
}

/** Before the ride: time to the end of the route, or the distance covered during a workout. */
export function estimateRoute(route: Route, p: Profile, c: Conditions = CALM, startM = 0, steps: Step[] | null = null): Estimate {
  const slope = slopeTarget(route, p, 100)
  const target: Target = (t, pos) => {
    const w = steps && workoutTarget(steps, t, p.ftp_w)
    return w != null ? [w, false] : slope(pos)
  }
  return ride(route, p, target, c, steps && workoutDuration(steps), { startM })
}

export interface RideNow {
  positionM: number // on the current lap
  speedMs: number
  elapsedS: number
  targetW: number // the ramp limiter's current value
  effortPct: number
  intensityPct: number
  /** set by hand (or the recent power in Sim) */
  manualW: number | null
  /** null: no workout, or over */
  steps: Step[] | null
}

export type Remaining = { kind: 'time' | 'distance'; value: number }

/** From the ride's state and settings: time to the end of the route (lap), or a workout
 * running, the distance before it ends. */
export function estimateRemaining(route: Route, p: Profile, c: Conditions, s: RideNow): Remaining {
  const slope = slopeTarget(route, p, s.effortPct)
  const target: Target = (t, pos) => {
    if (s.manualW != null) return [s.manualW, false]
    const w = s.steps && workoutTarget(s.steps, s.elapsedS + t, p.ftp_w)
    return w != null ? [(w * s.intensityPct) / 100, false] : slope(pos)
  }
  const from = { startM: s.positionM, speedMs: s.speedMs, targetW: s.targetW }
  if (s.steps) {
    const left = Math.max(0, workoutDuration(s.steps) - s.elapsedS)
    return { kind: 'distance', value: ride(route, p, target, c, left, from).distanceM }
  }
  return { kind: 'time', value: ride(route, p, target, c, null, from).durationS }
}
