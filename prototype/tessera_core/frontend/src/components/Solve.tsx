import { useQuery } from '@tanstack/react-query'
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
  const res = shownResult(ws)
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

  const compare = useChange()
  const progress = useQuery({
    queryKey: ['solve-progress'], enabled: compare.isPending, refetchInterval: 1000,
    queryFn: async () => (await api.GET('/api/solve/progress' as never)).data as unknown as Progress,
  })
  const solving = progressText(compare.isPending ? progress.data : undefined, ws.settings.time_limit)
  const run = (mode: 'preferences_first' | 'weights') => solve.mutate(() => api.POST('/api/solve', { body: { mode } }))
  const unrelax = (id: string) => solve.mutate(() => api.PUT('/api/relaxed', { body: { relaxed: ws.relaxed.filter((x) => x !== id) } }))
  // Relax one clashing preference and solve A and B again (works whatever the last run ended with).
  const relax = (id: string) => compare.mutate(async () => {
    const put = await api.PUT('/api/relaxed', { body: { relaxed: [...ws.relaxed, id] } })
    return put.data ? api.POST('/api/solve/compare' as never) : put
  })

  return (
    <section className="panel flex flex-col">
      <div className="panel-head">
        <span>Timetable</span>
        <span className="flex items-center gap-2">
          <button className="btn-primary" disabled={busy || compare.isPending || ws.courses.length === 0} onClick={() => compare.mutate(() => api.POST('/api/solve/compare' as never))}
            title="Runs A (students first: conflicts, then preferences with what is left) and B (professors first: every professor preference must hold, then conflicts) side by side. Both stay drafts until you press Use.">
            {compare.isPending ? solving : 'Solve'}
          </button>
        </span>
      </div>
      <CompareTable ws={ws} />
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-1.5 text-[11px] text-muted">
        <span>Uses the {ws.rules.filter((r) => r.status === 'approved').length} approved rules. A · Students first: fewest conflicts, then preferences with what is left. B · Professors first: every professor preference holds, then fewest conflicts.</span>
        {pending > 0 && <span className="text-[#8a6d00]">{pending} proposed rules are not used until you approve them.</span>}
        {ws.relaxed.map((id) => (
          <span key={id} className="rounded-[2px] border border-link/40 bg-[#e8f2fb] px-1 text-link">
            relaxed: {ws.rules.find((r) => r.id === id)?.text ?? id} <button onClick={() => unrelax(id)} aria-label={`Stop relaxing ${id}`}>✕</button>
          </span>
        ))}
      </div>
      {(solve.isError || fix.isError || compare.isError) && <Banner>{(solve.error ?? fix.error ?? compare.error)?.message}</Banner>}
      {/* No scroll box here: the page scrolls, so the timetable shows at full height. */}
      <div>
        {!compare.isPending && !busy && <ShowSwitch ws={ws} />}
        {compare.isPending ? <Waiting>{solving}. A: fewest conflicts first. B: every professor preference holds, then fewest conflicts.</Waiting>
          : busy ? <Waiting>Solving… this can take up to {ws.settings.time_limit} s. If it is impossible, finding the smallest set of clashing rules takes a little longer.</Waiting>
          : !res ? <><Waiting>Nothing solved yet. Approve your rules, then press <b>Solve</b>.</Waiting></>
          : res.status === 'INVALID_INPUT' ? <Banner>Fix these first:<ul className="m-0 pl-4">{res.errors?.map((e) => <li key={e}>{e}</li>)}</ul></Banner>
          : res.status === 'UNKNOWN' ? <Banner>{res.note} (change the solver time limit at the top right).</Banner>
          : FAILED.includes(res.status) ? <Conflict ws={ws} explaining={explain.isPending} explainError={explain.error?.message}
              onFix={(options) => fix.mutate(() => api.POST('/api/fix', { body: { options } }))}
              onCompromise={() => run('weights')} onRetry={() => explain.mutate(() => api.POST('/api/explain'))} />
          : <><Fallback ws={ws} res={res} onRelax={relax} />{timetable}</>}
      </div>
    </section>
  )
}

function Banner({ children }: { children: React.ReactNode }) {
  return <div className="m-3 rounded-[2px] border border-brand/30 bg-[#fff4f4] px-3 py-2 text-brand">{children}</div>
}
type Clash = { preferences: { id: string }[] }

/** B found no timetable with every professor preference held: it shows the "strong wishes" timetable instead,
 *  and the preferences that cannot all hold, each with Relax (then A and B are solved again). */
function Fallback({ ws, res, onRelax }: { ws: Workspace; res: NonNullable<Workspace['result']>; onRelax: (id: string) => void }) {
  const r = res as unknown as { b_fallback?: boolean; clashes?: Clash[]; clash_search_partial?: boolean }
  if (!r.b_fallback) return null
  const text = (id: string) => ws.rules.find((x) => x.id === id)?.text ?? id
  return (
    <Banner>
      B could not hold every professor preference, so it shows the timetable with the preferences as strong wishes.
      {(r.clashes ?? []).length > 0 && <> These cannot all hold together{r.clash_search_partial ? ' (search stopped at its time budget: maybe more)' : ''}:
        <ul className="m-0 pl-4">{r.clashes!.map((c, i) => <li key={i}>{c.preferences.map((p) => (
          <span key={p.id} className="mr-2">{p.id}: {text(p.id)} <button className="btn-link" onClick={() => onRelax(p.id)}>Relax</button></span>))}</li>)}</ul></>}
    </Banner>
  )
}

