import { useState } from 'react'

/** Browser engine on a browser without Web Bluetooth: say it, and what can be done. */
export function NoBluetooth() {
  const [copied, setCopied] = useState(false)
  // iPadOS announces itself as a Mac: told apart by its touch screen
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1)
  return (
    <div className="no-bt">
      <b>This browser cannot reach Bluetooth sensors</b>
      {ios ? (
        <>
          <p>Safari and Chrome on iPhone and iPad do not let a web page use Bluetooth. Your routes, workouts and history still work here.</p>
          <p>To ride from this device, open this address in the Bluefy browser (App Store).</p>
          <button
            onClick={() =>
              void navigator.clipboard
                ?.writeText(location.origin)
                .then(() => setCopied(true))
                .catch(() => {})
            }
          >
            {copied ? 'Address copied' : 'Copy the address'}
          </button>
        </>
      ) : (
        <p>Open this page in Chrome or Edge, on a computer or an Android phone.</p>
      )}
    </div>
  )
}
