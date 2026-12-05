import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, errorText, type Workspace } from '../api/client'
import { sync, useChange, useConfirm } from '../state'

type TermRow = { id: string; name: string; current: boolean; has_workspace: boolean }
type Proposed = { name: string; why: string; status: 'pending' | 'approved' | 'rejected' }
type StartReport = {
  from_term: string; at: string; notes: string[]
  changed_structure: { course: string; reasons: string[] }[]
  proposed: Record<string, Proposed[]>
  core_plan_check: CheckRow[]
}
type CheckRow = {
  season: string; cohort: string; program: string; error: string | null; catalogue_year?: string | null
  only_department?: string[]; only_catalogue?: string[]; department?: string[]
}

const report = (ws: Workspace) => (ws.start_report ?? null) as StartReport | null

/** An empty term: build it from another term (normally last year's same term). */
export function StartTermPanel({ ws }: { ws: Workspace }) {
  const qc = useQueryClient()
  const confirm = useConfirm()
  const terms = useQuery({ queryKey: ['terms'], queryFn: async () => ((await api.GET('/api/db/terms')).data ?? []) as TermRow[] })
  const sources = (terms.data ?? []).filter((t) => t.has_workspace && !t.current)
  const current = terms.data?.find((t) => t.current)
  const sameLastYear = current && sources.find((t) => t.id.slice(4) === current.id.slice(4) && Number(t.id.slice(0, 4)) === Number(current.id.slice(0, 4)) - 1)
  const [pick, setPick] = useState<string>('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  if (ws.courses.length || !current || !sources.length) return null
  const source = pick || sameLastYear?.id || sources[sources.length - 1].id
  const start = async () => {
    const name = sources.find((t) => t.id === source)?.name ?? source
    if (!(await confirm(`Start ${current.name} from ${name}?`, <>The courses, parts and sections, the permanent rules and the professor cards are copied. Card fields and who can teach come back for approval. Times, this term's rules and the result are not copied.</>, 'Start term'))) return
    setBusy(true)
    const { data, error: err } = await api.POST('/api/db/terms/{term_id}/start-from/{source_term_id}', { params: { path: { term_id: current.id, source_term_id: source }, query: {} } })
    setBusy(false)
    if (!data) { setError(errorText(err)); return }
    const d = data as { version: number }
    sync.switched(current.id, d.version)
    await qc.invalidateQueries()
  }
  return (
    <section className="panel mb-2 p-3 text-[12px]" aria-label="Start this term">
      <div className="mb-1 text-[14px] font-semibold text-ink">Start {current.name} from another term</div>
      <div className="flex items-center gap-2">
        <select className="field" value={source} onChange={(e) => setPick(e.target.value)} aria-label="Start from term">
          {sources.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.id}){t.id === sameLastYear?.id ? ' · last year' : ''}</option>)}
        </select>
        <button className="btn-primary" disabled={busy} onClick={start}>{busy ? 'Starting…' : 'Start term'}</button>
        {error && <span className="text-brand">{error}</span>}
      </div>
    </section>
  )
}

/** After a start: courses whose structure changed (flag), and teachers proposed from the history. */
export function StartReportPanel({ ws }: { ws: Workspace }) {
  const change = useChange()
  const [open, setOpen] = useState(true)
  const rep = report(ws)
  if (!rep) return null
  const pending = Object.entries(rep.proposed).flatMap(([cid, list]) => list.filter((p) => p.status === 'pending').map((p) => ({ cid, p })))
  if (!pending.length && !rep.changed_structure.length) return null
  const decide = (course_id: string, name: string, approve: boolean) =>
    change.mutate(() => api.POST('/api/db/workspace/proposed-teachers', { body: { course_id, name, approve } }))
  return (
    <section className="panel mb-2 p-3 text-[12px]" aria-label="Started from another term">
      <button className="m-0 text-[14px] font-semibold text-ink" onClick={() => setOpen(!open)}>
        {open ? '▾' : '▸'} Started from {rep.from_term}
        {rep.changed_structure.length > 0 && <span className="ml-2 rounded-full bg-[#fff1e0] px-1.5 text-[10px] text-[#b35c00]">⚑ {rep.changed_structure.length} changed structure</span>}
        {pending.length > 0 && <span className="ml-2 rounded-full bg-[#fff1e0] px-1.5 text-[10px] text-[#b35c00]">{pending.length} teachers to approve</span>}
      </button>
      {change.isError && <div className="mt-1 text-brand">{change.error.message}</div>}
      {open && <>
        {rep.changed_structure.length > 0 && <div className="mt-2">
          <div className="font-semibold">⚑ Changed structure</div>
          {rep.changed_structure.map((x) => <div key={x.course} className="border-t border-line py-1"><b>{x.course}</b>: {x.reasons.join('; ')}</div>)}
        </div>}
        {pending.length > 0 && <div className="mt-2">
          <div className="font-semibold">Who can teach (proposed, waiting for you)</div>
          {pending.map(({ cid, p }) => (
            <div key={cid + p.name} className="flex items-center gap-2 border-t border-line py-1">
              <span className="w-24 shrink-0 font-semibold">{cid}</span><span className="flex-1">{p.name} <span className="text-muted">({p.why})</span></span>
              <button className="btn-primary" onClick={() => decide(cid, p.name, true)}>Approve</button>
              <button className="btn" onClick={() => decide(cid, p.name, false)}>Reject</button>
            </div>))}
        </div>}
      </>}
    </section>
  )
}

/** Planning tab: the department's core plan vs the catalogue, per cohort and program (differences only). */
export function CorePlanCheck({ ws }: { ws: Workspace }) {
  const check = useQuery({
    queryKey: ['core-plan-check', sync.term, ws.version],
    enabled: !!sync.term,
    queryFn: async () => ((await api.GET('/api/db/terms/{term_id}/core-plan-check', { params: { path: { term_id: sync.term ?? '' } } })).data ?? []) as CheckRow[],
  })
  const rows = (check.data ?? report(ws)?.core_plan_check ?? []).filter((r) => r.error || r.only_department?.length || r.only_catalogue?.length)
  if (!rows.length) return null
  return (
    <section className="panel mb-2 p-3 text-[12px]" aria-label="Core plan vs catalogue">
      <div className="mb-1 text-[14px] font-semibold text-ink">Core plan vs catalogue: {rows.length} difference{rows.length > 1 ? 's' : ''}</div>
      <table className="w-full"><thead><tr className="text-left text-muted"><th className="px-2">Season</th><th className="px-2">Cohort</th><th className="px-2">Only in the core plan</th><th className="px-2">Only in the catalogue</th></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.season + r.cohort + r.program} className="border-t border-line">
            <td className="px-2">{r.season}</td><td className="px-2">{r.program} {r.cohort}</td>
            {r.error ? <td className="px-2 text-[#8a6d00]" colSpan={2}>{r.error}</td> : <>
              <td className="px-2">{(r.only_department ?? []).join(', ') || '—'}</td>
              <td className="px-2">{(r.only_catalogue ?? []).join(', ') || '—'}</td></>}
          </tr>))}</tbody>
      </table>
    </section>
  )
}
