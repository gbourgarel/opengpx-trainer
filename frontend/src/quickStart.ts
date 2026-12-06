// "Start a ride" on the Ride tab: what the choice of a workout and / or a route starts.
// Pure functions (checked in checks/quickStart.check.ts).

export type QuickKind = 'free' | 'erg' | 'gpx' | 'gpx-workout'

export function quickKind(workout: boolean, route: boolean): QuickKind {
  if (route) return workout ? 'gpx-workout' : 'gpx'
  return workout ? 'erg' : 'free'
}

/** The start button's label. */
export const QUICK_LABEL: Record<QuickKind, string> = {
  free: 'Free ride',
  erg: 'Ride workout (ERG)',
  gpx: 'Ride route',
  'gpx-workout': 'Ride route + workout',
}

/** What the ride does, in a few words (next to the button). */
export const QUICK_HINT: Record<QuickKind, string> = {
  free: 'ERG at a power you set, virtual speed on the flat',
  erg: 'ERG: the trainer holds each step’s power',
  gpx: 'Slope ERG: the route’s slope sets the power',
  'gpx-workout': 'The workout sets the power, the route loops until it ends',
}

/** Power of a free ride before the rider changes it: 60 % of the FTP, on a 5 W step (the
 * +/− step during the ride). */
export function defaultFreeRideW(ftpW: number | null | undefined): number {
  const ftp = ftpW && ftpW > 0 ? ftpW : 250
  return 5 * Math.round((0.6 * ftp) / 5)
}
