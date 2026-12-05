import { useState } from 'react'
import { useChange } from '../state'

type Call = Parameters<ReturnType<typeof useChange>['mutate']>[0]

/** One question from the agent, the same under the Department notes and on a professor card.
 *  Open: one line with the question, a small answer field and Send / Dismiss / Edit note.
 *  Answered or dismissed: one grey line "Q: … → A: …" with ✕ to remove it from view (it stays in the history). */
export function QuestionLine({ question, answer, status, send, dismiss, hide, edit }: {
  question: string
  answer?: string | null
  status: 'open' | 'answered' | 'dismissed'
  send?: (answer: string) => Call    // open questions
  dismiss?: () => Call
  edit?: () => void
  hide?: () => Call                   // answered or dismissed ones
}) {
  const change = useChange()
  const [text, setText] = useState('')
  const go = () => { const a = text.trim(); if (a && send && !change.isPending) change.mutate(send(a)) }

  if (status !== 'open') {
    return (
      <div className="flex items-start gap-1 py-0.5 text-[11px] text-muted">
        <span className="min-w-0 flex-1">Q: {question} → A: {status === 'dismissed' ? <i>dismissed</i> : answer}</span>
        {hide && <button className="btn-link text-muted" aria-label={`Remove from view: ${question}`} title="Remove from view (kept in the history)"
          disabled={change.isPending} onClick={() => change.mutate(hide())}>✕</button>}
      </div>
    )
  }
  return (
    <div className="py-0.5 text-[11px]">
      <div className="flex items-center gap-1.5">
        <span className="min-w-0 flex-1 text-[#b35c00]">❓ {question}</span>
        <input className="field h-6 w-44" placeholder="Your answer…" aria-label={`Answer: ${question}`} value={text}
          onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') go() }} />
        <button className="btn-primary h-6" disabled={!text.trim() || change.isPending} onClick={go}>{change.isPending ? 'Sending…' : 'Send'}</button>
        {dismiss && <button className="btn h-6" disabled={change.isPending} onClick={() => change.mutate(dismiss())}>Dismiss</button>}
        {edit && <button className="btn-link" onClick={edit}>Edit note</button>}
      </div>
      {change.isError && <div className="text-brand">{change.error.message}</div>}
    </div>
  )
}