function Waiting({ children }: { children: React.ReactNode }) {
  return <div className="px-6 py-10 text-center text-[12px] text-muted">{children}</div>
}

function Conflict(p: {
  ws: Workspace; explaining: boolean; explainError?: string
  onFix: (ids: string[]) => void; onCompromise: () => void; onRetry: () => void
}) {
  const confirm = useConfirm()
  const res = shownResult(p.ws)!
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

type Summary = Record<string, unknown> & { overlaps?: Record<string, number>; stranded?: Record<string, number>; taught_meetings?: Record<string, number>; mwf_tr?: Record<string, number>; lectures_after_17?: string[]; dept_broken?: string[]; warnings?: string[]; note?: string | null; preferences_unmet?: string[] }
type Compare = { at: string; shown?: 'a' | 'b' | null; used?: 'a' | 'b' | null; same?: boolean; a?: { a_is_b?: boolean }
  summary: { a: Summary; b: Summary } }
const compareOf = (ws: Workspace) => (ws as unknown as { compare?: Compare | null }).compare
const total = (o?: Record<string, number>) => Object.values(o ?? {}).reduce((x, y) => x + y, 0)

type Run = { elapsed: number; limit: number; done?: number | null }
type Progress = { side_by_side?: boolean; elapsed?: number; total?: number; runs?: Partial<Record<'a' | 'b' | 'clashes', Run>> }

/** "Solving A and B side by side… 82 s of 120 s · A done (118 s) · B running 82 s / 120 s". Side by side the total
 *  is the longer limit; one after the other it is the sum. */
function progressText(p: Progress | undefined, limit: number) {
  if (!p?.runs) return `Solving A and B… 0 s of ${limit} s`
  const one = (k: 'a' | 'b') => {
    const r = p.runs![k]
    if (!r) return ''
    return ` · ${r.done != null ? `${k.toUpperCase()} done (${Math.round(r.done)} s)` : r.elapsed > 0 ? `${k.toUpperCase()} running ${Math.round(r.elapsed)} s / ${r.limit} s` : `${k.toUpperCase()} waiting`}`
  }
  // The clash search is its own step with its own budget: the solve clock never runs past the time limit.
  const c = p.runs.clashes
  const clash = !c ? '' : c.done != null ? ` · clash search done (${Math.round(c.done)} s)` : ` · finding which preferences clash ${Math.round(c.elapsed)} s / ${c.limit} s`
  const solveSecs = Math.min(Math.round(p.elapsed ?? 0), p.total ?? 0)
  return `Solving ${p.side_by_side ? 'A and B side by side' : 'A, then B'}… ${solveSecs} s of ${p.total} s${one('a')}${one('b')}${clash}`
}

/** The result on screen: the A or B draft picked with the switch, else the timetable in use. */
export function shownResult(ws: Workspace): Workspace['result'] {
  const cmp = compareOf(ws)
  return cmp?.shown ? ((cmp as unknown as Record<string, Workspace['result']>)[cmp.shown] ?? ws.result) : ws.result
}

/** After Solve: A/B switch (grid, lists and exports follow it); Use makes the shown draft the timetable in use. */
function ShowSwitch({ ws }: { ws: Workspace }) {
  const act = useChange()
  const cmp = compareOf(ws)
  if (!cmp) return null
  const pick = (which: 'a' | 'b' | 'before') => act.mutate(() => api.POST('/api/solve/compare/show' as never, { body: { which } } as never))
  const btn = (k: 'a' | 'b', label: string) => (
    <button key={k} disabled={act.isPending} aria-pressed={cmp.shown === k} onClick={() => cmp.shown !== k && pick(k)}
      className={`h-7 border px-3 first:rounded-l-[3px] last:rounded-r-[3px] ${cmp.shown === k ? 'border-brand bg-brand text-white' : 'border-button bg-white'}`}>{label}{cmp.used === k ? ' (in use)' : ''}</button>)
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-1.5 text-[11px]">
      <span className="text-muted">Showing:</span>
      <span className="flex">{cmp.same ? btn('a', 'A = B') : <>{btn('a', 'A · Students first')}{btn('b', 'B · Professors first')}</>}</span>
      {cmp.shown && cmp.used !== cmp.shown && <button className="btn-primary h-7" disabled={act.isPending}
        onClick={() => act.mutate(() => api.POST('/api/solve/compare/use' as never, { body: { which: cmp.shown } } as never))}>Use {cmp.shown.toUpperCase()}</button>}
      <span className="text-muted">{cmp.used ? `${cmp.used.toUpperCase()} is the timetable in use.` : 'Both are drafts until you press Use.'} Grid, lists and exports follow this switch.</span>
      {!cmp.shown && <span className="text-muted">(showing the timetable in use)</span>}
      {cmp.shown && ws.result && <button className="btn-link" onClick={() => pick('before')}>show the timetable in use</button>}
    </div>
  )
}

