/** Keeping one tab's saves in step with the term's stored version.
 *
 * - Every request names the tab (X-Tessera-Client) and, for writes, the term and version the page last saw
 *   (X-Workspace-Term, X-Workspace-Version). The backend refuses a write with 409 only if ANOTHER tab saved
 *   after that version, so a tab never conflicts with its own saves.
 * - The version is taken from every successful answer (reads and writes), and only ever moves forward, so an
 *   old answer arriving late cannot move it back.
 * - An answer for a different term than the one this page shows means the term was switched in another
 *   window: the page is marked stale (reload), it never silently starts writing into the other term.
 * - Autosaves go through `SaveQueue`: one save in flight at a time; while one runs, only the latest pending
 *   save of each kind (key) is kept and sent after it.
 */

export type Headers = Record<string, string>

export class WorkspaceSync {
  readonly client: string
  term: string | null = null
  version: number | null = null
  stale: string | null = null
  private listeners = new Set<() => void>()

  constructor(client?: string) {
    this.client = client ?? `tab-${Math.random().toString(36).slice(2, 10)}`
  }

  /** The headers every request carries. */
  headers(): Headers {
    const h: Headers = { 'X-Tessera-Client': this.client }
    if (this.term !== null) h['X-Workspace-Term'] = this.term
    if (this.version !== null) h['X-Workspace-Version'] = String(this.version)
    return h
  }

  /** A successful answer named the current term and its version. */
  seen(term: string | null, version: number | null): void {
    if (!term || version === null || Number.isNaN(version)) return
    if (this.term === null) {
      this.term = term
      this.version = version
    } else if (term !== this.term) {
      this.markStale('The current term was changed in another window; reload')
    } else {
      this.version = Math.max(this.version ?? 0, version)
    }
  }

  /** Any successful answer. The answer to this tab's own term switch (PUT /api/db/terms/current) already names
   *  the new term, so it is followed, not taken as a switch made in another window. */
  answered(method: string, path: string, term: string | null, version: number | null): void {
    if (method === 'PUT' && path.endsWith('/api/db/terms/current') && term && version !== null && !Number.isNaN(version)) {
      this.switched(term, version)
    } else {
      this.seen(term, version)
    }
  }

  /** This tab switched the term itself: start following the new one. */
  switched(term: string, version: number): void {
    this.term = term
    this.version = version
  }

  markStale(why: string): void {
    if (this.stale) return
    this.stale = why
    this.listeners.forEach((f) => f())
  }

  subscribe(f: () => void): () => void {
    this.listeners.add(f)
    return () => { this.listeners.delete(f) }
  }
}

type Waiter = { resolve: (v: unknown) => void; reject: (e: unknown) => void }
type Pending = { call: () => Promise<unknown>; waiters: Waiter[] }

/** One save in flight; while it runs, each key keeps only its latest call (the replaced callers get that
 *  latest call's answer). Calls of different keys run in the order they were first queued. */
export class SaveQueue {
  private busy = false
  private pending = new Map<string, Pending>()

  run<T>(key: string, call: () => Promise<T>): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      const waiter = { resolve: resolve as (v: unknown) => void, reject }
      const p = this.pending.get(key)
      if (p) {
        p.call = call
        p.waiters.push(waiter)
      } else {
        this.pending.set(key, { call, waiters: [waiter] })
      }
      void this.next()
    })
  }

  get inFlight(): boolean {
    return this.busy
  }

  private async next(): Promise<void> {
    if (this.busy) return
    const first = this.pending.entries().next()
    if (first.done) return
    const [key, job] = first.value
    this.pending.delete(key)
    this.busy = true
    try {
      const out = await job.call()
      job.waiters.forEach((w) => w.resolve(out))
    } catch (e) {
      job.waiters.forEach((w) => w.reject(e))
    } finally {
      this.busy = false
      void this.next()
    }
  }
}
