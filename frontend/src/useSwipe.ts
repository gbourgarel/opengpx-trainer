import { useRef, type TouchEvent } from 'react'
import { swipeDirection, type Touch1 } from './swipe'

/** what has its own use for a sideways drag */
const OWN_DRAG = '.leaflet-container, input, select'

/** Touch handlers calling `on.left` / `on.right` after a swipe over the element. */
export function useSwipe(on: { left?: () => void; right?: () => void }) {
  const start = useRef<Touch1 | null>(null)
  return {
    onTouchStart: (e: TouchEvent) => {
      const own = e.target instanceof Element && e.target.closest(OWN_DRAG)
      const p = e.touches[0]
      start.current = e.touches.length === 1 && !own ? { x: p.clientX, y: p.clientY, t: e.timeStamp } : null
    },
    onTouchEnd: (e: TouchEvent) => {
      const p = e.changedTouches[0]
      const dir = start.current && swipeDirection(start.current, { x: p.clientX, y: p.clientY, t: e.timeStamp }, window.innerWidth)
      start.current = null
      if (dir) on[dir]?.()
    },
  }
}
