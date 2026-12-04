import { useRef, useState } from 'react'
import { api, type Rule, type Workspace } from '../api/client'
import { useChange, useConfirm, useDraft } from '../state'
import { QuestionLine } from './Question'

/** The note a rule came from, shown next to it everywhere. */
export function Source({ text }: { text?: string | null }) {
  if (!text) return null
  const where = text.startsWith('catalogue ') ? 'from the take-together list' : 'from the note'
  return <div className="mt-0.5 text-[11px] text-muted">{where}: <q className="italic">{text}</q></div>
}

/** "Import take-together groups": every group becomes a no-clash rule waiting for approval. */
function GroupsButton() {
  const change = useChange()
  const ref = useRef<HTMLInputElement>(null)
  return (
    <>
      <button className="btn" disabled={change.isPending} onClick={() => ref.current?.click()}>
        {change.isPending ? 'Importing…' : 'Import take-together groups'}
      </button>
      <input ref={ref} type="file" accept=".csv,text/csv" className="hidden" onChange={async (e) => {
        const f = e.target.files?.[0]
        e.target.value = ''
        if (f) { const csv = await f.text(); change.mutate(() => api.POST('/api/import/groups', { body: { csv } })) }
      }} />
      {change.isError && <span className="text-brand">{change.error.message}</span>}
    </>
  )
}

export function NotesPanel({ ws }: { ws: Workspace }) {
  const change = useChange('notes')
  const read = useChange()
  const draft = useDraft(ws.notes, (notes, done) => change.mutate(() => api.PUT('/api/notes', { body: { notes } }), { onSettled: done }))
  const text = draft.value
  const box = useRef<HTMLTextAreaElement>(null)
  const [showHidden, setShowHidden] = useState(false)
  const shown = ws.questions.filter((q) => q.status === 'open' || showHidden || !q.hidden)
  const hidden = ws.questions.filter((q) => q.hidden).length
  /** Put the cursor on the note a question came from, selected, so it can be corrected in place. */
  const editNote = (note?: string | null) => {
    const el = box.current
    if (!el) return
    const at = note ? el.value.indexOf(note) : -1
    el.focus()
    if (at >= 0) el.setSelectionRange(at, at + (note ?? '').length)
    el.scrollIntoView({ block: 'center' })
  }
  return (
    <div className="panel">
      <div className="panel-head">
        Department notes
        <button className="btn-primary" disabled={read.isPending || !text.trim()}
          onClick={() => read.mutate(async () => {
            await api.PUT('/api/notes', { body: { notes: text } })
            return api.POST('/api/notes/read')
          })}>
          {read.isPending ? 'Reading notes…' : 'Read notes'}
        </button>
      </div>
      <div className="p-3">
        <textarea className="field h-32 w-full resize-y py-1 leading-5" ref={box}
          placeholder="Paste or type the department's notes, e.g. “dr x comes TR”, “no lectures after 4”…"
          {...draft.bind} />
        {shown.length > 0 && <div className="mt-1">
          {shown.map((q) => (
            <QuestionLine key={q.id} question={q.question} answer={q.answer} status={q.status}
              send={(answer) => () => api.POST('/api/questions/{qid}/answer', { params: { path: { qid: q.id } }, body: { answer } })}
              dismiss={() => () => api.POST('/api/questions/{qid}/dismiss', { params: { path: { qid: q.id } } })}
              hide={() => () => api.POST('/api/questions/{qid}/hide', { params: { path: { qid: q.id } } })}
              edit={() => editNote(q.note)} />
          ))}
        </div>}
        {hidden > 0 && <button className="btn-link text-[11px]" onClick={() => setShowHidden(!showHidden)}>
          {showHidden ? 'hide earlier questions' : `earlier questions (${hidden})`}</button>}
        {read.isPending && <div className="mt-1 text-muted">The agent is reading the notes. This usually takes 10–40 s.</div>}
        {read.isError && <div className="mt-1 rounded-[2px] border border-brand/30 bg-[#fff4f4] px-2 py-1 text-brand">{read.error.message}</div>}
        <div className="mt-1 text-[11px] text-muted">The agent only proposes rules. Nothing is used until you approve it.</div>
      </div>
    </div>
  )
}

