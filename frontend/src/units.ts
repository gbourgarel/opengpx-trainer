// Display units. The app, its physics and the FIT files use SI units (kg, m, m/s, °C); only
// what the rider reads and types is converted here.
export type UnitSystem = 'metric' | 'imperial'

const KG_PER_LB = 0.45359237
const M_PER_MILE = 1609.344
const KM_PER_MILE = 1.609344
const M_PER_FOOT = 0.3048
const M2_PER_FT2 = 0.09290304
const KG_M2_PER_LB_FT2 = 0.45359237 * 0.3048 * 0.3048
const M_PER_INCH = 0.0254

export interface Units {
  system: UnitSystem
  weight: (kg: number) => number
  weightToKg: (value: number) => number
  weightUnit: string
  weightStep: number
  speed: (kmh: number) => number
  speedToKmh: (value: number) => number
  speedUnit: string
  distance: (m: number) => number
  distanceToM: (value: number) => number
  distanceUnit: string
  /** distance between profile ticks, and the "next …" summary step (1 km or 1 mile) */
  distanceStepM: number
  elevation: (m: number) => number
  elevationToM: (value: number) => number
  elevationUnit: string
  temperature: (c: number) => number
  temperatureToC: (value: number) => number
  temperatureUnit: string
  vam: (mh: number) => number
  vamUnit: string
  // Advanced speed-model parameters (Profile → Speed model → Custom)
  cda: (m2: number) => number
  cdaToM2: (value: number) => number
  cdaUnit: string
  inertia: (kgm2: number) => number
  inertiaToKgM2: (value: number) => number
  inertiaUnit: string
  diameter: (m: number) => number
  diameterToM: (value: number) => number
  diameterUnit: string
}

const METRIC: Units = {
  system: 'metric',
  weight: (kg) => kg,
  weightToKg: (value) => value,
  weightUnit: 'kg',
  weightStep: 0.1,
  speed: (kmh) => kmh,
  speedToKmh: (value) => value,
  speedUnit: 'km/h',
  distance: (m) => m / 1000,
  distanceToM: (value) => value * 1000,
  distanceUnit: 'km',
  distanceStepM: 1000,
  elevation: (m) => m,
  elevationToM: (value) => value,
  elevationUnit: 'm',
  temperature: (c) => c,
  temperatureToC: (value) => value,
  temperatureUnit: '°C',
  vam: (mh) => mh,
  vamUnit: 'm/h',
  cda: (m2) => m2,
  cdaToM2: (value) => value,
  cdaUnit: 'm²',
  inertia: (kgm2) => kgm2,
  inertiaToKgM2: (value) => value,
  inertiaUnit: 'kg·m²',
  diameter: (m) => m,
  diameterToM: (value) => value,
  diameterUnit: 'm',
}

const IMPERIAL: Units = {
  system: 'imperial',
  weight: (kg) => kg / KG_PER_LB,
  weightToKg: (value) => value * KG_PER_LB,
  weightUnit: 'lb',
  weightStep: 0.5,
  speed: (kmh) => kmh / KM_PER_MILE,
  speedToKmh: (value) => value * KM_PER_MILE,
  speedUnit: 'mph',
  distance: (m) => m / M_PER_MILE,
  distanceToM: (value) => value * M_PER_MILE,
  distanceUnit: 'mi',
  distanceStepM: M_PER_MILE,
  elevation: (m) => m / M_PER_FOOT,
  elevationToM: (value) => value * M_PER_FOOT,
  elevationUnit: 'ft',
  temperature: (c) => c * 1.8 + 32,
  temperatureToC: (value) => (value - 32) / 1.8,
  temperatureUnit: '°F',
  vam: (mh) => mh / M_PER_FOOT,
  vamUnit: 'ft/h',
  cda: (m2) => m2 / M2_PER_FT2,
  cdaToM2: (value) => value * M2_PER_FT2,
  cdaUnit: 'ft²',
  inertia: (kgm2) => kgm2 / KG_M2_PER_LB_FT2,
  inertiaToKgM2: (value) => value * KG_M2_PER_LB_FT2,
  inertiaUnit: 'lb·ft²',
  diameter: (m) => m / M_PER_INCH,
  diameterToM: (value) => value * M_PER_INCH,
  diameterUnit: 'in',
}

export function unitsFor(system?: UnitSystem | null): Units {
  return system === 'imperial' ? IMPERIAL : METRIC
}
