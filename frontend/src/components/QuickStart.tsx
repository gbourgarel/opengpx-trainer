import { useEffect, useState } from 'react'
import { api, fmtTime, type RideAgain, type RideAir, type RouteSummary, type StartRequest, type Workout } from '../api'
import { QUICK_HINT, QUICK_LABEL, defaultFreeRideW, quickKind, rideAgainText } from '../quickStart'
import { compassName, loadAir, loadWind, type WindSetting } from '../wind'
import { unitsFor, type UnitSystem } from '../units'

const STEP_W = 5

/**
 * "Start a ride" on the Ride tab when no ride is running: a workout and / or a route from the
 * libraries, or neither for a free ride (ERG at a power set here, then with +/− and ↑ / ↓).
 * A route starts from its beginning with the wind and air last used (per browser); the
 * Routes tab has the other options (weather, start point).
 */
export function QuickStart({
  ftpW,
  canStart,
  onWorkout,
  onRoute,
  onFree,
  onAgain,
  onMoreOptions,
  units = 'metric',
}: {
  ftpW: number | null | undefined
  canStart: boolean
  units?: UnitSystem
  onWorkout: (w: Workout) => Promise<unknown>
  onRoute: (routeId: number, reverse: boolean, w: Workout | undefined, wind: WindSetting, air: RideAir) => Promise<unknown>
  onFree: (watts: number) => Promise<unknown>
  /** "Ride again": start a past ride as it was started (from the route's start) */
  onAgain: (start: StartRequest) => Promise<unknown>
  onMoreOptions: () => void
}) {
  const [again, setAgain] = useState<RideAgain[]>([])
  const [workouts, setWorkouts] = useState<Workout[]>([])
  const [routes, setRoutes] = useState<RouteSummary[]>([])
  const [workoutId, setWorkoutId] = useState<number | null>(null)
  const [routeId, setRouteId] = useState<number | null>(null)
  const [reverse, setReverse] = useState(false)
  const [freeW, setFreeW] = useState<number | null>(null) // null: 60 % of the FTP
  const [busy, setBusy] = useState(false)
  const [estimate, setEstimate] = useState<{ key: string; s: number } | null>(null)
  const [wind] = useState(loadWind)
  const [air] = useState(loadAir)

  useEffect(() => {
    api.workouts().then(setWorkouts).catch(() => {})
    api.routes().then(setRoutes).catch(() => {})
    api.rideAgain().then(setAgain).catch(() => {})
  }, [])

  const u = unitsFor(units)
  const workout = workouts.find((w) => w.id === workoutId)
  const route = routes.find((r) => r.id === routeId)
  const kind = quickKind(!!workout, !!route)
  const watts = freeW ?? defaultFreeRideW(ftpW)

  // a route: its duration with the wind and air it will be ridden in
  const estKey = route ? JSON.stringify([route.id, reverse, workout?.id ?? null]) : ''
  useEffect(() => {
    if (!route) return
    let cancelled = false
    api
      .routeEstimate(route.id, { reverse, windKmh: wind.kmh, windFromDeg: wind.fromDeg, workoutId: workout?.id ?? null, air })
      .then((e) => !cancelled && setEstimate({ key: estKey, s: e.duration_s }))
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [route, reverse, workout, wind, air, estKey])
  const duration = route ? (estimate?.key === estKey ? estimate.s : null) : workout?.duration_s

  const start = () => {
    setBusy(true)
    const p = kind === 'free' ? onFree(watts) : route ? onRoute(route.id, reverse, workout, wind, air) : onWorkout(workout!)
    p.finally(() => setBusy(false))
  }
  const startAgain = (a: RideAgain) => {
    setBusy(true)
    onAgain(a.start).finally(() => setBusy(false))
  }

  return (
    <div className="quick-start">
      <div className="qs-grid">
        <label htmlFor="qs-workout">Workout</label>
        <select id="qs-workout" value={workoutId ?? ''} onChange={(e) => setWorkoutId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">none</option>
          {workouts.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name} — {fmtTime(w.duration_s)}
            </option>
          ))}
        </select>
        <label htmlFor="qs-route">Route</label>
        <div className="qs-route">
          <select id="qs-route" value={routeId ?? ''} onChange={(e) => setRouteId(e.target.value ? Number(e.target.value) : null)}>
            <option value="">none</option>
            {routes.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name} — {u.distance(r.distance_m).toFixed(1)} {u.distanceUnit} · +{Math.round(u.elevation(r.ascent_m))} {u.elevationUnit}
              </option>
            ))}
          </select>
          {route && (
            <label className="check">
              <input type="checkbox" checked={reverse} onChange={(e) => setReverse(e.target.checked)} /> Reverse
            </label>
          )}
        </div>
      </div>
      <div className="qs-foot">
        {kind === 'free' ? (
          <span className="qs-free">
            <span className="muted">Free ride, ERG at</span>
            <button onClick={() => setFreeW(Math.max(0, watts - STEP_W))} aria-label="5 W less">
              −
            </button>
            <b className="qs-watts">{watts} W</b>
            <button onClick={() => setFreeW(Math.min(2000, watts + STEP_W))} aria-label="5 W more">
              +
            </button>
            <small className="muted">↑ / ↓ during the ride</small>
          </span>
        ) : (
          <span className="muted">
            {QUICK_HINT[kind]}
            {duration != null && ` · ≈ ${fmtTime(duration)}`}
            {route && (
              <>
                <br />
                <small>
                  {wind.kmh > 0 ? `Wind ${Math.round(u.speed(wind.kmh))} ${u.speedUnit} from ${compassName(wind.fromDeg)}` : 'Calm'},{' '}
                  {Math.round(u.temperature(air.temperature_c))} {u.temperatureUnit}, from the start. Weather, start point:{' '}
                  <button className="link" onClick={onMoreOptions}>
                    Routes tab
                  </button>
                </small>
              </>
            )}
          </span>
        )}
        <button className="primary big" disabled={!canStart || busy} title={canStart ? undefined : 'Connect sensors first'} onClick={start}>
          {QUICK_LABEL[kind]}
        </button>
      </div>
      {kind === 'free' && <small className="muted">{QUICK_HINT.free}.</small>}
      {again.length > 0 && (
        <div className="ride-again">
          <h3>Ride again</h3>
          {again.map((a) => {
            const { name, kind: what } = rideAgainText(a)
            const day = new Date(a.last_started_at).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })
            return (
              <div key={JSON.stringify([a.start.workout_id, a.start.route_id, a.start.reverse])} className="again-row">
                <span className="again-name" title={name}>
                  {name}
                </span>
                <small className="muted">
                  {what} · {day}
                  {a.last_duration_s != null && ` · ${fmtTime(a.last_duration_s)}`}
                </small>
                <button disabled={!canStart || busy} title={canStart ? 'Start it again, from the start of the route, in the same conditions' : 'Connect sensors first'} onClick={() => startAgain(a)}>
                  Start
                </button>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
