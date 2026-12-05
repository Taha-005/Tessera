import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, errorText, type Workspace } from '../api/client'
import { sync, useChange, useConfirm } from '../state'

type VersionRow = {
  id: number; number: number; origin: string; mode: string | null; status: 'draft' | 'approved'
  created_at: string; note: string | null; rows: number; check_passed: boolean | null
  in_use: boolean; has_result: boolean; slots: string[]; is_term_approved: boolean
}

const when = (at: string) => at.replace('T', ' ').slice(0, 16)

/** Timetable tab: every solve is saved as a draft (the last 10 are kept). Use one, or approve it (locked). */
export function SavedDrafts({ ws }: { ws: Workspace }) {
  const qc = useQueryClient()
  const confirm = useConfirm()
  const change = useChange()
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const term = sync.term
  const list = useQuery({
    queryKey: ['versions', term, ws.version],
    enabled: !!term,
    queryFn: async () => ((await api.GET('/api/db/terms/{term_id}/versions', { params: { path: { term_id: term ?? '' } } })).data ?? []) as VersionRow[],
  })
  const rows = [...(list.data ?? [])].filter((v) => v.origin === 'tessera').reverse()
  if (!rows.length) return null
  const use = (v: VersionRow) => change.mutate(() => api.POST('/api/db/versions/{version_id}/use', { params: { path: { version_id: v.id } } }))
  const approve = async (v: VersionRow) => {
    if (!(await confirm(`Approve version ${v.number}?`, <>It becomes the term's approved timetable and is locked: it can no longer be changed or deleted.</>, 'Approve'))) return
    const { error: err } = await api.POST('/api/db/versions/{version_id}/approve', { params: { path: { version_id: v.id } } })
    setError(err ? errorText(err) : null)
    await qc.invalidateQueries({ queryKey: ['versions'] })
  }
  return (
    <section className="panel mb-2 p-2 text-[12px]" aria-label="Saved drafts">
      <button className="m-0 font-semibold text-ink" onClick={() => setOpen(!open)}>
        {open ? '▾' : '▸'} Saved drafts ({rows.length}){rows.some((v) => v.in_use) && <span className="ml-2 font-normal text-muted">in use: v{rows.find((v) => v.in_use)?.number}</span>}
      </button>
      {(change.isError || error) && <span className="ml-2 text-brand">{change.isError ? change.error.message : error}</span>}
      {open && <table className="mt-1 w-full">
        <thead><tr className="text-left text-muted"><th className="px-2">#</th><th className="px-2">Saved</th><th className="px-2">Mode</th><th className="px-2">Note</th><th className="px-2">Checker</th><th className="px-2" /></tr></thead>
        <tbody>{rows.map((v) => (
          <tr key={v.id} className="border-t border-line">
            <td className="px-2">v{v.number}</td><td className="px-2">{when(v.created_at)}</td><td className="px-2">{v.mode ?? '—'}</td>
            <td className="px-2">{v.note ?? ''}</td><td className="px-2">{v.check_passed == null ? '—' : v.check_passed ? 'PASS' : 'FAIL'}</td>
            <td className="flex justify-end gap-1 px-2 py-0.5">
              {v.in_use ? <span className="rounded-full bg-[#e6f4ea] px-1.5 text-[10px] text-[#1e7b34]">in use</span>
                : v.has_result && <button className="btn" disabled={change.isPending} onClick={() => use(v)}>Use</button>}
              {v.status === 'approved' ? <span className="rounded-full bg-[#eef] px-1.5 text-[10px]">🔒 approved{v.is_term_approved ? ' (term)' : ''}</span>
                : <button className="btn" onClick={() => approve(v)}>Approve</button>}
            </td>
          </tr>))}</tbody>
      </table>}
    </section>
  )
}
