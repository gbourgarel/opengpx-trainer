// Ride session engine, ticked at 4 Hz: port of backend/session.py, where the modes, the power
// source and the pause rules are explained. The two must behave the same: a change in one goes
// in the other, and checks/engine.check.ts compares them on recorded rides.
import type { Profile, StartRequest, Telemetry, Workout } from '../api'
import { type Conditions, estimateRemaining, type Remaining } from './estimate'
import { monotonic, type Readings, type Role, ROLES, type SensorHub, STALE_AFTER_S } from './hub'
import { clip, pyRound, roundOrNull } from './num'
import { FLAT_ROAD, GradeCurve, RateLimiter, SpeedModel, STANDARD_HUMIDITY, STANDARD_TEMPERATURE_C, VirtualBike } from './physics'
import { Recorder, RideAverages } from './recorder'
import type { Route, RoutePoint } from './route'
import { copyWorkout, stepTarget, workoutDuration, workoutPosition, workoutTarget } from './workout'

const MAX_MANUAL_TARGET_W = 2000
const DEFAULT_TRAINER_EFFECT_PCT = 50
const SIM_GRADE_RATE = 0.01 // per second
const SIM_GRADE_STEP = 0.001
const MAX_STEP_EXTENSION_S = 600
const FREE_RIDE_RESISTANCE_PCT = 20
const AUTO_PAUSE_AFTER_S = 3
const COAST_PAUSE_AFTER_S = 15
const COAST_PAUSE_MIN_GRADE = -0.03
const REMAINING_EVERY_S = 10
const RECENT_POWER_S = 30

type SourceName = 'power_meter' | 'trainer' | 'none'
type TargetMode = 'slope' | 'manual' | 'sim'

export interface PowerChoice {
  power: number | null
  cadence: number | null
  source: SourceName
  cadenceSource: SourceName
}

/** Power and cadence from the same sensor; cadence falls back to the other one. */
export function choosePower(r: Readings, preference: Profile['power_source']): PowerChoice {
  const pmOk = r.connected.power_meter && r.pmPower != null
  const trOk = r.connected.trainer && r.trainerPower != null
  const pm: [number | null, SourceName] = [r.connected.power_meter ? r.pmCadence : null, 'power_meter']
  const tr: [number | null, SourceName] = [r.connected.trainer ? r.trainerCadence : null, 'trainer']
  const usePm = preference === 'power_meter' || (preference === 'auto' && pmOk)
  const [cadence, cadenceSource] = (usePm ? [pm, tr] : [tr, pm]).find(([v]) => v != null) ?? [null, 'none' as const]
  if (usePm) return { power: pmOk ? r.pmPower : null, cadence, source: pmOk ? 'power_meter' : 'none', cadenceSource }
  return { power: trOk ? r.trainerPower : null, cadence, source: trOk ? 'trainer' : 'none', cadenceSource }
}

export const wPerKg = (w: number | null, massKg: number) => (w == null || massKg <= 0 ? null : pyRound(w / massKg, 2))

/** What the sensors read, in the telemetry (with or without a ride). */
export function readingsTelemetry(r: Readings, pc: PowerChoice, p: Profile): Partial<Telemetry> {
  return {
    power_w: roundOrNull(pc.power),
    power_wkg: wPerKg(pc.power, p.rider_mass_kg),
    rider_mass_kg: p.rider_mass_kg,
    power_source: pc.source,
    cadence_source: pc.cadenceSource,
    trainer_power_w: roundOrNull(r.trainerPower),
    pm_power_w: roundOrNull(r.pmPower),
    cadence_rpm: roundOrNull(pc.cadence),
    heart_rate_bpm: roundOrNull(r.heartRate),
  }
}

/** Sensors that sent data during this ride and went silent. */
class LostSensors {
  private seen = new Set<Role>()
  private since = new Map<Role, number>()

  update(r: Readings, unixS: number) {
    for (const role of ROLES) {
      if (r.connected[role]) {
        this.seen.add(role)
        this.since.delete(role)
      } else if (this.seen.has(role) && !this.since.has(role)) this.since.set(role, unixS - STALE_AFTER_S)
    }
    return ROLES.filter((x) => this.since.has(x)).map((role) => ({ role, since: pyRound(this.since.get(role)!, 1) }))
  }
}

