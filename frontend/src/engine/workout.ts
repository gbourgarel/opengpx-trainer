// Structured workout: port of backend/workouts/model.py, on the API's own JSON shape.
import type { Step, Workout } from '../api'
import { clip } from './num'

export interface WorkoutPosition {
  index: number
  timeInStepS: number
  remainingS: number
  finished: boolean
}

export const workoutDuration = (steps: Step[]) => steps.reduce((a, s) => a + s.duration_s, 0)

export function workoutPosition(steps: Step[], t: number): WorkoutPosition {
  let acc = 0
  for (let i = 0; i < steps.length; i++) {
    const d = steps[i].duration_s
    if (t < acc + d) return { index: i, timeInStepS: t - acc, remainingS: acc + d - t, finished: false }
    acc += d
  }
  const last = steps.length - 1
  return { index: last, timeInStepS: steps[last]?.duration_s ?? 0, remainingS: 0, finished: true }
}

/** Power of a step after `t` s in it; null = free ride. */
export function stepTarget(s: Step, t: number, ftpW: number): number | null {
  if (s.start == null) return null
  const x = s.duration_s > 0 ? clip(t / s.duration_s, 0, 1) : 0
  const v = s.start + ((s.end ?? s.start) - s.start) * x
  return s.unit === 'ftp' ? v * ftpW : v
}

export function workoutTarget(steps: Step[], t: number, ftpW: number): number | null {
  if (!steps.length) return null
  const pos = workoutPosition(steps, t)
  return pos.finished ? null : stepTarget(steps[pos.index], pos.timeInStepS, ftpW)
}

/** The session edits its own copy (skipped / extended steps). */
export const copyWorkout = (w: Workout): Workout => ({ ...w, steps: w.steps.map((s) => ({ ...s })) })
