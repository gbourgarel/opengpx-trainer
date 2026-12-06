import assert from 'node:assert/strict'
import { QUICK_LABEL, defaultFreeRideW, quickKind } from '../src/quickStart'

export const checks = {
  'the choice sets the kind of ride': () => {
    assert.equal(quickKind(false, false), 'free')
    assert.equal(quickKind(true, false), 'erg')
    assert.equal(quickKind(false, true), 'gpx')
    assert.equal(quickKind(true, true), 'gpx-workout')
    assert.equal(QUICK_LABEL[quickKind(false, false)], 'Free ride')
  },
  'a free ride starts at 60 % of the FTP, on a 5 W step': () => {
    assert.equal(defaultFreeRideW(250), 150)
    assert.equal(defaultFreeRideW(283), 170) // 169.8
    assert.equal(defaultFreeRideW(null), 150) // no FTP yet: as for 250 W
    assert.equal(defaultFreeRideW(0), 150)
  },
}
