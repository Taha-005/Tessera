import { useEffect, useRef, useState } from 'react'
import { api, type Workspace } from '../api/client'
import { useChange, useConfirm } from '../state'
import { Source } from './Rules'

type Explanation = NonNullable<Workspace['explanation']>
type Option = Explanation['groups'][number]['options'][number]

const FAILED = ['NO_SOLUTION', 'PREFERENCES_CLASH']

/** Right side: solve button, then the timetable or the conflict with its fix buttons. */
export function SolvePanel({ ws, timetable }: { ws: Workspace; timetable: React.ReactNode }) {
  const solve = useChange()
  const explain = useChange()
  const fix = useChange()
  const res = ws.result
  const busy = solve.isPending || fix.isPending
  const pending = ws.rules.filter((r) => r.status === 'pending').length

  // A failed solve is explained automatically, once per solve.
  const asked = useRef<string | null>(null)
  useEffect(() => {
    if (res && FAILED.includes(res.status) && !ws.explanation && res.solved_at && asked.current !== res.solved_at) {
      asked.current = res.solved_at
      explain.mutate(() => api.POST('/api/explain'))
    }
  }, [res, ws.explanation, explain])

  const run = (mode: 'preferences_first' | 'weights') => solve.mutate(() => api.POST('/api/solve', { body: { mode } }))
  const unrelax = (id: string) => solve.mutate(() => api.PUT('/api/relaxed', { body: { relaxed: ws.relaxed.filter((x) => x !== id) } }))

  return (
    <section className="panel flex min-h-0 flex-col">
      <div className="panel-head">
        <span>Timetable</span>
        <button className="btn-primary" disabled={busy || ws.courses.length === 0} onClick={() => run('preferences_first')}>
          {busy ? `Solving… (up to ${ws.settings.time_limit} s)` : 'Solve'}
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-1.5 text-[11px] text-muted">
        <span>Uses the {ws.rules.filter((r) => r.status === 'approved').length} approved rules. Preferences are tried as musts first.</span>
        {pending > 0 && <span className="text-[#8a6d00]">{pending} proposed rules are not used until you approve them.</span>}
        {ws.relaxed.map((id) => (
          <span key={id} className="rounded-[2px] border border-link/40 bg-[#e8f2fb] px-1 text-link">
            relaxed {id} <button onClick={() => unrelax(id)} aria-label={`Stop relaxing ${id}`}>✕</button>
          </span>
        ))}
      </div>
      {(solve.isError || fix.isError) && <Banner>{(solve.error ?? fix.error)?.message}</Banner>}
      <div className="min-h-0 flex-1 overflow-auto">
        {busy ? <Waiting>Solving… this can take up to {ws.settings.time_limit} s. If it is impossible, finding the smallest set of clashing rules takes a little longer.</Waiting>
          : !res ? <Waiting>Nothing solved yet. Approve your rules, then press <b>Solve</b>.</Waiting>
          : res.status === 'INVALID_INPUT' ? <Banner>Fix these first:<ul className="m-0 pl-4">{res.errors?.map((e) => <li key={e}>{e}</li>)}</ul></Banner>
          : res.status === 'UNKNOWN' ? <Banner>{res.note} (change the solver time limit at the top right).</Banner>
          : FAILED.includes(res.status) ? <Conflict ws={ws} explaining={explain.isPending} explainError={explain.error?.message}
              onFix={(options) => fix.mutate(() => api.POST('/api/fix', { body: { options } }))}
              onCompromise={() => run('weights')} onRetry={() => explain.mutate(() => api.POST('/api/explain'))} />
          : timetable}
      </div>
    </section>
  )
}

function Banner({ children }: { children: React.ReactNode }) {
  return <div className="m-3 rounded-[2px] border border-brand/30 bg-[#fff4f4] px-3 py-2 text-brand">{children}</div>
}
function Waiting({ children }: { children: React.ReactNode }) {
  return <div className="px-6 py-10 text-center text-[12px] text-muted">{children}</div>
}

