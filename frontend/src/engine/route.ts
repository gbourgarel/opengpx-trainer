// A GPX route resampled and smoothed: port of backend/gpx/route.py (same numbers).
import type { RouteDetail } from '../api'
import type { WindVec } from './physics'
import { clip, degrees, interp, mod, pyRound, radians } from './num'

const EARTH_RADIUS_M = 6_371_008.8
const STEP_M = 5
const SMOOTHING_SIGMA_M = 25
const MAX_ABS_GRADE = 0.3

export interface GpxTrack {
  name: string
  lat: number[]
  lon: number[]
  /** null: the point has no elevation */
  ele: (number | null)[]
}

export interface RoutePoint {
  lat: number
  lon: number
  altitudeM: number
  grade: number
  headingDeg: number
}

function haversine(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const [a1, o1, a2, o2] = [lat1, lon1, lat2, lon2].map(radians)
  const a = Math.sin((a2 - a1) / 2) ** 2 + Math.cos(a1) * Math.cos(a2) * Math.sin((o2 - o1) / 2) ** 2
  return 2 * EARTH_RADIUS_M * Math.asin(Math.sqrt(a))
}

/** Gaussian smoothing with an odd reflection at the ends (keeps the end slopes). */
function gaussianSmooth(values: Float64Array, stepM: number, sigmaM: number): Float64Array {
  const n = values.length
  if (sigmaM <= 0 || n < 3) return values.slice()
  const half = Math.min(Math.ceil((3 * sigmaM) / stepM), n - 1)
  const k = Array.from({ length: 2 * half + 1 }, (_, i) => Math.exp(-0.5 * (((i - half) * stepM) / sigmaM) ** 2))
  const sum = k.reduce((a, b) => a + b, 0)
  const at = (i: number) => (i < 0 ? 2 * values[0] - values[-i] : i >= n ? 2 * values[n - 1] - values[2 * (n - 1) - i] : values[i])
  return values.map((_, i) => {
    let acc = 0
    for (let j = -half; j <= half; j++) acc += at(i + j) * k[j + half]
    return acc / sum
  })
}

/** Elevation of every point: gaps interpolated by point index, all zero when there is none. */
function fillElevation(ele: (number | null)[]): number[] {
  const idx: number[] = []
  const known: number[] = []
  ele.forEach((e, i) => {
    if (e != null) {
      idx.push(i)
      known.push(e)
    }
  })
  return known.length ? ele.map((e, i) => e ?? interp(i, idx, known)) : ele.map(() => 0)
}

export class Route {
  readonly name: string
  readonly totalM: number
  private readonly stepM: number
  private readonly d: Float64Array
  private readonly lat: Float64Array
  private readonly lon: Float64Array
  private readonly ele: Float64Array
  private readonly slope: Float64Array
  private readonly cumGain: Float64Array
  private readonly heading: Float64Array
  private readonly dirE: Float64Array
  private readonly dirN: Float64Array

  constructor(track: GpxTrack, reverse = false) {
    const pts = fillElevation(track.ele).map((e, i): [number, number, number] => [track.lat[i], track.lon[i], e])
    if (reverse) pts.reverse()
    this.name = reverse ? `${track.name} (reverse)` : track.name
    if (pts.length < 2) throw new Error('Route needs at least two points')
    // duplicated points dropped (closer than 0.2 m to the previous one of the file)
    const kept = pts.filter((p, i) => i === 0 || haversine(pts[i - 1][0], pts[i - 1][1], p[0], p[1]) > 0.2)
    if (kept.length < 2) throw new Error('Route has no length')
    const cum = [0]
    for (let i = 1; i < kept.length; i++) cum.push(cum[i - 1] + haversine(kept[i - 1][0], kept[i - 1][1], kept[i][0], kept[i][1]))
    this.totalM = cum[cum.length - 1]
    const n = Math.max(2, Math.ceil(this.totalM / STEP_M))
    this.stepM = this.totalM / n
    this.d = Float64Array.from({ length: n + 1 }, (_, i) => (i === n ? this.totalM : i * this.stepM))
    const resample = (axis: 0 | 1 | 2) => {
      const src = kept.map((p) => p[axis])
      return this.d.map((x) => interp(x, cum, src))
    }
    this.lat = resample(0)
    this.lon = resample(1)
    this.ele = gaussianSmooth(resample(2), this.stepM, SMOOTHING_SIGMA_M)
    const ele = this.ele
    this.slope = ele.map((_, i) => {
      const a = Math.max(i - 1, 0)
      const b = Math.min(i + 1, n)
      return clip((ele[b] - ele[a]) / (this.d[b] - this.d[a]), -MAX_ABS_GRADE, MAX_ABS_GRADE)
    })
    this.cumGain = new Float64Array(n + 1)
    this.heading = new Float64Array(n + 1)
    for (let i = 1; i <= n; i++) {
      this.cumGain[i] = this.cumGain[i - 1] + Math.max(0, ele[i] - ele[i - 1])
      const [la1, la2, dlon] = [this.lat[i - 1], this.lat[i], this.lon[i] - this.lon[i - 1]].map(radians)
      const y = Math.sin(dlon) * Math.cos(la2)
      const x = Math.cos(la1) * Math.sin(la2) - Math.sin(la1) * Math.cos(la2) * Math.cos(dlon)
      this.heading[i - 1] = mod(degrees(Math.atan2(y, x)), 360)
    }
    this.heading[n] = this.heading[n - 1]
    // direction of travel for the wind: smoothed unit vectors (no 359/0 wrap)
    this.dirE = gaussianSmooth(this.heading.map((h) => Math.sin(radians(h))), this.stepM, SMOOTHING_SIGMA_M)
    this.dirN = gaussianSmooth(this.heading.map((h) => Math.cos(radians(h))), this.stepM, SMOOTHING_SIGMA_M)
  }

