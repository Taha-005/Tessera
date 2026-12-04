import { useEffect, useRef, useState } from 'react'
import { api, errorText, type Workspace } from '../api/client'
import { useQueryClient } from '@tanstack/react-query'
import { useAssistant, useChange } from '../state'

type Diff = { what: string; before: string; after: string }
type Change = { id: string; tool: string; summary: string; ok: boolean; error: string | null; diff: Diff[]; needs: string[]; applied?: boolean }
type NameQ = { text: string; kind: 'which' | 'unknown'; question: string; candidates: string[]; where: string }
type Names = { status: 'open' | 'answered' | 'cancelled'; questions: NameQ[]; answers?: Record<string, string | null> }
type Attachment = { id: string; name: string; kind: string; pages?: number | null; chars: number; truncated: boolean; warnings: string[] }
type Msg = {
  id: string; role: 'user' | 'assistant'; text: string; at: string; focus?: string | null; reads?: string[]; attachments?: Attachment[]
  problems?: string[]; ran?: string; error?: boolean; repaired?: boolean; names?: Names; proposal?: { status: 'open' | 'applied' | 'dismissed'; changes: Change[] }
}
type ToolInfo = { name: string; kind: string; doc: string; params: Record<string, string> }

const ACCEPT = '.pdf,.docx,.pptx,.xlsx,.xlsm,.csv,.tsv,.txt,.md,.eml,.html,.htm'

/** The file's bytes as base64 (FileReader is fast even for a 10 MB file). */
function base64(f: File): Promise<string> {
  return new Promise((ok, fail) => {
    const r = new FileReader()
    r.onload = () => ok(String(r.result).split(',', 2)[1] ?? '')
    r.onerror = () => fail(new Error(`Could not open ${f.name}`))
    r.readAsDataURL(f)
  })
}

function sizeText(a: Attachment): string {
  const unit = a.kind === 'pdf' ? 'page' : a.kind === 'powerpoint' ? 'slide' : a.kind === 'excel' ? 'sheet' : ''
  const label: Record<string, string> = { pdf: 'PDF', word: 'Word', powerpoint: 'PowerPoint', excel: 'Excel', table: 'CSV', text: 'Text', email: 'E-mail', html: 'HTML' }
  const parts = [label[a.kind] ?? a.kind]
  if (unit && a.pages) parts.push(`${a.pages} ${unit}${a.pages > 1 ? 's' : ''}`)
  parts.push(`${a.chars.toLocaleString()} characters`)
  return parts.join(' · ')
}

