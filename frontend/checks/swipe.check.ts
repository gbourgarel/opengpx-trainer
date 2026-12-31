import assert from 'node:assert/strict'
import { swipeDirection } from '../src/swipe.ts'

const at = (x: number, y = 300, t = 0) => ({ x, y, t })

export const checks = {
  'a sideways drag is a swipe, in its direction': () => {
    assert.equal(swipeDirection(at(300), at(150, 310, 200), 390), 'left')
    assert.equal(swipeDirection(at(100), at(250, 290, 200), 390), 'right')
  },
  'a scroll, a tap or a slow drag is not': () => {
    assert.equal(swipeDirection(at(200), at(130, 500, 200), 390), null)
    assert.equal(swipeDirection(at(200), at(190, 300, 100), 390), null)
    assert.equal(swipeDirection(at(300), at(100, 300, 900), 390), null)
  },
  'the edges are left to the system back gesture': () => {
    assert.equal(swipeDirection(at(10), at(200, 300, 200), 390), null)
    assert.equal(swipeDirection(at(385), at(150, 300, 200), 390), null)
  },
}
