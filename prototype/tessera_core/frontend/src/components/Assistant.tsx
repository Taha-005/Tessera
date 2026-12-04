import { useEffect, useRef, useState } from 'react'
import { api, type Workspace } from '../api/client'
import { useAssistant, useChange } from '../state'

type Diff = { what: string; before: string; after: string }
type Change = { id: string; tool: string; summary: string; ok: boolean; error: string | null; diff: Diff[]; needs: string[]; applied?: boolean }
type Msg = {
  id: string; role: 'user' | 'assistant'; text: string; at: string; focus?: string | null; reads?: string[]
  problems?: string[]; ran?: string; error?: boolean; proposal?: { status: 'open' | 'applied' | 'dismissed'; changes: Change[] }
}
type ToolInfo = { name: string; kind: string; doc: string; params: Record<string, string> }

/** One chat for the whole term. Reading needs nothing; every edit is a proposal that waits for Apply. */
export function AssistantPanel({ ws }: { ws: Workspace }) {
  const { focus, show, close, prefill } = useAssistant()
  const send = useChange()
  const clear = useChange()
  const [text, setText] = useState('')
  const [tools, setTools] = useState<ToolInfo[] | null>(null)
  const msgs = ((ws.assistant as { messages?: Msg[] }).messages) ?? []
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [msgs.length, send.isPending])
  useEffect(() => { if (prefill) setText(prefill.text) }, [prefill])  // "Reply in assistant": the question, ready to answer

  const ask = () => {
    const t = text.trim()
    if (!t) return
    send.mutate(() => api.POST('/api/assistant/chat', { body: { text: t, focus } }), { onSuccess: () => setText((now) => (now === t ? '' : now)) })
  }
  const listTools = async () => setTools(tools ? null : ((await api.GET('/api/assistant/tools')).data as ToolInfo[]))

  return (
    <aside className="flex w-[400px] shrink-0 flex-col border-l border-line bg-white text-[13px]" aria-label="Assistant">
      <div className="flex items-center gap-2 border-b border-line bg-strip px-3 py-2">
        <span className="font-semibold text-ink">Assistant</span>
        <button className="btn-link text-[11px]" onClick={listTools}>{tools ? 'hide tools' : 'what can it do?'}</button>
        <button className="btn-link ml-auto text-[11px]" disabled={!msgs.length || clear.isPending}
          onClick={() => clear.mutate(() => api.POST('/api/assistant/clear'))}>new chat</button>
        <button className="btn-link text-[15px]" aria-label="Close the assistant" onClick={close}>✕</button>
      </div>
      {tools && (
        <div className="max-h-64 overflow-y-auto border-b border-line px-3 py-2 text-[11px]">
          {(['read', 'edit', 'run'] as const).map((k) => (
            <div key={k} className="mb-1">
              <div className="font-semibold text-muted">{k === 'read' ? 'Reads (answer at once)' : k === 'edit' ? 'Edits (proposed, need Apply)' : 'Runs (solve: a draft only)'}</div>
              {tools.filter((t) => t.kind === k).map((t) => <div key={t.name}><code>{t.name}</code> {t.doc}</div>)}
            </div>
          ))}
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2">
        {!msgs.length && (
          <div className="text-muted">
            Ask anything about the term, or ask for a change. Changes are shown with before/after and wait for <b>Apply</b>.
            <ul className="mt-1 list-disc pl-4 text-[12px]">
              {['How many 321L sections do we need?', 'Why is 311-3 at 8?', 'Which cohorts have overlaps?', 'Who teaches 290?'].map((q) => (
                <li key={q}><button className="btn-link text-left" onClick={() => setText(q)}>{q}</button></li>
              ))}
            </ul>
          </div>
        )}
        {msgs.map((m) => <Message key={m.id} m={m} />)}
        {send.isPending && <div className="my-1 text-muted">Thinking… (a solve can take up to the time limit)</div>}
        {send.isError && <div className="my-1 text-brand">{send.error.message}</div>}
        <div ref={end} />
      </div>
      <div className="border-t border-line p-2">
        {focus && (
          <div className="mb-1 text-[11px] text-muted">About <b className="text-ink">{focus}</b>
            <button className="btn-link ml-1" aria-label="Stop focusing on this professor" onClick={() => show(null)}>✕</button></div>
        )}
        <textarea className="field h-16 w-full resize-none py-1 leading-5" value={text} placeholder="Ask, or ask for a change…"
          aria-label="Message to the assistant" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask() } }} />
        <div className="mt-1 flex items-center">
          <span className="text-[10px] text-muted">Names are hidden from the language model.</span>
          <button className="btn-primary ml-auto" disabled={!text.trim() || send.isPending} onClick={ask}>Send</button>
        </div>
      </div>
    </aside>
  )
}

function Message({ m }: { m: Msg }) {
  if (m.role === 'user') {
    return <div className="my-2 ml-8 rounded-[3px] bg-[#e8f2fb] px-2 py-1 text-ink">{m.text}</div>
  }
  return (
    <div className="my-2 mr-4">
      {m.text && <div className={`whitespace-pre-wrap ${m.error ? 'text-brand' : 'text-ink'}`}>{m.text}</div>}
      {!!m.reads?.length && <div className="text-[10px] text-[#999]">looked at: {[...new Set(m.reads)].join(', ')}</div>}
      {!!m.problems?.length && <div className="text-[10px] text-[#b35c00]">{m.problems.join('; ')}</div>}
      {m.ran && <div className="mt-1 rounded-[3px] bg-strip px-2 py-1 text-[12px]">{m.ran}</div>}
      {m.proposal && <Proposal id={m.id} p={m.proposal} />}
    </div>
  )
}

