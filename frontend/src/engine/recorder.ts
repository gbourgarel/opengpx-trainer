// What a ride records: port of `Sample`, `Recorder` and `RideAverages` (backend/recording.py).
// Names are the backend's: samples and sensors are posted as they are (POST /api/rides).
import type { Device, Role, SensorIdentity } from './hub'

export interface Sample {
  timestamp_s: number
  elapsed_s: number
  power_w: number | null
  cadence_rpm: number | null
  heart_rate_bpm: number | null
  speed_ms: number
  distance_m: number
  altitude_m: number | null
  lat: number | null
  lon: number | null
  grade: number | null
  target_w: number | null
  step_index: number | null
  lr_balance: number | null
  rr_s: number[] | null
}

export interface UsedSensor {
  role: Role
  transport: string | null
  device_number: number | null
  name: string | null
  identity: SensorIdentity
  first_seen_s: number
}

/** 1 Hz samples: the last tick of each second is kept. */
export class Recorder {
  readonly samples: Sample[] = []
  readonly sensors: UsedSensor[] = []

  add(s: Sample) {
    const prev = this.samples.at(-1)
    if (prev && Math.floor(prev.timestamp_s) === Math.floor(s.timestamp_s)) {
      if (prev.rr_s) s.rr_s = [...prev.rr_s, ...(s.rr_s ?? [])] // beats are events: kept
      this.samples[this.samples.length - 1] = s
    } else this.samples.push(s)
  }

  sensorSeen(role: Role, d: Device, now: number) {
    const known = this.sensors.find((u) => u.role === role && u.transport === d.transport && u.device_number === d.deviceNumber && u.name === d.name)
    if (known) known.identity = d.identity
    else this.sensors.push({ role, transport: d.transport, device_number: d.deviceNumber, name: d.name, identity: d.identity, first_seen_s: now })
  }

  /** Mean power of the last `n` recorded seconds. */
  recentPower(n: number): number {
    const recent = this.samples.slice(-n)
    return recent.length ? recent.reduce((a, s) => a + (s.power_w ?? 0), 0) / recent.length : 0
  }
}

/** Average and normalized power over the riding time, updated at each tick. */
export class RideAverages {
  private static readonly WINDOW = 30
  private timeS = 0
  private energyJ = 0
  private bucketT = 0
  private bucketE = 0
  private window: number[] = []
  private windowSum = 0
  private sum4 = 0
  private n4 = 0

  add(powerW: number, dt: number) {
    if (dt <= 0) return
    this.timeS += dt
    this.energyJ += powerW * dt
    this.bucketT += dt
    this.bucketE += powerW * dt
    while (this.bucketT >= 1) {
      // close a 1 s bucket (a tick spanning a boundary is split)
      const over = this.bucketT - 1
      this.push(this.bucketE - powerW * over)
      this.bucketT = over
      this.bucketE = powerW * over
    }
  }

  private push(p: number) {
    const n = RideAverages.WINDOW
    this.window.push(p)
    this.windowSum += p
    if (this.window.length > n) this.windowSum -= this.window.shift()!
    if (this.window.length === n) {
      this.sum4 += (this.windowSum / n) ** 4
      this.n4 += 1
    }
  }

  get avg(): number | null {
    return this.timeS > 0 ? this.energyJ / this.timeS : null
  }

  get np(): number | null {
    return this.n4 ? (this.sum4 / this.n4) ** 0.25 : null
  }
}
