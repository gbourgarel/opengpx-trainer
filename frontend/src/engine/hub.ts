// Sensor hub of the browser engine: port of backend/ant/hub.py. Transports (Web Bluetooth,
// simulator, and later ANT+ over WebUSB) write readings here and take the trainer commands.
// `poll` is called at every engine tick: hubs need no timer of their own (a hidden tab's
// timers are throttled, the engine clock is not: see ticker.worker.ts).
import type { DeviceStatus } from '../api'

export const STALE_AFTER_S = 5
const MAX_PENDING_RR = 64

export type Role = 'trainer' | 'power_meter' | 'heart_rate'
export const ROLES: readonly Role[] = ['trainer', 'power_meter', 'heart_rate']

/** Same fields as `SensorIdentity` in the backend, which writes them in the FIT. */
export interface SensorIdentity {
  manufacturer: number | null
  product: number | null
  serial_number: number | null
  hardware_version: number | null
  software_version: number | null
  battery_voltage: number | null
  battery_status: number | null
  battery_level: number | null
  product_name: string | null
}

export const newIdentity = (): SensorIdentity => ({
  manufacturer: null,
  product: null,
  serial_number: null,
  hardware_version: null,
  software_version: null,
  battery_voltage: null,
  battery_status: null,
  battery_level: null,
  product_name: null,
})

export interface Device {
  connected: boolean
  transport: 'ble' | 'sim' | null
  deviceNumber: number | null
  bleId: string | null
  name: string | null
  wanted: string | null
  lastSeen: number
  identity: SensorIdentity
}

const newDevice = (): Device => ({ connected: false, transport: null, deviceNumber: null, bleId: null, name: null, wanted: null, lastSeen: -Infinity, identity: newIdentity() })

type Channel = 'trainerPower' | 'trainerCadence' | 'pmPower' | 'pmCadence' | 'pmBalance' | 'heartRate'

export interface Readings {
  trainerPower: number | null
  trainerCadence: number | null
  pmPower: number | null
  pmCadence: number | null
  pmBalance: number | null
  heartRate: number | null
  connected: Record<Role, boolean>
}

/** Monotonic seconds. */
export const monotonic = () => performance.now() / 1000

export abstract class SensorHub {
  readonly devices: Record<Role, Device> = { trainer: newDevice(), power_meter: newDevice(), heart_rate: newDevice() }
  private values = new Map<Channel, { value: number | null; at: number }>()
  private rr: number[] = []

  abstract stop(): void
  abstract poll(now: number): void
  abstract setTargetPower(watts: number): void
  /** Free ride (no target). */
  abstract setFreeRide(percent: number): void
  /** Sim mode: the trainer sets the resistance for this grade (rise / run). */
  abstract setSlope(grade: number): void

  protected set(channel: Channel, value: number | null, now = monotonic()) {
    this.values.set(channel, { value, at: now })
  }

  protected seen(role: Role, info: Partial<Pick<Device, 'transport' | 'deviceNumber' | 'bleId' | 'name'>>, now = monotonic()) {
    const d = this.devices[role]
    if (info.bleId != null && info.bleId !== d.bleId) d.identity = newIdentity() // another sensor
    Object.assign(d, info)
    d.lastSeen = now
    d.connected = true
  }

  protected addRr(intervals: number[]) {
    this.rr = [...this.rr, ...intervals].slice(-MAX_PENDING_RR)
  }

  /** Beat-to-beat intervals (s) received since the last call. */
  drainRr(): number[] {
    const out = this.rr
    this.rr = []
    return out
  }

  readings(now = monotonic()): Readings {
    const fresh = (c: Channel) => {
      const v = this.values.get(c)
      return v && now - v.at <= STALE_AFTER_S ? v.value : null
    }
    for (const r of ROLES) this.devices[r].connected = now - this.devices[r].lastSeen <= STALE_AFTER_S
    return {
      trainerPower: fresh('trainerPower'),
      trainerCadence: fresh('trainerCadence'),
      pmPower: fresh('pmPower'),
      pmCadence: fresh('pmCadence'),
      pmBalance: fresh('pmBalance'),
      heartRate: fresh('heartRate'),
      connected: { trainer: this.devices.trainer.connected, power_meter: this.devices.power_meter.connected, heart_rate: this.devices.heart_rate.connected },
    }
  }

  status(): Record<Role, DeviceStatus> {
    const one = (r: Role): DeviceStatus => {
      const d = this.devices[r]
      return {
        connected: d.connected,
        transport: d.transport,
        device_number: d.deviceNumber,
        ble_id: d.bleId,
        name: d.name,
        wanted: d.wanted,
        can_calibrate: false,
        calibration_requested: false,
        calibration: null,
        battery: { status: d.identity.battery_status, voltage: d.identity.battery_voltage, level: d.identity.battery_level },
      }
    }
    return { trainer: one('trainer'), power_meter: one('power_meter'), heart_rate: one('heart_rate') }
  }
}
