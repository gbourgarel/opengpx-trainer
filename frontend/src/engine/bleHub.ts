// Bluetooth LE sensors through Web Bluetooth: port of backend/ble/ble_hub.py.
//
// The browser gives a page no free scan: each sensor is chosen by the user in the browser's own
// dialog (`pair`, which must be called from a click), and the page may use it until it is
// reloaded. A sensor that drops is reconnected without asking again.
//
// Nothing here relies on timers (see hub.ts): reconnections and trainer commands are driven by
// `poll`, called at every engine tick.
import { CHAR, CrankCadence, decodeText, type DeviceStrings, parseBattery, parseControlResponse, parseCyclingPower, parseDeviceInformation, parseHeartRate, parseIndoorBike, parsePowerRange, type PowerRange, REQUEST_CONTROL, SERVICE, simulationCommand, START, targetPowerCommand } from './bleProtocol'
import { clip } from './num'
import { monotonic, newIdentity, type Role, ROLES, SensorHub } from './hub'

const RECONNECT_DELAY_S = 3
const CONNECT_TIMEOUT_S = 20
const COMMAND_RESEND_S = 5
const COMMAND_RETRY_S = 1

const ROLE_SERVICE: Record<Role, number> = { trainer: SERVICE.ftms, power_meter: SERVICE.power, heart_rate: SERVICE.heartRate }

export const bluetoothAvailable = () => typeof navigator !== 'undefined' && !!navigator.bluetooth

/** One physical device; it may fill several roles. */
interface Link {
  device: BluetoothDevice
  roles: Set<Role>
  state: 'idle' | 'connecting' | 'up'
  /** idle: when to try again; connecting: since when */
  at: number
}

type Command = Uint8Array<ArrayBuffer>

export class BleHub extends SensorHub {
  private links = new Map<string, Link>()
  private stopped = false
  private control: BluetoothRemoteGATTCharacteristic | null = null
  private range: PowerRange | null = null
  private wanted: (() => Command) | null = null
  private sent: Command | null = null
  private sentAt = -Infinity
  private writing = false

  /** Ask the user for the sensor of a role (from a click), then connect to it. */
  async pair(role: Role, allDevices = false): Promise<void> {
    // Full 128-bit UUIDs: the 16-bit numbers are valid too, but not every browser takes them
    const uuid = (n: number) => `0000${n.toString(16).padStart(4, '0')}-0000-1000-8000-00805f9b34fb`
    const optionalServices = [...Object.values(ROLE_SERVICE), SERVICE.battery, SERVICE.deviceInfo].map(uuid)
    // allDevices: no filter, for browsers (Bluefy) that find nothing with one
    const device = await navigator.bluetooth.requestDevice(
      allDevices
        ? { acceptAllDevices: true, optionalServices }
        : { filters: [{ services: [uuid(ROLE_SERVICE[role])] }], optionalServices },
    )
    if (this.stopped) return
    if (this.links.get(device.id)?.roles.has(role)) return
    this.unpair(role)
    let link = this.links.get(device.id)
    if (!link) {
      link = { device, roles: new Set(), state: 'idle', at: 0 }
      this.links.set(device.id, link)
      const l = link
      device.addEventListener('gattserverdisconnected', () => this.down(l))
    }
    link.roles.add(role)
    // bleId now, not at the first notification: it would reset the identity read meanwhile
    Object.assign(this.devices[role], { wanted: device.name ?? device.id, name: device.name ?? null, transport: 'ble', bleId: device.id, identity: newIdentity() })
    link.device.gatt?.disconnect() // already up for another role: subscribe again with both
    link.state = 'idle'
    link.at = 0
  }

  unpair(role: Role) {
    for (const [id, link] of this.links) {
      if (!link.roles.delete(role)) continue
      if (role === 'trainer') this.control = null
      const d = this.devices[role]
      d.wanted = d.name = d.bleId = null
      d.lastSeen = -Infinity
      if (!link.roles.size) this.links.delete(id)
      link.device.gatt?.disconnect() // comes back by itself for its other roles
      link.state = 'idle'
    }
  }

  stop() {
    this.stopped = true
    for (const l of this.links.values()) l.device.gatt?.disconnect()
    this.links.clear()
    this.control = null
  }

  setTargetPower(watts: number) {
    // a target outside the trainer's range may be refused: bounded when it is sent
    this.wanted = () => targetPowerCommand(this.range ? clip(watts, this.range.min, this.range.max) : watts)
  }
  setFreeRide() {
    this.wanted = () => simulationCommand(0) // flat road feel
  }
  setSlope(grade: number) {
    this.wanted = () => simulationCommand(grade)
  }

  poll(now: number) {
    for (const l of this.links.values()) {
      if (l.state === 'idle' && now >= l.at) void this.connect(l)
      else if (l.state === 'connecting' && now - l.at > CONNECT_TIMEOUT_S) l.device.gatt?.disconnect()
    }
    void this.sendCommand(now)
  }

  private down(l: Link) {
    if (l.roles.has('trainer')) this.control = null
    l.state = 'idle'
    l.at = monotonic() + RECONNECT_DELAY_S
  }

