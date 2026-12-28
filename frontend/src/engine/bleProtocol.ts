// Bluetooth LE GATT profiles (pure functions): port of backend/ble/protocols.py. Little-endian.
import { clip, pyRound } from './num'
import { newIdentity, type SensorIdentity } from './hub'

export const SERVICE = { heartRate: 0x180d, power: 0x1818, ftms: 0x1826, battery: 0x180f, deviceInfo: 0x180a } as const
export const CHAR = {
  heartRate: 0x2a37,
  power: 0x2a63,
  indoorBike: 0x2ad2,
  controlPoint: 0x2ad9,
  powerRange: 0x2ad8,
  battery: 0x2a19,
  // Device Information strings, each optional. The serial number (0x2A25) is left out: Web
  // Bluetooth blocks reading it, as it would identify the user across sites.
  manufacturer: 0x2a29,
  model: 0x2a24,
  hardware: 0x2a27,
  firmware: 0x2a26,
  software: 0x2a28,
} as const

export function parseHeartRate(d: DataView): { bpm: number | null; rr: number[] } {
  if (d.byteLength < 2) return { bpm: null, rr: [] }
  const flags = d.getUint8(0)
  const wide = !!(flags & 0x01)
  if (wide && d.byteLength < 3) return { bpm: null, rr: [] }
  const bpm = (wide ? d.getUint16(1, true) : d.getUint8(1)) || null
  const rr: number[] = []
  if (flags & 0x10) {
    for (let off = (wide ? 3 : 2) + (flags & 0x08 ? 2 : 0); off + 2 <= d.byteLength; off += 2) {
      const s = d.getUint16(off, true) / 1024
      if (s >= 0.2 && s <= 3) rr.push(s) // implausible ones dropped
    }
  }
  return { bpm, rr }
}

export interface CyclingPower {
  powerW: number
  crankRevs: number | null
  crankEventTime: number | null // 1/1024 s
  /** FIT left_right_balance byte: bit 7 set = bits 0-6 are the right's share */
  balance: number | null
}

export function parseCyclingPower(d: DataView): CyclingPower | null {
  if (d.byteLength < 4) return null
  const flags = d.getUint16(0, true)
  const out: CyclingPower = { powerW: Math.max(0, d.getInt16(2, true)), crankRevs: null, crankEventTime: null, balance: null }
  let off = 4
  if (flags & 0x0001 && d.byteLength >= off + 1) {
    const raw = d.getUint8(off)
    const pct = pyRound(raw / 2)
    if (raw !== 0xff && pct <= 100) out.balance = flags & 0x0002 ? 0x80 | (100 - pct) : pct
    off += 1
  }
  if (flags & 0x0004) off += 2 // accumulated torque
  if (flags & 0x0010) off += 6 // wheel revolutions
  if (flags & 0x0020 && d.byteLength >= off + 4) {
    out.crankRevs = d.getUint16(off, true)
    out.crankEventTime = d.getUint16(off + 2, true)
  }
  return out
}

/** half the wrap (64 s) of the crank event time */
const MAX_CRANK_GAP_S = 32

/** Cadence from cumulative crank revolutions; 0 after 3 s without a new crank event. After a
 * stop longer than the event time can tell, the first event only sets the new reference. */
export class CrankCadence {
  private last: [number, number] | null = null
  private changedAt = 0
  private cadence: number | null = null

  update(revs: number, time: number, now: number): number | null {
    if (!this.last) {
      this.last = [revs, time]
      this.changedAt = now
      return null
    }
    const dRevs = (revs - this.last[0]) & 0xffff
    const dT = (time - this.last[1]) & 0xffff
    if (dRevs && dT) {
      if (now - this.changedAt <= MAX_CRANK_GAP_S) this.cadence = (dRevs / (dT / 1024)) * 60
      this.last = [revs, time]
      this.changedAt = now
    } else if (this.stalled(now)) this.cadence = 0
    return this.cadence
  }

  stalled(now: number): boolean {
    return this.last != null && now - this.changedAt > 3
  }
}

export interface IndoorBike {
  cadence: number | null
  powerW: number | null
  heartRate: number | null
}

