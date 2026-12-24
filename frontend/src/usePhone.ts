import { useSyncExternalStore } from 'react'

/** A phone: narrow (portrait), or low and touch (landscape). Tablets and computers keep the
 * desktop layout. The app puts the `phone` class on its root; phone.css is written under it. */
export const PHONE_QUERY = '(max-width: 600px), (max-height: 500px) and (pointer: coarse)'

const subscribe = (onChange: () => void) => {
  const m = window.matchMedia(PHONE_QUERY)
  m.addEventListener('change', onChange)
  return () => m.removeEventListener('change', onChange)
}

export const usePhone = () => useSyncExternalStore(subscribe, () => window.matchMedia(PHONE_QUERY).matches)
