import { useEffect, useState } from 'react'
import { api, type Workspace } from '../api/client'
import { useChange, useConfirm } from '../state'

type Plan = {
  programs: string[]; cohorts: string[]; projections: Record<string, Record<string, number>>
  core_plan: Record<string, string[]>; other_demand: Record<string, Record<string, number>>; outside: string[]
}
type Counts = Record<string, number> & { missing?: never }
type PlanRow = { students: number; from: string[]; need: Counts | { missing: string[] }; computed: Counts | { missing: string[] }; now: Counts; effective: number; need_without_rate: Counts | { missing: string[] }; last_enrolled: number | null; suggested_rate: number | null; rate_used: number | null; max_seats: Record<string, number>; borderline: Borderline[]; overflow: string[]; last_counts: Record<string, number> | null; e_classrooms: number; need_without_e: Counts | { missing: string[] } | null; caps: Record<string, number>; capped: string[] }
type Borderline = { part: string; students: number; more: number; fewer: number; seats: number; max: number; empty_if_more: number; per_meeting_if_fewer: number; answer: string | null }
type CohortRow = { cohort: string; courses: string[]; sections: Record<string, number>; combinations: number; ok: boolean; sections_without_combination: string[]; overlaps?: number; overlap_cost?: number; overlap_pairs?: [string, string, number][] }

const EMPTY: Plan = { programs: ['CSE', 'CCE', 'ECE'], cohorts: ['E1', 'E2', 'E3', 'E4'], projections: {}, core_plan: {}, other_demand: {}, outside: [] }
const num = (v: string) => Math.max(0, Number(v) || 0)
const same = (a: object, b: object) => { const x = a as Record<string, number>, y = b as Record<string, number>; return Object.keys(x).length === Object.keys(y).length && Object.keys(x).every((k) => x[k] === y[k]) }