/** Learns the trainer / power meter offset, added to the target so that the meter reads it. */
class PowerMatch {
  offsetW = 0

  update(r: Readings, targetW: number | null, dt: number) {
    if (targetW == null || r.trainerPower == null || r.pmPower == null) return
    if (r.pmPower < 40 || (r.pmCadence || r.trainerCadence || 0) < 40) return // not steady
    this.offsetW += Math.min(dt / 10, 1) * (r.trainerPower - r.pmPower - this.offsetW)
    const lim = 0.15 * Math.max(targetW, 100)
    this.offsetW = clip(this.offsetW, -lim, lim)
  }

  apply(targetW: number) {
    return Math.max(0, targetW + this.offsetW)
  }
}

/** Climb rate over the last 30 s and cumulative elevation gain. */
class ClimbTracker {
  private hist: [number, number][] = []
  gainM = 0

  update(elapsedS: number, altitudeM: number) {
    const last = this.hist.at(-1)
    if (last) this.gainM += Math.max(0, altitudeM - last[1])
    this.hist.push([elapsedS, altitudeM])
    while (elapsedS - this.hist[0][0] > 30) this.hist.shift()
  }

  /** The route wrapped back to its start: the altitude jump is not climbing. */
  breakContinuity() {
    this.hist = []
  }

  get vam(): number | null {
    const [a, b] = [this.hist[0], this.hist.at(-1)]
    return !a || !b || b[0] - a[0] < 5 ? null : ((b[1] - a[1]) / (b[0] - a[0])) * 3600
  }
}

export interface SessionOptions {
  request: StartRequest
  workout?: Workout | null
  route?: Route | null
}

export class RideSession {
  readonly id = crypto.randomUUID().replaceAll('-', '')
  readonly name: string
  readonly mode: 'erg' | 'gpx'
  readonly workout: Workout | null
  readonly startRequest: StartRequest
  readonly recorder = new Recorder()
  readonly profile: Profile
  hub: SensorHub
  state: 'ready' | 'running' | 'paused' | 'finished' = 'ready'
  startedAt: Date | null = null
  elapsedS = 0
  intensityPct = 100
  effortPct = 100
  targetMode: TargetMode = 'slope'
  manualTargetW: number | null = null
  trainerEffectPct = DEFAULT_TRAINER_EFFECT_PCT
  workoutRev = 0
  saved: { ride_id: number } | null = null

  private readonly route: Route | null
  private readonly request: StartRequest
  private readonly startM: number
  private readonly conditions: Conditions
  private readonly bike: VirtualBike
  private readonly curve: GradeCurve
  private readonly limiter: RateLimiter
  private readonly match = new PowerMatch()
  private readonly lost = new LostSensors()
  private readonly climb = new ClimbTracker()
  private readonly averages = new RideAverages()
  private simGrade: number | null = null
  private requestedW: number | null = null
  private sentW: number | null = null
  private lap = 0
  private workoutEndLap: number | null = null
  private idleS = 0
  private coastS = 0
  private lastTick: number | null = null
  private stepIndex: number | null = null
  private stepEnergyJ = 0
  private stepTimeS = 0
  private remaining: { est: Remaining; elapsedS: number; distanceM: number; settings: string } | null = null