function Conflict(p: {
  ws: Workspace; explaining: boolean; explainError?: string
  onFix: (ids: string[]) => void; onCompromise: () => void; onRetry: () => void
}) {
  const confirm = useConfirm()
  const res = p.ws.result!
  const exp = p.ws.explanation
  const prefs = res.status === 'PREFERENCES_CLASH'
  // One choice per group, starting from the recommended option; all are applied in one solve.
  const [picked, setPicked] = useState<Record<number, string>>({})
  useEffect(() => {
    setPicked(Object.fromEntries((exp?.groups ?? []).map((g, i) => [i, (g.options.find((o) => o.recommended) ?? g.options[0])?.id]).filter(([, v]) => v)))
  }, [exp])
  const chosen = Object.values(picked)

  const apply = async () => {
    const all = (exp?.groups ?? []).flatMap((g) => g.options.map((o) => ({ o, rules: g.rules })))
    const drops = all.filter(({ o }) => o.kind === 'drop' && chosen.includes(o.id))
    if (drops.length && !(await confirm(`Drop ${drops.length === 1 ? 'this rule' : 'these rules'}?`, <>
      The solver will run without:
      {drops.map(({ o, rules }) => { const r = rules.find((x) => x.id === o.id); return <div key={o.id} className="mt-1"><b>{o.id}: {r?.text}</b><Source text={r?.source} /></div> })}
      <div className="mt-1">You can restore dropped rules later from “Rejected or dropped”.</div></>, 'Drop and solve'))) return
    p.onFix(chosen)
  }
  const describeChoice = (o: Option) => o.label

  return (
    <div className="p-3">
      <div className={`rounded-[2px] border px-3 py-2 ${prefs ? 'border-[#e0b400] bg-[#fffbe6]' : 'border-brand/30 bg-[#fff4f4]'}`}>
        <div className="text-[13px] font-semibold text-ink">
          {prefs ? 'Every must-rule fits, but some preferences cannot all be met together.' : 'These rules cannot all hold together. Nothing was scheduled.'}
        </div>
        <div className="text-muted">Choose one option per group (the recommended one is pre-selected), then apply them together. Each option was proven by the solver.</div>
        {prefs && <button className="btn mt-2" onClick={p.onCompromise}>Automatic compromise (use the preference weights)</button>}
      </div>
      {res.conflict_note && <Banner>{res.conflict_note}</Banner>}
      {p.explaining && <Waiting>Working out why, and which changes would fix it… (the solver tests each option)</Waiting>}
      {p.explainError && <Banner>{p.explainError} <button className="btn-link" onClick={p.onRetry}>Try again</button></Banner>}
      {exp?.llm_error && <div className="mt-2 text-[11px] text-[#8a6d00]">The language model is not available, so there is no written explanation. The options below are still proven by the solver.</div>}
      {exp?.groups.map((g, i) => (
        <div key={i} className="mt-3 rounded-[2px] border border-line">
          <div className="border-b border-line bg-strip px-3 py-1.5 font-semibold text-ink">{prefs ? `Clash ${i + 1}` : 'Conflict'}</div>
          <div className="px-3 py-2">
            {g.explanation && <p className="m-0 mb-2 leading-5 text-ink">{g.explanation}</p>}
            <div className="mb-1 text-[11px] font-semibold text-muted">RULES INVOLVED</div>
            {g.rules.map((r) => (
              <div key={r.id} className="border-t border-line py-1">
                <span className="mr-2 font-semibold text-muted">{r.id}</span>{r.text}
                <Source text={r.source} />
              </div>
            ))}
            {g.facts.length > 0 && <>
              <div className="mt-2 mb-1 text-[11px] font-semibold text-muted">FACTS (counted by code)</div>
              <ul className="m-0 pl-4 text-[11px]">{g.facts.map((f) => <li key={f}>{f}</li>)}</ul>
            </>}
            <div className="mt-2 mb-1 text-[11px] font-semibold text-muted">OPTIONS</div>
            <div className="flex flex-col gap-1">
              {g.options.map((o) => (
                <button key={o.id} onClick={() => setPicked({ ...picked, [i]: o.id })} aria-pressed={picked[i] === o.id} title={describeChoice(o)}
                  className={`flex items-center gap-2 rounded-[3px] border px-2 py-1 text-left hover:bg-strip ${picked[i] === o.id ? 'border-brand bg-[#fdf2f5] ring-1 ring-brand' : 'border-line'}`}>
                  <span className="text-brand">{picked[i] === o.id ? '◉' : '○'}</span>
                  <span className={`rounded-[2px] px-1 text-[10px] font-semibold uppercase ${o.kind === 'reassign' ? 'bg-[#e6f4ea] text-[#1d6b2f]' : o.kind === 'drop' ? 'bg-[#fff4f4] text-brand' : 'bg-[#e8f2fb] text-link'}`}>{o.kind === 'reassign' ? 'keeps every rule' : o.kind}</span>
                  <span className="flex-1">{o.label}</span>
                  {o.then_everything_else_fits && <span className="text-[11px] text-[#1d6b2f]">then everything else fits</span>}
                  {o.recommended && <span className="text-[11px] font-semibold text-brand">recommended</span>}
                </button>
              ))}
            </div>
            {g.alternative_change && <div className="mt-2 text-[11px] text-muted">Another idea (not tested by the solver): {g.alternative_change}</div>}
            {g.note && <div className="mt-1 text-[11px] text-[#8a6d00]">{g.note}</div>}
          </div>
        </div>
      ))}
      {exp && exp.groups.length > 0 && (
        <div className="sticky bottom-0 mt-3 flex items-center justify-between border-t border-line bg-white py-2">
          <span className="text-muted">{chosen.length} of {exp.groups.length} chosen: {chosen.join(', ')}</span>
          <button className="btn-primary" disabled={chosen.length === 0} onClick={apply}>Apply {chosen.length > 1 ? 'these fixes' : 'this fix'} and solve</button>
        </div>
      )}
    </div>
  )
}
