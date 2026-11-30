import { useEffect, useState } from 'react'
import { api, type Workspace } from '../api/client'
import { useChange, useDebounced } from '../state'
import { UploadButton } from './Upload'

type Fields = {
  days?: string[]; not_before?: string; not_after?: string; window_days?: string
  blocked?: { days: string; start: string; end: string }[]
  preference?: { kind: string; days?: string[]; weight?: number }; max_load?: number
  counts?: Record<string, { exact?: number; max?: number }>
}
type Card = { notes: string; status: string; error?: string | null; fields: Fields & { can_teach?: string[] }; from: Record<string, string>
  questions?: string[]; other?: string[]; read_notes?: string }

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
  const needs = all.filter(([n, c]) => ['needs', 'failed'].includes(c.status) || checks[n]?.length)
  const unclear = ((ws.paste_report as { unclear?: { text: string; question: string }[] } | null)?.unclear) ?? []
  const ready = all.filter(([n, c]) => c.status === 'done' && !checks[n]?.length && Object.values(c.from).includes('notes'))
  return (
    <div>
      <div className="panel mb-2 flex flex-wrap items-center gap-3 px-3 py-2">
        <b className="text-[13px] text-ink">Professors · {ws.professors.length}</b>
        <input className="field w-48" placeholder="Find a professor…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <UploadButton label="Upload a faculty list (any Excel/CSV)" />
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
                {(c.questions ?? []).map((q) => <div key={q}>❓ {q}</div>)}
                {(c.other ?? []).map((o) => <div key={o} className="text-muted">not a field (add a rule if needed): “{o}”</div>)}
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
      <div className="grid grid-cols-1 gap-2 xl:grid-cols-2">
        {people.map((p) => <ProfCard key={p.name} ws={ws} name={p.name} rank={p.rank ?? null} card={cards[p.name] ?? EMPTY} />)}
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

function ProfCard({ ws, name, rank, card }: { ws: Workspace; name: string; rank: string | null; card: Card }) {
  const change = useChange()
  const f = card.fields
  const [notes, setNotes] = useState(card.notes)
  useEffect(() => setNotes(card.notes), [card.notes])
  const saveNotes = useDebounced((n: string) => change.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body: { notes: n } })))
  const set = (fields: Fields) => change.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body: { fields } }))
  const teaches = ws.courses.filter((c) => c.pool?.includes(name)).map((c) => c.id)
  const setTeach = (list: string[]) => change.mutate(() => api.PUT('/api/cards/{name}', { params: { path: { name } }, body: { can_teach: list } }))
  const [addCourse, setAddCourse] = useState('')
  const partTime = (rank ?? '').toLowerCase().includes('part-time')
  const daysValue = f.days ? f.days.join(',') : ''

  return (
    <div className="panel">
      <div className="panel-head">
        <span>{name} <span className="font-normal text-muted">· {rank ?? 'rank unknown'}{rank ? (partTime ? ' · part-time' : ' · full-time') : ''}</span></span>
        <span className="flex items-center gap-2 text-[11px] font-normal">
          <Status s={card.status} />
          {card.status === 'failed' && <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/cards/{name}/read', { params: { path: { name } } }))}>retry</button>}
          {Object.values(card.from).includes('notes') && card.status !== 'reading' && <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/cards/{name}/approve', { params: { path: { name } } }))}>approve</button>}
        </span>
      </div>
      <div className="grid grid-cols-[1fr_1fr] gap-3 p-3">
        <div>
          <div className="mb-0.5 text-[11px] text-muted">Notes (an email, a message, your own words)</div>
          <textarea className="field h-28 w-full resize-y py-1 leading-5" placeholder="e.g. only TR, not before 10, prefers mornings, max 3 sections"
            value={notes} onChange={(e) => { setNotes(e.target.value); saveNotes(e.target.value) }} />
          <div className="mt-1 text-[11px] text-muted">Can teach</div>
          <div className="flex flex-wrap gap-1">
            {teaches.map((cid) => (
              <span key={cid} className="inline-flex items-center gap-1 rounded-[2px] border border-line px-1.5">
                <span className="text-ink">{cid}</span>
                <input className="h-5 w-8 border border-line text-center text-[10px]" title="at most this many sections of this course (empty = no limit)"
                  placeholder="max" defaultValue={f.counts?.[cid]?.max ?? f.counts?.[cid]?.exact ?? ''}
                  onBlur={(e) => {
                    const v = e.target.value.trim()
                    const counts = { ...(f.counts ?? {}) }
                    if (v) counts[cid] = { max: Number(v) }; else delete counts[cid]
                    set({ counts })
                  }} />
                <button className="btn-link text-brand" aria-label={`${name} no longer teaches ${cid}`} onClick={() => setTeach(teaches.filter((x) => x !== cid))}>✕</button>
              </span>
            ))}
            <input className="field h-6 w-24" list="all-courses" placeholder="+ course" value={addCourse} onChange={(e) => setAddCourse(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && ws.courses.some((c) => c.id === addCourse.trim())) { setTeach([...teaches, addCourse.trim()]); setAddCourse('') } }} />
            <datalist id="all-courses">{ws.courses.map((c) => <option key={c.id} value={c.id} />)}</datalist>
          </div>
          {(f.can_teach ?? []).filter((x) => !teaches.includes(x)).length > 0 &&
            <div className="text-[11px] text-[#b35c00]">From notes, waiting for approval: also {(f.can_teach ?? []).filter((x) => !teaches.includes(x)).join(', ')}</div>}
          {teaches.length === 0 && !(f.can_teach ?? []).length && <div className="text-[11px] text-[#b35c00]">Nothing to teach yet.</div>}
          {(card.questions ?? []).map((q) => <div key={q} className="text-[11px] text-[#b35c00]">❓ {q}</div>)}
        </div>
        <div className="flex flex-col gap-1.5 text-[12px]">
          <Row label="Days" tag={card.from.days}>
            <select className="field" value={['', 'MWF', 'TR', 'MW', 'MTWR'].includes(daysValue) ? daysValue : 'custom'}
              onChange={(e) => set({ days: e.target.value ? e.target.value.split(',') : undefined })}>
              <option value="">any</option><option value="MWF">MWF only</option><option value="TR">TR only</option>
              <option value="MW">MW only</option><option value="MTWR">not Friday</option>
              {!['', 'MWF', 'TR', 'MW', 'MTWR'].includes(daysValue) && <option value="custom">{daysValue}</option>}
            </select>
          </Row>
          <Row label="Not before / after" tag={card.from.not_before}>
            <input type="time" className="field" value={f.not_before ?? ''} onChange={(e) => set({ not_before: e.target.value || undefined })} />
            <input type="time" className="field" value={f.not_after ?? ''} onChange={(e) => set({ not_after: e.target.value || undefined })} />
            <input className="field w-14" placeholder="on days" title="only on these days, e.g. F (empty = every day)" defaultValue={f.window_days ?? ''}
              onBlur={(e) => set({ window_days: e.target.value.toUpperCase() || undefined })} />
          </Row>
          <Row label="Blocked" tag={card.from.blocked}>
            <div className="flex flex-col gap-0.5">
              {(f.blocked ?? []).map((b, i) => (
                <span key={i}>{b.days} {b.start}–{b.end} <button className="btn-link text-brand" onClick={() => set({ blocked: (f.blocked ?? []).filter((_, j) => j !== i) })}>✕</button></span>
              ))}
              <BlockedAdd onAdd={(b) => set({ blocked: [...(f.blocked ?? []), b] })} />
            </div>
          </Row>
          <Row label="Preference" tag={card.from.preference}>
            <select className="field" value={f.preference?.kind ?? ''} onChange={(e) => set({ preference: e.target.value ? { kind: e.target.value, weight: f.preference?.weight ?? 3 } : undefined })}>
              <option value="">none</option><option value="mornings">mornings</option><option value="afternoons">afternoons</option>
            </select>
            {f.preference && <select className="field" value={f.preference.weight ?? 3} title="how strongly (1 slight – 5 strong)"
              onChange={(e) => set({ preference: { ...f.preference!, weight: Number(e.target.value) } })}>
              {[1, 2, 3, 4, 5].map((w) => <option key={w} value={w}>strength {w}</option>)}
            </select>}
          </Row>
          <Row label="Max load" tag={card.from.max_load}>
            <input type="number" min={0} className="field w-16" defaultValue={f.max_load ?? ''} key={f.max_load ?? 'none'}
              onBlur={(e) => set({ max_load: e.target.value === '' ? undefined : Number(e.target.value) })} />
            <span className="text-[11px] text-muted">classes taught (a shared lecture counts once)</span>
          </Row>
        </div>
      </div>
      {change.isError && <div className="border-t border-line bg-[#fff4f4] px-3 py-1 text-brand">{change.error.message}</div>}
    </div>
  )
}

function Row({ label, tag, children }: { label: string; tag?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-28 shrink-0 text-[11px] text-muted">{label}<Tag src={tag} /></span>
      <div className="flex flex-wrap items-center gap-1">{children}</div>
    </div>
  )
}

function BlockedAdd({ onAdd }: { onAdd: (b: { days: string; start: string; end: string }) => void }) {
  const [d, setD] = useState('')
  const [a, setA] = useState('')
  const [b, setB] = useState('')
  return (
    <span className="flex items-center gap-1">
      <input className="field h-6 w-12" placeholder="days" value={d} onChange={(e) => setD(e.target.value.toUpperCase())} />
      <input type="time" className="field h-6" value={a} onChange={(e) => setA(e.target.value)} />
      <input type="time" className="field h-6" value={b} onChange={(e) => setB(e.target.value)} />
      <button className="btn h-6" disabled={!d || !a || !b} onClick={() => { onAdd({ days: d, start: a, end: b }); setD(''); setA(''); setB('') }}>+ block</button>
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
              onClick={() => change.mutate(() => api.POST('/api/cards/paste', { body: { text } }), { onSuccess: () => setText('') })}>Split into cards</button>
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
