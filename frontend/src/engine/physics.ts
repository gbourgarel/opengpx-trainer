// Cycling speed model: port of backend/physics/model.py and grade_power.py (the equations and
// their justification are documented there). Kept in step by checks/engine.check.ts.
import type { Profile } from '../api'
import { clip, interp } from './num'

const G = 9.80665 // m/s^2
const R_DRY = 287.058 // J/(kg K)
const R_VAPOR = 461.495
const P0 = 101_325 // Pa
const T0 = 288.15 // K
const LAPSE = 0.0065 // K/m
const BARO_EXP = G / (R_DRY * LAPSE)

export const STANDARD_TEMPERATURE_C = 15
export const STANDARD_HUMIDITY = 0.5

/** (headwind, crosswind) in m/s relative to the direction of travel */
export type WindVec = [number, number]

export interface Air {
  temperatureC: number
  humidity: number // 0-1
}

export const STANDARD_AIR: Air = { temperatureC: STANDARD_TEMPERATURE_C, humidity: STANDARD_HUMIDITY }

/** Moist-air density (kg/m^3): ISA pressure at the altitude, local temperature, Tetens. */
export function airDensity(altitudeM: number, air: Air): number {
  const pressure = P0 * (1 - (LAPSE * clip(altitudeM, -500, 9000)) / T0) ** BARO_EXP
  const tK = air.temperatureC + 273.15
  const pSat = 610.78 * 10 ** ((7.5 * air.temperatureC) / (air.temperatureC + 237.3))
  const pVapor = clip(air.humidity, 0, 1) * pSat
  return (pressure - pVapor) / (R_DRY * tK) + pVapor / (R_VAPOR * tK)
}

export interface Forces {
  gravity: number
  rolling: number
  aero: number
}

export class SpeedModel {
  readonly massKg: number
  readonly inertialMassKg: number
  readonly maxSpeedMs: number
  readonly efficiency: number
  private readonly crr: number
  private readonly cda: number
  private readonly air: Air

  constructor(p: Profile, air: Air = STANDARD_AIR) {
    this.massKg = p.rider_mass_kg + p.bike_mass_kg
    this.inertialMassKg = this.massKg + p.wheel_inertia_kg_m2 / (p.wheel_diameter_m / 2) ** 2
    this.maxSpeedMs = p.max_speed_kmh / 3.6
    this.efficiency = p.drivetrain_efficiency
    this.crr = p.crr
    this.cda = p.cda_m2
    this.air = air
  }

  rho(altitudeM: number): number {
    return airDensity(altitudeM, this.air)
  }

  /** Resistive forces (N) at ground speed v; positive = opposing the motion. */
  forces(v: number, grade: number, rho: number, [head, cross]: WindVec): Forces {
    const h = Math.sqrt(1 + grade * grade)
    const va = v + head
    return {
      gravity: (this.massKg * G * grade) / h,
      rolling: (this.massKg * G * this.crr) / h,
      aero: 0.5 * rho * this.cda * Math.hypot(va, cross) * va,
    }
  }

  private resistance(v: number, grade: number, rho: number, wind: WindVec): number {
    const f = this.forces(v, grade, rho, wind)
    return f.gravity + f.rolling + f.aero
  }

  /** dv/dt (m/s^2); the drive force eta P / v is capped below V_MIN (finite starting torque). */
  accel(v: number, powerW: number, grade: number, rho: number, wind: WindVec): number {
    const drive = (this.efficiency * Math.max(powerW, 0)) / Math.max(v, V_MIN)
    return (drive - this.resistance(v, grade, rho, wind)) / this.inertialMassKg
  }