export function RulesPanel({ ws }: { ws: Workspace }) {
  const change = useChange()
  const confirm = useConfirm()
  const [editing, setEditing] = useState<Rule | 'new' | null>(null)
  const by = (s: string) => ws.rules.filter((r) => r.status === s)
  const pending = by('pending'), approved = by('approved'), off = ws.rules.filter((r) => r.status === 'rejected' || r.status === 'dropped')
  const setStatus = (id: string, status: 'pending' | 'approved' | 'rejected') =>
    change.mutate(() => api.PATCH('/api/rules/{rid}/status', { params: { path: { rid: id } }, body: { status } }))
  const approveAll = () => pending.filter((r) => !r.problems.length && r.type !== 'unsupported').forEach((r) => setStatus(r.id, 'approved'))
  const drop = async (r: Rule) => {
    if (await confirm(`Delete rule ${r.id}?`, <><b>{r.text}</b><Source text={r.source} /></>, 'Delete rule'))
      change.mutate(() => api.DELETE('/api/rules/{rid}', { params: { path: { rid: r.id } } }))
  }

  return (
    <div className="panel">
      <div className="panel-head">
        <span>Rules <span className="font-normal text-muted">· {approved.length} approved, {pending.length} waiting</span></span>
        <div className="flex gap-2">
          <GroupsButton />
          <button className="btn" onClick={() => setEditing('new')}>+ Rule by hand</button>
        </div>
      </div>
      {change.isError && <div className="border-b border-line bg-[#fff4f4] px-3 py-1 text-brand">{change.error.message}</div>}
      {editing && <RuleForm ws={ws} rule={editing === 'new' ? null : editing} onDone={() => setEditing(null)} />}

      {pending.length > 0 && (
        <Group title={`Proposed: waiting for you (${pending.length})`} action={<button className="btn" onClick={approveAll}>Approve all valid</button>}>
          {pending.map((r) => (
            <RuleRow key={r.id} r={r}>
              {r.type === 'unsupported'
                ? <span className="text-[11px] text-[#8a6d00]">can't be used by the solver</span>
                : <button className="btn-primary" disabled={!!r.problems.length} onClick={() => setStatus(r.id, 'approved')}>Approve</button>}
              <button className="btn" onClick={() => setStatus(r.id, 'rejected')}>Reject</button>
              <button className="btn-link" onClick={() => setEditing(r)}>Edit</button>
            </RuleRow>
          ))}
        </Group>
      )}
      <Group title={`Approved: used by the solver (${approved.length})`}>
        {approved.length === 0 && <div className="py-2 text-muted">No approved rules yet. Read the notes or add a rule by hand.</div>}
        {approved.map((r) => (
          <RuleRow key={r.id} r={r}>
            <button className="btn-link" onClick={() => setEditing(r)}>Edit</button>
            <button className="btn-link" onClick={() => setStatus(r.id, 'pending')}>Unapprove</button>
            <button className="btn-link text-brand" onClick={() => drop(r)}>Delete</button>
          </RuleRow>
        ))}
      </Group>
      {off.length > 0 && (
        <Group title={`Rejected or dropped (${off.length})`} collapsed>
          {off.map((r) => (
            <RuleRow key={r.id} r={r} faded>
              <span className="text-muted">{r.status === 'dropped' ? 'dropped to fix a conflict' : 'rejected'}</span>
              <button className="btn-link" onClick={() => setStatus(r.id, 'pending')}>Restore</button>
            </RuleRow>
          ))}
        </Group>
      )}
      {ws.checker_rejected.length > 0 && (
        <Group title={`Stopped by the input check (${ws.checker_rejected.length})`} collapsed>
          {ws.checker_rejected.map((x, i) => (
            <div key={i} className="border-t border-line py-1">
              <Source text={x.source} />
              <div className="text-brand">{x.errors.join('; ')}</div>
            </div>
          ))}
        </Group>
      )}
      {(ws.groups_report?.length ?? 0) > 0 && (
        <Group title="Take-together import: notes" collapsed>
          {(ws.groups_report ?? []).map((x, i) => <div key={i} className="border-t border-line py-1">{x}</div>)}
        </Group>
      )}
      {ws.ignored.length > 0 && (
        <Group title={`Ignored by the agent (${ws.ignored.length})`} collapsed>
          {ws.ignored.map((x, i) => <div key={i} className="border-t border-line py-1"><q>{x.note}</q> <span className="text-muted">({x.why})</span></div>)}
        </Group>
      )}
    </div>
  )
}

