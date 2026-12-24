// Simulated sensors, for a try without hardware: port of backend/ant/simulator.py (without the
// fake calibrations).
import type { SimSettings } from '../api'
import { clip } from './num'
import { SensorHub } from './hub'

const DT = 0.25

const gauss = (sigma: number) => sigma * Math.sqrt(-2 * Math.log(1 - Math.random())) * Math.cos(2 * Math.PI * Math.random())

export class SimulatedHub extends SensorHub {
  settings: SimSettings = { mode: 'follow', manual_power_w: 200, cadence_rpm: 90, pedaling: true, noise: true, power_meter: true, heart_rate: true, pm_bias: -0.03, pm_battery_low: false }
  private target = 0
  private power = 0
  private hr = 90
  private t = 0

  stop() {}
  setTargetPower(watts: number) {
    this.target = watts
  }
  setFreeRide(percent: number) {
    this.target = 120 + percent
  }
  setSlope(grade: number) {
    this.target = clip(180 + 2000 * grade, 60, 450)
  }

  update(changes: Partial<SimSettings>): SimSettings {
    const s = { ...this.settings, ...changes }
    s.manual_power_w = clip(s.manual_power_w, 0, 2000)
    s.cadence_rpm = clip(s.cadence_rpm, 0, 200)
    s.pm_bias = clip(s.pm_bias, -0.5, 0.5)
    this.settings = s
    return s
  }

  /** One sample per engine tick (4 Hz). */
  poll(now: number) {
    const s = this.settings
    this.t += DT
    const goal = !s.pedaling ? 0 : s.mode === 'manual' ? s.manual_power_w : this.target
    if (s.mode === 'manual' || !s.pedaling) this.power = goal
    else this.power += (goal - this.power) * (1 - Math.exp(-DT / 1.5))
    const noisy = s.noise && s.pedaling
    const p = s.pedaling ? Math.max(0, this.power + (noisy ? gauss(4) : 0)) : 0
    const cadence = s.pedaling ? s.cadence_rpm + (noisy ? 4 * Math.sin(this.t / 20) + gauss(1) : 0) : 0
    this.hr += (60 + 0.38 * p - this.hr) * (1 - Math.exp(-DT / 30))
    this.seen('trainer', { transport: 'sim', deviceNumber: 12345 }, now)
    this.set('trainerPower', p, now)
    this.set('trainerCadence', cadence, now)
    if (s.power_meter) {
      this.seen('power_meter', { transport: 'sim', deviceNumber: 54321 }, now)
      this.set('pmPower', Math.max(0, p * (1 + s.pm_bias) + (noisy ? gauss(3) : 0)), now)
      this.set('pmCadence', cadence, now)
      const id = this.devices.power_meter.identity
      id.battery_voltage = s.pm_battery_low ? 3.77 : 3.86
      id.battery_status = s.pm_battery_low ? 4 : 3
    }
    if (s.heart_rate) {
      this.seen('heart_rate', { transport: 'sim', deviceNumber: 777 }, now)
      this.set('heartRate', Math.round(this.hr), now)
    }
  }
}