  private async connect(l: Link) {
    const gatt = l.device.gatt
    if (!gatt) return
    const since = monotonic()
    l.state = 'connecting'
    l.at = since
    // an attempt replaced meanwhile (role added, unpaired) must not touch the next one
    const current = () => !this.stopped && l.state === 'connecting' && l.at === since
    try {
      const server = await gatt.connect()
      if (!current()) return
      await this.subscribe(server, l)
      if (current()) l.state = 'up'
    } catch (e) {
      console.warn(`Bluetooth: ${l.device.name ?? l.device.id}:`, e)
      if (current()) {
        gatt.disconnect()
        this.down(l)
      }
    }
  }

  // One GATT operation at a time per device (Web Bluetooth refuses overlapping ones).
  private async subscribe(server: BluetoothRemoteGATTServer, l: Link) {
    const info = { transport: 'ble' as const, bleId: l.device.id, name: l.device.name ?? null }
    const roles = [...l.roles]
    const listen = async (service: number, char: number, on: (d: DataView) => void) => {
      const c = await (await server.getPrimaryService(service)).getCharacteristic(char)
      c.addEventListener('characteristicvaluechanged', () => c.value && on(c.value))
      return c.startNotifications()
    }

    if (l.roles.has('heart_rate')) {
      await listen(SERVICE.heartRate, CHAR.heartRate, (d) => {
        const { bpm, rr } = parseHeartRate(d)
        this.seen('heart_rate', info)
        this.set('heartRate', bpm)
        this.addRr(rr)
      })
    }
    if (l.roles.has('power_meter')) {
      const crank = new CrankCadence()
      await listen(SERVICE.power, CHAR.power, (d) => {
        const p = parseCyclingPower(d)
        if (!p) return
        const now = monotonic()
        let cadence: number | null = null
        let power = p.powerW
        if (p.crankRevs != null && p.crankEventTime != null) {
          cadence = crank.update(p.crankRevs, p.crankEventTime, now)
          if (crank.stalled(now)) power = 0 // repeated last frame while not pedalling
        }
        this.seen('power_meter', info)
        this.set('pmPower', power)
        this.set('pmCadence', cadence == null ? null : Math.round(cadence))
        if (p.balance != null && power > 0) this.set('pmBalance', p.balance)
      })
    }
    if (l.roles.has('trainer')) {
      await listen(SERVICE.ftms, CHAR.indoorBike, (d) => {
        const b = parseIndoorBike(d)
        if (!b) return
        this.seen('trainer', info)
        if (b.powerW != null) this.set('trainerPower', b.powerW)
        if (b.cadence != null) this.set('trainerCadence', Math.round(b.cadence))
        if (b.heartRate && !this.devices.heart_rate.connected) this.set('heartRate', b.heartRate) // relayed
      })
      const control = await listen(SERVICE.ftms, CHAR.controlPoint, (d) => {
        const r = parseControlResponse(d)
        if (r && r.result !== 'success') console.warn(`FTMS command 0x${r.op.toString(16)}: ${r.result}`)
      })
      this.range = null
      try {
        const c = await control.service.getCharacteristic(CHAR.powerRange)
        this.range = parsePowerRange(await c.readValue())
      } catch {
        // optional: the targets are then sent as they are
      }
      await control.writeValueWithResponse(REQUEST_CONTROL)
      await control.writeValueWithResponse(START)
      if (l.roles.has('trainer')) {
        this.control = control
        this.sent = null // (re)connected: always send the current command
        this.sentAt = -Infinity
      }
    }

    // what follows is optional on every device
    const strings: DeviceStrings = {}
    try {
      const s = await server.getPrimaryService(SERVICE.deviceInfo)
      for (const k of ['manufacturer', 'model', 'hardware', 'firmware', 'software'] as const) {
        try {
          strings[k] = decodeText(await (await s.getCharacteristic(CHAR[k])).readValue())
        } catch {
          // this string is missing
        }
      }
    } catch {
      // no Device Information
    }
    const known = Object.entries(parseDeviceInformation(strings)).filter(([, v]) => v != null)
    for (const r of roles) Object.assign(this.devices[r].identity, Object.fromEntries(known))
    const battery = (d: DataView) => {
      const level = parseBattery(d)
      if (level != null) for (const r of roles) this.devices[r].identity.battery_level = level
    }
    try {
      const c = await (await server.getPrimaryService(SERVICE.battery)).getCharacteristic(CHAR.battery)
      battery(await c.readValue())
      c.addEventListener('characteristicvaluechanged', () => c.value && battery(c.value))
      await c.startNotifications()
    } catch {
      // no battery level, or no notification of it
    }
  }

  private async sendCommand(now: number) {
    const c = this.control
    if (!c || !this.wanted || this.writing) return
    const cmd = this.wanted()
    const changed = !this.sent || cmd.length !== this.sent.length || cmd.some((b, i) => b !== this.sent![i])
    if (now - this.sentAt < (changed ? 0 : COMMAND_RESEND_S)) return
    this.writing = true
    try {
      await c.writeValueWithResponse(cmd)
      if (c === this.control) this.sent = cmd
      this.sentAt = now
    } catch (e) {
      console.warn('Trainer command not sent:', e)
      this.sentAt = now + COMMAND_RETRY_S // try again in a moment, not at every tick
    } finally {
      this.writing = false
    }
  }

  /** The sensors chosen so far, connected or not. */
  paired(): Record<Role, boolean> {
    const has = (r: Role) => [...this.links.values()].some((l) => l.roles.has(r))
    return Object.fromEntries(ROLES.map((r) => [r, has(r)])) as Record<Role, boolean>
  }
}