  constructor(hub: SensorHub, profile: Profile, { request, workout = null, route = null }: SessionOptions) {
    this.hub = hub
    this.profile = profile
    this.request = request
    this.mode = request.mode
    this.workout = workout && copyWorkout(workout)
    this.route = route
    if (this.mode === 'gpx' && !route) throw new Error('GPX mode needs a route')
    if (this.mode === 'erg' && !workout && request.free_ride_w == null) throw new Error('ERG mode needs a workout, or the power of a free ride')
    this.name = [route?.name, workout?.name].filter((x) => x != null).join(' · ') || 'Free ride'
    if (this.freeRide) {
      this.targetMode = 'manual'
      this.manualTargetW = clip(request.free_ride_w!, 0, MAX_MANUAL_TARGET_W)
    }
    this.curve = new GradeCurve(profile)
    this.limiter = new RateLimiter(profile.target_ramp_w_per_s)
    // the wind and air chosen at the start: GPX rides only
    this.conditions = {
      windKmh: route ? Math.max(0, request.wind_kmh ?? 0) : 0,
      windFromDeg: (request.wind_from_deg ?? 0) % 360,
      air: {
        temperatureC: (route && request.temperature_c) ?? STANDARD_TEMPERATURE_C,
        humidity: (route && request.relative_humidity) ?? STANDARD_HUMIDITY,
      },
    }
    const { windKmh, windFromDeg, air } = this.conditions
    this.startM = route ? clip(request.start_m ?? 0, 0, Math.max(route.totalM - 100, 0)) : 0
    // "Ride again": from the route's start, same conditions
    this.startRequest = {
      mode: this.mode,
      workout_id: workout?.id ?? null,
      route_id: route ? (request.route_id ?? null) : null,
      reverse: !!(route && request.reverse),
      ...(route && { wind_kmh: windKmh, wind_from_deg: windFromDeg, temperature_c: air.temperatureC, relative_humidity: air.humidity }),
      ...(this.freeRide && { free_ride_w: this.manualTargetW! }),
    }
    const at = (d: number) => (this.startM + d) % route!.totalM // the route repeats
    this.bike = new VirtualBike(
      new SpeedModel(profile, air),
      route
        ? {
            grade: (d) => [route.gradeAt(at(d)), route.altitudeAt(at(d))],
            wind: (d) => route.windComponents(at(d), windKmh / 3.6, windFromDeg),
          }
        : FLAT_ROAD,
    )
  }

  // -- controls --
  pause() {
    if (this.state === 'running') this.state = 'paused'
  }

  resume() {
    if (this.state !== 'paused' && this.state !== 'ready') return
    this.startedAt ??= new Date()
    this.state = 'running'
    this.coastS = 0
  }

  finish() {
    this.state = 'finished'
  }

  adjust(a: { intensity_pct?: number; effort_pct?: number; target_mode?: TargetMode; manual_target_w?: number; trainer_effect_pct?: number }) {
    if (a.target_mode != null) {
      if (this.mode !== 'gpx') throw new Error('target_mode only applies to GPX rides')
      if (a.target_mode === 'manual' && this.manualTargetW == null) {
        // from the current target (no jump), on a multiple of 5 W
        this.manualTargetW = 5 * pyRound((this.requestedW ?? this.curve.watts(0)) / 5)
      }
      this.targetMode = a.target_mode
    }
    if (a.manual_target_w != null) {
      if (this.mode !== 'gpx' && !this.freeRide) throw new Error('manual_target_w only applies to GPX rides and free rides')
      this.manualTargetW = clip(a.manual_target_w, 0, MAX_MANUAL_TARGET_W)
      this.targetMode = 'manual'
    }
    if (a.intensity_pct != null) this.intensityPct = clip(a.intensity_pct, 10, 200)
    if (a.effort_pct != null) this.effortPct = clip(a.effort_pct, 10, 200)
    if (a.trainer_effect_pct != null) this.trainerEffectPct = clip(a.trainer_effect_pct, 0, 100)
  }

  private currentStep() {
    if (!this.workout) throw new Error('No workout in this ride')
    if (this.workoutDone || this.state === 'finished') throw new Error('The workout is over')
    const pos = workoutPosition(this.workout.steps, this.elapsedS)
    return { step: this.workout.steps[pos.index], pos }
  }

  skipStep() {
    const { step, pos } = this.currentStep()
    step.duration_s = pos.timeInStepS
    this.workoutEdited()
  }

  extendStep(seconds: number) {
    if (!(seconds > 0 && seconds <= MAX_STEP_EXTENSION_S)) throw new Error(`seconds must be in (0, ${MAX_STEP_EXTENSION_S}]`)
    this.currentStep().step.duration_s += seconds
    this.workoutEdited()
  }

  private workoutEdited() {
    this.workout!.duration_s = workoutDuration(this.workout!.steps)
    this.workoutRev += 1
  }

  // -- progress --
  get freeRide() {
    return this.mode === 'erg' && !this.workout
  }

  private get workoutDone() {
    return !!this.workout && this.elapsedS >= workoutDuration(this.workout.steps)
  }

  private get workoutRunning() {
    return !!this.workout && !this.workoutDone
  }

  private get simActive() {
    return this.mode === 'gpx' && this.targetMode === 'sim' && !this.workoutRunning
  }

  /** Distance along the route, laps one after the other. */
  private get routeM() {
    return this.startM + this.bike.distanceM
  }

