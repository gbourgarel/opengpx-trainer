import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './phone.css'
import { initApi } from './api.ts'
import App from './App.tsx'
import { LoginPage } from './pages/LoginPage.tsx'

const root = createRoot(document.getElementById('root')!)

// a link pasted over the app's address only changes the fragment: reload to read it
window.addEventListener('hashchange', () => location.hash.startsWith('#invite=') && location.reload())
const invite = new URLSearchParams(location.hash.slice(1)).get('invite')

initApi().then(
  (signedIn) =>
    root.render(<StrictMode>{signedIn && !invite ? <App /> : <LoginPage invite={invite} />}</StrictMode>),
  (e: Error) =>
    root.render(
      <div className="error">
        Cannot reach the server ({e.message}). <button onClick={() => location.reload()}>Try again</button>
      </div>,
    ),
)
