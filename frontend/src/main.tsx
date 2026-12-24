import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { initApi } from './api.ts'
import App from './App.tsx'

const root = createRoot(document.getElementById('root')!)

initApi().then(
  () =>
    root.render(
      <StrictMode>
        <App />
      </StrictMode>,
    ),
  (e: Error) =>
    root.render(
      <div className="error">
        Cannot reach the server ({e.message}). <button onClick={() => location.reload()}>Try again</button>
      </div>,
    ),
)
