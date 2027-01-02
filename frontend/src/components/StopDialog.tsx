import { useState } from 'react'
import { fmtTime } from '../api'
import { useEscape } from '../useEscape'
import { unitsFor, type Units } from '../units'

const METRIC = unitsFor('metric')

/** "Stop the ride?": Save, Discard (asked twice: it cannot be undone) or Keep riding. */
export function StopDialog({
  elapsedS,
  distanceM,
  units = METRIC,
  onSave,
  onDiscard,
  onClose,
}: {
  elapsedS?: number
  distanceM?: number
  units?: Units
  onSave: () => void
  onDiscard: () => void
  onClose: () => void
}) {
  const [discarding, setDiscarding] = useState(false)
  useEscape(discarding ? () => setDiscarding(false) : onClose) // Back, else Keep riding
  const dist = distanceM != null && distanceM > 0 ? ` · ${units.distance(distanceM).toFixed(1)} ${units.distanceUnit}` : ''
  const ridden = `${fmtTime(elapsedS ?? 0)}${dist}`
  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="dialog" aria-label="Stop the ride">
        <h3>{discarding ? 'Discard this ride?' : 'Stop the ride?'}</h3>
        <p className="muted">
          {discarding ? `${ridden} of riding will be lost. It cannot be undone.` : `${ridden} ridden. Save it to the history, or discard it.`}
        </p>
        <div className="dialog-actions">
          {discarding ? (
            <>
              <button autoFocus onClick={() => setDiscarding(false)}>
                Back
              </button>
              <button className="danger" onClick={onDiscard}>
                Discard
              </button>
            </>
          ) : (
            <>
              <button autoFocus onClick={onClose}>
                Keep riding
              </button>
              <button className="danger" onClick={() => setDiscarding(true)}>
                Discard
              </button>
              <button className="primary" onClick={onSave}>
                Save
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