/** One chat for the whole term. Reading needs nothing; every edit is a proposal that waits for Apply. */
export function AssistantPanel({ ws }: { ws: Workspace }) {
  const { focus, show, close, prefill } = useAssistant()
  const send = useChange()
  const clear = useChange()
  const [text, setText] = useState('')
  const [tools, setTools] = useState<ToolInfo[] | null>(null)
  const [files, setFiles] = useState<Attachment[]>([])     // attached, not sent yet
  const [reading, setReading] = useState(0)                 // files being read
  const [fileErr, setFileErr] = useState<string[]>([])
  const [over, setOver] = useState(false)                   // a file is dragged over the panel
  const picker = useRef<HTMLInputElement>(null)
  const [sending, setSending] = useState<{ text: string; attachments: Attachment[] } | null>(null)  // shown at once
  const qc = useQueryClient()
  const msgs = ((ws.assistant as { messages?: Msg[] }).messages) ?? []
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [msgs.length, send.isPending, sending])
  useEffect(() => { if (prefill) setText(prefill.text) }, [prefill])  // "Reply in assistant": the question, ready to answer

  // The message shows in the chat and the box clears at once; the answer comes when the assistant is done.
  const ask = () => {
    const t = text.trim()
    if ((!t && !files.length) || reading || send.isPending) return
    const sent = files
    setSending({ text: t, attachments: sent })
    setText('')
    setFiles([])
    send.mutate(() => api.POST('/api/assistant/chat', { body: { text: t, focus, attachments: sent.map((f) => f.id) } }), {
      onSuccess: () => setSending(null),
      onError: async () => {  // nothing is lost: what the server kept shows in the chat, anything else comes back
        await qc.invalidateQueries({ queryKey: ['workspace'] })
        setSending(null)
        const fresh = (qc.getQueryData(['workspace']) as Workspace | undefined)?.assistant as { messages?: Msg[] } | undefined
        const kept = [...(fresh?.messages ?? [])].reverse().find((x) => x.role === 'user')
        if (!kept || kept.text !== t) {
          setText((now) => now || t)
          setFiles((now) => [...sent, ...now])
        }
      },
    })
  }
  // Each file is read by the backend (no language model yet); it is sent with the next message.
  const attach = async (list: FileList | File[]) => {
    const picked = Array.from(list)
    if (!picked.length) return
    setFileErr([]); setReading((n) => n + picked.length)
    await Promise.all(picked.map(async (f) => {
      try {
        const { data, error } = await api.POST('/api/assistant/attach', { body: { filename: f.name, content_base64: await base64(f) } })
        if (data) setFiles((now) => [...now, data as Attachment])
        else setFileErr((now) => [...now, errorText(error)])
      } catch (e) {
        setFileErr((now) => [...now, (e as Error).message])
      } finally {
        setReading((n) => n - 1)
      }
    }))
  }
  const unattach = (a: Attachment) => {
    setFiles((now) => now.filter((f) => f.id !== a.id))
    api.DELETE('/api/assistant/attach/{attachment_id}', { params: { path: { attachment_id: a.id } } })
  }
  const listTools = async () => setTools(tools ? null : ((await api.GET('/api/assistant/tools')).data as ToolInfo[]))

  return (
    <aside className={`relative flex w-[400px] shrink-0 flex-col border-l border-line bg-white text-[13px] ${over ? 'outline outline-2 -outline-offset-2 outline-link' : ''}`}
      aria-label="Assistant"
      onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); setOver(true) } }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false) }}
      onDrop={(e) => { e.preventDefault(); setOver(false); attach(e.dataTransfer.files) }}>
      {over && <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center bg-white/80 text-[14px] font-semibold text-link">Drop to attach</div>}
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
            <div className="mt-1 text-[12px]">You can also attach a document (an e-mail, memo, minutes, PDF, Word or Excel file):
              the assistant reads it and proposes what it changes.</div>
            <ul className="mt-1 list-disc pl-4 text-[12px]">
              {['How many 321L sections do we need?', 'Why is 311-3 at 8?', 'Which cohorts have overlaps?', 'Who teaches 290?'].map((q) => (
                <li key={q}><button className="btn-link text-left" onClick={() => setText(q)}>{q}</button></li>
              ))}
            </ul>
          </div>
        )}
        {msgs.map((m) => <Message key={m.id} m={m} />)}
        {sending && <Message m={{ id: 'sending', role: 'user', at: '', ...sending }} pending />}
        {send.isPending && <div className="my-1 text-muted">Thinking… (a solve can take up to the time limit)</div>}
        {send.isError && !msgs.at(-1)?.error && <div className="my-1 text-brand">{send.error.message}</div>}
        <div ref={end} />
      </div>
      <div className="border-t border-line p-2">
        {focus && (
          <div className="mb-1 text-[11px] text-muted">About <b className="text-ink">{focus}</b>
            <button className="btn-link ml-1" aria-label="Stop focusing on this professor" onClick={() => show(null)}>✕</button></div>
        )}
        {(!!files.length || !!reading || !!fileErr.length) && (
          <div className="mb-1 flex flex-col gap-1">
            {files.map((a) => (
              <div key={a.id} className="rounded-[3px] border border-line bg-strip px-2 py-1 text-[11px]">
                <div className="flex items-center gap-1">
                  <span className="truncate font-semibold text-ink" title={a.name}>{a.name}</span>
                  <span className="shrink-0 text-muted">{sizeText(a)}</span>
                  <button className="btn-link ml-auto shrink-0" aria-label={`Remove ${a.name}`} onClick={() => unattach(a)}>✕</button>
                </div>
                {a.warnings.map((w) => <div key={w} className="text-[#8a6d00]">{w}</div>)}
              </div>
            ))}
            {!!reading && <div className="text-[11px] text-muted">Reading {reading} file{reading > 1 ? 's' : ''}…</div>}
            {fileErr.map((e) => <div key={e} className="text-[11px] text-brand">{e}</div>)}
          </div>
        )}
        <input ref={picker} type="file" className="hidden" accept={ACCEPT} multiple
          onChange={(e) => { if (e.target.files) attach(e.target.files); e.target.value = '' }} />
        <textarea className="field h-16 w-full resize-none py-1 leading-5" value={text}
          placeholder={files.length ? 'What should it do with the document? (optional)' : 'Ask, ask for a change, or attach a document…'}
          aria-label="Message to the assistant" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask() } }} />
        <div className="mt-1 flex items-center gap-2">
          <button className="btn shrink-0" onClick={() => picker.current?.click()} disabled={send.isPending}
            title="PDF, Word, PowerPoint, Excel, CSV, text, e-mail (.eml) or HTML, up to 10 MB. You can also drop files here.">
            Attach file
          </button>
          <span className="text-[10px] leading-3 text-muted">Names are hidden from the language model; in documents, e-mails and ID numbers too.</span>
          <button className="btn-primary ml-auto shrink-0" disabled={(!text.trim() && !files.length) || !!reading || send.isPending} onClick={ask}>Send</button>
        </div>
      </div>
    </aside>
  )
}

