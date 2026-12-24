// Small numeric helpers matching Python / numpy, so that both engines give the same numbers.

export const clip = (x: number, lo: number, hi: number) => Math.min(Math.max(x, lo), hi)

/** Python's `round`: halves go to the even neighbour. */
export function pyRound(x: number, digits = 0): number {
  const k = 10 ** digits
  const y = x * k
  const f = Math.floor(y)
  const r = y - f === 0.5 ? (f % 2 === 0 ? f : f + 1) : Math.round(y)
  return r / k || 0 // no -0
}

export const roundOrNull = (x: number | null, digits = 0) => (x == null ? null : pyRound(x, digits))

/** `np.interp` at one point (xp increasing); flat beyond the ends. */
export function interp(x: number, xp: ArrayLike<number>, fp: ArrayLike<number>): number {
  const n = xp.length
  if (x <= xp[0]) return fp[0]
  if (x >= xp[n - 1]) return fp[n - 1]
  let lo = 0
  let hi = n - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1
    if (xp[mid] <= x) lo = mid
    else hi = mid
  }
  return fp[lo] + ((fp[hi] - fp[lo]) / (xp[hi] - xp[lo])) * (x - xp[lo])
}

export const radians = (d: number) => (d * Math.PI) / 180
export const degrees = (r: number) => (r * 180) / Math.PI
/** Python's `%` (result has the sign of the divisor). */
export const mod = (a: number, b: number) => ((a % b) + b) % b
