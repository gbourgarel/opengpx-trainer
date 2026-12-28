// Rides not on the server yet, in this browser (IndexedDB): the ride in progress is written as
// it goes, so that a crash, a closed tab or a lost connection does not lose it, and removed once
// the server has it. A ride left over is sent at the next start (see LocalEngine.recover).
import type { StartRequest } from '../api'
import type { Sample, UsedSensor } from './recorder'

export interface RideHeader {
  session_id: string
  /** hosted version: the account that rode it (see rideOwner.ts) */
  user_id?: number | null
  mode: 'erg' | 'gpx'
  name: string
  started_at: string
  /** local time of the rider (rides stored by an older version have none) */
  utc_offset_s?: number
  workout_name: string | null
  start: StartRequest
  sensors: UsedSensor[]
  /** ended normally: only the sending is missing */
  finished: boolean
}

interface Chunk {
  session_id: string
  from: number
  samples: Sample[]
}

const done = <T>(r: IDBRequest<T>) =>
  new Promise<T>((resolve, reject) => {
    r.onsuccess = () => resolve(r.result)
    r.onerror = () => reject(r.error)
  })

const committed = (t: IDBTransaction) =>
  new Promise<void>((resolve, reject) => {
    t.oncomplete = () => resolve()
    t.onerror = t.onabort = () => reject(t.error)
  })

const chunksOf = (id: string) => IDBKeyRange.bound([id, 0], [id, Infinity])

export class RideStore {
  private db: Promise<IDBDatabase> | null = null

  private open() {
    this.db ??= (() => {
      const r = indexedDB.open('opengpx-trainer', 1)
      r.onupgradeneeded = () => {
        r.result.createObjectStore('rides', { keyPath: 'session_id' })
        r.result.createObjectStore('chunks', { keyPath: ['session_id', 'from'] })
      }
      return done(r)
    })()
    return this.db
  }

  private async write() {
    return (await this.open()).transaction(['rides', 'chunks'], 'readwrite')
  }

  /** The header as it is now, and the samples from index `from` on. */
  async append(header: RideHeader, from: number, samples: Sample[]) {
    const t = await this.write()
    t.objectStore('rides').put(header)
    if (samples.length) t.objectStore('chunks').put({ session_id: header.session_id, from, samples } satisfies Chunk)
    return committed(t)
  }

  async remove(id: string) {
    const t = await this.write()
    t.objectStore('rides').delete(id)
    t.objectStore('chunks').delete(chunksOf(id))
    return committed(t)
  }

  async ids(): Promise<string[]> {
    const t = (await this.open()).transaction('rides')
    return (await done(t.objectStore('rides').getAllKeys())) as string[]
  }

  async load(id: string): Promise<{ header: RideHeader; samples: Sample[] } | null> {
    const t = (await this.open()).transaction(['rides', 'chunks'])
    const header = done<RideHeader | undefined>(t.objectStore('rides').get(id))
    const chunks = done<Chunk[]>(t.objectStore('chunks').getAll(chunksOf(id)))
    const h = await header
    // by index: a write repeated after a failure may overlap the next one
    const samples: Sample[] = []
    for (const c of await chunks) c.samples.forEach((s, i) => (samples[c.from + i] = s))
    return h ? { header: h, samples: samples.filter(Boolean) } : null
  }
}
