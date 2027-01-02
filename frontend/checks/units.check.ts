import assert from 'node:assert/strict'
import { unitsFor } from '../src/units'

const near = (a: number, b: number, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`)

export const checks = {
  'metric keeps the stored values and labels them': () => {
    const u = unitsFor('metric')
    assert.equal(u.system, 'metric')
    assert.equal(u.weight(79), 79)
    assert.equal(u.speed(30), 30)
    assert.equal(u.distance(1000), 1)
    assert.equal(u.elevation(40), 40)
    assert.equal(u.temperature(15), 15)
    assert.deepEqual([u.weightUnit, u.speedUnit, u.distanceUnit, u.elevationUnit, u.temperatureUnit], ['kg', 'km/h', 'km', 'm', '°C'])
  },
  'imperial converts every family of display units': () => {
    const u = unitsFor('imperial')
    assert.equal(u.system, 'imperial')
    near(u.weight(79), 174.165, 0.01)
    near(u.weightToKg(u.weight(79)), 79)
    near(u.speed(30), 18.641, 0.01)
    near(u.speedToKmh(20), 32.18688)
    near(u.distance(1609.344), 1)
    near(u.distanceToM(26.2), 42164.8128)
    near(u.elevation(1000), 3280.84, 0.01)
    near(u.elevationToM(1000), 304.8)
    near(u.temperature(20), 68)
    near(u.temperatureToC(68), 20)
    near(u.temperatureToC(-4), -20)
    near(u.vam(300), 984.252, 0.01)
    near(u.cda(u.cdaToM2(3.44)), 3.44)
    near(u.inertia(u.inertiaToKgM2(3.32)), 3.32)
    near(u.diameter(u.diameterToM(26.38)), 26.38)
    assert.deepEqual([u.weightUnit, u.speedUnit, u.distanceUnit, u.elevationUnit, u.temperatureUnit], ['lb', 'mph', 'mi', 'ft', '°F'])
  },
  'missing unit preference reads as metric': () => {
    assert.equal(unitsFor(undefined).system, 'metric')
    assert.equal(unitsFor(null).system, 'metric')
    assert.equal(unitsFor('imperial').system, 'imperial')
  },
}
