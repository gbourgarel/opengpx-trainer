import { useCallback, useSyncExternalStore } from 'react'

/** A phone: narrow (portrait), or low and touch (landscape). Tablets and computers keep the
 * desktop layout. The app puts the `phone` class on its root; phone.css is written under it. */
export const PHONE_QUERY = '(max-width: 600px), (max-height: 500px) and (pointer: coarse)'

function useMedia(query: string): boolean {
  return useSyncExternalStore(
    useCallback(
      (onChange: () => void) => {
        const m = window.matchMedia(query)
        m.addEventListener('change', onChange)
        return () => m.removeEventListener('change', onChange)
      },
      [query],
    ),
    () => window.matchMedia(query).matches,
  )
}

export const usePhone = () => useMedia(PHONE_QUERY)
export const useLandscape = () => useMedia('(orientation: landscape)')