function Message({ m, pending }: { m: Msg; pending?: boolean }) {
  if (m.role === 'user') {
    return (
      <div className={`my-2 ml-8 rounded-[3px] bg-[#e8f2fb] px-2 py-1 text-ink ${pending ? 'opacity-70' : ''}`}>
        {m.text || (m.attachments?.length ? <span className="text-muted">Read the attached document and propose what it changes.</span> : null)}
        {m.attachments?.map((a) => (
          <div key={a.id} className="mt-1 rounded-[2px] border border-link/30 bg-white px-1.5 py-0.5 text-[11px]">
            <span className="font-semibold">{a.name}</span> <span className="text-muted">{sizeText(a)}{a.truncated ? ' · only the beginning read' : ''}</span>
          </div>
        ))}
        {pending && <div className="text-right text-[10px] text-muted">sending…</div>}
      </div>
    )
  }
  return (
    <div className="my-2 mr-4">
      {m.text && <div className={`whitespace-pre-wrap ${m.error ? 'text-brand' : 'text-ink'}`}>{m.text}</div>}
      {!!m.reads?.length && <div className="text-[10px] text-[#999]">looked at: {[...new Set(m.reads)].join(', ')}</div>}
      {!!m.problems?.length && <div className="text-[10px] text-[#b35c00]">{m.problems.join('; ')}</div>}
      {m.repaired && <div className="text-[10px] text-[#999]">corrected its first proposal after a dry run</div>}
      {m.ran && <div className="mt-1 rounded-[3px] bg-strip px-2 py-1 text-[12px]">{m.ran}</div>}
      {m.names && <NameQuestions id={m.id} n={m.names} />}
      {m.proposal && <Proposal id={m.id} p={m.proposal} />}
    </div>
  )
}