  /** Equilibrium speed (m/s) at a constant power, by bisection (stable root). */
  steadySpeed(powerW: number, grade: number, rho: number, wind: WindVec): number {
    const p = Math.max(0, powerW)
    if (this.resistance(0, grade, rho, wind) > 0 && p === 0) return 0
    const f = (v: number) => (this.resistance(v, grade, rho, wind) * v) / this.efficiency - p
    let lo = 0
    let hi = 1
    while (f(hi) < 0 && hi < 200) hi *= 2
    while (hi - lo > 1e-6) {
      const mid = 0.5 * (lo + hi)
      if (f(mid) < 0) lo = mid
      else hi = mid
    }
    return Math.min(0.5 * (lo + hi), this.maxSpeedMs)
  }
}

const V_MIN = 1 // m/s
const SUBSTEP_S = 0.05

export interface Road {
  /** distance (m) -> [grade, altitude] */
  grade: (d: number) => [number, number]
  /** distance (m) -> wind on the heading there */
  wind: (d: number) => WindVec
}

export const FLAT_ROAD: Road = { grade: () => [0, 0], wind: () => [0, 0] }

/** Time integration of the equation of motion (explicit midpoint, 50 ms sub-steps). */
export class VirtualBike {
  readonly model: SpeedModel
  private readonly road: Road
  speedMs = 0
  distanceM = 0 // horizontal
  grade: number
  altitudeM: number
  wind: WindVec
  forces: Forces | null = null

  constructor(model: SpeedModel, road: Road = FLAT_ROAD) {
    this.model = model
    this.road = road
    ;[this.grade, this.altitudeM] = road.grade(0)
    this.wind = road.wind(0)
  }

  step(powerW: number, dt: number) {
    const m = this.model
    const n = Math.max(1, Math.ceil(dt / SUBSTEP_S))
    const h = dt / n
    let v = this.speedMs
    for (let i = 0; i < n; i++) {
      const [grade, alt] = this.road.grade(this.distanceM)
      const wind = this.road.wind(this.distanceM)
      const rho = m.rho(alt)
      const a1 = m.accel(v, powerW, grade, rho, wind)
      if (v <= 0 && a1 <= 0) {
        v = 0 // stopped: no rolling backwards
        continue
      }
      const a2 = m.accel(Math.max(0, v + 0.5 * h * a1), powerW, grade, rho, wind)
      const next = Math.min(Math.max(0, v + h * a2), m.maxSpeedMs) // virtual braking
      this.distanceM += (0.5 * (v + next) * h) / Math.sqrt(1 + grade * grade)
      v = next
    }
    this.speedMs = v
    ;[this.grade, this.altitudeM] = this.road.grade(this.distanceM)
    this.wind = this.road.wind(this.distanceM)
    this.forces = m.forces(v, this.grade, m.rho(this.altitudeM), this.wind)
  }
}

/** Slope ERG: target power as a piecewise-linear function of the grade. */
export class GradeCurve {
  readonly lookaheadM: number
  private readonly g: number[]
  private readonly f: number[]
  private readonly p: Profile

  constructor(p: Profile) {
    const pts = [...p.grade_curve].sort((a, b) => a[0] - b[0] || a[1] - b[1])
    if (pts.length < 2) throw new Error('Grade/power curve needs at least two points')
    this.g = pts.map((x) => x[0])
    this.f = pts.map((x) => x[1])
    this.lookaheadM = p.grade_lookahead_m
    this.p = p
  }

  /** Target (W) at a grade (rise / run) and an effort (1 = 100 %). */
  watts(grade: number, effort = 1): number {
    const frac = clip(interp(grade * 100, this.g, this.f), this.p.grade_curve_min_frac, this.p.grade_curve_max_frac)
    return frac * this.p.ftp_w * effort
  }
}

/** Limits how fast a target may change (W/s). */
export class RateLimiter {
  value: number | null = null
  private readonly maxRate: number

  constructor(maxRate: number) {
    this.maxRate = maxRate
  }

  next(target: number, dt: number): number {
    if (this.value == null) this.value = target
    else this.value += clip(target - this.value, -this.maxRate * dt, this.maxRate * dt)
    return this.value
  }
}
