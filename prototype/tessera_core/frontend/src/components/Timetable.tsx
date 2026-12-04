import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { api, type Workspace } from '../api/client'
import { shownResult } from './Solve'

type Row = NonNullable<NonNullable<Workspace['result']>['timetable']>[number]
const DAYS = [['M', 'Mon'], ['T', 'Tue'], ['W', 'Wed'], ['R', 'Thu'], ['F', 'Fri']] as const
const hm = (m: number) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
const PALETTE = ['#e8f2fb', '#fdf2f5', '#e6f4ea', '#fff7e0', '#efe9fb', '#e9f7f7', '#fbeee6', '#eef1f4']

/** Solved timetable: week grid (filter by course/professor), per professor, and list with export. */
export function Timetable({ ws }: { ws: Workspace }) {
  const res = shownResult(ws)!
  const rows = res.timetable ?? []
  const [view, setView] = useState<'week' | 'prof' | 'list' | 'cohort'>('week')
  const [course, setCourse] = useState('')
  const [prof, setProf] = useState('')
  const courses = useMemo(() => [...new Set(rows.map((r) => r.course))].sort(), [rows])
  const profs = useMemo(() => [...new Set(rows.map((r) => r.instructor ?? ((r as { no_teacher?: boolean }).no_teacher ? 'no teacher' : 'TA')))].sort(), [rows])
  const color = (c: string) => PALETTE[courses.indexOf(c) % PALETTE.length]
  const shown = rows.filter((r) => (!course || r.course === course) && (!prof || (r.instructor ?? ((r as { no_teacher?: boolean }).no_teacher ? 'no teacher' : 'TA')) === prof))
  const unmet = Object.entries(res.soft_unmet ?? {})

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-line px-3 py-2">
        <b className="text-ink">{res.status === 'SOLVED' ? 'Best timetable found' : 'Valid timetable (time limit reached, maybe not the best)'}</b>
        {' · '}checker <b className={res.check?.passed ? 'text-[#1d6b2f]' : 'text-brand'}>{res.check?.passed ? 'PASS' : 'FAIL'}</b>
        {' · '}{rows.length} meetings ({res.stats?.sections ?? '?'} sections){res.no_teacher?.length ? <b className="text-[#b35c00]"> · {res.no_teacher.length} sections without a teacher</b> : null}{res.mode === 'weights' && ' · automatic compromise'}
        {unmet.length > 0 && <div className="text-[11px] text-[#8a6d00]">Preferences not fully met: {unmet.map(([k, n]) => `${ws.rules.find((r) => r.id === k)?.text ?? 'a rule that was removed'} (${n} ${n === 1 ? 'section' : 'sections'})`).join('; ')}</div>}
        {res.check && !res.check.passed && <ul className="m-0 pl-4 text-brand">{res.check.problems.slice(0, 5).map((p) => <li key={p}>{p}</li>)}</ul>}
      </div>
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-strip px-3 py-1.5">
        {(['week', 'prof', 'list', ...(ws.planning ? ['cohort'] as const : [])] as const).map((v) => (
          <button key={v} onClick={() => setView(v)} className={`h-7 rounded-[3px] border px-3 ${view === v ? 'border-brand bg-brand text-white' : 'border-button bg-white'}`}>
            {v === 'week' ? 'Week grid' : v === 'prof' ? 'By professor' : v === 'list' ? 'List' : 'By cohort'}
          </button>
        ))}
        <select className="field ml-2" value={course} onChange={(e) => setCourse(e.target.value)} aria-label="Filter by course">
          <option value="">All courses</option>{courses.map((c) => <option key={c}>{c}</option>)}
        </select>
        <select className="field" value={prof} onChange={(e) => setProf(e.target.value)} aria-label="Filter by professor">
          <option value="">All professors</option>{profs.map((c) => <option key={c}>{c}</option>)}
        </select>
        <span className="ml-auto"><ExportMenu ws={ws} /></span>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {view === 'week' && <Week rows={shown} color={color} />}
        {view === 'cohort' && <CohortWeek ws={ws} rows={rows} color={color} />}
        {view === 'prof' && profs.filter((p) => !prof || p === prof).map((p) => {
          const mine = shown.filter((r) => (r.instructor ?? ((r as { no_teacher?: boolean }).no_teacher ? 'no teacher' : 'TA')) === p)
          return mine.length ? <div key={p} className="border-b border-line"><div className="bg-strip px-3 py-1 font-semibold text-ink">{p} · {mine.length} sections</div><Week rows={mine} color={color} compact /></div> : null
        })}
        {view === 'list' && (
          <table className="w-full border-collapse text-[12px]">
            <thead className="sticky top-0 bg-strip text-left text-muted"><tr>{['Meeting', 'Course', 'Part', 'Sections', 'Professor', 'Days', 'Time'].map((h) => <th key={h} className="px-3 py-1 font-semibold">{h}</th>)}</tr></thead>
            <tbody>
              {[...shown].sort((a, b) => a.section.localeCompare(b.section, undefined, { numeric: true })).map((r) => (
                <tr key={r.section} className="border-t border-line">
                  <td className="px-3 py-0.5 font-semibold text-ink">{r.section}</td><td className="px-3">{r.course}</td><td className="px-3">{(r as { part?: string }).part ?? r.component}{r.e_classroom && <span className="ml-1 rounded-full bg-[#e3f1e6] px-1.5 text-[10px] text-[#1d6b2f]">e-classroom</span>}</td><td className="px-3 text-[11px] text-muted">{((r as { sections?: string[] }).sections ?? [r.section]).map((x) => x.split("-").pop()).join(", ")}</td>
                  <td className="px-3">{r.instructor ?? ((r as { no_teacher?: boolean }).no_teacher ? 'no teacher' : 'TA')}</td><td className="px-3">{r.days}</td><td className="px-3">{hm(r.start)}–{hm(r.end)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  )
}

/** Five day columns; each start time is a row, sections stacked inside the cell. */
function Week({ rows, color, compact }: { rows: Row[]; color: (c: string) => string; compact?: boolean }) {
  const starts = [...new Set(rows.map((r) => r.start))].sort((a, b) => a - b)
  if (!rows.length) return <div className="px-3 py-6 text-center text-muted">No sections match the filter.</div>
  return (
    <table className="w-full table-fixed border-collapse text-[11px]">
      <thead className="sticky top-0 z-10 bg-strip text-muted"><tr><th className="w-14 py-1" />{DAYS.map(([, d]) => <th key={d} className="border-l border-line py-1 font-semibold">{d}</th>)}</tr></thead>
      <tbody>
        {starts.map((s) => (
          <tr key={s} className="border-t border-line align-top">
            <td className="px-1 py-1 text-right font-semibold text-muted">{hm(s)}</td>
            {DAYS.map(([d]) => (
              <td key={d} className="border-l border-line p-0.5">
                {rows.filter((r) => r.start === s && r.days.includes(d)).sort((a, b) => a.section.localeCompare(b.section, undefined, { numeric: true })).map((r) => (
                  <div key={r.section} className="mb-0.5 rounded-[2px] border border-black/5 px-1" style={{ background: color(r.course) }} title={`${r.section} · ${r.instructor ?? ((r as { no_teacher?: boolean }).no_teacher ? 'no teacher' : 'TA')} · ${r.time}`}>
                    <span className="font-semibold text-ink">{r.section}</span>{r.e_classroom && <span className="text-[#1d6b2f]" title="e-classroom"> ·e</span>}{!compact && <span className="text-muted"> · {r.instructor ?? ((r as { no_teacher?: boolean }).no_teacher ? 'no teacher' : 'TA')}</span>}
                    <span className="text-muted"> · {hm(r.end)}</span>
                  </div>
                ))}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

type CohortOut = { cohort: string; courses: string[]; sections: string[]; contains?: string | null; students?: number; combinations: number; overlap_cost?: number
  schedules: { sections: string[]; days: number; minutes_on_campus: number }[]; overlaps: { a: string; b: string; students: number }[] }

/** One cohort: its courses, the most compact clash-free week (from the cohort check, not the solver),
 *  how many clash-free combinations exist, and the conflicts that remain. */
function CohortWeek({ ws, rows, color }: { ws: Workspace; rows: Row[]; color: (c: string) => string }) {
  const cohorts = Object.keys(((ws.planning as { core_plan?: Record<string, string[]> } | null)?.core_plan) ?? {})
  const [cohort, setCohort] = useState(cohorts[0] ?? '')
  const [k, setK] = useState(0)
  const [must, setMust] = useState('')
  const q = useQuery({
    queryKey: ['cohort', cohort, must, shownResult(ws)?.solved_at],
    enabled: !!cohort,
    queryFn: async () => (await api.GET('/api/planning/cohort-schedule', { params: { query: { cohort, ...(must ? { contains: must } : {}) } } })).data as unknown as CohortOut,
  })
  const d = q.data
  const pick = d?.schedules[Math.min(k, (d?.schedules.length ?? 1) - 1)]
  const mine = pick ? rows.filter((r) => ((r as { sections?: string[] }).sections ?? [r.section]).some((s) => pick.sections.includes(s))) : []
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-1.5 text-[12px]">
        <select className="field" aria-label="Cohort" value={cohort} onChange={(e) => { setCohort(e.target.value); setK(0); setMust('') }}>
          {cohorts.map((c) => <option key={c}>{c}</option>)}
        </select>
        {d && <>
          <select className="field" aria-label="Must include section" value={must} onChange={(e) => { setMust(e.target.value); setK(0) }}>
            <option value="">any section</option>{d.sections.map((s) => <option key={s}>{s}</option>)}
          </select>
          <span>{d.courses.join(', ') || 'no scheduled courses'}{d.students ? ` · ${d.students} students` : ''}</span>
          <span className={d.combinations ? 'text-[#1d6b2f]' : 'text-brand'}>· {d.combinations} clash-free combinations</span>
          {pick && <span className="text-muted">· showing #{k + 1} of the {d.schedules.length} most compact: {pick.days} days, {Math.round(pick.minutes_on_campus / 60)} h on campus</span>}
          {d.schedules.length > 1 && <><button className="btn" disabled={k === 0} onClick={() => setK(k - 1)}>Previous</button>
            <button className="btn" disabled={k >= d.schedules.length - 1} onClick={() => setK(k + 1)}>Next</button></>}
        </>}
      </div>
      {d && (d.overlaps.length > 0
        ? <div className="border-b border-line px-3 py-1 text-[11px] text-[#b35c00]">{d.overlaps.length} conflicts remain ({d.overlap_cost} expected students): {d.overlaps.slice(0, 6).map((o) => `${o.a} with ${o.b} (${o.students})`).join(', ')}{d.overlaps.length > 6 ? ', …' : ''}</div>
        : <div className="border-b border-line px-3 py-1 text-[11px] text-[#1d6b2f]">No conflicts between this cohort's courses.</div>)}
      {q.isPending && cohort && <div className="px-3 py-6 text-center text-muted">Building the cohort's week…</div>}
      {d && !pick && <div className="px-3 py-6 text-center text-brand">{must ? `None: no clash-free combination for ${d.cohort} contains ${must}.` : 'No clash-free combination for this cohort.'}</div>}
      {pick && <Week rows={mine} color={color} />}
    </div>
  )
}

const YEAR_NAMES: Record<number, string> = { 1: '1st Y', 2: '2nd Y', 3: '3rd Y', 4: '4th Y' }

/** One "Export ▾" button: full schedule, one cohort…, one year…, raw data. Exports follow the A/B switch. */
function ExportMenu({ ws }: { ws: Workspace }) {
  const cohorts = Object.keys(((ws.planning as { core_plan?: Record<string, string[]> } | null)?.core_plan) ?? {})
  const years = [...new Set(cohorts.map((c) => Number(/E(\d)/.exec(c)?.[1] ?? 4)))].sort()
  const [open, setOpen] = useState(false)
  const [sub, setSub] = useState<'' | 'cohort' | 'year'>('')
  const close = () => { setOpen(false); setSub('') }
  const item = 'block w-full whitespace-nowrap px-3 py-1 text-left text-ink hover:bg-strip'
  return (
    <span className="relative" onMouseLeave={close}>
      <button className="btn" aria-haspopup="menu" aria-expanded={open} onClick={() => (open ? close() : setOpen(true))}>Export ▾</button>
      {open && (
        <div role="menu" className="absolute right-0 top-full z-30 min-w-[190px] rounded-[3px] border border-line bg-white py-1 shadow">
          <a role="menuitem" className={item} href="/api/export/schedule" download onClick={close}>Full schedule (.xlsx)</a>
          {cohorts.length > 0 && <SubMenu label="One cohort…" open={sub === 'cohort'} onOpen={() => setSub('cohort')} item={item}>
            {cohorts.map((c) => <a key={c} role="menuitem" className={item} href={`/api/export/cohort?cohort=${encodeURIComponent(c)}`} download onClick={close}>{c}</a>)}
          </SubMenu>}
          {years.length > 0 && <SubMenu label="One year…" open={sub === 'year'} onOpen={() => setSub('year')} item={item}>
            {years.map((y) => <a key={y} role="menuitem" className={item} href={`/api/export/year?year=${y}`} download onClick={close}>{YEAR_NAMES[y] ?? `E${y}`}</a>)}
          </SubMenu>}
          <a role="menuitem" className={item} href="/api/export/csv" download onClick={close}>Raw data (.csv)</a>
        </div>
      )}
    </span>
  )
}

function SubMenu({ label, open, onOpen, item, children }: { label: string; open: boolean; onOpen: () => void; item: string; children: React.ReactNode }) {
  return (
    <div className="relative" onMouseEnter={onOpen}>
      <button role="menuitem" aria-haspopup="menu" aria-expanded={open} className={`${item} flex justify-between gap-3`} onClick={onOpen}>{label}<span>▸</span></button>
      {open && <div role="menu" className="absolute right-full top-0 max-h-[60vh] min-w-[120px] overflow-auto rounded-[3px] border border-line bg-white py-1 shadow">{children}</div>}
    </div>
  )
}
