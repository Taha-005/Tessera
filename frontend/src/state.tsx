import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { api, errorText, type Workspace } from './api/client'
import { DraftSync } from './draft'
import { SaveQueue, WorkspaceSync } from './sync'

// ------------------------------------------------------------------ the term's version (stale saves are refused)

/** This tab: which term and version it shows; sent with every request, updated from every answer. */
export const sync = new WorkspaceSync()
const autosaves = new SaveQueue()

api.use({
  onRequest({ request }) {
    for (const [k, v] of Object.entries(sync.headers())) request.headers.set(k, v)
    return request
  },
  async onResponse({ request, response }) {
    if (response.ok) {
      const v = response.headers.get('X-Workspace-Version')
      sync.answered(request.method, new URL(request.url).pathname, response.headers.get('X-Workspace-Term'), v === null ? null : Number(v))
    } else if (response.status === 409) {
      const body = await response.clone().json().catch(() => ({})) as { detail?: unknown }
      if (typeof body.detail === 'string' && /reload/i.test(body.detail)) sync.markStale(body.detail)
    }
    return response
  },
})

/** Why this page must be reloaded (another window changed the term), or null. */
export function useStale(): string | null {
  return useSyncExternalStore((f) => sync.subscribe(f), () => sync.stale)
}

/** The one workspace, loaded from the backend and replaced by every change's answer. */
export function useWorkspace() {
  return useQuery({
    queryKey: ['workspace'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/workspace')
      if (!data) throw new Error(errorText(error))
      return data
    },
    // While the agent reads cards in the background, refresh so cards fill in as results arrive.
    refetchInterval: (q) => (Object.values((q.state.data?.cards ?? {}) as Record<string, { status?: string }>)
      .some((c) => c.status === 'reading') ? 1500 : false),
  })
}

export function useStatus() {
  return useQuery({
    queryKey: ['status'],
    queryFn: async () => (await api.GET('/api/status')).data ?? null,
  })
}

type Call = () => Promise<{ data?: Workspace; error?: unknown }>

/** Runs one API change; the answer (the new workspace) replaces the cached one.
 *  With `autosave` (a key such as 'notes'): the change waits for the save in flight, and only the latest
 *  pending change of that key is sent (used by the boxes that save while typing). */
export function useChange(autosave?: string) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: async (call: Call) => {
      const { data, error } = await (autosave ? autosaves.run(autosave, call) : call())
      if (!data) throw new Error(errorText(error))
      return data
    },
    onSuccess: (ws) => qc.setQueryData(['workspace'], ws),
  })
  return m
}

/** Calls `save` once typing stops for `ms`. */
export function useDebounced<T>(save: (v: T) => void, ms = 600) {
  const t = useRef<ReturnType<typeof setTimeout>>(undefined)
  return useCallback((v: T) => {
    clearTimeout(t.current)
    t.current = setTimeout(() => save(v), ms)
  }, [save, ms])
}

// ------------------------------------------------------------------ confirmation dialog

type Ask = { title: string; body: ReactNode; ok: string; resolve: (yes: boolean) => void }
const ConfirmCtx = createContext<(title: string, body: ReactNode, ok?: string) => Promise<boolean>>(
  async () => false,
)

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [ask, setAsk] = useState<Ask | null>(null)
  const confirm = useCallback((title: string, body: ReactNode, ok = 'Yes, continue') =>
    new Promise<boolean>((resolve) => setAsk({ title, body, ok, resolve })), [])
  const close = (yes: boolean) => { ask?.resolve(yes); setAsk(null) }
  return (
    <ConfirmCtx.Provider value={confirm}>
      {children}
      {ask && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30" role="dialog" aria-modal>
          <div className="w-[420px] rounded-[3px] bg-white shadow-xl">
            <div className="border-b border-line px-4 py-3 text-[14px] font-semibold text-ink">{ask.title}</div>
            <div className="px-4 py-3 text-[12px] leading-5">{ask.body}</div>
            <div className="flex justify-end gap-2 border-t border-line bg-strip px-4 py-2">
              <button className="btn" onClick={() => close(false)} autoFocus>Cancel</button>
              <button className="btn-primary" onClick={() => close(true)}>{ask.ok}</button>
            </div>
          </div>
        </div>
      )}
    </ConfirmCtx.Provider>
  )
}

export const useConfirm = () => useContext(ConfirmCtx)

/** A text box that auto-saves: local draft + debounced save; server answers never overwrite newer typing.
 *  Spread `bind` on the input: value, onChange, onFocus, onBlur. */
export function useDraft(server: string, save: (v: string, done: () => void) => void, ms = 600) {
  const d = useRef(new DraftSync(server)).current
  const [, render] = useState(0)
  const latest = useRef(server)
  latest.current = server
  useEffect(() => { if (d.server(server)) render((n) => n + 1) }, [server, d])
  const debounced = useDebounced((p: { v: string; seq: number }) => save(p.v, () => d.saved(p.seq)), ms)
  const set = (v: string) => { const seq = d.edit(v); render((n) => n + 1); debounced({ v, seq }) }
  return {
    value: d.value, set, dirty: d.dirty,
    bind: {
      value: d.value,
      onChange: (e: { target: { value: string } }) => set(e.target.value),
      onFocus: () => { d.focused = true },
      onBlur: () => { d.focused = false; if (d.server(latest.current)) render((n) => n + 1) },
    },
  }
}

// ------------------------------------------------------------------ assistant panel (open on every tab)

type AssistantState = {
  open: boolean; focus: string | null; prefill: { text: string; n: number } | null
  show: (focus?: string | null, text?: string) => void; close: () => void
}
const AssistantCtx = createContext<AssistantState>({ open: false, focus: null, prefill: null, show: () => {}, close: () => {} })

export function AssistantProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const [focus, setFocus] = useState<string | null>(null)
  const [prefill, setPrefill] = useState<{ text: string; n: number } | null>(null)
  const value: AssistantState = {
    open, focus, prefill,
    show: (f, text) => { setOpen(true); if (f !== undefined) setFocus(f); if (text) setPrefill((p) => ({ text, n: (p?.n ?? 0) + 1 })) },
    close: () => setOpen(false),
  }
  return <AssistantCtx.Provider value={value}>{children}</AssistantCtx.Provider>
}

export const useAssistant = () => useContext(AssistantCtx)