export function parseIndoorBike(d: DataView): IndoorBike | null {
  if (d.byteLength < 2) return null
  const flags = d.getUint16(0, true)
  const out: IndoorBike = { cadence: null, powerW: null, heartRate: null }
  let off = 2
  /** Offset of a field of `size` bytes, or null when absent; NaN offset = truncated. */
  const field = (present: boolean, size: number): number | null => {
    if (!present) return null
    const at = off
    off += size
    return at + size <= d.byteLength ? at : null
  }
  field(!(flags & 0x0001), 2) // "More Data" clear: speed (not used, the app has its own)
  field(!!(flags & 0x0002), 2) // average speed
  const cadence = field(!!(flags & 0x0004), 2)
  field(!!(flags & 0x0008), 2) // average cadence
  field(!!(flags & 0x0010), 3) // distance
  field(!!(flags & 0x0020), 2) // resistance
  const power = field(!!(flags & 0x0040), 2)
  field(!!(flags & 0x0080), 2) // average power
  field(!!(flags & 0x0100), 5) // energy
  const hr = field(!!(flags & 0x0200), 1)
  if (cadence != null) out.cadence = d.getUint16(cadence, true) * 0.5
  if (power != null) out.powerW = Math.max(0, d.getInt16(power, true))
  if (hr != null) out.heartRate = d.getUint8(hr) || null
  return out
}

export const parseBattery = (d: DataView): number | null => (d.byteLength >= 1 && d.getUint8(0) <= 100 ? d.getUint8(0) : null)

export interface PowerRange {
  min: number
  max: number
}

export function parsePowerRange(d: DataView): PowerRange | null {
  if (d.byteLength < 6) return null
  const min = d.getInt16(0, true)
  const max = d.getInt16(2, true)
  return min >= 0 && min < max ? { min, max } : null
}

// --- FTMS control point ---
export const REQUEST_CONTROL = new Uint8Array([0x00])
export const START = new Uint8Array([0x07])

export function targetPowerCommand(watts: number): Uint8Array<ArrayBuffer> {
  const d = new DataView(new ArrayBuffer(3))
  d.setUint8(0, 0x05)
  d.setInt16(1, pyRound(clip(watts, 0, 4000)), true)
  return new Uint8Array(d.buffer)
}

/** Indoor bike simulation: grade (rise / run); no wind, Crr 0.004, 0.51 kg/m. */
export function simulationCommand(grade: number): Uint8Array<ArrayBuffer> {
  const d = new DataView(new ArrayBuffer(7))
  d.setUint8(0, 0x11)
  d.setInt16(1, 0, true)
  d.setInt16(3, pyRound(clip(grade, -0.4, 0.4) * 10000), true)
  d.setUint8(5, 40)
  d.setUint8(6, 51)
  return new Uint8Array(d.buffer)
}

const RESULTS: Record<number, string> = { 1: 'success', 2: 'not supported', 3: 'invalid parameter', 4: 'operation failed', 5: 'control not permitted' }

export function parseControlResponse(d: DataView): { op: number; result: string } | null {
  if (d.byteLength < 3 || d.getUint8(0) !== 0x80) return null
  return { op: d.getUint8(1), result: RESULTS[d.getUint8(2)] ?? `code ${d.getUint8(2)}` }
}

// --- Device Information ---
// FIT manufacturer ids by the start of the name sent (lower case, letters and digits only)
const FIT_MANUFACTURERS: Record<string, number> = {
  garmin: 1, saris: 9, suunto: 23, wahoo: 32, '4iiii': 51, stages: 69, scosche: 83, elite: 86, tacx: 89, magene: 107, igpsport: 115,
  thinkrider: 116, polar: 123, cycplus: 132, coospo: 135, lezyne: 258, zwift: 260, favero: 263, bryton: 267, jetblack: 293, coros: 294,
  whoop: 305, decathlon: 310,
}

export interface DeviceStrings {
  manufacturer?: string | null
  model?: string | null
  hardware?: string | null
  firmware?: string | null
  software?: string | null
}

export function decodeText(d: DataView): string | null {
  const bytes = new Uint8Array(d.buffer, d.byteOffset, d.byteLength)
  const end = bytes.indexOf(0)
  return new TextDecoder().decode(end < 0 ? bytes : bytes.subarray(0, end)).trim() || null
}

export function parseDeviceInformation(t: DeviceStrings): SensorIdentity {
  const out = newIdentity()
  const key = (t.manufacturer ?? '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
  out.manufacturer = Object.entries(FIT_MANUFACTURERS).find(([k]) => key.startsWith(k))?.[1] ?? null
  out.product_name = out.manufacturer == null && t.manufacturer ? [t.manufacturer, t.model].filter(Boolean).join(' ') : (t.model ?? null)
  if (t.hardware && /^\d+$/.test(t.hardware) && Number(t.hardware) <= 0xff) out.hardware_version = Number(t.hardware)
  for (const rev of [t.firmware, t.software]) {
    const m = /(\d+)(?:\.(\d+))?/.exec(rev ?? '')
    if (m && Number(m[2] ?? 0) < 100 && Number(m[1]) < 600) {
      out.software_version = Number(m[1]) + Number(m[2] ?? 0) / 100
      break
    }
  }
  return out
}