/** "A: 0 conflicts, 100% preferences · B: 6 conflicts, 100% preferences — respecting all preferences costs 6 conflicts" */
function line(cmp: Compare) {
  const { a, b } = cmp.summary
  const pct = (x: Summary) => (x.preferences_met_pct == null ? 'no professor preferences' : `${x.preferences_met_pct}% preferences`)
  const pa = 'preferences not used'
  const oa = total(a.overlaps)
  // Headline: students who can't build a clash-free week; conflicting section pairs are the detail.
  const hl = (x: Summary) => `${total(x.stranded)} students without a clash-free week (${total(x.overlaps)} conflicting pairs)`
  if (cmp.same) return `A = B (no professor preferences approved): ${hl(a)}`
  const bb = (cmp as unknown as { b?: { status?: string; clashes?: unknown[]; b_fallback?: boolean } }).b
  if (bb?.status === 'PREFERENCES_CLASH') {
    const n = bb.clashes?.length ?? 0
    return `A: ${oa} conflicts, ${pa} · B: the professor preferences cannot all hold (${n} ${n === 1 ? 'clash' : 'clashes'}): switch to B to see which`
  }
  const ob = total(b.overlaps)
  const bLabel = bb?.b_fallback ? `B (preferences as strong wishes): ${(b.preferences_unmet ?? []).length} not met` : `B: ${pct(b)}`
  const head = `A: ${hl(a)}, ${pa}${cmp.a?.a_is_b ? ' (A uses B\'s timetable: B\'s search found fewer conflicts)' : ''} · ${bLabel}, ${hl(b)}`
  // A cost only exists when B holds a professor preference that A broke; otherwise B is A's problem again.
  if (!b.preferences || !(a.preferences_unmet ?? []).length) return `${head} — same problem as A: no extra professor preferences approved`
  const cost = ob - oa
  return `${head} — respecting all preferences costs ${Math.max(0, cost)} conflict${cost === 1 ? '' : 's'}`
}

/** One summary line; the full table on click. */
function CompareTable({ ws }: { ws: Workspace }) {
  const [open, setOpen] = useState(false)
  const cmp = compareOf(ws)
  if (!cmp) return null
  const { a, b } = cmp.summary
  const perCohort = (o?: Record<string, number>) => {
    const hit = Object.entries(o ?? {}).filter(([, v]) => v > 0)
    return hit.length ? `${hit.map(([k, v]) => `${k}: ${v}`).join(', ')}${hit.length < Object.keys(o ?? {}).length ? '; the rest 0' : ''}` : 'all 0'
  }
  const rows: [string, (s: Summary) => React.ReactNode][] = [
    ['Students without a clash-free week', (s) => total(s.stranded)],
    ['Cohort conflicting pairs (total)', (s) => total(s.overlaps)],
    ['Conflicts per cohort', (s) => perCohort(s.overlaps)],
    ['Preferences met', (s) => s.preferences_met_pct == null ? 'no preference goals' : `${s.preferences_met_pct}% (${s.preferences_met} of ${s.preferences})`],
    ['Full-time / part-time classes', (s) => `${s.taught_meetings?.['Full-time'] ?? 0} / ${s.taught_meetings?.['Part-time'] ?? 0}${s.taught_meetings?.unknown ? ` (+${s.taught_meetings.unknown} unknown)` : ''}`],
    ['MWF / TR lectures', (s) => `${s.mwf_tr?.MWF ?? 0} / ${s.mwf_tr?.TR ?? 0}`],
    ['Department rules broken', (s) => s.dept_broken == null ? '— (run Compare again)' : s.dept_broken.length ? s.dept_broken.join('; ') : 'none'],
    ['Solve time', (s) => `${s.solve_seconds} s (${s.status})`],
    ['Checker', (s) => (s.checker ? 'PASS' : `FAIL (${s.checker_problems})`)],
  ]
  const warnings = [...new Set([...(a.warnings ?? []), ...(b.warnings ?? [])])]
  return (
    <div className="border-b border-line px-3 py-1.5 text-[11px]">
      <div className="flex flex-wrap items-center gap-2">
        <span>{line(cmp)}</span>
        <button className="btn-link" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'hide details' : 'details'}</button>
      </div>

      {warnings.map((w) => <div key={w} className="text-[#b35c00]">⚠ {w}</div>)}
      {open && <table className="mt-1 w-full"><thead><tr className="text-left text-muted"><th></th><th>A · Students first</th><th>B · Professors first</th></tr></thead>
        <tbody>{rows.map(([label, f]) => <tr key={label} className="border-t border-line"><td className="pr-2 text-muted">{label}</td><td>{f(a)}</td><td>{f(b)}</td></tr>)}</tbody></table>}
    </div>
  )
}