  private get routePositionM() {
    return this.route ? this.routeM % this.route.totalM : 0
  }

  private lookaheadGrade() {
    return this.route!.meanGrade(this.routePositionM, this.curve.lookaheadM)
  }

  // -- target --
  private target(dt: number): number | null {
    const fromWorkout = () => {
      const t = workoutTarget(this.workout!.steps, this.elapsedS, this.profile.ftp_w)
      return t == null ? null : (t * this.intensityPct) / 100
    }
    if (this.mode === 'erg' && !this.freeRide) return fromWorkout()
    // the limiter follows, for a smooth hand-over to the slope curve later
    if (this.targetMode === 'manual' && this.manualTargetW != null) return (this.limiter.value = this.manualTargetW)
    if (this.workoutRunning) {
      const t = fromWorkout()
      if (t != null) return (this.limiter.value = t)
    }
    return this.limiter.next(this.curve.watts(this.lookaheadGrade(), this.effortPct / 100), dt)
  }

  private nextSimGrade(dt: number): number {
    let want = (this.route!.gradeAt(this.routePositionM) * this.trainerEffectPct) / 100
    const prev = this.simGrade
    if (prev != null) {
      want = clip(want, prev - SIM_GRADE_RATE * dt, prev + SIM_GRADE_RATE * dt)
      if (Math.abs(want - prev) < SIM_GRADE_STEP) return prev
    }
    return (this.simGrade = pyRound(want / SIM_GRADE_STEP) * SIM_GRADE_STEP)
  }

  private command(r: Readings, pc: PowerChoice, dt: number, running: boolean) {
    if (this.simActive) {
      this.requestedW = this.sentW = null
      this.hub.setSlope(this.nextSimGrade(dt))
      return
    }
    this.simGrade = null
    this.requestedW = this.target(dt)
    if (this.requestedW == null) {
      this.sentW = null
      this.hub.setFreeRide(FREE_RIDE_RESISTANCE_PCT)
      return
    }
    const useMatch = this.profile.power_match && pc.source === 'power_meter'
    if (useMatch && running) this.match.update(r, this.sentW, dt)
    this.sentW = useMatch ? this.match.apply(this.requestedW) : this.requestedW
    this.hub.setTargetPower(this.sentW)
  }

  // -- main tick --
  tick(now = monotonic(), unixS = Date.now() / 1000): Telemetry {
    const dt = this.lastTick == null ? 0 : clip(now - this.lastTick, 0, 1)
    this.lastTick = now
    const r = this.hub.readings(now)
    const lost = this.lost.update(r, unixS)
    const rr = this.hub.drainRr()
    const pc = choosePower(r, this.profile.power_source)
    const pedaling = (pc.power ?? 0) > 5 || (pc.cadence ?? 0) > 5

    if (pedaling && (this.state === 'ready' || (this.state === 'paused' && this.idleS >= AUTO_PAUSE_AFTER_S))) {
      this.startedAt ??= new Date(unixS * 1000)
      this.state = 'running'
    }
    const running = this.state === 'running'
    if (running) this.elapsedS += dt
    // also while ready / paused, so that ERG is set when pedalling starts
    if (this.state !== 'finished') this.command(r, pc, running ? dt : 0, running)

    const power = pc.power ?? 0
    if (running) {
      this.bike.step(power * (1 + this.profile.speed_power_scale_pct / 100), dt)
      this.averages.add(power, dt)
      if (this.workoutRunning) {
        const { index } = workoutPosition(this.workout!.steps, this.elapsedS)
        if (index !== this.stepIndex) {
          this.stepIndex = index
          this.stepEnergyJ = this.stepTimeS = 0
        }
        this.stepEnergyJ += power * dt
        this.stepTimeS += dt
      }
    }
    if (this.route) {
      const lap = Math.floor(this.routeM / this.route.totalM)
      if (lap !== this.lap) {
        this.climb.breakContinuity()
        this.lap = lap
      }
      if (running) this.climb.update(this.elapsedS, this.bike.altitudeM)
    }
    if (running) this.autoPause(pc, pedaling, dt)
    if (this.isOver(running)) this.state = 'finished'
    const point = this.route?.pointAt(this.routePositionM) ?? null
    if (running) this.record(r, pc, rr, point, unixS)
    if (running && this.isFinished()) {
      // hand the trainer back to free ride instead of holding the last target
      this.requestedW = this.sentW = null
      this.hub.setFreeRide(FREE_RIDE_RESISTANCE_PCT)
    }
    this.updateRemaining()
    return this.telemetry(r, pc, point, lost)
  }

