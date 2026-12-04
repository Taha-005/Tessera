import { useEffect, useRef, useState } from 'react'
import { api, type Course, type Workspace } from '../api/client'
import {
  comps, groupSizes, groupsText, makeGroups, newCourse, parseGroups, partName, partSentence, renameCourse,
  setSectionCount, slotLabel, structure, taughtBy, taughtPart, type Component,
} from '../offering'
import { DraftSync } from '../draft'
import { useChange, useConfirm, useDebounced } from '../state'
import { UploadButton } from './Upload'

type SlotKind = Workspace['slot_kinds'][string]
type Draft = { term_name: string; slot_kinds: Record<string, SlotKind>; courses: Course[] }

const pick = (ws: Workspace): Draft => ({ term_name: ws.term_name, slot_kinds: ws.slot_kinds, courses: ws.courses })

/** Offering: one row per course. Import last year's export, then fix who teaches what. Edits auto-save. */
export function OfferingPanel({ ws }: { ws: Workspace }) {
  const change = useChange()
  const confirm = useConfirm()
  const [draft, setDraft] = useState<Draft>(() => pick(ws))
  const [editing, setEditing] = useState<number | null>(null)
  const [showSlots, setShowSlots] = useState(false)
  const [showReport, setShowReport] = useState(false)
  const [filter, setFilter] = useState('')
  const sync = useRef(new DraftSync<string>('')).current  // edits vs saves: an older answer never wins
  const focused = useRef(false)

  const server = JSON.stringify(pick(ws))
  useEffect(() => { sync.focused = focused.current; if (sync.server(server)) setDraft(JSON.parse(server)) }, [server, sync])

  const autosave = useChange('offering')
  const save = useDebounced((p: { d: Draft; seq: number }) => {
    autosave.mutate(() => api.PUT('/api/offering', { body: { ...p.d, instructors: ws.instructors } }),
      { onSettled: () => sync.saved(p.seq) })
  })
  const update = (d: Draft) => { setDraft(d); save({ d, seq: sync.edit(JSON.stringify(d)) }) }
  const setCourse = (i: number, c: Course) => update({ ...draft, courses: draft.courses.map((x, j) => (j === i ? c : x)) })
  const removeCourse = async (i: number) => {
    const c = draft.courses[i]
    if (await confirm(`Delete ${c.id}?`, `This removes the course and its ${c.sections.length} sections. Rules that name it will be flagged.`, 'Delete course')) {
      setEditing(null)
      update({ ...draft, courses: draft.courses.filter((_, j) => j !== i) })
    }
  }

  const notEmpty = draft.courses.length > 0
  const importExport = async (file: File) => {
    if (notEmpty && !(await confirm('Replace the offering?', <>Importing <b>{file.name}</b> replaces the courses, sections, rules and last result. Your notes are kept. Times in the file are <i>not</i> used for solving.</>, 'Import and replace'))) return
    const csv = await file.text()
    change.mutate(() => api.POST('/api/import/registrar', { body: { csv } }), { onSuccess: () => setShowReport(true) })
  }
  const importFaculty = async (file: File) => {
    const buf = new Uint8Array(await file.arrayBuffer())
    let bin = ''
    buf.forEach((b) => { bin += String.fromCharCode(b) })
    change.mutate(() => api.POST('/api/import/faculty', { body: { xlsx_base64: btoa(bin) } }))
  }

  const total = draft.courses.reduce((n, c) => n + c.sections.length, 0)
  const shown = draft.courses.map((c, i) => [c, i] as const)
    .filter(([c]) => !filter || `${c.id} ${(c.also ?? []).join(' ')} ${c.title ?? ''} ${taughtBy(c)}`.toLowerCase().includes(filter.toLowerCase()))

  return (
    <div className="panel">
      <div className="panel-head">
        <span>Offering <span className="font-normal text-muted">· {draft.courses.length} courses, {total} sections</span></span>
        <div className="flex flex-wrap justify-end gap-2">
          <UploadButton />
          <FileButton label="Import registrar export" accept=".csv,text/csv" onFile={importExport} />
          <FileButton label="Import faculty list" accept=".xlsx" onFile={importFaculty} />
          {ws.import_report && <button className="btn" onClick={() => setShowReport(true)}>Import report</button>}
          <button className="btn" onClick={() => setShowSlots(!showSlots)}>{showSlots ? 'Hide' : 'Edit'} time slots</button>
          <button className="btn-primary" onClick={() => { update({ ...draft, courses: [...draft.courses, newCourse(draft.courses.length + 1, draft.slot_kinds)] }); setEditing(draft.courses.length) }}>+ Course</button>
        </div>
      </div>
      {(change.error ?? autosave.error) && <div className="border-b border-line bg-[#fff4f4] px-3 py-1 text-brand">{(change.error ?? autosave.error)?.message}</div>}
      {(change.isPending || autosave.isPending) && <div className="border-b border-line px-3 py-1 text-muted">Working…</div>}
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <label className="text-muted" htmlFor="term">Term</label>
        <input id="term" className="field flex-1" placeholder="e.g. Fall 2027-28" value={draft.term_name}
          onChange={(e) => update({ ...draft, term_name: e.target.value })}
          onFocus={() => { focused.current = true }} onBlur={() => { focused.current = false }} />
        {draft.courses.length > 8 && <input className="field w-40" placeholder="Find a course or person…" value={filter} onChange={(e) => setFilter(e.target.value)} />}
      </div>
      {showSlots && <SlotEditor kinds={draft.slot_kinds} onChange={(slot_kinds) => update({ ...draft, slot_kinds })} />}
      {ws.term_errors.length > 0 && (
        <ul className="m-0 list-none border-b border-line bg-[#fff4f4] px-3 py-2 text-brand">
          {ws.term_errors.slice(0, 8).map((e) => <li key={e}>⚠ {e}</li>)}
        </ul>
      )}
      {draft.courses.length === 0 ? (
        <div className="px-3 py-6 text-center text-muted">
          No courses yet. Start from <b>last year's export for the same term</b> (Import registrar export), press <b>+ Course</b>, or load an example from the header.
        </div>
      ) : (
        <table className="w-full border-collapse text-[12px]">
          <thead>
            <tr className="bg-strip text-left text-muted">
              <th className="px-2 py-1 font-semibold">Course</th><th className="px-2 font-semibold">Parts</th>
              <th className="w-14 px-2 font-semibold">Sections</th><th className="px-2 font-semibold">Who can teach</th><th className="w-8" />
            </tr>
          </thead>
          <tbody>
            {shown.map(([c, i]) => (
              <CourseRow key={i} c={c} ws={ws} kinds={draft.slot_kinds} active={editing === i}
                onEdit={() => setEditing(editing === i ? null : i)} onChange={(nc) => setCourse(i, nc)} confirm={confirm} />
            ))}
          </tbody>
        </table>
      )}
      <Professors ws={ws} />
      {editing != null && draft.courses[editing] && (
        <CoursePanel c={draft.courses[editing]} ws={ws} kinds={draft.slot_kinds} onClose={() => setEditing(null)}
          onChange={(nc) => setCourse(editing, nc)} onDelete={() => removeCourse(editing)} />
      )}
      {showReport && ws.import_report && <ImportReport report={ws.import_report} onClose={() => setShowReport(false)} />}
    </div>
  )
}