function Proposal({ id, p }: { id: string; p: NonNullable<Msg['proposal']> }) {
  const apply = useChange()
  const dismiss = useChange()
  const [on, setOn] = useState<Set<string>>(() => new Set(p.changes.filter((c) => c.ok).map((c) => c.id)))
  const open = p.status === 'open'
  // unticking a change unticks what needs it; ticking one ticks what it needs
  const toggle = (c: Change) => {
    const next = new Set(on)
    if (next.has(c.id)) {
      const drop = (x: string) => { next.delete(x); p.changes.filter((d) => d.needs.includes(x) && next.has(d.id)).forEach((d) => drop(d.id)) }
      drop(c.id)
    } else {
      const add = (x: Change) => { next.add(x.id); x.needs.forEach((n) => { const d = p.changes.find((y) => y.id === n); if (d && !next.has(n)) add(d) }) }
      add(c)
    }
    setOn(next)
  }
  return (
    <div className="mt-1 rounded-[3px] border border-line">
      <div className="border-b border-line bg-strip px-2 py-1 text-[11px] font-semibold text-muted">
        Proposed change{p.changes.length > 1 ? 's' : ''} {p.status !== 'open' && <span className="ml-1 font-normal">· {p.status}</span>}
      </div>
      {p.changes.map((c) => (
        <div key={c.id} className="border-b border-line px-2 py-1 last:border-b-0">
          <label className="flex items-start gap-1.5">
            <input type="checkbox" className="mt-0.5" disabled={!open || !c.ok} checked={open ? on.has(c.id) : !!c.applied}
              onChange={() => toggle(c)} aria-label={`Apply: ${c.summary}`} />
            <span className="text-ink">{c.summary}{!!c.needs.length && <span className="text-[10px] text-muted"> (needs {c.needs.join(', ')})</span>}</span>
            <span className="ml-auto text-[10px] text-[#999]">{c.id}</span>
          </label>
          {c.error && <div className="ml-5 text-[11px] text-brand">Can't apply: {c.error}</div>}
          {!!c.diff.length && (
            <table className="ml-5 mt-0.5 text-[11px]"><tbody>
              {c.diff.slice(0, 12).map((d, i) => (
                <tr key={i}><td className="pr-2 text-muted">{d.what}</td><td className="pr-1 text-[#999] line-through">{d.before}</td><td className="text-[#1d6b2f]">→ {d.after}</td></tr>
              ))}
              {c.diff.length > 12 && <tr><td className="text-muted">… {c.diff.length - 12} more</td></tr>}
            </tbody></table>
          )}
          {c.ok && !c.diff.length && <div className="ml-5 text-[11px] text-muted">no visible change</div>}
        </div>
      ))}
      {open && (
        <div className="flex items-center gap-2 px-2 py-1">
          <button className="btn-primary" disabled={!on.size || apply.isPending}
            onClick={() => apply.mutate(() => api.POST('/api/assistant/apply', { body: { message_id: id, change_ids: p.changes.filter((c) => on.has(c.id)).map((c) => c.id) } }))}>
            {apply.isPending ? 'Applying…' : `Apply ${on.size} of ${p.changes.length}`}
          </button>
          <button className="btn-link" onClick={() => dismiss.mutate(() => api.POST('/api/assistant/dismiss/{message_id}', { params: { path: { message_id: id } } }))}>Dismiss</button>
          {apply.isError && <span className="text-[11px] text-brand">{apply.error.message}</span>}
        </div>
      )}
    </div>
  )
}

/** On the Timetable tab: the assistant's draft. Using it is a person's decision. */
export function DraftBanner({ ws }: { ws: Workspace }) {
  const change = useChange()
  const d = ws.draft_result
  if (!d) return null
  const s = d as { status: string; stats?: { total_seconds?: number }; check?: { passed: boolean }; over_cap?: number; cohort_overlap?: { pairs: number } }
  return (
    <div className="mb-2 flex flex-wrap items-center gap-2 rounded-[3px] border border-[#e0b44c] bg-[#fff8e6] px-3 py-2 text-[12px]">
      <b>Draft timetable from the assistant:</b> {s.status} in {s.stats?.total_seconds ?? '?'} s · checker {s.check ? (s.check.passed ? 'PASS' : 'FAIL') : '—'}
      {s.over_cap != null && <> · over cap {s.over_cap}</>}{s.cohort_overlap && <> · conflicts {s.cohort_overlap.pairs}</>}
      <span className="text-muted">The timetable below is unchanged until you choose.</span>
      <button className="btn-primary ml-auto" onClick={() => change.mutate(() => api.POST('/api/assistant/draft/use'))}>Use this draft</button>
      <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/assistant/draft/discard'))}>Discard</button>
      {change.isError && <span className="text-brand">{change.error.message}</span>}
    </div>
  )
}