  /** (a call: `state` may have changed since the compiler last looked) */
  private isFinished() {
    return this.state === 'finished'
  }

  private autoPause(pc: PowerChoice, pedaling: boolean, dt: number) {
    if (pedaling) {
      this.idleS = this.coastS = 0
      return
    }
    // ERG: on pedalling alone (the flat virtual road coasts for minutes)
    if (this.mode === 'erg' || this.bike.speedMs < 0.5) {
      this.idleS += dt
      if (this.idleS >= AUTO_PAUSE_AFTER_S) this.state = 'paused'
    }
    // a route: coasting too, on zeros really reported, and not down a real descent
    if (this.mode === 'gpx' && pc.power != null) {
      if (this.lookaheadGrade() > COAST_PAUSE_MIN_GRADE) this.coastS += dt
      if (this.coastS >= COAST_PAUSE_AFTER_S && this.state === 'running') {
        this.state = 'paused'
        this.idleS = Math.max(this.idleS, AUTO_PAUSE_AFTER_S) // so that it resumes by itself
      }
    }
  }

  private isOver(running: boolean): boolean {
    if (this.isFinished()) return true
    if (!this.route) return running && this.workoutDone
    if (this.workoutRunning) return false // the route loops
    if (this.workout) this.workoutEndLap ??= this.lap // then until the end of this lap
    return this.routeM >= ((this.workoutEndLap ?? 0) + 1) * this.route.totalM - 0.5
  }

  private record(r: Readings, pc: PowerChoice, rr: number[], point: RoutePoint | null, unixS: number) {
    for (const role of ROLES) if (r.connected[role]) this.recorder.sensorSeen(role, this.hub.devices[role], unixS)
    this.recorder.add({
      timestamp_s: unixS,
      elapsed_s: this.elapsedS,
      power_w: pc.power,
      cadence_rpm: pc.cadence,
      heart_rate_bpm: r.heartRate,
      speed_ms: this.bike.speedMs,
      distance_m: this.bike.distanceM,
      altitude_m: point?.altitudeM ?? null,
      lat: point?.lat ?? null,
      lon: point?.lon ?? null,
      grade: point?.grade ?? null,
      target_w: this.requestedW,
      // one FIT lap per workout step; after the workout, the rest is a lap of its own
      step_index: this.workout && (this.mode === 'erg' || !this.workoutDone) ? workoutPosition(this.workout.steps, this.elapsedS).index : null,
      lr_balance: r.pmBalance,
      rr_s: rr.length ? rr : null,
    })
  }

  // -- live estimate --
  /** Computed every 10 s of riding or when a setting changes, counted down in between. */
  private updateRemaining() {
    if (!this.route || this.isFinished()) return
    const steps = this.workoutRunning ? this.workout!.steps : null
    const settings = JSON.stringify([this.targetMode, this.targetMode === 'manual' && this.manualTargetW, this.simActive, this.effortPct, this.intensityPct, this.workoutRev, !steps, this.lap])
    if (this.remaining?.settings === settings && this.elapsedS - this.remaining.elapsedS < REMAINING_EVERY_S) return
    // Sim: the rider chooses the power, the recent one is assumed (~0: the slope curve)
    const recent = this.simActive ? this.recorder.recentPower(RECENT_POWER_S) : 0
    const est = estimateRemaining(this.route, this.profile, this.conditions, {
      positionM: this.routePositionM,
      speedMs: this.bike.speedMs,
      elapsedS: this.elapsedS,
      targetW: this.limiter.value ?? 0,
      effortPct: this.effortPct,
      intensityPct: this.intensityPct,
      manualW: this.targetMode === 'manual' && this.manualTargetW != null ? this.manualTargetW : recent >= 20 ? recent : null,
      steps,
    })
    this.remaining = { est, elapsedS: this.elapsedS, distanceM: this.bike.distanceM, settings }
  }

