// Phone: the bottom tab bar and the sensors (a status line, and the sheet it opens), in place
// of the desktop header.
import { browserEngine, type DeviceStatus } from '../api'
import { bluetoothAvailable } from '../engine/bleHub'
import type { Role } from '../engine/hub'
import { NoBluetooth } from './NoBluetooth'
import { PairSensors } from './PairSensors'

type PhoneTab = 'ride' | 'workouts' | 'routes' | 'history' | 'profile' | 'help'

export function TabBar({ tab, onTab }: { tab: PhoneTab; onTab: (t: PhoneTab) => void }) {
  const items: [PhoneTab, string, boolean][] = [
    ['ride', 'Ride', tab === 'ride'],
    ['workouts', 'Library', tab === 'workouts' || tab === 'routes'],
    ['history', 'History', tab === 'history'],
    ['profile', 'Profile', tab === 'profile' || tab === 'help'],
  ]
  return (
    <nav className="tabbar">
      {items.map(([k, label, on]) => (
        <button key={k} className={on ? 'on' : ''} aria-current={on ? 'page' : undefined} onClick={() => onTab(k)}>
          {label}
        </button>
      ))}
    </nav>
  )
}

const ROLES: [Role, string][] = [
  ['trainer', 'Trainer'],
  ['power_meter', 'Power'],
  ['heart_rate', 'HR'],
]

/** `unused`: the sensors the rider does not have ("None" in Profile → Devices), not shown */
const shown = (unused: Role[]) => ROLES.filter(([role]) => !unused.includes(role))

type Devices = Partial<Record<Role, DeviceStatus>>

export function SensorBar({ hub, devices, unused, onOpen }: { hub: string | null | undefined; devices?: Devices; unused: Role[]; onOpen: () => void }) {
  return (
    <button className={`sensor-bar ${hub ? '' : 'primary'}`} onClick={onOpen}>
      {hub ? (
        <>
          {shown(unused).map(([role, label]) => (
            <span key={role} className={`dev ${devices?.[role]?.connected ? 'on' : ''}`}>
              <i />
              {label}
            </span>
          ))}
          <span className="sensor-bar-more">›</span>
        </>
      ) : (
        'Connect sensors'
      )}
    </button>
  )
}

export function PhoneSensors({
  hub,
  devices,
  unused,
  simulatorOffered,
  connecting,
  riding,
  error,
  onConnect,
  onDisconnect,
  onSettings,
}: {
  hub: string | null | undefined
  devices?: Devices
  unused: Role[]
  simulatorOffered: boolean
  connecting: boolean
  riding: boolean
  error: string | null
  onConnect: (kind: 'devices' | 'simulator') => void
  onDisconnect: () => void
  onSettings: () => void
}) {
  const noBluetooth = browserEngine() && !bluetoothAvailable()
  return (
    <>
      {noBluetooth && <NoBluetooth />}
      {error && <div className="error">{error}</div>}
      {!hub ? (
        <>
          {!noBluetooth && (
            <button className="primary" disabled={connecting} onClick={() => onConnect('devices')}>
              {connecting ? 'Connecting…' : 'Connect sensors'}
            </button>
          )}
          {simulatorOffered && (
            <button disabled={connecting} onClick={() => onConnect('simulator')}>
              Simulator
            </button>
          )}
          {!browserEngine() && <p className="muted">The sensors are connected to the computer running OpenGPX Trainer, not to this phone.</p>}
        </>
      ) : (
        <>
          {browserEngine() && hub === 'devices' ? (
            <>
              <p className="muted">Wake the sensors up (pedal, wear the strap) and close the other apps using them.</p>
              <PairSensors devices={devices} />
            </>
          ) : (
            shown(unused).map(([role, label]) => {
              const d = devices?.[role]
              return (
                <div key={role} className="sensor-line">
                  <span className={`dev ${d?.connected ? 'on' : ''}`}>
                    <i />
                    {label}
                  </span>
                  <span className="muted">{d?.connected ? (d.name ?? d.device_number ?? 'connected') : 'searching…'}</span>
                </div>
              )
            })
          )}
          {!browserEngine() && <button onClick={onSettings}>Choose other devices…</button>}
          <button className="ghost" disabled={riding} onClick={onDisconnect}>
            Disconnect
          </button>
        </>
      )}
    </>
  )
}