/** Unclear names in a message or a document: settled here before anything goes to the language model. */
function NameQuestions({ id, n }: { id: string; n: Names }) {
  const send = useChange()
  const [pick, setPick] = useState<Record<string, string | null>>({})
  const open = n.status === 'open'
  const unknown = n.questions.filter((q) => q.kind === 'unknown')
  const done = n.questions.every((q) => q.text in pick)
  const post = (body: { answers?: Record<string, string | null>; cancel?: boolean }) =>
    send.mutate(() => api.POST('/api/assistant/names', { body: { message_id: id, answers: body.answers ?? {}, cancel: !!body.cancel } }))
  if (!open) {
    const hidden = Object.values(n.answers ?? {}).filter((v) => v === null).length
    const named = Object.entries(n.answers ?? {}).filter(([, v]) => v)
    return (
      <div className="mt-1 text-[11px] text-muted">
        {n.status === 'cancelled' ? 'Not sent.' : [
          ...named.map(([k, v]) => `'${k}' = ${v}`),
          ...(hidden ? [`${hidden} name${hidden > 1 ? 's' : ''} hidden as (unknown person)`] : []),
        ].join(' · ')}
      </div>
    )
  }
  return (
    <div className="mt-1 rounded-[3px] border border-[#e0c46c] bg-[#fffbea]">
      <div className="max-h-72 overflow-y-auto">
        {n.questions.map((q) => (
          <div key={q.text} className="border-b border-[#f0e2b0] px-2 py-1 last:border-b-0">
            <div className="text-[12px]"><b>{q.text}</b> <span className="text-[10px] text-muted">in {q.where}</span></div>
            {(q.kind === 'unknown' || q.text.includes(',')) && <div className="text-[11px] text-muted">{q.question.replace(/^[^?]*\?\s*/, '')}</div>}
            <div className="mt-0.5 flex flex-wrap gap-1">
              {q.candidates.map((c) => (
                <button key={c} className={`btn !px-1.5 !py-0 text-[11px] ${pick[q.text] === c ? '!border-link !bg-[#e8f2fb] font-semibold' : ''}`}
                  onClick={() => setPick({ ...pick, [q.text]: c })}>{c}</button>
              ))}
              <button className={`btn !px-1.5 !py-0 text-[11px] ${q.text in pick && pick[q.text] === null ? '!border-link !bg-[#e8f2fb] font-semibold' : ''}`}
                onClick={() => setPick({ ...pick, [q.text]: null })}>Hide</button>
            </div>
          </div>
        ))}
      </div>
      <div className="flex items-center gap-2 border-t border-[#e0c46c] px-2 py-1">
        {unknown.length > 1 && (
          <button className="btn-link text-[11px]" onClick={() => setPick({ ...pick, ...Object.fromEntries(unknown.map((q) => [q.text, null])) })}>
            Hide all {unknown.length} not on the list
          </button>
        )}
        <button className="btn-link ml-auto text-[11px]" disabled={send.isPending} onClick={() => post({ cancel: true })}>Don't send</button>
        <button className="btn-primary" disabled={!done || send.isPending} onClick={() => post({ answers: pick })}>
          {send.isPending ? 'Sending…' : 'Send'}
        </button>
      </div>
      {send.isError && <div className="px-2 pb-1 text-[11px] text-brand">{send.error.message}</div>}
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
      {open && p.changes.some((c) => !c.ok) && (
        <div className="border-t border-line bg-[#fff8e6] px-2 py-1 text-[11px] text-[#8a6d00]">
          {p.changes.filter((c) => !c.ok).map((c) => c.id).join(', ')} can't be applied, so this proposal is incomplete.
          Apply the rest only if it makes sense on its own, or ask the assistant again.
        </div>
      )}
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
      {s.over_cap != null && <> · over cap {s.over_cap}</>}{s.cohort_overlap && <> · overlaps {s.cohort_overlap.pairs}</>}
      <span className="text-muted">The timetable below is unchanged until you choose.</span>
      <button className="btn-primary ml-auto" onClick={() => change.mutate(() => api.POST('/api/assistant/draft/use'))}>Use this draft</button>
      <button className="btn-link" onClick={() => change.mutate(() => api.POST('/api/assistant/draft/discard'))}>Discard</button>
      {change.isError && <span className="text-brand">{change.error.message}</span>}
    </div>
  )
}
