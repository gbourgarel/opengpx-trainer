// Settings remembered per browser (localStorage), under "opengpx-trainer.<name>".
// Both throw like localStorage itself (private mode, storage disabled): callers catch.

const PREFIX = 'opengpx-trainer.'

export function getSetting(name: string): string | null {
  return localStorage.getItem(PREFIX + name)
}

export function setSetting(name: string, value: string) {
  localStorage.setItem(PREFIX + name, value)
}
