import assert from 'node:assert/strict'
import { QUICK_LABEL, defaultFreeRideW, quickKind, rideAgainText } from '../src/quickStart'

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
  'a past ride reads as route (direction) + workout': () => {
    const t = (route_name: string | null, workout_name: string | null, mode: string, reverse = false) =>
      rideAgainText({ route_name, workout_name, start: { mode, reverse } })
    assert.deepEqual(t(null, 'Sweet spot', 'erg'), { name: 'Sweet spot', kind: 'ERG' })
    assert.deepEqual(t('Croix Fry', null, 'gpx', true), { name: 'Croix Fry (reverse)', kind: 'GPX' })
    assert.deepEqual(t('IM 90', 'Frac FTP', 'gpx'), { name: 'IM 90 + Frac FTP', kind: 'GPX + workout' })
  },
}
