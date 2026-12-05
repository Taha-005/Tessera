import { useState } from 'react'
import { api, type Workspace } from '../api/client'
import { useAssistant, useChange, useDraft } from '../state'
import { QuestionLine } from './Question'
import { ImportFileButton } from './Upload'

type Slot = { days: string; start: string; end: string }
type Fields = {
  days?: string[]; slots?: Slot[]
  blocked?: Slot[]
  preference?: { kind: string; days?: string[]; weight?: number }; max_load?: number
  counts?: Record<string, { exact?: number; max?: number; max_students?: number }>
  max_students?: number; rank?: string; employment?: string
}
type Other = { text: string; rule_id?: string | null; rule_note?: string }
type Card = { notes: string; status: string; error?: string | null; fields: Fields & { can_teach?: string[] }; from: Record<string, string>
  questions?: string[]; other?: Other[]; read_notes?: string; answers?: { question: string; answer: string; at?: string; dismissed?: boolean; hidden?: boolean }[]
  history?: { text: string; at?: string | null }[]; stale?: string[]; trace?: { text: string; to: string }[]; other_notes?: Other[]
  faculty_check?: Record<string, { card_value: string; faculty_value: string; card_at?: string | null; faculty_at?: string | null }> }

const EMPTY: Card = { notes: '', status: 'idle', fields: {}, from: {} }

