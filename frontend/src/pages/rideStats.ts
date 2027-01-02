// The small figures of the ride screen (desktop and phone layouts).
import { fmtTime } from '../api'
import { hrZone } from '../zones'
import type { RideCtx } from './RideCockpit'

export type Stat = { key: string; label: string; value: string | number | null | undefined; unit?: string; sub?: string; color?: string; title?: string }

export function stats(c: RideCtx): Stat[] {
  const t = c.tel
  const hz = hrZone(t.heart_rate_bpm, c.lthr)
  return [
    { key: 'time', label: 'Time', value: fmtTime(t.elapsed_s) },
    {
      key: 'speed',
      label: 'Speed',
      value: t.speed_kmh != null ? c.units.speed(t.speed_kmh).toFixed(1) : undefined,
      unit: c.units.speedUnit,
      sub: t.avg_speed_kmh != null ? `avg ${c.units.speed(t.avg_speed_kmh).toFixed(1)}` : undefined,
    },
    { key: 'cad', label: 'Cadence', value: t.cadence_rpm, unit: 'rpm' },
    { key: 'hr', label: hz ? `HR · Z${hz.n}` : 'HR', value: t.heart_rate_bpm, unit: 'bpm', color: hz?.color, title: hz ? `Heart-rate zone ${hz.n}: ${hz.name} (% of threshold HR)` : undefined },
    // unit in the label: "437 / 437" plus a unit does not fit a narrow tile
    { key: 'avg', label: 'Avg / NP (W)', value: t.avg_power_w != null ? `${t.avg_power_w} / ${t.np_w ?? '—'}` : null },
    { key: 'dist', label: 'Distance', value: c.units.distance(t.distance_m ?? 0).toFixed(2), unit: c.units.distanceUnit },
  ]
}