  private remainingTelemetry(): Partial<Telemetry> {
    const rem = this.remaining
    if (!rem) return {}
    if (rem.est.kind === 'time') return { remaining_time_s: pyRound(Math.max(0, rem.est.value - (this.elapsedS - rem.elapsedS))) }
    return { remaining_workout_distance_m: pyRound(Math.max(0, rem.est.value - (this.bike.distanceM - rem.distanceM))) }
  }

  // -- telemetry (same fields and rounding as the backend) --
  private telemetry(r: Readings, pc: PowerChoice, point: RoutePoint | null, lost: Telemetry['lost_sensors']): Telemetry {
    const { bike, profile: p } = this
    const v = bike.speedMs
    const f = bike.forces
    const out: Telemetry = {
      ...readingsTelemetry(r, pc, p),
      session_id: this.id,
      workout_id: this.workout?.id ?? null,
      route_id: this.route ? (this.request.route_id ?? null) : null,
      route_reversed: !!(this.route && this.request.reverse),
      lost_sensors: lost,
      mode: this.mode,
      free_ride: this.freeRide,
      state: this.state,
      name: this.name,
      elapsed_s: pyRound(this.elapsedS, 2),
      target_w: roundOrNull(this.requestedW),
      target_wkg: wPerKg(this.requestedW, p.rider_mass_kg),
      sent_target_w: roundOrNull(this.sentW),
      power_match_offset_w: pyRound(this.match.offsetW, 1),
      speed_kmh: pyRound(v * 3.6, 2),
      avg_speed_kmh: this.elapsedS > 0 ? pyRound((bike.distanceM / this.elapsedS) * 3.6, 2) : null,
      avg_power_w: roundOrNull(this.averages.avg),
      np_w: roundOrNull(this.averages.np),
      distance_m: pyRound(bike.distanceM, 1),
      grade: pyRound(bike.grade, 4),
      altitude_m: pyRound(bike.altitudeM, 1),
      air_density: pyRound(bike.model.rho(bike.altitudeM), 4),
      power_split_w: f ? { gravity: pyRound(f.gravity * v, 1), rolling: pyRound(f.rolling * v, 1), aero: pyRound(f.aero * v, 1) } : { gravity: 0, rolling: 0, aero: 0 },
      intensity_pct: this.intensityPct,
      effort_pct: this.effortPct,
      target_mode: this.targetMode,
      manual_target_w: this.manualTargetW,
      trainer_effect_pct: this.trainerEffectPct,
      sim_grade_pct: this.simGrade == null ? null : pyRound(this.simGrade * 100, 1),
      ...this.remainingTelemetry(),
    }
    if (this.route && point) {
      Object.assign(out, {
        lat: point.lat,
        lon: point.lon,
        heading_deg: pyRound(point.headingDeg, 1),
        route_distance_m: pyRound(this.route.totalM, 1),
        route_position_m: pyRound(this.routePositionM, 1),
        route_start_m: pyRound(this.startM, 1),
        lap: this.lap + 1,
        wind_kmh: pyRound(this.conditions.windKmh, 1),
        wind_from_deg: pyRound(this.conditions.windFromDeg),
        headwind_kmh: pyRound(bike.wind[0] * 3.6, 1),
        crosswind_kmh: pyRound(bike.wind[1] * 3.6, 1),
        vam_mh: roundOrNull(this.climb.vam),
        vam_instant_mh: pyRound(v * Math.sin(Math.atan(bike.grade)) * 3600),
        elevation_gain_m: pyRound(this.climb.gainM, 1),
        elevation_left_m: pyRound(this.route.gainBetween(this.routePositionM, this.route.totalM), 1),
      } satisfies Partial<Telemetry>)
    }
    if (this.workout) {
      const { steps } = this.workout
      const pos = workoutPosition(steps, this.elapsedS)
      const next = steps[pos.index + 1] ? stepTarget(steps[pos.index + 1], 0, p.ftp_w) : null
      Object.assign(out, {
        workout_rev: this.workoutRev,
        step_index: pos.index,
        step_remaining_s: pyRound(pos.remainingS, 1),
        workout_duration_s: workoutDuration(steps),
        next_target_w: next == null ? null : pyRound((next * this.intensityPct) / 100),
        step_avg_power_w: this.stepIndex === pos.index && this.stepTimeS > 0 ? pyRound(this.stepEnergyJ / this.stepTimeS) : null,
      } satisfies Partial<Telemetry>)
    }
    return out
  }
}
