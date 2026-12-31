// Ride screen on a phone: the 3 s power in very large type, the figures in a grid, one panel at
// a time (ahead / route / map / session), and the main controls fixed at the bottom, under the
// thumb. In landscape the three blocks sit side by side (phone.css).
import { useState, type ReactNode } from 'react'
import { fmtTime, wkg } from '../api'
import { targetZone, type TargetZone } from '../targetZone'
import { useSwipe } from '../useSwipe'
import { powerZone } from '../zones'
import { ZoneBar } from './Immersive'
import { AheadCard, MapCard, RouteProgressCard, SessionCard, type RideCtx } from './RideCockpit'
import { stats } from './rideStats'
import { Metric } from './RidePage'

const ZONE_LABEL: Record<TargetZone, string> = { on: 'On target', high: 'Slightly high', 'too-high': 'Too high', low: 'Slightly low', 'too-low': 'Too low' }

function Power({ c }: { c: RideCtx }) {
  const t = c.tel
  const target = c.showGauge ? t.target_w! : null
  const p3 = t.power_avg3_w ?? t.power_w ?? 0
  const shown = t.power_avg3_w != null ? Math.round(t.power_avg3_w) : t.power_w
  const zone = target ? targetZone(p3, target) : null
  const pz = shown ? powerZone(shown, c.ftp) : null
  return (
    <div className="card ph-power">
      <div className="ph-power-head">
        <span>Power · 3 s</span>
        <span>
          {target ? `target ${target} W` : t.sim_grade_pct != null ? `Sim · ${t.sim_grade_pct.toFixed(1)} %` : 'free ride'}
          {target && c.sourceLabel ? ` · ${c.sourceLabel}` : ''}
        </span>
      </div>
      <div className={`ph-watts ${zone ? `zone-fg-${zone}` : ''}`}>{shown ?? '—'}</div>
      {target && <ZoneBar power={p3} target={target} />}
      <div className="ph-power-foot">
        <span className={zone ? `zone-fg-${zone}` : ''}>{zone ? ZONE_LABEL[zone] : ''}</span>
        <span>
          {wkg(shown, t.rider_mass_kg)} W/kg{pz && <b style={{ color: pz.color }}> · Z{pz.n}</b>}
        </span>
      </div>
    </div>
  )
}

export function PhoneCockpit({ c, bar, onSwipeToView }: { c: RideCtx; bar: ReactNode; onSwipeToView?: () => void }) {
  const swipe = useSwipe({ left: onSwipeToView })
  const t = c.tel
  const inWorkout = !!c.workout && !(t.workout_duration_s != null && (t.elapsed_s ?? 0) >= t.workout_duration_s)
  const all = stats(c)
  const tile = (key: string) => {
    const s = all.find((x) => x.key === key)!
    return <Metric key={key} label={s.label} value={s.value} unit={s.unit} valueColor={s.color} />
  }
  const panes: [string, ReactNode][] = []
  if (c.route) {
    panes.push(['Ahead', <AheadCard key="ahead" c={c} />], ['Route', <RouteProgressCard key="route" c={c} />], ['Map', <MapCard key="map" c={c} />])
  }
  if (c.workout) panes.push(['Session', <SessionCard key="session" c={c} />])
  const [chosen, setPane] = useState('Ahead')
  const pane = panes.find(([name]) => name === chosen) ?? panes[0]

  return (
    <div className="ph-ride" {...swipe}>
      <div className="ph-scroll">
        {c.head}
        <div className="ph-body">
          <Power c={c} />
          <div className="ph-tiles">
            {inWorkout && (
              <>
                <Metric label="Step left" value={fmtTime(t.step_remaining_s)} />
                <Metric label="Interval avg" value={t.step_avg_power_w} unit="W" />
                <Metric label="Next" value={t.next_target_w} unit="W" />
              </>
            )}
            {tile('cad')}
            {tile('hr')}
            {tile('speed')}
            {tile('time')}
            {tile('dist')}
            {tile('avg')}
          </div>
          {pane && (
            <div className="ph-panel">
              {panes.length > 1 && (
                <div className="seg ph-panes">
                  {panes.map(([name]) => (
                    <button key={name} className={name === pane[0] ? 'on' : ''} onClick={() => setPane(name)}>
                      {name}
                    </button>
                  ))}
                </div>
              )}
              <div className={`ph-pane ${pane[0] === 'Map' ? 'map' : ''}`}>{pane[1]}</div>
            </div>
          )}
        </div>
      </div>
      <div className="ph-bar">{bar}</div>
    </div>
  )
}
