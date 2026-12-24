/** A horizontal swipe between the ride dashboard and the 3D view (phone). */

export interface Touch1 {
  x: number
  y: number
  /** milliseconds */
  t: number
}

const MIN_PX = 60
const MAX_MS = 600
/** left to the system: iOS and Android go back with a swipe from the edge */
export const EDGE_PX = 24

export function swipeDirection(start: Touch1, end: Touch1, width: number): 'left' | 'right' | null {
  if (start.x < EDGE_PX || start.x > width - EDGE_PX || end.t - start.t > MAX_MS) return null
  const dx = end.x - start.x
  // clearly sideways: a scroll that drifts is not a swipe
  if (Math.abs(dx) < MIN_PX || Math.abs(dx) < 2 * Math.abs(end.y - start.y)) return null
  return dx < 0 ? 'left' : 'right'
}
