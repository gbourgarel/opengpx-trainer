import { useState, type FormEvent } from 'react'
import { auth, currentUser } from '../api'
import { PrivacyNotice } from './PrivacyNotice'

/** Hosted version, Profile tab: take one's data, delete one's account. */
export function AccountCard() {
  const user = currentUser()
  const [deleting, setDeleting] = useState(false)
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  if (!user) return null

  const remove = (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    auth.deleteAccount(password).then(
      () => location.reload(),
      (e: Error) => setError(e.message),
    )
  }

  return (
    <div className="card account">
      <h3>Account: {user.name}</h3>
      <p>
        <a href="/api/account/export">Download my data</a> (zip: profile, routes, workouts, rides and FIT files)
      </p>
      {!user.is_owner &&
        (deleting ? (
          <form onSubmit={remove}>
            <p className="error-inline">Everything is erased: routes, workouts, rides. There is no undo.</p>
            <input type="password" placeholder="Password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            <button type="submit" className="danger">
              Delete my account
            </button>
            <button type="button" onClick={() => setDeleting(false)}>
              Cancel
            </button>
            {error && <p className="error-inline">{error}</p>}
          </form>
        ) : (
          <button type="button" onClick={() => setDeleting(true)}>
            Delete my account…
          </button>
        ))}
      <PrivacyNotice />
    </div>
  )
}