/** Projections (cohort x program), other departments, core plan grid, cohort rules. */
export function PlanningTab({ ws }: { ws: Workspace }) {
  const change = useChange()
  const saved = (ws.planning as Plan | null) ?? EMPTY
  const [p, setP] = useState<Plan>(saved)
  useEffect(() => setP((ws.planning as Plan | null) ?? EMPTY), [ws.planning])
  const dirty = JSON.stringify(p) !== JSON.stringify(saved)
  const save = () => change.mutate(() => api.PUT('/api/planning', { body: p }))
  const offered = new Set(ws.courses.flatMap((c) => [c.id, ...(c.also ?? [])]))
  const missing = [...new Set(Object.values(p.core_plan).flat())].filter((c) => !offered.has(c) && !p.outside.includes(c))
  const report = (ws.cohort_report ?? []) as CohortRow[]

  const setProj = (y: string, prog: string, v: string) =>
    setP({ ...p, projections: { ...p.projections, [y]: { ...p.projections[y], [prog]: num(v) } } })
  const demandText = Object.entries(p.other_demand).map(([c, d]) => `${c}: ${Object.entries(d).map(([k, v]) => `${k} ${v}`).join(', ')}`).join('\n')
  const parseDemand = (t: string) => Object.fromEntries(t.split('\n').filter((l) => l.includes(':')).map((l) => {
    const [c, rest] = l.split(':')
    return [c.trim(), Object.fromEntries(rest.split(',').map((x) => x.trim().split(/\s+/)).filter((x) => x.length === 2).map(([k, v]) => [k, num(v)]))]
  }))

  return (
    <div className="flex flex-col gap-2 text-[12px]">
      <section className="panel p-3">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="m-0 text-[15px] font-semibold text-ink">Projections (students per cohort)</h2>
          <button className="btn-primary" disabled={!dirty || change.isPending} onClick={save}>{dirty ? 'Save planning' : 'Saved'}</button>
        </div>
        <table aria-label="Projections">
          <thead><tr className="text-muted"><th className="px-2 text-left" />{p.programs.map((g) => <th key={g} className="px-2">{g}</th>)}</tr></thead>
          <tbody>{p.cohorts.map((y) => (
            <tr key={y}><td className="px-2 font-semibold">{y}</td>{p.programs.map((g) => (
              <td key={g} className="px-1"><input className="field w-16 text-right" aria-label={`${g} ${y}`} value={p.projections[y]?.[g] ?? ''}
                onChange={(e) => setProj(y, g, e.target.value)} /></td>))}</tr>))}</tbody>
        </table>
        <h3 className="mb-1 mt-3 text-[13px] font-semibold text-ink">Other departments</h3>
        <div className="mb-1 text-muted">One course per line, like “EECE 210: INDE 120, MECH 170”.</div>
        <textarea className="field h-16 w-[420px] font-mono" aria-label="Other departments" defaultValue={demandText} key={demandText}
          onBlur={(e) => setP({ ...p, other_demand: parseDemand(e.target.value) })} />
      </section>

      <section className="panel p-3">
        <h2 className="m-0 mb-2 text-[15px] font-semibold text-ink">Core plan (courses each cohort takes this term)</h2>
        <table className="w-full" aria-label="Core plan">
          <thead><tr className="text-muted"><th className="px-2 text-left" />{p.programs.map((g) => <th key={g} className="px-2 text-left">{g}</th>)}</tr></thead>
          <tbody>{p.cohorts.map((y) => (
            <tr key={y} className="border-t border-line"><td className="px-2 font-semibold">{y}</td>{p.programs.map((g) => {
              const k = `${g} ${y}`
              return <td key={g} className="px-1 py-1"><input className="field w-full" aria-label={`Core plan ${k}`}
                defaultValue={(p.core_plan[k] ?? []).join(', ')} key={(p.core_plan[k] ?? []).join(',')}
                onBlur={(e) => setP({ ...p, core_plan: { ...p.core_plan, [k]: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) } })} /></td>
            })}</tr>))}</tbody>
        </table>
        <div className="mt-2">Outside our schedule (ignored): <input className="field w-48" aria-label="Outside our schedule" defaultValue={p.outside.join(', ')} key={p.outside.join(',')}
          onBlur={(e) => setP({ ...p, outside: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} /></div>
        {missing.length > 0 && <div className="mt-2 text-[#b35c00]">Not in the offering: {missing.map((c) => (
          <button key={c} className="btn ml-1" onClick={() => change.mutate(() => api.POST('/api/planning/add-course', { body: { id: c } }))}>Add {c}</button>))}
          <span className="ml-1 text-muted">(standard lecture slots, seats to fill in on Courses)</span></div>}
        <div className="mt-3 flex items-center gap-2">
          <button className="btn-primary" disabled={dirty || change.isPending} onClick={() => change.mutate(() => api.POST('/api/planning/cohort-rules'))}>
            Make cohort rules
          </button>
          <span className="text-muted">Each cohort’s courses must fit together, whichever section a student is in (hard rule). Replaces earlier cohort rules.</span>
        </div>
        <FreePairs p={p} offered={offered} />
        {(ws.groups_report ?? []).length > 0 && <ul className="mb-0 mt-1 text-muted">{(ws.groups_report ?? []).map((n) => <li key={n}>{n}</li>)}</ul>}
      </section>

      {report.length > 0 && <section className="panel p-3">
        <h2 className="m-0 mb-2 text-[15px] font-semibold text-ink">Cohort check (last solve)</h2>
        <table aria-label="Cohort check"><thead><tr className="text-left text-muted"><th className="px-2">Cohort</th><th className="px-2">Courses (sections)</th><th className="px-2">Clash-free combinations</th><th className="px-2">Overlaps (expected students hit)</th></tr></thead>
          <tbody>{report.map((r) => (
            <tr key={r.cohort} className="border-t border-line"><td className="px-2 font-semibold">{r.cohort}</td>
              <td className="px-2">{r.courses.map((c) => `${c} (${r.sections[c]})`).join(', ')}</td>
              <td className={`px-2 ${r.ok && !r.sections_without_combination.length ? 'text-[#1d6b2f]' : 'text-brand'}`}>
                {r.ok ? `${r.combinations}` : 'none'}{r.sections_without_combination.length > 0 && ` · no fit for ${r.sections_without_combination.join(', ')}`}</td>
              <td className="px-2" title={(r.overlap_pairs ?? []).slice(0, 8).map(([a, b, w]) => `${a} with ${b}: ${w}`).join('\n')}>
                {r.overlaps ? `${r.overlaps} (${r.overlap_cost})` : <span className="text-[#1d6b2f]">none</span>}</td></tr>))}</tbody>
        </table>
      </section>}
    </div>
  )
}

const SHOW_RATES = false  // take rates are off for now (department decision); the column comes back with this flag

/** Courses tab: students, seats per section and per part, sections needed (override), Apply. */
export function SeatsTable({ ws }: { ws: Workspace }) {
  const change = useChange()
  const confirm = useConfirm()
  const rows = (ws.plan_counts ?? {}) as Record<string, PlanRow>
  const [open, setOpen] = useState(true)
  const [overOpen, setOverOpen] = useState<Set<string>>(new Set())
  const [summary, setSummary] = useState<string | null>(null)
  if (!ws.planning) return null
  const put = (i: number, key: 'seats' | 'plan_override' | 'max_seats' | 'borderline', name: string, v: string) => {
    const courses = ws.courses.map((c, j) => {
      if (j !== i) return c
      const cur = { ...((c[key] as Record<string, number> | null) ?? {}) }
      if (v.trim() === '') delete cur[name]; else (cur as Record<string, unknown>)[name] = key === 'borderline' ? v : num(v)
      return { ...c, [key]: cur, ...(key === 'seats' ? { seats_note: null } : {}) }
    })
    change.mutate(() => api.PUT('/api/offering', { body: { term_name: ws.term_name, slot_kinds: ws.slot_kinds, courses, instructors: ws.instructors } }))
  }
  const setRate = (i: number, v: number | string | null) => {
    const courses = ws.courses.map((c, j) => (j === i ? { ...c, take_rate: v } : c))
    change.mutate(() => api.PUT('/api/offering', { body: { term_name: ws.term_name, slot_kinds: ws.slot_kinds, courses, instructors: ws.instructors } }))
  }
  const setE = (i: number, v: number | null) => {
    const courses = ws.courses.map((c, j) => (j === i ? { ...c, e_classrooms: v } : c))
    change.mutate(() => api.PUT('/api/offering', { body: { term_name: ws.term_name, slot_kinds: ws.slot_kinds, courses, instructors: ws.instructors } }))
  }
  const togglePart = async (cid: string, kind: 'lab' | 'recitation', on: boolean) => {
    const e = kind === 'lab' ? (ws.courses.find((c) => c.id === cid)?.e_classrooms ?? null) : null
    const alsoE = e != null ? ` Its e-classroom setting (${e} lab${e === 1 ? '' : 's'}) is cleared too.` : ''
    if (!on && !(await confirm(`Remove the ${kind} from ${cid}?`, `${cid} will no longer have a ${kind}: its ${kind} meetings, seats and override go away.${alsoE} You can tick it again later.`, `Remove ${kind}`))) return
    change.mutate(() => api.POST('/api/planning/part', { body: { course_id: cid, kind, on } }))
  }
  const fmt = (c: Record<string, number>) => Object.entries(c).filter(([k]) => k !== 'section').map(([k, v]) => `${k} ${v}`).join(', ')
  const differs = ws.courses.filter((c) => { const r = rows[c.id]; return r && r.students > 0 && !('missing' in r.need) && !same(r.need, r.now) })
  const questions = ws.courses.flatMap((c, i) => (rows[c.id]?.borderline ?? []).map((q) => ({ c, i, q, r: rows[c.id] })))
  return (
    <section className="panel mb-2 p-3 text-[12px]">
      {questions.length > 0 && <div className="mb-2 rounded-[3px] border border-[#f0c48a] bg-[#fff8ee] p-2" aria-label="Questions for the department">
        <div className="mb-1 font-semibold text-ink">Questions for the department ({questions.filter((x) => !x.q.answer).length} open)</div>
        {questions.map(({ c, i, q, r }) => (
          <div key={c.id + q.part} className="mb-1 flex flex-wrap items-center gap-2">
            <span><b>{c.id}</b>{q.part !== 'lecture' ? ` ${q.part}` : ''}: {q.students} students. {q.more} {q.part === 'lecture' ? 'lectures' : q.part} at {q.seats} seats ({q.empty_if_more} empty), or {q.fewer} using overflow (~{q.per_meeting_if_fewer} each, max {q.max})?
              <span className="text-muted"> Last year: {r.last_counts?.[q.part] ?? '—'}, {r.last_enrolled ?? '—'} enrolled.</span></span>
            {(['more', 'fewer'] as const).map((a) => (
              <button key={a} className={(q.answer ?? 'more') === a ? 'btn-primary' : 'btn'} onClick={() => put(i, 'borderline', q.part, a)}>
                {a === 'more' ? `${q.more} (round up)` : `${q.fewer} (overflow)`}{!q.answer && a === 'more' ? ' · default' : ''}
              </button>))}
          </div>))}
      </div>}
      <div className="flex items-center justify-between">
        <button className="m-0 text-[15px] font-semibold text-ink" onClick={() => setOpen(!open)}>{open ? '▾' : '▸'} Seats and sections needed</button>
        <button className="btn-primary" disabled={!differs.length || change.isPending} onClick={() => change.mutate(() => api.POST('/api/planning/apply', { body: {} }))}>
          Apply all ({differs.length})
        </button>
      </div>
      {open && <table className="mt-2 w-full" aria-label="Seats and sections needed">
        <thead><tr className="text-left text-muted"><th className="px-2">Course</th><th className="px-2">Students</th><th className="px-2">Parts</th><th className="px-2">Seats per part<div className="text-[10px] font-normal">Seats = planned per section · Max room capacity = the most it can take (overflow)</div></th>{SHOW_RATES && <th className="px-2">Take rate <span className="font-normal">(estimate from last year)</span></th>}<th className="px-2">Needed number of sections</th><th className="px-2">Now</th><th className="px-2">After override</th><th className="px-2">Edits</th><th className="px-2" title="✓ = now matches needed">✓ <span className="font-normal">(now matches needed)</span></th></tr></thead>
        <tbody>{ws.courses.map((c, i) => {
          const r = rows[c.id]
          if (!r) return null
          const parts = (c.components ?? []).map((p) => p.name ?? p.kind)
          const seats = (c.seats ?? {}) as Record<string, number>
          const over = (c.plan_override ?? {}) as Record<string, number>
          const need = r.need as Record<string, number> & { missing?: string[] }
          const comp = r.computed as Record<string, number> & { missing?: string[] }
          const hasOver = Object.keys(over).length > 0
          const showOver = hasOver || overOpen.has(c.id)
          const edits = courseEdits(ws, c.id)
          const done = !need.missing && same(r.need, r.now)
          return (
            <tr key={c.id} className="border-t border-line align-top">
              <td className="px-2 py-1 font-semibold">{c.id}</td>
              <td className="px-2 py-1" title={r.from.join(' + ')}>{r.students || <span className="text-muted">none</span>}{r.from.length > 0 && <div className="text-[11px] text-muted">{r.from.join(' + ')}</div>}</td>
              <td className="px-2 py-1 whitespace-nowrap">{(['lab', 'recitation'] as const).map((k) => {
                const has = (c.components ?? []).some((p) => p.kind === k)
                const only = has && (c.components ?? []).every((p) => p.kind === k)
                return (
                  <label key={k} className="block"><input type="checkbox" checked={has} disabled={only || change.isPending}
                    title={only ? `the only part of ${c.id}` : undefined} onChange={() => togglePart(c.id, k, !has)} /> Add {k}</label>)
              })}
                {(() => {
                  const lab = (c.components ?? []).some((p) => p.kind === 'lab')
                  const ticked = c.e_classrooms != null
                  if (!lab) return null
                  return <>
                    <label className="block" title="some labs in an e-classroom (40 seats instead of 18)">
                      <input type="checkbox" checked={ticked} disabled={change.isPending} onChange={() => setE(i, ticked ? null : 1)} /> Add e-classroom</label>
                    {ticked && <label className="ml-4 block text-[11px] text-muted">labs in an e-classroom{' '}
                      <select className="field" aria-label={`${c.id} e-classroom labs`} value={c.e_classrooms ?? 0} onChange={(e) => setE(i, Number(e.target.value))}>
                        {[0, 1, 2].map((n) => <option key={n} value={n}>{n}</option>)}</select></label>}
                  </>
                })()}</td>
              <td className="px-2 py-1">{parts.map((k) => (
                <div key={k} className="mb-1">
                  <label className="whitespace-nowrap"><span className="inline-block w-20 capitalize">{k}</span>
                    <input className="field w-12 text-right" aria-label={`${c.id} seats ${k}`} defaultValue={seats[k] ?? ''} key={`${seats[k]}`}
                      onBlur={(e) => e.target.value !== String(seats[k] ?? '') && put(i, 'seats', k, e.target.value)} /></label>
                  <label className="ml-20 block whitespace-nowrap text-[11px] text-muted">Max room capacity{' '}
                    <input className="field w-10 text-right" aria-label={`${c.id} max room capacity ${k}`} defaultValue={r.max_seats[k] ?? ''} key={`${k}${r.max_seats[k]}`}
                      onBlur={(e) => e.target.value !== String(r.max_seats[k] ?? '') && put(i, 'max_seats', k, e.target.value)} /></label>
                </div>))}
                {c.seats_note && <span className="rounded-full bg-[#fff1e0] px-1.5 text-[10px] text-[#b35c00]">{c.seats_note}</span>}</td>
              {SHOW_RATES && <td className="px-2 py-1">
                <div className="text-[11px] text-muted">last year {r.last_enrolled ?? '—'} enrolled · suggested {r.suggested_rate ?? 'no rate'}</div>
                <select className="field" aria-label={`${c.id} take rate`} disabled={!r.students}
                  value={c.take_rate == null ? 'off' : typeof c.take_rate === 'string' ? 'suggested' : 'own'}
                  onChange={(e) => setRate(i, e.target.value === 'off' ? null : e.target.value === 'suggested' ? 'suggested' : (r.suggested_rate ?? 1))}>
                  <option value="off">don’t use</option>
                  <option value="suggested" disabled={r.suggested_rate == null}>use suggested{r.suggested_rate != null ? ` (${r.suggested_rate})` : ''}</option>
                  <option value="own">own rate</option>
                </select>
                {typeof c.take_rate === 'number' && <input className="field ml-1 w-14 text-right" aria-label={`${c.id} own take rate`} defaultValue={c.take_rate} key={c.take_rate}
                  onBlur={(e) => { const v = Math.min(1, Math.max(0, Number(e.target.value) || 0)); if (v !== c.take_rate) setRate(i, v) }} />}
                {r.rate_used != null && <div className="text-[11px] text-[#b35c00]">{r.effective} students used (estimate)</div>}</td>}
              <td className="px-2 py-1">{comp.missing ? <span className="text-[#b35c00]">enter seats ({comp.missing.join(', ')})</span>
                : <><b>{comp.section}</b> sections<div className="text-[11px] text-muted">{fmt(comp)}</div>
                  {r.e_classrooms > 0 && r.need_without_e && !('missing' in r.need_without_e) && (() => {
                    const lab = (c.components ?? []).find((p) => p.kind === 'lab'); const k = lab?.name ?? 'lab'
                    return <div className="text-[11px] text-[#1d6b2f]">with {r.e_classrooms} e-classroom{r.e_classrooms > 1 ? 's' : ''}: {comp[k]} labs instead of {(r.need_without_e as Record<string, number>)[k]}</div>
                  })()}
                  {r.rate_used != null && !('missing' in r.need_without_rate) && <div className="text-[11px] text-muted">without rate: {r.need_without_rate.section}</div>}</>}</td>
              <td className="px-2 py-1">{r.now.section}<div className="text-[11px] text-muted">{fmt(r.now)}</div>
                {r.overflow.length > 0 && <div className="text-[11px] text-[#b35c00]" title={r.overflow.join(' · ')}>⚠ uses overflow seats</div>}
                {r.capped.map((x) => <div key={x} className="text-[11px] text-[#b35c00]">⚠ {x}</div>)}</td>
              <td className="px-2 py-1">{hasOver && !need.missing ? <><b>{need.section}</b> sections<div className="text-[11px] text-muted">{fmt(need)}</div></> : <span className="text-muted">—</span>}
                {showOver && parts.map((k) => (
                  <label key={k} className="block whitespace-nowrap text-[11px]"><span className="inline-block w-16">{k}</span><input className="field w-10 text-right" aria-label={`${c.id} override ${k}`} defaultValue={over[k] ?? ''} key={`${over[k]}`}
                    onBlur={(e) => e.target.value !== String(over[k] ?? '') && put(i, 'plan_override', k, e.target.value)} /></label>))}</td>
              <td className="px-2 py-1 text-[11px]">{edits.length ? <details><summary className="cursor-pointer">{edits.length} edit{edits.length > 1 ? 's' : ''} · {day(edits[edits.length - 1].at)}</summary>
                {[...edits].reverse().map((e, j) => <div key={j}><span className="text-muted">{day(e.at)}</span> {e.change}</div>)}</details>
                : <span className="text-muted">none yet (history comes with the database)</span>}</td>
              <td className="px-2 py-1 whitespace-nowrap">
                <button className="btn mr-1" aria-expanded={showOver} onClick={() => setOverOpen((s) => { const n = new Set(s); if (n.has(c.id)) n.delete(c.id); else n.add(c.id); return n })}>Override</button>
                <button className="btn mr-1" onClick={() => setSummary(c.id)}>Summary</button>
                {r.students > 0 && !need.missing && !done &&
                <button className="btn" onClick={() => change.mutate(() => api.POST('/api/planning/apply', { body: { course_ids: [c.id] } }))}>Apply</button>}
                {done && r.students > 0 && <span className="text-[#1d6b2f]" title="now matches needed">✓</span>}</td>
            </tr>
          )
        })}</tbody>
      </table>}
      {summary && <CourseSummary ws={ws} cid={summary} r={rows[summary]} close={() => setSummary(null)} />}
    </section>
  )
}

type Edit = { at: string; change: string }
/** A course's edits: the term history (conflict fixes, parts ticked, assistant changes) lines that name it. */
function courseEdits(ws: Workspace, cid: string): Edit[] {
  const re = new RegExp(`${cid.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![0-9])`)
  return ((ws.history ?? []) as Edit[]).filter((e) => re.test(e.change))
}
const day = (at: string) => (at ?? '').slice(0, 10)

/** Everything about one course in one place. */
function CourseSummary({ ws, cid, r, close }: { ws: Workspace; cid: string; r: PlanRow; close: () => void }) {
  const c = ws.courses.find((x) => x.id === cid)
  if (!c || !r) return null
  const seats = (c.seats ?? {}) as Record<string, number>
  const over = (c.plan_override ?? {}) as Record<string, number>
  const fmtc = (x: Counts | { missing: string[] }) => ('missing' in x && x.missing) ? `enter seats (${x.missing.join(', ')})` : `${(x as Counts).section} sections (${Object.entries(x).filter(([k]) => k !== 'section').map(([k, v]) => `${k} ${v}`).join(', ')})`
  const rules = (ws.rules ?? []).filter((x) => JSON.stringify(x.params ?? {}).includes(cid))
  const rows = ((ws.result?.timetable ?? []) as { section: string; course: string; part?: string; component: string; instructor?: string | null; no_teacher?: boolean; time: string; e_classroom?: boolean }[]).filter((t) => t.course === cid)
  const edits = courseEdits(ws, cid)
  const H = ({ children }: { children: React.ReactNode }) => <div className="mt-3 mb-1 text-[12px] font-semibold text-ink">{children}</div>
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30" role="dialog" aria-modal aria-label={`${cid} summary`} onClick={close}>
      <div className="max-h-[85vh] w-[640px] overflow-y-auto rounded-[3px] bg-white shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center border-b border-line px-4 py-3 text-[14px] font-semibold text-ink">{cid}{c.title ? ` · ${c.title}` : ''}
          <button className="btn-link ml-auto text-[15px]" aria-label="Close the summary" onClick={close} autoFocus>✕</button></div>
        <div className="px-4 pb-4 text-[12px] leading-5">
          <H>Parts, seats and capacities</H>
          <table><tbody>{(c.components ?? []).map((p) => { const k = p.name ?? p.kind; return (
            <tr key={k}><td className="pr-3 capitalize">{k}</td><td className="pr-3">{seats[k] ?? '—'} seats</td><td className="pr-3 text-muted">max room {r.max_seats[k] ?? '—'}</td>
              <td className="text-muted">{p.kind === 'lab' && r.e_classrooms > 0 ? `${r.e_classrooms} in an e-classroom (40 seats)` : ''}</td></tr>) })}</tbody></table>
          <H>Students</H>
          <div>{r.students} students{r.from.length > 0 && <span className="text-muted"> · from {r.from.join(' + ')}</span>}</div>
          <H>Sections</H>
          <div>Needed: {fmtc(r.computed)}</div>
          {r.e_classrooms > 0 && r.need_without_e && <div className="text-muted">without e-classrooms: {fmtc(r.need_without_e)}</div>}
          <div>Now: {fmtc(r.now)}</div>
          <div>Override: {Object.keys(over).length ? `${Object.entries(over).map(([k, v]) => `${k} ${v}`).join(', ')} → ${fmtc(r.need)}` : 'none'}</div>
          {r.overflow.length > 0 && <div className="text-[#b35c00]">⚠ {r.overflow.join(' · ')}</div>}
          {r.capped.map((x) => <div key={x} className="text-[#b35c00]">⚠ {x}</div>)}
          <H>Who can teach (cap)</H>
          <div>{Object.keys(r.caps).length ? Object.entries(r.caps).map(([p, n]) => `${p} (${n})`).join(', ') : <span className="text-muted">nobody listed (TA-run or no teacher yet)</span>}</div>
          <H>Rules about {cid}</H>
          {rules.length ? rules.map((x) => <div key={x.id}><span className="text-muted">{x.id}</span> {x.text ?? x.type}</div>) : <div className="text-muted">none</div>}
          <H>Timetable</H>
          {rows.length ? <table><tbody>{rows.map((t) => <tr key={t.section}><td className="pr-3 font-semibold">{t.section}</td><td className="pr-3">{t.part ?? t.component}{t.e_classroom ? ' (e-classroom)' : ''}</td>
            <td className="pr-3">{t.instructor ?? (t.no_teacher ? 'no teacher' : 'TA')}</td><td>{t.time}</td></tr>)}</tbody></table> : <div className="text-muted">not in the current timetable</div>}
          <H>Edits</H>
          {edits.length ? [...edits].reverse().map((e, j) => <div key={j}><span className="text-muted">{day(e.at)}</span> {e.change}</div>) : <div className="text-muted">none yet (history comes with the database)</div>}
        </div>
      </div>
    </div>
  )
}

/** Course pairs (both in the core plan and offered) that no cohort takes together: they may share a slot. */
function FreePairs({ p, offered }: { p: Plan; offered: Set<string> }) {
  const [open, setOpen] = useState(false)
  const lists = Object.values(p.core_plan).map((cs) => cs.filter((c) => offered.has(c) && !p.outside.includes(c)))
  const courses = [...new Set(lists.flat())].sort()
  const together = new Set(lists.flatMap((cs) => cs.flatMap((a) => cs.map((b) => `${a}|${b}`))))
  const pairs = courses.flatMap((a, i) => courses.slice(i + 1).filter((b) => !together.has(`${a}|${b}`)).map((b) => `${a} and ${b}`))
  if (courses.length < 2) return null
  return (
    <div className="mt-2">
      <button className="btn-link" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'} course pairs with no common cohort ({pairs.length}): they can share a slot</button>
      {open && <div className="mt-1 columns-3 text-[11px] text-muted">{pairs.map((x) => <div key={x}>{x}: no common cohort</div>)}</div>}
    </div>
  )
}