/** One card per professor: notes (main input) + fields. Hand edits apply at once, no LLM call. */
export function ProfessorsTab({ ws }: { ws: Workspace }) {
  const [filter, setFilter] = useState('')
  const cards = (ws.cards ?? {}) as Record<string, Card>
  const people = ws.professors.filter((p) => !filter || p.name.toLowerCase().includes(filter.toLowerCase()))
  const change = useChange()
  const checks = (ws.card_checks ?? {}) as Record<string, string[]>
  const all = Object.entries(cards)
  const reading = all.filter(([, c]) => c.status === 'reading').length
  const fresh = all.filter(([, c]) => c.notes?.trim() && c.read_notes !== c.notes && c.status !== 'reading').length
  const needs = all.filter(([n, c]) => ['needs', 'failed'].includes(c.status) || checks[n]?.length || Object.keys(c.faculty_check ?? {}).length)
    .concat(Object.keys(checks).filter((n) => !cards[n]).map((n) => [n, EMPTY] as [string, Card]))
  const unclear = ((ws.paste_report as { unclear?: { text: string; question: string }[] } | null)?.unclear) ?? []
  const ready = all.filter(([n, c]) => c.status === 'done' && !checks[n]?.length && Object.values(c.from).includes('notes'))
  return (
    <div>
      <div className="panel mb-2 flex flex-wrap items-center gap-3 px-3 py-2">
        <b className="text-[13px] text-ink">Professors · {ws.professors.length}</b>
        <input className="field w-48" placeholder="Find a professor…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <ImportFileButton label="Import a faculty list (any Excel/CSV)" />
        <button className="btn-primary" disabled={!fresh || change.isPending} onClick={() => change.mutate(() => api.POST('/api/cards/read-all'))}>
          {reading ? `Reading ${reading} card(s)…` : `Read all${fresh ? ` (${fresh} new)` : ''}`}
        </button>
        <span className="text-[11px] text-muted">Write notes on any cards, then Read all: the agent fills the fields in the background; you keep working. Fields you set by hand apply at once.</span>
      </div>
      <PasteBox ws={ws} />
      {(needs.length > 0 || ready.length > 0 || unclear.length > 0) && (
        <div className="panel mb-2">
          <div className="panel-head">Review
            {ready.length > 0 && <button className="btn-primary" onClick={() => change.mutate(() => api.POST('/api/cards/approve-ready'))}>Approve all ready ({ready.length})</button>}
          </div>
          {(needs.length > 0 || unclear.length > 0) && <div className="border-b border-line px-3 py-2">
            <div className="mb-1 font-semibold text-[#b35c00]">Needs you ({needs.length + unclear.length})</div>
            {unclear.map((u) => (
              <div key={u.text} className="border-t border-line py-1">
                <b className="text-ink">Pasted text</b> “{u.text}”<div>❓ {u.question} Not added to any card: write it on the right card by hand.</div>
              </div>
            ))}
            {needs.map(([n, c]) => (
              <div key={n} className="border-t border-line py-1">
                <b className="text-ink">{n}</b>{' '}
                {c.status === 'failed' && <span className="text-brand">could not be read: {c.error} </span>}
                {(c.questions ?? []).map((q) => <CardQuestion key={q} name={n} q={q} />)}
                {(c.other ?? []).map((o) => <div key={o.text} className="text-muted">other note: “{o.text}”{o.rule_id ? <> → proposed rule <b>{o.rule_id}</b> (Rules tab)</> : ' (comment for people)'}{o.rule_note ? ` — ${o.rule_note}` : ''}</div>)}
                {(c.stale ?? []).map((k) => (
                  <div key={k} className="text-[#b35c00]">⚠ {k}: not in current notes — keep or remove?{' '}
                    <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/cards/{name}/stale' as never, { params: { path: { name: n } }, body: { field: k, keep: true } } as never))}>keep</button>{' '}
                    <button className="btn-link text-brand" onClick={() => change.mutate(() => api.POST('/api/cards/{name}/stale' as never, { params: { path: { name: n } }, body: { field: k, keep: false } } as never))}>remove</button></div>))}
                {Object.entries(c.faculty_check ?? {}).map(([k, f]) => (
                  <div key={k} className="text-[#b35c00]">⚑ {k}: the faculty list says <b>{f.faculty_value}</b>, the card (newer) says <b>{f.card_value}</b>. Keep{' '}
                    <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/db/workspace/cards/{name}/keep', { params: { path: { name: n } }, body: { field: k, keep: 'faculty' } }))}>{f.faculty_value} (faculty list)</button>{' or '}
                    <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/db/workspace/cards/{name}/keep', { params: { path: { name: n } }, body: { field: k, keep: 'card' } }))}>{f.card_value} (card; updates the faculty record)</button></div>))}
                {(c.trace ?? []).filter((t) => t.to === 'not placed').map((t) => <div key={t.text} className="text-brand">⚠ not placed by the reader: “{t.text}” (add it to a field or rule by hand)</div>)}
                {(checks[n] ?? []).map((x) => <div key={x} className="text-[#b35c00]">⚠ {x}</div>)}
              </div>
            ))}
          </div>}
          {ready.length > 0 && <div className="px-3 py-2">
            <div className="mb-1 font-semibold text-[#1d6b2f]">Ready ({ready.length})</div>
            <div className="text-muted">{ready.map(([n]) => n).join(', ')}</div>
          </div>}
        </div>
      )}
      <div className="grid grid-cols-1 gap-2 2xl:grid-cols-2">
        {people.map((p) => <ProfCard key={p.name} ws={ws} name={p.name} rank={p.rank ?? null} employment={p.employment ?? null} card={cards[p.name] ?? EMPTY} />)}
      </div>
    </div>
  )
}

function Status({ s }: { s: string }) {
  const map: Record<string, [string, string]> = {
    reading: ['reading…', 'text-link'], done: ['done', 'text-[#1d6b2f]'], needs: ['needs you', 'text-[#b35c00]'], failed: ['failed', 'text-brand'],
  }
  const v = map[s]
  return v ? <span className={v[1]}>{v[0]}</span> : null
}

function Tag({ src }: { src?: string }) {
  if (!src) return null
  const [txt, cls] = src === 'notes' ? ['from notes', 'bg-[#fff1e0] text-[#b35c00]'] : src === 'approved' ? ['approved', 'bg-[#e6f4ea] text-[#1d6b2f]'] : ['edited by hand', 'bg-strip text-muted']
  return <span className={`ml-1 rounded-[2px] px-1 text-[10px] ${cls}`}>{txt}</span>
}

const RANKS = ['Chairperson', 'Professor', 'Associate Professor', 'Assistant Professor', 'Lecturer', 'Instructor', 'Other']

function ProfCard({ ws, name, rank, employment, card }: { ws: Workspace; name: string; rank: string | null; employment: string | null; card: Card }) {
  const change = useChange()
  const f = card.fields
  const assistant = useAssistant()
  const autosave = useChange(`card-notes:${name}`)
  const draft = useDraft(card.notes, (n, done) => autosave.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body: { notes: n } }), { onSettled: done }))
  const set = (fields: Fields) => change.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body: { fields } }))
  const teaches = ws.courses.filter((c) => c.pool?.includes(name)).map((c) => c.id)
  const setTeach = (list: string[]) => change.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body: { can_teach: list } }))
  const [addCourse, setAddCourse] = useState('')
  const who = (body: { rank?: string; employment?: 'Full-time' | 'Part-time' | '' }) => change.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body }))
  const daysValue = f.days ? f.days.join(',') : ''
  const decide = (field: string) => card.from[field] === 'notes' && card.status !== 'reading'
    ? (ok: boolean) => change.mutate(() => api.POST(`/api/cards/{name}/${ok ? 'approve' : 'reject'}-field` as never, { params: { path: { name } }, body: { field } } as never))
    : undefined
  const history = card.history ?? []
  const [earlier, setEarlier] = useState(false)
  const shownHistory = earlier ? history : history.slice(-1)

  return (
    <div className="panel">
      <div className="panel-head">
        <span className="flex items-center gap-1"><NameEdit name={name} />
          <select className="field h-6 font-normal" aria-label={`${name} rank`} value={rank ?? ''} onChange={(e) => who({ rank: e.target.value })}>
            <option value="">rank unknown</option>
            {[...RANKS, ...(rank && !RANKS.includes(rank) ? [rank] : [])].map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
          <select className="field h-6 font-normal" aria-label={`${name} employment`} value={employment ?? ''} onChange={(e) => who({ employment: e.target.value as 'Full-time' | 'Part-time' | '' })}>
            <option value="">full/part-time?</option><option value="Full-time">Full-time</option><option value="Part-time">Part-time</option>
          </select>
          {(['rank', 'employment'] as const).filter((k) => f[k] && card.from[k] === 'notes').map((k) => (
            <span key={k} className="inline-flex items-center gap-1 whitespace-nowrap text-[11px] font-normal text-[#8a6d00]">proposed {k}: <b>{f[k]}</b>
              <Decide on={decide(k)} /></span>))}
          {employment === 'Full-time' && <TargetLoad name={name} ws={ws} />}</span>
        <span className="flex items-center gap-2 text-[11px] font-normal">
          <Status s={card.status} />
          {card.status === 'failed' && <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/cards/{name}/read', { params: { path: { name } } }))}>retry</button>}
          <button className="btn-link" onClick={() => assistant.show(name)}>ask the assistant</button>
          {Object.values(card.from).includes('notes') && card.status !== 'reading' && <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/cards/{name}/approve', { params: { path: { name } } }))}>approve</button>}
        </span>
      </div>
      <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-3 p-3">
        <div>
          {(history.length > 0 || (card.answers ?? []).length > 0) && <div className="mb-1 max-h-28 overflow-auto rounded-[2px] border border-line bg-strip px-2 py-1 text-[11px]">
            {history.length > 1 && <button className="btn-link text-[11px]" onClick={() => setEarlier(!earlier)}>{earlier ? 'hide earlier' : `show earlier (${history.length - 1})`}</button>}
            {shownHistory.map((h, i) => <div key={i}><span className="text-muted">{h.at ? h.at.slice(0, 10) : 'earlier'}:</span> {h.text}</div>)}
            {(card.answers ?? []).map((a, i) => <div key={`a${i}`} className="text-muted">Q: {a.question} → {a.dismissed ? <i>dismissed</i> : <b className="text-ink">A: {a.answer}</b>}</div>)}
          </div>}
          {(card.trace ?? []).length > 0 && <details className="mb-1 text-[11px]"><summary className="cursor-pointer text-link">Where each sentence went ({(card.trace ?? []).length})</summary>
            {(card.trace ?? []).map((t, i) => <div key={i} className={t.to === 'not placed' ? 'text-brand' : ''}>“{t.text}” → {t.to}</div>)}</details>}
          {(card.other_notes ?? []).length > 0 && <div className="mb-1 text-[11px]"><span className="text-muted">Other notes:</span> {(card.other_notes ?? []).map((o) => o.text + (o.rule_id ? ` (rule ${o.rule_id})` : '')).join(' · ')}</div>}
          <div className="mb-0.5 text-[11px] text-muted">{(card.history ?? []).length ? 'Add a note (kept under the earlier ones, with the date)' : 'Notes (an email, a message, your own words)'}</div>
          <textarea id={notesId(name)} rows={2} className="field min-h-[44px] w-full resize-none overflow-hidden py-1 leading-5" placeholder="e.g. only TR, not before 10, prefers mornings, max 3 sections"
            {...draft.bind} ref={grow} onInput={(e) => grow(e.currentTarget)} />
          <div className="mt-1 text-[11px] text-muted">Can teach</div>
          <div className="flex flex-wrap gap-1">
            {teaches.map((cid) => (
              <span key={cid} className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-[2px] border border-line px-1.5 py-0.5">
                <span className="font-semibold text-ink">{cid}</span>
                {(['max', 'max_students'] as const).map((k) => <CountBox key={k} name={name} cid={cid} k={k} f={f} set={set} />)}
                <button className="btn-link text-brand" aria-label={`${name} no longer teaches ${cid}`} onClick={() => setTeach(teaches.filter((x) => x !== cid))}>✕</button>
              </span>
            ))}
            <input className="field h-6 w-24" list="all-courses" placeholder="+ course" value={addCourse} onChange={(e) => setAddCourse(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && ws.courses.some((c) => c.id === addCourse.trim())) { setTeach([...teaches, addCourse.trim()]); setAddCourse('') } }} />
            <datalist id="all-courses">{ws.courses.map((c) => <option key={c.id} value={c.id} />)}</datalist>
          </div>
          {(f.can_teach ?? []).filter((x) => !teaches.includes(x)).length > 0 &&
            <div className="text-[11px] text-[#b35c00]">From notes, waiting for approval: also {(f.can_teach ?? []).filter((x) => !teaches.includes(x)).join(', ')} <Decide on={decide('can_teach')} /></div>}
          {teaches.length === 0 && !(f.can_teach ?? []).length && <div className="text-[11px] text-[#b35c00]">Nothing to teach yet.</div>}
          {(card.questions ?? []).map((q) => <CardQuestion key={q} name={name} q={q} />)}
          {(card.answers ?? []).filter((a) => !a.hidden).map((a, i) => (
            <QuestionLine key={`a${i}`} question={a.question} answer={a.answer} status={a.dismissed ? 'dismissed' : 'answered'}
              hide={() => () => api.POST('/api/cards/{name}/hide-answer', { params: { path: { name } }, body: { question: a.question } })} />))}
        </div>
        <div className="flex flex-col gap-1.5 text-[12px]">
          <Row label="Days" tag={card.from.days} decide={decide('days')}>
            <select className="field" value={['', 'MWF', 'TR', 'MW', 'MTWR'].includes(daysValue) ? daysValue : 'custom'}
              onChange={(e) => set({ days: e.target.value ? e.target.value.split(',') : undefined })}>
              <option value="">any</option><option value="MWF">MWF only</option><option value="TR">TR only</option>
              <option value="MW">MW only</option><option value="MTWR">not Friday</option>
              {!['', 'MWF', 'TR', 'MW', 'MTWR'].includes(daysValue) && <option value="custom">{daysValue}</option>}
            </select>
          </Row>
          <Row label="Available slots" tag={card.from.slots} decide={decide('slots')}>
            <div className="flex flex-col gap-0.5">
              {(f.slots ?? []).map((b, i) => (
                <span key={i}>{b.days} {b.start}–{b.end} <button className="btn-link text-brand" aria-label={`remove slot ${b.days} ${b.start}`} onClick={() => set({ slots: (f.slots ?? []).filter((_, j) => j !== i) })}>✕</button></span>
              ))}
              {!(f.slots ?? []).length && <span className="text-[11px] text-muted">none: available any time</span>}
              <SlotAdd label="+ add slot" onAdd={(b) => set({ slots: [...(f.slots ?? []), b] })} />
            </div>
          </Row>
          <Row label="Blocked" tag={card.from.blocked} decide={decide('blocked')}>
            <div className="flex flex-col gap-0.5">
              <span className="text-[11px] text-muted">times they can't teach, e.g. a committee meeting</span>
              {(f.blocked ?? []).map((b, i) => (
                <span key={i}>{b.days} {b.start}–{b.end} <button className="btn-link text-brand" onClick={() => set({ blocked: (f.blocked ?? []).filter((_, j) => j !== i) })}>✕</button></span>
              ))}
              <SlotAdd label="+ block" onAdd={(b) => set({ blocked: [...(f.blocked ?? []), b] })} />
            </div>
          </Row>
          <Row label="Preference" tag={card.from.preference} decide={decide('preference')}>
            {/* "days" preferences (prefers TR / MWF, e.g. set by the assistant) show as their own options */}
            <select className="field" value={prefValue(f.preference)} onChange={(e) => set({ preference: prefFrom(e.target.value, f.preference?.weight ?? 3) })}>
              <option value="">none</option><option value="mornings">mornings</option><option value="afternoons">afternoons</option>
              <option value="days:TR">TR days</option><option value="days:MWF">MWF days</option>
              {!['', 'mornings', 'afternoons', 'days:TR', 'days:MWF'].includes(prefValue(f.preference)) && <option value={prefValue(f.preference)}>{prefValue(f.preference).replace('days:', '')} days</option>}
            </select>
            {f.preference && <select className="field" value={f.preference.weight ?? 3} title="how strongly (1 slight – 5 strong)"
              onChange={(e) => set({ preference: { ...f.preference!, weight: Number(e.target.value) } })}>
              {[1, 2, 3, 4, 5].map((w) => <option key={w} value={w}>strength {w}</option>)}
            </select>}
          </Row>
          <Row label="Max load" tag={card.from.max_load}>
            <input type="number" min={0} className="field w-16" defaultValue={f.max_load ?? ''} key={f.max_load ?? 'none'}
              onBlur={(e) => set({ max_load: e.target.value === '' ? undefined : Number(e.target.value) })} />
            <span className="text-[11px] text-muted">classes</span>
            <Decide on={decide('max_load')} />
          </Row>
          <Row label="Max students per section (all courses)">
            <input title="Applies to every course they teach, including courses added later, unless a course has its own number" className="field w-14" inputMode="numeric" aria-label={`${name} max students all courses`}
              defaultValue={f.max_students ?? ''} key={`ms${f.max_students ?? ''}`}
              onBlur={(e) => { const v = e.target.value.trim(); if (v !== String(f.max_students ?? '')) set({ max_students: v ? Number(v) : null } as unknown as Fields) }} />
            <Tag src={card.from.max_students} /><Decide on={decide('max_students')} />
          </Row>
        </div>
      </div>
      <CardRules ws={ws} name={name} />
      {(change.error ?? autosave.error) && <div className="border-t border-line bg-[#fff4f4] px-3 py-1 text-brand">{(change.error ?? autosave.error)?.message}</div>}
    </div>
  )
}

/** The name, with a rename box. Renaming moves the card, sections, can-teach lists, rules and timetables. */
function NameEdit({ name }: { name: string }) {
  const change = useChange()
  const [text, setText] = useState<string | null>(null)
  const save = () => {
    const v = (text ?? '').trim()
    if (!v || v === name) { setText(null); return }
    change.mutate(() => api.POST('/api/professors/rename', { body: { old: name, new: v } }), { onSuccess: () => setText(null) })
  }
  if (text === null) {
    return <span className="flex items-center gap-1">{name}
      <button className="btn-link text-[11px] font-normal" aria-label={`Rename ${name}`} title="Rename this professor everywhere" onClick={() => setText(name)}>✎</button></span>
  }
  return (
    <span className="flex items-center gap-1 font-normal">
      <input className="field h-6 w-36" autoFocus aria-label={`New name for ${name}`} value={text} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter') save(); if (e.key === 'Escape') setText(null) }} />
      <button className="btn-primary h-6" disabled={change.isPending} onClick={save}>Save</button>
      <button className="btn h-6" onClick={() => setText(null)}>Cancel</button>
      {change.error && <span className="text-[11px] text-brand">{change.error.message}</span>}
    </span>
  )
}

type RuleRow = { id: string; text: string; status: string; hard?: boolean; origin?: string | null; params: Record<string, unknown>; fits_card?: boolean }

/** Rules about this professor made on the Rules tab or by the assistant (the card's own fields are above). */
function CardRules({ ws, name }: { ws: Workspace; name: string }) {
  const change = useChange()
  const mine = (ws.rules as unknown as RuleRow[]).filter((r) => r.params?.instructor_id === name && r.origin !== 'card' && ['approved', 'pending'].includes(r.status))
  if (!mine.length) return null
  return (
    <div className="border-t border-line px-3 py-2 text-[12px]">
      <div className="mb-0.5 text-[11px] text-muted">Rules about {name} (change or remove them on the Rules tab)</div>
      {mine.map((r) => (
        <div key={r.id}><b className="text-ink">{r.id}</b> {r.text}
          {r.hard === false && <span className="ml-1 rounded-[2px] bg-[#e8f2fb] px-1 text-[10px] text-link">preference</span>}
          {r.status === 'pending' && <span className="ml-1 rounded-[2px] bg-[#fff1e0] px-1 text-[10px] text-[#b35c00]">proposed, not used until approved</span>}
          {r.fits_card && <button className="btn-link ml-2 text-[11px]" disabled={change.isPending} title="Put this in the card's fields above and remove the separate rule"
            onClick={() => change.mutate(() => api.POST('/api/cards/{name}/move-rule', { params: { path: { name } }, body: { rule_id: r.id } }))}>move to card</button>}
        </div>
      ))}
      {mine.filter((r) => r.fits_card).length > 1 && <button className="btn-link text-[11px]" disabled={change.isPending}
        onClick={async () => { for (const r of mine.filter((x) => x.fits_card)) await change.mutateAsync(() => api.POST('/api/cards/{name}/move-rule', { params: { path: { name } }, body: { rule_id: r.id } })) }}>move all to card</button>}
      {change.error && <div className="text-[11px] text-brand">{change.error.message}</div>}
    </div>
  )
}

type Pref = { kind: string; days?: string[]; weight?: number }
function prefValue(p?: Pref): string {
  if (!p) return ''
  return p.kind === 'days' ? `days:${(p.days ?? []).join(',')}` : p.kind
}
function prefFrom(v: string, weight: number): Pref | undefined {
  if (!v) return undefined
  return v.startsWith('days:') ? { kind: 'days', days: v.slice(5).split(','), weight } : { kind: v, weight }
}

function Row({ label, tag, decide, children }: { label: string; tag?: string; decide?: (ok: boolean) => void; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-28 shrink-0 text-[11px] text-muted">{label}<Tag src={tag} /></span>
      <div className="flex flex-wrap items-center gap-1">{children}<Decide on={decide} /></div>
    </div>
  )
}

/** Small Approve / Reject buttons next to a value proposed from the notes. */
function Decide({ on }: { on?: (ok: boolean) => void }) {
  if (!on) return null
  return (
    <span className="inline-flex gap-1">
      <button className="h-5 rounded-[2px] border border-[#1d6b2f] bg-[#e6f4ea] px-1.5 text-[10px] font-semibold text-[#1d6b2f]" onClick={() => on(true)}>Approve</button>
      <button className="h-5 rounded-[2px] border border-brand/50 bg-white px-1.5 text-[10px] font-semibold text-brand" onClick={() => on(false)}>Reject</button>
    </span>
  )
}

function grow(el: HTMLTextAreaElement | null) {
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight + 2}px`
}

/** One can-teach number. Max students without its own number shows the card default as "40 · default". */
function CountBox({ name, cid, k, f, set }: { name: string; cid: string; k: 'max' | 'max_students'; f: Fields; set: (x: Fields) => void }) {
  const cur = f.counts?.[cid] ?? {}
  const own = k === 'max' ? (cur.max ?? cur.exact) : cur.max_students
  const fallback = k === 'max_students' && own == null ? f.max_students : undefined
  const [editing, setEditing] = useState(false)
  const label = k === 'max' ? 'max sections' : 'max students'
  return (
    <label className="inline-flex items-center gap-1 text-[10px] text-muted">{label}
      {fallback != null && !editing
        ? <button className="text-[11px] text-ink hover:underline" title="the card default: click to give this course its own number" onClick={() => setEditing(true)}>{fallback} · default</button>
        : <input className="h-5 w-10 rounded-[2px] border border-line text-center text-[11px]" inputMode="numeric" autoFocus={editing} aria-label={`${name} ${cid} ${label}`}
            title={k === 'max' ? 'at most this many sections of this course (empty = no limit)' : 'at most this many students in each of their sections (smaller sections; the course may need more)'}
            defaultValue={own ?? ''} key={`${k}${own ?? ''}`}
            onBlur={(e) => {
              setEditing(false)
              const v = e.target.value.trim()
              if (String(own ?? '') === v) return
              const next = { ...cur }
              if (k === 'max') { delete next.exact; delete next.max }
              if (v) next[k] = Number(v); else delete next[k]
              const counts = { ...(f.counts ?? {}) }
              if (Object.keys(next).length) counts[cid] = next; else delete counts[cid]
              set({ counts })
            }} />}
    </label>
  )
}

function SlotAdd({ label, onAdd }: { label: string; onAdd: (b: Slot) => void }) {
  const [d, setD] = useState('')
  const [a, setA] = useState('')
  const [b, setB] = useState('')
  return (
    <span className="flex flex-wrap items-center gap-1">
      <input className="field h-6 w-12 px-1" placeholder="days" value={d} onChange={(e) => setD(e.target.value.toUpperCase())} />
      <input type="time" className="field h-6 w-[92px] px-1" value={a} onChange={(e) => setA(e.target.value)} />
      <input type="time" className="field h-6 w-[92px] px-1" value={b} onChange={(e) => setB(e.target.value)} />
      <button className="btn h-6" disabled={!d || !a || !b || a >= b} onClick={() => { onAdd({ days: d, start: a, end: b }); setD(''); setA(''); setB('') }}>{label}</button>
    </span>
  )
}

/** Paste one text about many professors: code splits it into the cards (no LLM), then Read all. */
function PasteBox({ ws }: { ws: Workspace }) {
  const change = useChange()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const rep = ws.paste_report as { cards: Record<string, number>; general: string[]; unclear: unknown[] } | null
  return (
    <div className="panel mb-2">
      <button className="w-full px-3 py-2 text-left font-semibold text-ink" onClick={() => setOpen(!open)}>
        {open ? '▾' : '▸'} Paste one text about many professors (an email, minutes of a meeting…)
      </button>
      {open && (
        <div className="border-t border-line p-3">
          <textarea className="field h-32 w-full resize-y py-1 leading-5" value={text} onChange={(e) => setText(e.target.value)}
            placeholder="e.g. Nassar can only come TR. He also wants at most 3 classes. Farah prefers afternoons…" />
          <div className="mt-1 flex items-center gap-2">
            <button className="btn-primary" disabled={!text.trim() || change.isPending}
              onClick={() => { const sent = text; change.mutate(() => api.POST('/api/cards/paste', { body: { text: sent } }), { onSuccess: () => setText((now) => (now === sent ? '' : now)) }) }}>Split into cards</button>
            <span className="text-[11px] text-muted">Each sentence goes to the professor it names (by code, nothing sent anywhere); then press Read all.</span>
          </div>
          {rep && (
            <div className="mt-2 text-[12px]">
              Last split: added to {Object.keys(rep.cards).length} card(s) ({Object.entries(rep.cards).map(([n, k]) => `${n} ${k}`).join(', ')})
              {rep.general.length > 0 && <>; {rep.general.length} sentence(s) about nobody went to the general notes (Rules tab)</>}
              {rep.unclear.length > 0 && <span className="text-[#b35c00]">; {rep.unclear.length} with an unclear name (see Review)</span>}.
            </div>
          )}
          {change.isError && <div className="text-brand">{change.error.message}</div>}
        </div>
      )}
    </div>
  )
}

const notesId = (name: string) => `card-notes-${name.replace(/\W+/g, '-')}`

/** The card's notes box, focused and in view (the note a question came from is corrected or added to there). */
function editCardNote(name: string) {
  const el = document.getElementById(notesId(name)) as HTMLTextAreaElement | null
  el?.scrollIntoView({ block: 'center' })
  el?.focus()
}

/** One of the agent's questions on a card, in the same line as on the Rules tab. Send saves the answer on the card
 * and reads the card again (fields come back "from notes" for approval); Dismiss drops it unanswered (logged). */
function CardQuestion({ name, q }: { name: string; q: string }) {
  return (
    <QuestionLine question={q} status="open" edit={() => editCardNote(name)}
      send={(answer) => () => api.POST('/api/cards/{name}/answer', { params: { path: { name } }, body: { question: q, answer } })}
      dismiss={() => () => api.POST('/api/cards/{name}/dismiss', { params: { path: { name } }, body: { question: q } })} />
  )
}

/** Full-timer's target load, given by the department. Empty = last year's load is used as a flagged estimate. */
function TargetLoad({ name, ws }: { name: string; ws: Workspace }) {
  const change = useChange()
  const p = ws.professors.find((x) => x.name === name) as { target_load?: number | null; last_load?: number } | undefined
  const given = p?.target_load
  return (
    <label className="flex items-center gap-1 whitespace-nowrap text-[11px] font-normal text-muted">target load
      <input className="field h-6 w-10" aria-label={`${name} target load`} inputMode="numeric" defaultValue={given ?? ''} key={given ?? 'none'}
        onBlur={(e) => { const v = e.target.value.trim(); if (v !== String(given ?? '')) change.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body: { target_load: v === '' ? '' : Number(v) } as never })) }} />
      {given == null && <span className="text-[#b35c00]" title="Not from the department: last year's load is used until you enter a number">estimate {p?.last_load ?? 0}, not from department</span>}
    </label>
  )
}