function Group({ title, action, collapsed, children }: { title: string; action?: React.ReactNode; collapsed?: boolean; children: React.ReactNode }) {
  const [open, setOpen] = useState(!collapsed)
  return (
    <div className="border-b border-line px-3 py-2 last:border-b-0">
      <div className="flex items-center justify-between">
        <button className="text-[12px] font-semibold text-ink" onClick={() => setOpen(!open)}>{open ? '▾' : '▸'} {title}</button>
        {action}
      </div>
      {open && <div className="mt-1">{children}</div>}
    </div>
  )
}

function RuleRow({ r, faded, children }: { r: Rule; faded?: boolean; children: React.ReactNode }) {
  return (
    <div className={`flex items-start gap-3 border-t border-line py-1.5 ${faded ? 'opacity-60' : ''}`}>
      <span className="mt-0.5 w-9 shrink-0 font-semibold text-muted">{r.id}</span>
      <div className="min-w-0 flex-1">
        <div className={r.type === 'unsupported' ? 'text-[#8a6d00]' : 'text-ink'}>
          {r.text}
          {!r.hard && <span className="ml-1 rounded-[2px] bg-[#e8f2fb] px-1 text-[10px] text-link">preference</span>}
          {r.origin === 'import' && <span className="ml-1 rounded-[2px] bg-[#e6f4ea] px-1 text-[10px] text-[#1d6b2f]">student groups</span>}
          {r.origin === 'form' && <span className="ml-1 rounded-[2px] bg-strip px-1 text-[10px] text-muted">by hand</span>}
          <ScopeToggle r={r} />
        </div>
        <Source text={r.source} />
        {r.problems.map((p) => <div key={p} className="text-[11px] text-brand">⚠ no longer fits the offering: {p}</div>)}
      </div>
      <div className="flex shrink-0 items-center gap-2">{children}</div>
    </div>
  )
}

/** "permanent" (copied to the next term) or "this term" (not copied); click to change. */
function ScopeToggle({ r }: { r: Rule }) {
  const change = useChange()
  const permanent = r.scope === 'permanent'
  const next = permanent ? 'this_term' : 'permanent'
  return (
    <button className={`ml-1 rounded-[2px] px-1 text-[10px] ${permanent ? 'bg-[#efe8fb] text-[#5b3c96]' : 'bg-strip text-muted'}`}
      title={permanent ? 'Copied to the next term. Click: this term only' : 'This term only. Click: copy to the next term too'}
      disabled={change.isPending}
      onClick={() => change.mutate(() => api.PUT('/api/db/rules/{rule_id}/scope', { params: { path: { rule_id: r.id } }, body: { scope: next } }))}>
      {permanent ? 'permanent' : 'this term'}
    </button>
  )
}

// ------------------------------------------------------------------ hand-made rule form

const TYPES: Record<string, string> = {
  instructor_days: 'Professor teaches only on certain days',
  instructor_time_window: 'Professor teaches only within certain hours',
  course_days: 'Course meets only on certain days',
  component_time_window: 'Lectures / labs only within certain hours',
  no_clash_group: 'Courses students must be able to take together',
  clash_exception: 'Two courses or sections MAY clash',
}

