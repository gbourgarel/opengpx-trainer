import { useEffect, useState, type FormEvent } from 'react'
import { auth } from '../api'
import { PrivacyNotice } from '../components/PrivacyNotice'

/** Hosted version: sign in, or make the account (or new password) of an invitation link. */
export function LoginPage({ invite }: { invite: string | null }) {
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  /** of the link: the account whose password it resets, null for a new one */
  const [resetName, setResetName] = useState<string | null>(null)
  const [badLink, setBadLink] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!invite) return
    auth.invite(invite).then(
      (r) => setResetName(r.reset_name),
      (e: Error) => setBadLink(e.message),
    )
  }, [invite])

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (invite && password !== again) return setError('The two passwords differ')
    setError(null)
    setBusy(true)
    const done = invite ? auth.register(invite, resetName ?? name, password) : auth.login(name, password)
    done.then(
      () => location.replace(location.pathname), // drops the link from the address
      (e: Error) => {
        setError(e.message)
        setBusy(false)
      },
    )
  }

  const title = !invite ? 'Sign in' : resetName ? `New password for ${resetName}` : 'Create your account'
  return (
    <div className="login">
      <h1>OpenGPX Trainer</h1>
      {badLink ? (
        <div className="card">
          <p className="error-inline">{badLink}</p>
          <a href={location.pathname} onClick={() => history.replaceState(null, '', location.pathname)}>
            Sign in
          </a>
        </div>
      ) : (
        <form className="card" onSubmit={submit}>
          <h3>{title}</h3>
          {!resetName && (
            <label>
              User name
              <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="username" autoCapitalize="none" required />
            </label>
          )}
          <label>
            Password
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={invite ? 'new-password' : 'current-password'} minLength={invite ? 10 : undefined} required />
          </label>
          {invite && (
            <label>
              Password again
              <input type="password" value={again} onChange={(e) => setAgain(e.target.value)} autoComplete="new-password" required />
            </label>
          )}
          {error && <p className="error-inline">{error}</p>}
          <button className="primary" type="submit" disabled={busy}>
            {busy ? 'Please wait…' : invite ? 'Save' : 'Sign in'}
          </button>
          {!invite && <p className="muted">Accounts are by invitation. Forgotten password: ask for a new link.</p>}
          <PrivacyNotice />
        </form>
      )}
    </div>
  )
}
