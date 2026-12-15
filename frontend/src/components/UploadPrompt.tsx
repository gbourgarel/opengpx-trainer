import { useState } from 'react'
import { api } from '../api'

const STRAVA_UPLOAD = 'https://www.strava.com/upload/select'
const GARMIN_UPLOAD = 'https://connect.garmin.com/app/import-data'

/** After a ride is saved: its FIT file to download (to upload by hand, e.g. to Strava or Garmin Connect) and,
 * with an intervals.icu key, the upload there, asked (never automatic). */
export function UploadPrompt({ rideId, name, canUpload, onClose }: { rideId: number; name?: string; canUpload: boolean; onClose: () => void }) {
  const [status, setStatus] = useState<{ kind: 'ask' | 'sending' | 'error'; msg?: string } | { kind: 'done'; id: string; already: boolean }>({ kind: 'ask' })

  const upload = () => {
    setStatus({ kind: 'sending' })
    api
      .uploadRide(rideId)
      .then((r) => setStatus({ kind: 'done', id: r.intervals_activity_id, already: !!r.already }))
      .catch((e: Error) => setStatus({ kind: 'error', msg: e.message }))
  }

  return (
    <div className="upload-prompt" role="dialog" aria-label="Ride saved">
      <span>
        Ride saved{name ? ` — ${name}` : ''} (#{rideId}).{' '}
        {status.kind === 'done' ? (
          <>
            {status.already ? 'Already on intervals.icu' : 'Uploaded to intervals.icu'} ✓{' '}
            {status.id && (
              <a href={`https://intervals.icu/activities/${status.id}`} target="_blank" rel="noreferrer">
                open
              </a>
            )}
          </>
        ) : status.kind === 'error' ? (
          <span className="error-inline">Upload failed: {status.msg}</span>
        ) : canUpload ? (
          'Upload it to intervals.icu?'
        ) : null}
      </span>
      <span className="actions">
        {canUpload && status.kind !== 'done' && (
          <button className="primary" disabled={status.kind === 'sending'} onClick={upload}>
            {status.kind === 'sending' ? 'Uploading…' : status.kind === 'error' ? 'Retry' : 'Upload'}
          </button>
        )}
        <a className="button ghost" href={`/api/rides/${rideId}/fit`} title="The FIT file, to upload by hand (Strava, Garmin Connect…)">
          Download .fit
        </a>
        <a className="button ghost" href={STRAVA_UPLOAD} target="_blank" rel="noreferrer" title="Strava's page to upload a file">
          Strava ↗
        </a>
        <a className="button ghost" href={GARMIN_UPLOAD} target="_blank" rel="noreferrer" title="Garmin Connect's page to import a file">
          Garmin ↗
        </a>
        <button disabled={status.kind === 'sending'} onClick={onClose} title="The FIT file stays in History">
          {canUpload && status.kind !== 'done' ? 'Not now' : 'Close'}
        </button>
      </span>
    </div>
  )
}
