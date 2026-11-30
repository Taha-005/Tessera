import { useMemo, useState } from 'react'
import type { Workspace } from '../api/client'

type Row = NonNullable<NonNullable<Workspace['result']>['timetable']>[number]
const DAYS = [['M', 'Mon'], ['T', 'Tue'], ['W', 'Wed'], ['R', 'Thu'], ['F', 'Fri']] as const
const hm = (m: number) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
const PALETTE = ['#e8f2fb', '#fdf2f5', '#e6f4ea', '#fff7e0', '#efe9fb', '#e9f7f7', '#fbeee6', '#eef1f4']

/** Solved timetable: week grid (filter by course/professor), per professor, and list with export. */
export function Timetable({ ws }: { ws: Workspace }) {
  const res = ws.result!
  const rows = res.timetable ?? []
  const [view, setView] = useState<'week' | 'prof' | 'list'>('week')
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
        {unmet.length > 0 && <div className="text-[11px] text-[#8a6d00]">Preferences not fully met: {unmet.map(([k, n]) => `${k} (${n} sections)`).join(', ')}</div>}
        {res.check && !res.check.passed && <ul className="m-0 pl-4 text-brand">{res.check.problems.slice(0, 5).map((p) => <li key={p}>{p}</li>)}</ul>}
      </div>
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-strip px-3 py-1.5">
        {(['week', 'prof', 'list'] as const).map((v) => (
          <button key={v} onClick={() => setView(v)} className={`h-7 rounded-[3px] border px-3 ${view === v ? 'border-brand bg-brand text-white' : 'border-button bg-white'}`}>
            {v === 'week' ? 'Week grid' : v === 'prof' ? 'By professor' : 'List'}
          </button>
        ))}
        <select className="field ml-2" value={course} onChange={(e) => setCourse(e.target.value)} aria-label="Filter by course">
          <option value="">All courses</option>{courses.map((c) => <option key={c}>{c}</option>)}
        </select>
        <select className="field" value={prof} onChange={(e) => setProf(e.target.value)} aria-label="Filter by professor">
          <option value="">All professors</option>{profs.map((c) => <option key={c}>{c}</option>)}
        </select>
        <span className="ml-auto flex gap-2">
          <a className="btn" href="/api/export/xlsx" download>Excel</a>
          <a className="btn" href="/api/export/csv" download>CSV</a>
        </span>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {view === 'week' && <Week rows={shown} color={color} />}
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
                  <td className="px-3 py-0.5 font-semibold text-ink">{r.section}</td><td className="px-3">{r.course}</td><td className="px-3">{(r as { part?: string }).part ?? r.component}</td><td className="px-3 text-[11px] text-muted">{((r as { sections?: string[] }).sections ?? [r.section]).map((x) => x.split("-").pop()).join(", ")}</td>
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
                    <span className="font-semibold text-ink">{r.section}</span>{!compact && <span className="text-muted"> · {r.instructor ?? ((r as { no_teacher?: boolean }).no_teacher ? 'no teacher' : 'TA')}</span>}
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
