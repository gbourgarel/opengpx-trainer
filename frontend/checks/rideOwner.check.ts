import assert from 'node:assert/strict'
import { maySend } from '../src/engine/rideOwner'

const owner = { id: 1, name: 'a', is_owner: true }
const other = { id: 2, name: 'b', is_owner: false }

export const checks = {
  "a stored ride only goes to its rider's account": () => {
    assert.equal(maySend(2, other), true)
    assert.equal(maySend(2, owner), false)
    assert.equal(maySend(1, other), false)
    assert.equal(maySend(2, null), false)
  },
  'a ride recorded without accounts is the owner\'s': () => {
    for (const rider of [null, undefined]) {
      assert.equal(maySend(rider, null), true)
      assert.equal(maySend(rider, owner), true)
      assert.equal(maySend(rider, other), false)
    }
  },
}