  gradeAt(m: number): number {
    return interp(m, this.d, this.slope)
  }

  altitudeAt(m: number): number {
    return interp(m, this.d, this.ele)
  }

  /** Positive elevation gain between two positions. */
  gainBetween(a: number, b: number): number {
    return b <= a ? 0 : interp(b, this.d, this.cumGain) - interp(a, this.d, this.cumGain)
  }

  /** Average grade over [start, start + length]. */
  meanGrade(startM: number, lengthM: number): number {
    const a = clip(startM, 0, this.totalM)
    const b = clip(startM + lengthM, 0, this.totalM)
    return b - a < 1 ? this.gradeAt(a) : (this.altitudeAt(b) - this.altitudeAt(a)) / (b - a)
  }

  /** (headwind, crosswind from the right) for a wind blowing FROM `fromDeg`. */
  windComponents(m: number, windMs: number, fromDeg: number): WindVec {
    if (windMs === 0) return [0, 0]
    const heading = Math.atan2(interp(m, this.d, this.dirE), interp(m, this.d, this.dirN))
    const delta = radians(fromDeg) - heading
    return [windMs * Math.cos(delta), windMs * Math.sin(delta)]
  }

  pointAt(m: number): RoutePoint {
    const d = clip(m, 0, this.totalM)
    return {
      lat: interp(d, this.d, this.lat),
      lon: interp(d, this.d, this.lon),
      altitudeM: this.altitudeAt(d),
      grade: this.gradeAt(d),
      headingDeg: this.heading[Math.min(Math.floor(d / this.stepM), this.d.length - 1)],
    }
  }

  /** What `GET /api/routes/{id}` returns: summary, decimated polyline and profile. */
  detail(id: number, reversed: boolean, maxPoints = 2000): RouteDetail {
    const n = this.d.length
    const stride = Math.max(1, Math.floor(n / maxPoints))
    const idx: number[] = []
    for (let i = 0; i < n; i += stride) idx.push(i)
    if (idx[idx.length - 1] !== n - 1) idx.push(n - 1)
    let descent = 0
    for (let i = 1; i < n; i++) descent += Math.max(0, this.ele[i - 1] - this.ele[i])
    const min = (a: Float64Array) => a.reduce((x, y) => Math.min(x, y))
    const max = (a: Float64Array) => a.reduce((x, y) => Math.max(x, y))
    return {
      id,
      reversed,
      name: this.name,
      distance_m: pyRound(this.totalM, 1),
      ascent_m: pyRound(this.cumGain[n - 1], 1),
      descent_m: pyRound(descent, 1),
      max_grade: pyRound(max(this.slope), 4),
      min_grade: pyRound(min(this.slope), 4),
      min_altitude_m: pyRound(min(this.ele), 1),
      max_altitude_m: pyRound(max(this.ele), 1),
      latlon: idx.map((i) => [pyRound(this.lat[i], 6), pyRound(this.lon[i], 6)]),
      profile_distance_m: idx.map((i) => pyRound(this.d[i], 1)),
      altitude_m: idx.map((i) => pyRound(this.ele[i], 1)),
      grade: idx.map((i) => pyRound(this.slope[i], 4)),
    }
  }
}

/** Points of a GPX file: its tracks, else its routes (browser only: DOMParser). */
export function parseGpx(text: string): GpxTrack {
  const doc = new DOMParser().parseFromString(text, 'application/xml')
  if (doc.querySelector('parsererror')) throw new Error('Cannot parse the GPX file')
  const all = (tag: string) => [...doc.getElementsByTagNameNS('*', tag)]
  const child = (e: Element | undefined, tag: string) => [...(e?.children ?? [])].find((c) => c.localName === tag)
  const text1 = (e: Element | undefined, tag: string) => child(e, tag)?.textContent?.trim() || null
  const track = all('trkpt')
  const pts = track.length ? track : all('rtept')
  if (!pts.length) throw new Error('GPX contains no track or route points')
  const number = (s: string | null) => (s == null || !Number.isFinite(Number(s)) ? null : Number(s))
  return {
    name: text1(all('metadata')[0], 'name') ?? text1(all('gpx')[0], 'name') ?? text1(all('trk')[0], 'name') ?? 'Route',
    lat: pts.map((p) => Number(p.getAttribute('lat'))),
    lon: pts.map((p) => Number(p.getAttribute('lon'))),
    ele: pts.map((p) => number(text1(p, 'ele'))),
  }
}
