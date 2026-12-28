import assert from 'node:assert/strict'
import { BleHub } from '../src/engine/bleHub'
import { CrankCadence, parseControlResponse, parseCyclingPower, parseDeviceInformation, parseHeartRate, parseIndoorBike, parsePowerRange, simulationCommand, targetPowerCommand } from '../src/engine/bleProtocol'

const view = (...bytes: number[]) => new DataView(new Uint8Array(bytes).buffer)

export const checks = {
  'heart rate, 8 and 16 bits, with R-R intervals': () => {
    assert.deepEqual(parseHeartRate(view(0x00, 142)), { bpm: 142, rr: [] })
    assert.deepEqual(parseHeartRate(view(0x19, 0x2c, 0x01, 9, 9, 0x00, 0x04)), { bpm: 300, rr: [1] }) // energy skipped
    assert.equal(parseHeartRate(view(0x00, 0)).bpm, null)
  },
  'cycling power: balance and crank data after the optional fields': () => {
    // flags: balance (left reference), accumulated torque, crank
    const p = parseCyclingPower(view(0x27, 0x00, 0xfa, 0x00, 104, 0, 0, 0x05, 0x00, 0x00, 0x04))
    assert.deepEqual(p, { powerW: 250, balance: 0x80 | 48, crankRevs: 5, crankEventTime: 1024 })
    assert.equal(parseCyclingPower(view(0, 0, 0xfb, 0xff))?.powerW, 0) // negative
  },
  'cadence over the counters rolling over, then a stall': () => {
    const c = new CrankCadence()
    c.update(65535, 65024, 0)
    assert.equal(c.update(0, 0, 0.5), 120) // 1 turn in 512 / 1024 s
    assert.equal(c.update(0, 0, 3), 120)
    assert.equal(c.update(0, 0, 4), 0)
    assert.ok(c.stalled(4))
  },
  'cadence after a stop longer than the event time can tell': () => {
    const c = new CrankCadence()
    c.update(100, 1000, 0)
    c.update(101, 1683, 0.7)
    c.update(101, 1683, 5)
    const t = 1683 + Math.floor(64.1 * 1024)
    assert.equal(c.update(102, t & 0xffff, 64.8), 0) // read as 0.1 s: 602 rpm
    assert.equal(Math.round(c.update(103, (t + 683) & 0xffff, 65.5)!), 90)
  },
  'indoor bike data: speed, cadence, power, truncated frame': () => {
    const d = [0x44, 0x00, 0xb8, 0x0b, 0xb4, 0x00, 0xc8, 0x00]
    assert.deepEqual(parseIndoorBike(view(...d)), { cadence: 90, powerW: 200, heartRate: null })
    assert.deepEqual(parseIndoorBike(view(...d.slice(0, 7))), { cadence: 90, powerW: null, heartRate: null })
  },
  'control point commands and answers': () => {
    assert.deepEqual([...targetPowerCommand(250)], [5, 0xfa, 0])
    assert.deepEqual([...simulationCommand(-0.05)], [0x11, 0, 0, 0x0c, 0xfe, 40, 51]) // as the backend's
    assert.deepEqual(parseControlResponse(view(0x80, 5, 3)), { op: 5, result: 'invalid parameter' })
    assert.deepEqual(parsePowerRange(view(0, 0, 0xd0, 7, 1, 0)), { min: 0, max: 2000 })
  },
  'the identity read before the first notification is kept': async () => {
    const device = { id: 'x1', name: 'Pedals', addEventListener: () => undefined }
    Object.defineProperty(navigator, 'bluetooth', { value: { requestDevice: async () => device }, configurable: true })
    class Hub extends BleHub {
      notified = () => this.seen('power_meter', { transport: 'ble', bleId: 'x1', name: 'Pedals' })
    }
    const hub = new Hub()
    await hub.pair('power_meter')
    hub.devices.power_meter.identity.battery_level = 10
    hub.notified()
    assert.equal(hub.devices.power_meter.identity.battery_level, 10)
    hub.unpair('power_meter')
    device.id = 'x2'
    await hub.pair('power_meter')
    assert.equal(hub.devices.power_meter.identity.battery_level, null) // another sensor
  },
  'device information in FIT terms': () => {
    const a = parseDeviceInformation({ manufacturer: 'Polar Electro Oy', model: 'H10', firmware: '3.1.1', hardware: '00760690.03' })
    assert.deepEqual([a.manufacturer, a.product_name, a.software_version, a.hardware_version], [123, 'H10', 3.01, null])
    assert.equal(parseDeviceInformation({ manufacturer: 'Acme', model: 'X' }).product_name, 'Acme X')
  },
}