function FileButton({ label, accept, onFile, primary }: { label: string; accept: string; onFile: (f: File) => void; primary?: boolean }) {
  const ref = useRef<HTMLInputElement>(null)
  return (
    <>
      <button className={primary ? 'btn-primary' : 'btn'} onClick={() => ref.current?.click()}>{label}</button>
      <input ref={ref} type="file" accept={accept} className="hidden"
        onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = '' }} />
    </>
  )
}

// ------------------------------------------------------------------ one row per course

function CourseRow(p: {
  c: Course; ws: Workspace; kinds: Draft['slot_kinds']; active: boolean
  onEdit: () => void; onChange: (c: Course) => void; confirm: ReturnType<typeof useConfirm>
}) {
  const { c } = p
  const pool = c.pool ?? []
  const hint = c.last_year ?? {}
  const [add, setAdd] = useState('')
  const taOnly = !taughtPart(c) && pool.length === 0
  const fixed = c.sections.filter((s) => s.instructor)
  const setCount = async (n: number) => {
    if (!n || n < 1 || n === c.sections.length) return
    if (n < c.sections.length && !(await p.confirm(`Remove ${c.sections.length - n} section(s) of ${c.id}?`,
      `The last ${c.sections.length - n} section(s) are deleted. Rules that name them will be flagged.`, 'Remove sections'))) return
    p.onChange(setSectionCount(c, n))
  }
  const addName = (name: string) => {
    const n = name.trim()
    if (!n || pool.includes(n)) return
    const known = p.ws.instructors.find((x) => x.toLowerCase() === n.toLowerCase())
    p.onChange({ ...c, pool: [...pool, known ?? n] })
    setAdd('')
  }
  const suggestions = add.trim()
    ? p.ws.instructors.filter((n) => n.toLowerCase().startsWith(add.trim().toLowerCase()) && !pool.includes(n)).slice(0, 6) : []
  const nobody = pool.length === 0 && fixed.length === 0 && !taOnly

  return (
    <tr className={`border-t border-line align-top ${nobody ? 'bg-[#fff1e0]' : p.active ? 'bg-[#fdf2f5]' : ''}`}>
      <td className="px-2 py-1">
        <button className="btn-link text-left font-semibold text-ink" onClick={p.onEdit}>{c.id}{c.also?.length ? <span className="font-normal text-muted"> / {c.also.join(' / ')}</span> : null}</button>
        {c.title && <div className="text-[11px] text-muted">{c.title}</div>}
      </td>
      <td className="px-2 py-1 text-[11px]">{structure(c, p.kinds)}</td>
      <td className="px-2 py-1">
        <input type="number" min={1} className="field w-14" defaultValue={c.sections.length} key={c.sections.length}
          onBlur={(e) => setCount(Number(e.target.value))} aria-label={`Number of sections of ${c.id}`} />
      </td>
      <td className="relative px-2 py-1">
        <div className="flex flex-wrap items-center gap-1">
          {pool.map((n) => (
            <span key={n} className="inline-flex items-center gap-1 rounded-[2px] border border-line bg-white px-1.5">
              <span className="text-ink">{n}</span>
              {hint[n] != null && <span className="text-[10px] text-[#999]" title="last year's sections (a hint, not a rule)">· last year {hint[n]}</span>}
              <span className="text-[10px] text-[#999]" title="soft cap: most sections of this course for this person (default last year + 1)">· cap</span>
              <input type="number" min={0} className="h-5 w-9 border border-line px-0.5 text-[10px]" key={`${n}${c.caps?.[n] ?? ''}`}
                defaultValue={c.caps?.[n] ?? (hint[n] ?? 0) + 1} aria-label={`Most sections of ${c.id} for ${n}`}
                onBlur={(e) => { const v = Number(e.target.value); const caps = { ...(c.caps ?? {}) }; if (v === (hint[n] ?? 0) + 1) delete caps[n]; else caps[n] = v; p.onChange({ ...c, caps }) }} />
              <button className="btn-link text-brand" aria-label={`${n} can no longer teach ${c.id}`} onClick={() => p.onChange({ ...c, pool: pool.filter((x) => x !== n) })}>✕</button>
            </span>
          ))}
          <input className="field h-6 w-28" placeholder={pool.length ? '+ add' : taOnly ? 'TA (labs) · + add' : 'who can teach?'} value={add}
            aria-label={`Add someone who can teach ${c.id}`}
            onChange={(e) => setAdd(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') addName(add) }} onBlur={() => setTimeout(() => setAdd(''), 150)} />
        </div>
        {c.cap_note && <div className="text-[11px] text-[#b35c00]">{c.cap_note}</div>}
        {nobody && <div className="text-[11px] text-[#b35c00]">Nobody can teach this course yet: it will be scheduled without a teacher.</div>}
        {fixed.length > 0 && <div className="text-[11px] text-muted">fixed: {Object.entries(fixed.reduce<Record<string, number>>((a, s) => { a[s.instructor!] = (a[s.instructor!] ?? 0) + 1; return a }, {})).map(([n, k]) => `${n} ${k}`).join(' · ')} (Advanced)</div>}
        {suggestions.length > 0 && (
          <div className="absolute left-2 z-20 mt-0.5 w-56 rounded-[2px] border border-field bg-white shadow">
            {suggestions.map((n) => <button key={n} className="block w-full px-2 py-0.5 text-left hover:bg-strip" onMouseDown={(e) => { e.preventDefault(); addName(n) }}>{n}</button>)}
          </div>
        )}
      </td>
      <td className="py-1"><button className="btn-link" onClick={p.onEdit} aria-label={`Edit ${c.id}`}>Edit</button></td>
    </tr>
  )
}

// ------------------------------------------------------------------ side panel: structure + advanced

function CoursePanel({ c, ws, kinds, onClose, onChange, onDelete }: {
  c: Course; ws: Workspace; kinds: Draft['slot_kinds']; onClose: () => void; onChange: (c: Course) => void; onDelete: () => void
}) {
  const parts = comps(c)
  const [editing, setEditing] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const setPart = (i: number, np: Component) => onChange({ ...c, components: parts.map((x, j) => (j === i ? np : x)) })
  const removePart = (i: number) => onChange({ ...c, components: parts.filter((_, j) => j !== i) })
  const addPart = () => {
    const once = Object.keys(kinds).filter((k) => kinds[k].day_patterns.every((d) => d.length === 1))
    onChange({ ...c, components: [...parts, { kind: 'recitation', name: uniqueName(parts, 'recitation'), teacher: 'ta', slot_kinds: once.slice(0, 1) }] })
  }

  return (
    <aside className="fixed top-14 right-0 bottom-8 z-40 flex w-[480px] flex-col border-l border-field bg-white shadow-2xl" aria-label={`Edit ${c.id}`}>
      <div className="flex items-center justify-between border-b border-line bg-strip px-4 py-2">
        <div>
          <b className="text-[14px] text-ink">{c.id}</b>{c.also?.length ? <span className="text-muted"> / {c.also.join(' / ')}</span> : null}
          {c.title && <div className="text-[11px] text-muted">{c.title}</div>}
        </div>
        <button className="btn" onClick={onClose}>Close</button>
      </div>
      <div className="flex-1 overflow-y-auto px-4 py-3">
        <div className="mb-1 flex items-center justify-between">
          <span className="font-semibold text-ink">Format · {c.sections.length} sections</span>
          {!editing && <button className="btn" onClick={() => setEditing(true)}>Edit format</button>}
        </div>
        {!editing ? (
          <ul className="m-0 list-none p-0">
            {parts.map((p, i) => <li key={i} className="border-t border-line py-1.5 text-[12px] text-ink">{partSentence(c, p, kinds)}</li>)}
          </ul>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Course code"><input className="field" value={c.id} onChange={(e) => onChange(renameCourse(c, e.target.value))} /></Field>
              <Field label="Same course under another code"><input className="field" placeholder="e.g. EECE 640" value={(c.also ?? []).join(', ')}
                onChange={(e) => onChange({ ...c, also: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} /></Field>
              <div className="col-span-2"><Field label="Title"><input className="field w-full" value={c.title ?? ''} onChange={(e) => onChange({ ...c, title: e.target.value })} /></Field></div>
            </div>
            {parts.map((p, i) => <PartEditor key={i} c={c} p={p} parts={parts} kinds={kinds} onChange={(np) => setPart(i, np)} onRemove={parts.length > 1 ? () => removePart(i) : undefined} />)}
            <div className="flex justify-between">
              <button className="btn" onClick={addPart}>+ Add a part (lab, recitation…)</button>
              <button className="btn-primary" onClick={() => setEditing(false)}>Done editing</button>
            </div>
          </>
        )}

        <button className="mt-4 block font-semibold text-ink" onClick={() => setAdvanced(!advanced)}>{advanced ? '▾' : '▸'} Advanced</button>
        {advanced && (
          <div className="mt-1">
            {parts.map((p, i) => c.sections.length > 1 && <ExactGroups key={i} c={c} p={p} onChange={(np) => setPart(i, np)} />)}
            <div className="mt-2 mb-0.5 text-[11px] text-muted">Section by section: fix a teacher, name a lab teacher, or skip a part for one section.</div>
            <SectionsTable c={c} ws={ws} onChange={onChange} />
          </div>
        )}
      </div>
      <div className="flex justify-between border-t border-line bg-strip px-4 py-2">
        <button className="btn text-brand" onClick={onDelete}>Delete course</button>
        <button className="btn-primary" onClick={onClose}>Done</button>
      </div>
    </aside>
  )
}

const uniqueName = (parts: Component[], kind: string) => {
  const used = new Set(parts.map(partName))
  if (!used.has(kind)) return kind
  let n = 2
  while (used.has(`${kind} ${n}`)) n++
  return `${kind} ${n}`
}

const Help = ({ children }: { children: React.ReactNode }) => <div className="mt-0.5 text-[10px] text-[#888]">{children}</div>

function PartEditor({ c, p, parts, kinds, onChange, onRemove }: {
  c: Course; p: Component; parts: Component[]; kinds: Draft['slot_kinds']; onChange: (p: Component) => void; onRemove?: () => void
}) {
  const sizes = groupSizes(p)
  const shared = sizes.length > 0
  const n = shared ? Math.max(...sizes) : 2
  const others = parts.filter((x) => x !== p)
  const unit = p.kind === 'lecture' ? 'lecture' : p.kind === 'lab' ? 'lab' : 'session'
  return (
    <div className="my-2 rounded-[2px] border border-line p-2">
      <div className="flex items-start gap-3">
        <div>
          <Field label="Part">
            <select className="field" value={p.kind} onChange={(e) => onChange({ ...p, kind: e.target.value, name: uniqueName(others, e.target.value) })}>
              <option value="lecture">Lecture</option><option value="lab">Lab</option><option value="recitation">Recitation</option>
            </select>
          </Field>
        </div>
        <div>
          <Field label="Who runs it">
            <select className="field" value={p.teacher ?? 'section'} onChange={(e) => onChange({ ...p, teacher: e.target.value as 'section' | 'ta' })}>
              <option value="section">the professor</option><option value="ta">a TA</option>
            </select>
          </Field>
          <Help>A professor's days and hours apply; a TA part has no such rules.</Help>
        </div>
        {onRemove && <button className="btn-link ml-auto text-brand" onClick={onRemove}>Remove</button>}
      </div>
      <div className="mt-2 text-[11px] text-muted">When</div>
      <div className="flex flex-wrap gap-1">
        {Object.entries(kinds).sort(([, a], [, b]) => slotLabel(a).localeCompare(slotLabel(b))).map(([k, v]) => (
          <label key={k} className={`cursor-pointer rounded-[2px] border px-1.5 text-[11px] ${p.slot_kinds.includes(k) ? 'border-link bg-[#e8f2fb] text-link' : 'border-line text-muted'}`}
            title={`starts: ${v.starts.join(', ')}`}>
            <input type="checkbox" className="sr-only" checked={p.slot_kinds.includes(k)}
              onChange={(e) => onChange({ ...p, slot_kinds: e.target.checked ? [...p.slot_kinds, k] : p.slot_kinds.filter((x) => x !== k) })} />
            {slotLabel(v)}
          </label>
        ))}
      </div>
      <Help>Tick every pattern this part may use; the solver picks one for each {unit}.</Help>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]">
        <span className="text-muted">Start times</span>
        {p.starts ? (
          <>
            <input className="field h-6 w-48" key={p.starts.join(' ')} defaultValue={p.starts.join(' ')} aria-label={`Allowed start times of ${p.name}`}
              onBlur={(e) => { const v = e.target.value.split(/[\s,]+/).filter(Boolean); onChange({ ...p, starts: v.length ? v : null }) }} />
            <button className="btn-link" onClick={() => onChange({ ...p, starts: null })}>use the full grid</button>
          </>
        ) : (
          <>
            <span>full grid</span>
            {p.last_starts?.length ? <button className="btn-link" onClick={() => onChange({ ...p, starts: p.last_starts })}>use last year's ({p.last_starts.join(', ')})</button> : null}
          </>
        )}
        {p.starts && p.last_starts && <span className="text-[#999]">last year {p.last_starts.join(', ')}</span>}
      </div>
      {c.sections.length > 1 && (
        <div className="mt-2">
          <div className="text-[11px] text-muted">Sections</div>
          <label className="mr-3"><input type="radio" checked={!shared} onChange={() => onChange({ ...p, groups: null })} /> each has its own {unit}</label>
          <label><input type="radio" checked={shared} onChange={() => onChange({ ...p, groups: makeGroups(c, p, 2) })} /> shared: </label>
          <input type="number" min={2} max={c.sections.length} className="field ml-1 h-6 w-12" disabled={!shared} value={n}
            onChange={(e) => onChange({ ...p, groups: makeGroups(c, p, Number(e.target.value)) })} /> sections per {unit}
          <Help>Shared = one {unit} for several sections at the same time. Which sections go together: Advanced.</Help>
        </div>
      )}
    </div>
  )
}

function ExactGroups({ c, p, onChange }: { c: Course; p: Component; onChange: (p: Component) => void }) {
  const [text, setText] = useState(groupsText(p))
  const [err, setErr] = useState('')
  useEffect(() => setText(groupsText(p)), [p])
  return (
    <div className="mb-2">
      <Field label={`${p.kind[0].toUpperCase()}${p.kind.slice(1)}: which sections share (section numbers)`}>
        <input className={`field w-full ${err ? 'border-brand' : ''}`} placeholder="none: every section has its own" value={text}
          onChange={(e) => setText(e.target.value)}
          onBlur={() => { const g = parseGroups(text, c, p); if (typeof g === 'string') setErr(g); else { setErr(''); onChange({ ...p, groups: g.some((x) => x.length > 1) ? g : null }) } }} />
      </Field>
      <Help>e.g. 1+8, 2+9 means sections 1 and 8 sit in one {p.kind === 'lecture' ? 'lecture' : 'session'}, 2 and 9 in another.</Help>
      {err && <div className="text-[11px] text-brand">{err}</div>}
    </div>
  )
}

function SectionsTable({ c, ws, onChange }: { c: Course; ws: Workspace; onChange: (c: Course) => void }) {
  const parts = comps(c)
  const ta = parts.filter((p) => p.teacher === 'ta')
  const setSec = (sid: string, f: (s: Course['sections'][number]) => Course['sections'][number]) =>
    onChange({ ...c, sections: c.sections.map((s) => (s.id === sid ? f(s) : s)) })
  return (
    <table className="mt-1 w-full text-[11px]">
      <thead><tr className="text-left text-muted"><th>Section</th><th title="Leave empty: the solver picks from who can teach">Fixed teacher</th>{ta.map((p) => <th key={partName(p)}>{partName(p)} teacher</th>)}<th>Attends</th></tr></thead>
      <tbody>
        <datalist id="profs-adv">{ws.instructors.map((x) => <option key={x} value={x} />)}</datalist>
        {c.sections.map((s) => (
          <tr key={s.id} className="border-t border-line">
            <td className="py-0.5 pr-1 font-semibold">{s.id}</td>
            <td className="pr-1"><input className="field h-6 w-24" list="profs-adv" aria-label={`${s.id} instructor`} value={s.instructor ?? ''} onChange={(e) => setSec(s.id, (x) => ({ ...x, instructor: e.target.value || null }))} /></td>
            {ta.map((p) => (
              <td key={partName(p)} className="pr-1"><input className="field h-6 w-24" list="profs-adv" placeholder="TA" aria-label={`${s.id} ${partName(p)} teacher`} value={s.teachers?.[partName(p)] ?? ''}
                onChange={(e) => setSec(s.id, (x) => ({ ...x, teachers: { ...(x.teachers ?? {}), [partName(p)]: e.target.value } }))} /></td>
            ))}
            <td>
              {parts.map((p) => {
                const name = partName(p)
                const on = (s.parts ?? parts.map(partName)).includes(name)
                return <label key={name} className="mr-1"><input type="checkbox" aria-label={`${s.id} attends ${name}`} checked={on} onChange={(e) => {
                  const now = s.parts ?? parts.map(partName)
                  const next = e.target.checked ? [...now, name] : now.filter((x) => x !== name)
                  setSec(s.id, (x) => ({ ...x, parts: next.length === parts.length ? null : next }))
                }} /> {name}</label>
              })}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// ------------------------------------------------------------------ import report

function ImportReport({ report, onClose }: { report: Record<string, unknown>; onClose: () => void }) {
  const r = report as {
    term: string; courses: number; sections: number; skipped_no_time: string[]; rows_joined: number
    shared_lecture_groups: { same_instructor_rule: number; same_room_rule: number; differences: { course: string; sections: string[]; found_by: string }[] }
    cross_listed: { course: string; also: string }[]; rare_kinds: { pattern: string; used_by: string[] }[]
    rare_starts: { kind: string; start: string; used_by: string[] }[]; double_booked_in_real_schedule: string[]
    not_in_faculty_list: string[]
  }
  const s = r.shared_lecture_groups
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30" role="dialog" aria-modal>
      <div className="flex max-h-[85vh] w-[640px] flex-col rounded-[3px] bg-white shadow-xl">
        <div className="border-b border-line px-4 py-3 text-[14px] font-semibold text-ink">Import report: {r.term}</div>
        <div className="overflow-y-auto px-4 py-3 text-[12px] leading-5">
          <p className="mt-0"><b>{r.courses}</b> courses, <b>{r.sections}</b> sections. Times in the file are not used for solving: they only taught Tessera the structure.</p>
          <Sec title={`Skipped: no time (${r.skipped_no_time.length})`}>{r.skipped_no_time.join(', ') || 'none'}</Sec>
          <Sec title="Joined rows">{r.rows_joined} rows of the same section at the same time were joined into one meeting (e.g. M + WF → MWF).</Sec>
          <Sec title="Shared lectures">
            {s.same_instructor_rule} groups found by <i>same course + time + instructor</i> (used), {s.same_room_rule} by <i>same room</i>.
            {s.differences.length > 0 && <ul className="my-1 pl-4">{s.differences.map((d, i) => <li key={i}>{d.sections.join(' + ')} <span className="text-muted">({d.found_by})</span></li>)}</ul>}
          </Sec>
          <Sec title={`Cross-listed, kept as one course (${r.cross_listed.length})`}>{r.cross_listed.map((x) => `${x.course} / ${x.also}`).join(', ') || 'none'}</Sec>
          <Sec title="Rare patterns and start times: please check">
            <ul className="my-1 pl-4">
              {r.rare_kinds.map((k, i) => <li key={'k' + i}>{k.pattern}: {k.used_by.join(', ')}</li>)}
              {r.rare_starts.map((k, i) => <li key={'s' + i}>{k.kind} at {k.start}: {k.used_by.join(', ')}</li>)}
            </ul>
          </Sec>
          <Sec title="Instructors double-booked in last year's real schedule">{r.double_booked_in_real_schedule.length ? <ul className="my-1 pl-4">{r.double_booked_in_real_schedule.map((d) => <li key={d}>{d}</li>)}</ul> : 'none'}</Sec>
          {r.not_in_faculty_list?.length > 0 && <Sec title="Teaching but not in the faculty list">{r.not_in_faculty_list.join(', ')}</Sec>}
        </div>
        <div className="flex justify-end border-t border-line bg-strip px-4 py-2"><button className="btn-primary" onClick={onClose}>OK</button></div>
      </div>
    </div>
  )
}

const Sec = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <div className="mb-2"><div className="font-semibold text-ink">{title}</div><div>{children}</div></div>
)

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="flex flex-col gap-0.5 text-[11px] text-muted">{label}{children}</label>
}

// ------------------------------------------------------------------ slot grid and professors

function SlotEditor({ kinds, onChange }: { kinds: Record<string, SlotKind>; onChange: (k: Record<string, SlotKind>) => void }) {
  const list = (s: string) => s.split(/[\s,]+/).filter(Boolean)
  const set = (name: string, k: SlotKind) => onChange({ ...kinds, [name]: k })
  return (
    <div className="border-b border-line bg-strip px-3 py-2">
      <div className="mb-1 text-muted">Time slots: when a part of each kind may meet. Days: M T W R F (R = Thursday).</div>
      <table className="w-full text-[12px]">
        <thead><tr className="text-left text-muted"><th>Name</th><th>Day patterns</th><th>Minutes</th><th>Start times</th><th /></tr></thead>
        <tbody>
          {Object.entries(kinds).map(([name, k]) => (
            <tr key={name + JSON.stringify(k)}>
              <td className="pr-2 font-semibold text-ink">{name}</td>
              <td className="pr-2"><input className="field w-28" defaultValue={k.day_patterns.join(' ')} onBlur={(e) => set(name, { ...k, day_patterns: list(e.target.value.toUpperCase()) })} /></td>
              <td className="pr-2"><input className="field w-14" type="number" min={10} defaultValue={k.minutes} onBlur={(e) => set(name, { ...k, minutes: Number(e.target.value) })} /></td>
              <td className="pr-2"><input className="field w-full" defaultValue={k.starts.join(' ')} onBlur={(e) => set(name, { ...k, starts: list(e.target.value) })} /></td>
              <td><button className="btn-link text-brand" onClick={() => { const n = { ...kinds }; delete n[name]; onChange(n) }} aria-label={`Delete ${name}`}>✕</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="btn mt-1" onClick={() => {
        const name = window.prompt('Name of the new time-slot kind (e.g. day_110min):')?.trim()
        if (name && !kinds[name]) set(name, { day_patterns: ['M', 'T', 'W', 'R', 'F'], minutes: 50, starts: ['08:00'] })
      }}>+ Slot kind</button>
    </div>
  )
}

function Professors({ ws }: { ws: Workspace }) {
  const change = useChange()
  const confirm = useConfirm()
  const [add, setAdd] = useState('')
  if (ws.professors.length === 0 && !ws.courses.length) return null
  const rename = (old: string) => {
    const name = window.prompt(`Rename ${old} to:`, old)?.trim()
    if (name && name !== old) change.mutate(() => api.POST('/api/professors/rename', { body: { old, new: name } }))
  }
  const remove = async (name: string) => {
    if (await confirm(`Remove ${name}?`, `${name} teaches no sections. Rules that name them will be flagged.`, 'Remove'))
      change.mutate(() => api.DELETE('/api/professors/{name}', { params: { path: { name } } }))
  }
  const addOne = () => {
    const name = add.trim()
    if (!name || ws.instructors.includes(name)) return
    change.mutate(() => api.PUT('/api/offering', { body: { term_name: ws.term_name, slot_kinds: ws.slot_kinds, courses: ws.courses, instructors: [...ws.instructors, name] } }))
    setAdd('')
  }
  return (
    <div className="border-t border-line px-3 py-2">
      <div className="mb-1 flex items-center gap-2">
        <span className="text-muted">Professors ({ws.professors.length}):</span>
        <input className="field h-6 w-32" placeholder="Add a name" value={add} onChange={(e) => setAdd(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && addOne()} />
      </div>
      {ws.professors.map((p) => (
        <span key={p.name} className={`mr-1 mb-1 inline-flex items-center gap-1 rounded-[2px] border px-1.5 ${p.sections ? 'border-line' : 'border-[#e0b400] bg-[#fffbe6]'}`}
          title={`${p.rank ?? 'rank unknown'} · ${p.sections ? `${p.sections} sections` : 'teaches no sections'}`}>
          <button className="btn-link text-ink" onClick={() => rename(p.name)}>{p.name}</button>
          <span className="text-muted">{p.sections || 'unused'}</span>
          {!p.sections && <button className="btn-link text-brand" onClick={() => remove(p.name)} aria-label={`Remove ${p.name}`}>✕</button>}
        </span>
      ))}
      {change.error && <div className="text-brand">{change.error.message}</div>}
    </div>
  )
}
