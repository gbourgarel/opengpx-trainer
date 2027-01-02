// 3D view on a phone: the landscape, and only what is needed while riding: power (in the colour
// of on / off target), time left in the step, grade and distance left, heart rate if there is a
// sensor. A tap shows pause and the way back to the dashboard, which has everything else; so
// does a swipe to the right.
import { lazy, Suspense, useEffect, useState, type ReactNode } from 'react'
import { fmtTime, type RouteDetail, type Telemetry, type Workout } from '../api'
import { attribution } from '../scenery/tiles'
import { targetZone } from '../targetZone'
import { useSwipe } from '../useSwipe'
import { hrZone } from '../zones'
import type { Units } from '../units'
import './immersive.css'

const Scenery3D = lazy(() => import('../components/Scenery3D'))

const OVERLAY_MS = 4000
/** the next target shows for the last seconds of a step */
const NEXT_STEP_S = 10

export function PhoneImmersive({
  tel,
  route,
  workout,
  lthr,
  units,
  routePos,
  remainingDist,
  pauseButton,
  error,
  onExit,
}: {
  tel: Telemetry
  route: RouteDetail
  workout?: Workout
  lthr: number | null
  units: Units
  routePos?: number
  remainingDist: number | null
  pauseButton: ReactNode
  error: string | null
  onExit: () => void
}) {
  const [tapped, setTapped] = useState(0) // when the overlay was asked for; 0: hidden
  useEffect(() => {
    if (!tapped) return
    const timer = window.setTimeout(() => setTapped(0), OVERLAY_MS)
    return () => window.clearTimeout(timer)
  }, [tapped])
  // not running: the button to start or resume stays on screen
  const overlay = tapped > 0 || tel.state !== 'running'
  const swipe = useSwipe({ right: onExit })

  const target = tel.target_w != null && (tel.state === 'running' || tel.state === 'paused') ? tel.target_w : null
  const shown = tel.power_avg3_w != null ? Math.round(tel.power_avg3_w) : tel.power_w
  const zone = target ? targetZone(tel.power_avg3_w ?? tel.power_w ?? 0, target) : null
  const inWorkout = !!workout && (tel.elapsed_s ?? 0) < (tel.workout_duration_s ?? 0)
  const left = inWorkout ? tel.step_remaining_s : tel.remaining_time_s
  const next = inWorkout && (tel.step_remaining_s ?? Infinity) <= NEXT_STEP_S ? tel.next_target_w : null
  const hr = tel.devices?.heart_rate?.connected ? tel.heart_rate_bpm : null
  const hz = hrZone(hr, lthr)
  const done = Math.min(1, Math.max(0, (routePos ?? 0) / (route.distance_m || 1)))

  return (
    <div className="immersive pim" {...swipe} onClick={() => setTapped(tapped ? 0 : Date.now())}>
      <Suspense fallback={<div className="im-loading">Loading the 3D view…</div>}>
        <Scenery3D route={route} tel={tel} />
      </Suspense>

      <button className="pim-exit" aria-label="Dashboard and settings" onClick={onExit}>
        <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
          {[2, 11].flatMap((x) => [2, 11].map((y) => <rect key={`${x}-${y}`} x={x} y={y} width="7" height="7" rx="1.5" />))}
        </svg>
      </button>

      {overlay && (
        <div className="pim-overlay">
          <div className="pim-summary">
            <b>{tel.name}</b>
            <span>
              {fmtTime(tel.elapsed_s)}
              {tel.cadence_rpm != null && ` · ${tel.cadence_rpm} rpm`}
              {tel.speed_kmh != null && ` · ${units.speed(tel.speed_kmh).toFixed(1)} ${units.speedUnit}`}
            </span>
            {tel.state === 'ready' && <span>Start pedalling to begin</span>}
            {tel.state === 'paused' && <span>Paused</span>}
          </div>
          {/* the buttons keep the tap: it must not also close the overlay */}
          <div className="pim-actions" onClick={(e) => e.stopPropagation()}>
            {pauseButton}
            <button onClick={onExit}>Dashboard and settings</button>
          </div>
        </div>
      )}
      {error && <div className="pim-error">{error}</div>}

      <div className={`pim-bottom ${overlay ? 'behind' : ''}`}>
        <div className="pim-power">
          <b className={zone ? `zone-fg-${zone}` : ''}>
            {shown ?? '—'}
            <small>W</small>
          </b>
          <span>{target ? `target ${target} W` : tel.sim_grade_pct != null ? `Sim · ${tel.sim_grade_pct.toFixed(1)} %` : 'power'}</span>
          {hr != null && (
            <span className="pim-hr" style={hz ? { color: hz.color } : undefined}>
              ♥ {hr} bpm
            </span>
          )}
        </div>
        {left != null && (
          <div className="pim-left">
            {next != null && <span className="pim-next">next {next} W</span>}
            <b>{fmtTime(left)}</b>
            <span>{inWorkout ? 'step left' : 'to finish'}</span>
          </div>
        )}
        <div className="pim-road">
          {tel.grade != null && `${tel.grade < 0 ? '▼' : '▲'} ${Math.abs(tel.grade * 100).toFixed(1)} %`}
          {remainingDist != null && ` · ${units.distance(remainingDist).toFixed(1)} ${units.distanceUnit} left`}
        </div>
      </div>
      <div className="pim-progress">
        <div style={{ width: `${done * 100}%` }} />
      </div>
      <div className="pim-attrib" dangerouslySetInnerHTML={{ __html: attribution() }} />
    </div>
  )
}
