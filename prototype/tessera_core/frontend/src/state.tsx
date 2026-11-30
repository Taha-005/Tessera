import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react'
import { api, errorText, type Workspace } from './api/client'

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

/** Runs one API change; the answer (the new workspace) replaces the cached one. */
export function useChange() {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: async (call: Call) => {
      const { data, error } = await call()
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