function RuleForm({ ws, rule, onDone }: { ws: Workspace; rule: Rule | null; onDone: () => void }) {
  const change = useChange()
  const [type, setType] = useState(rule?.type && rule.type in TYPES ? rule.type : 'instructor_days')
  const [hard, setHard] = useState(rule?.hard ?? true)
  const [weight, setWeight] = useState(rule?.weight ?? 3)
  const [p, setP] = useState<Record<string, unknown>>(rule?.params ?? {})
  const [source, setSource] = useState(rule?.source ?? '')
  const set = (k: string, v: unknown) => setP((o) => { const n = { ...o }; if (v === '' || v == null || (Array.isArray(v) && !v.length)) delete n[k]; else n[k] = v; return n })
  const str = (k: string) => (p[k] as string) ?? ''
  const courses = ws.courses.map((c) => c.id)
  const hardOnly = type === 'no_clash_group' || type === 'clash_exception'

  const submit = () => {
    const body = { type, hard: hardOnly || hard, weight: hardOnly || hard ? null : weight, params: p, source: source || null }
    change.mutate(() => rule ? api.PUT('/api/rules/{rid}', { params: { path: { rid: rule.id } }, body }) : api.POST('/api/rules', { body }),
      { onSuccess: onDone })
  }
  const patterns = (
    <Field label="Days">
      <input className="field w-48" placeholder="e.g. TR   or   MWF, TR" value={((p.allowed_patterns as string[]) ?? []).join(', ')}
        onChange={(e) => set('allowed_patterns', e.target.value.toUpperCase().split(/[\s,]+/).filter(Boolean))} />
    </Field>
  )
  const window = (
    <>
      <Field label="Start at or after"><input type="time" className="field" value={str('earliest')} onChange={(e) => set('earliest', e.target.value)} /></Field>
      <Field label="End by"><input type="time" className="field" value={str('latest')} onChange={(e) => set('latest', e.target.value)} /></Field>
    </>
  )
  const select = (k: string, opts: string[], blank = '— choose —') => (
    <select className="field" value={str(k)} onChange={(e) => set(k, e.target.value)}>
      <option value="">{blank}</option>{opts.map((o) => <option key={o}>{o}</option>)}
    </select>
  )

  return (
    <div className="border-b border-line bg-strip px-3 py-2">
      <div className="mb-2 font-semibold text-ink">{rule ? `Edit rule ${rule.id}` : 'New rule'}</div>
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Kind of rule">
          <select className="field" value={type} onChange={(e) => { setType(e.target.value); setP({}) }}>
            {Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </Field>
        {(type === 'instructor_days' || type === 'instructor_time_window') && <Field label="Professor">{select('instructor_id', ws.instructors)}</Field>}
        {type === 'course_days' && <Field label="Course">{select('course_id', courses)}</Field>}
        {type === 'component_time_window' && <>
          <Field label="Component">{select('component', ['lecture', 'lab', 'recitation', 'in-lecture lab'])}</Field>
          <Field label="Only course (optional)">{select('course_id', courses, 'all courses')}</Field>
        </>}
        {(type === 'instructor_days' || type === 'course_days') && patterns}
        {type.endsWith('time_window') && window}
        {type === 'instructor_time_window' && <Field label="Only on (optional)"><input className="field w-20" placeholder="e.g. F" value={str('days')} onChange={(e) => set('days', e.target.value.toUpperCase())} /></Field>}
        {type === 'clash_exception' && <>
          <Field label="Course or section A">{select('a', [...courses, ...ws.courses.flatMap((c) => c.sections.map((s) => s.id))])}</Field>
          <Field label="Course or section B">{select('b', [...courses, ...ws.courses.flatMap((c) => c.sections.map((s) => s.id))])}</Field>
          <Field label="Reason"><input className="field w-48" value={str('reason')} onChange={(e) => set('reason', e.target.value)} /></Field>
        </>}
        {type === 'no_clash_group' && <>
          <Field label="Group name (optional)"><input className="field w-24" value={str('cohort_id')} onChange={(e) => set('cohort_id', e.target.value)} /></Field>
          <Field label="Guarantee">{select('mode', ['every_section', 'at_least_one'], 'every_section (default)')}</Field>
        </>}
      </div>
      {type === 'no_clash_group' && (
        <div className="mt-2 flex flex-wrap gap-2">
          {courses.map((c) => {
            const list = (p.course_ids as string[]) ?? []
            return <label key={c} className="flex items-center gap-1"><input type="checkbox" checked={list.includes(c)}
              onChange={(e) => set('course_ids', e.target.checked ? [...list, c] : list.filter((x) => x !== c))} />{c}</label>
          })}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-end gap-3">
        <Field label="Strength">
          <select className="field" value={hardOnly || hard ? 'hard' : 'soft'} disabled={hardOnly} onChange={(e) => setHard(e.target.value === 'hard')}>
            <option value="hard">Must (hard rule)</option><option value="soft">Preference</option>
          </select>
        </Field>
        {!hardOnly && !hard && <Field label="Weight (1 = slight, 5 = strong)">
          <select className="field" value={weight} onChange={(e) => setWeight(Number(e.target.value))}>{[1, 2, 3, 4, 5].map((w) => <option key={w}>{w}</option>)}</select>
        </Field>}
        <Field label="Where it came from (note)"><input className="field w-64" placeholder="e.g. chair's email, 3 Nov" value={source} onChange={(e) => setSource(e.target.value)} /></Field>
        <button className="btn-primary" onClick={submit} disabled={change.isPending}>{rule ? 'Save changes' : 'Add rule'}</button>
        <button className="btn" onClick={onDone}>Cancel</button>
      </div>
      {change.isError && <div className="mt-2 text-brand">The input check refused this rule: {change.error.message}</div>}
    </div>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="flex flex-col gap-0.5 text-[11px] text-muted">{label}{children}</label>
}
