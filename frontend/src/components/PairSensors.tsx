import { useState } from 'react'
import { api, type DeviceStatus } from '../api'
import type { Role } from '../engine/hub'
import { useEscape } from '../useEscape'

const ROLES: [Role, string, string][] = [
  ['trainer', 'Trainer', 'required'],
  ['power_meter', 'Power meter', 'optional'],
  ['heart_rate', 'Heart rate', 'optional'],
]

/** Browser engine: each Bluetooth sensor is chosen in the browser's own dialog. */
export function PairSensors({ devices }: { devices?: Partial<Record<Role, DeviceStatus>> }) {
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState<Role | null>(null)

  const run = (action: Promise<unknown>, role?: Role) => {
    setError(null)
    setRetry(null)
    setBusy(true)
    action
      .catch((e: Error) => {
        // NotFoundError is also what closing the dialog gives ("User cancelled…"): stay quiet then
        if (e.name === 'NotFoundError' && /cancel/i.test(e.message)) return
        setError(`${e.name}: ${e.message}`)
        if (e.name === 'NotFoundError' && role) setRetry(role)
      })
      .finally(() => setBusy(false))
  }

  return (
    <>
      {ROLES.map(([role, label, need]) => {
        const d = devices?.[role]
        return (
          <div key={role} className="role-row">
            <span className="role-label">{label}</span>
            <div className="dev-field">{d?.wanted ? <b>{d.wanted}</b> : <span className="muted">{need}</span>}</div>
            <div>
              <button type="button" disabled={busy} onClick={() => run(d?.wanted ? api.unpair(role) : api.pair(role), role)}>
                {d?.wanted ? 'Remove' : 'Choose…'}
              </button>
            </div>
            <small className="muted role-live">{d?.wanted ? (d.connected ? 'connected' : 'connecting…') : ''}</small>
          </div>
        )
      })}
      {error && <p className="error-inline">{error}</p>}
      {retry && (
        <button type="button" disabled={busy} onClick={() => run(api.pair(retry, true))}>
          Show all Bluetooth devices
        </button>
      )}
    </>
  )
}

export function PairDialog({ devices, onClose }: { devices?: Partial<Record<Role, DeviceStatus>>; onClose: () => void }) {
  useEscape(onClose)
  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="dialog" aria-label="Bluetooth sensors">
        <h3>Bluetooth sensors</h3>
        <p className="muted">Wake the sensors up (pedal, wear the strap) and close the other apps using them. They have to be chosen again after the page is reloaded.</p>
        <PairSensors devices={devices} />
        <div className="dialog-actions">
          <button className="primary" onClick={onClose}>
            Done
          </button>
        </div>
      </div>
    </div>
  )
}
