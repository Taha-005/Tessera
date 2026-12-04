import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type Workspace } from './api/client'
import { OfferingPanel } from './components/Offering'
import { PlanningTab, SeatsTable } from './components/Planning'
import { NotesPanel, RulesPanel } from './components/Rules'
import { ProfessorsTab } from './components/Professors'
import { SolvePanel, shownResult } from './components/Solve'
import { Timetable } from './components/Timetable'
import { AssistantPanel, DraftBanner } from './components/Assistant'
import { AssistantProvider, ConfirmProvider, useAssistant, useChange, useConfirm, useStatus, useWorkspace } from './state'

export default function App() {
  return (
    <ConfirmProvider>
      <AssistantProvider>
        <Shell />
      </AssistantProvider>
    </ConfirmProvider>
  )
}

function Shell() {
  const ws = useWorkspace()
  const assistant = useAssistant()
  return (
    <div className="flex h-full flex-col">
      <Header ws={ws.data} />
      <div className="border-b border-line bg-strip px-4 py-2 text-[13px]">
        <span className="text-link">Scheduling</span>
        <span className="mx-2 text-[#999]">•</span>
        <span className="text-muted">Term workspace</span>
      </div>
      {ws.isPending && <Centered>Loading the workspace…</Centered>}
      {ws.isError && <Centered><span className="text-brand">Cannot reach the backend: {ws.error.message}</span></Centered>}
      {ws.data && (
        <div className="flex min-h-0 flex-1">
          <div className="flex min-w-0 flex-1 flex-col"><Workbench ws={ws.data} /></div>
          {assistant.open && <AssistantPanel ws={ws.data} />}
        </div>
      )}
      <BottomBar ws={ws.data} />
    </div>
  )
}

function Centered({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-1 items-center justify-center text-[13px] text-muted">{children}</div>
}

function Header({ ws }: { ws?: Workspace }) {
  const change = useChange()
  const confirm = useConfirm()
  const assistant = useAssistant()
  const notEmpty = !!ws && (ws.courses.length > 0 || ws.notes.trim() !== '' || ws.rules.length > 0)

  const loadExample = async (which: 'hard' | 'prefs') => {
    if (notEmpty && !(await confirm('Replace the workspace?',
      'Loading the example replaces the current offering, notes, rules and result. This cannot be undone.',
      'Replace with example'))) return
    change.mutate(() => api.POST('/api/workspace/example', { body: { which } }))
  }
  const reset = async () => {
    if (!(await confirm('Start over?',
      'This clears the offering, notes, rules and result. The time slots go back to the AUB grid. This cannot be undone.',
      'Clear everything'))) return
    change.mutate(() => api.POST('/api/workspace/reset'))
  }

  return (
    <header className="flex h-14 shrink-0 items-center justify-between border-b-[3px] border-accent bg-brand px-4 text-white">
      <div className="flex items-baseline gap-3">
        <span className="text-[20px] font-semibold tracking-wide">Tessera</span>
        <span className="text-[12px] text-white/75">EECE course scheduling</span>
      </div>
      <div className="flex items-center gap-2 text-[12px]">
        <button className={`h-7 rounded-[3px] border border-white/40 px-3 ${assistant.open ? 'bg-white text-brand' : 'hover:bg-white/10'}`}
          onClick={() => (assistant.open ? assistant.close() : assistant.show())}>Assistant</button>
        <select
          className="h-7 rounded-[3px] border border-white/40 bg-white/10 px-2 text-white"
          value=""
          onChange={(e) => e.target.value && loadExample(e.target.value as 'hard' | 'prefs')}
          aria-label="Load example"
        >
          <option value="" className="text-ink">Load example…</option>
          <option value="hard" className="text-ink">2nd-year: hard rules</option>
          <option value="prefs" className="text-ink">2nd-year: with preferences</option>
        </select>
        <button className="h-7 rounded-[3px] border border-white/40 px-3 hover:bg-white/10" onClick={reset}>
          Start over
        </button>
      </div>
    </header>
  )
}

type Tab = 'planning' | 'courses' | 'professors' | 'rules' | 'timetable'

/** Four tabs in working order, each with a counter of what needs attention. */
function Workbench({ ws }: { ws: Workspace }) {
  const [tab, setTab] = useState<Tab>(() => { try { return (localStorage.getItem('tessera-tab') as Tab) || 'courses' } catch { return 'courses' } })
  const go = (t: Tab) => { setTab(t); try { localStorage.setItem('tessera-tab', t) } catch { /* private mode */ } }
  const nobody = ws.courses.filter((c) => !(c.pool?.length) && !c.sections.some((s) => s.instructor)
    && (c.components ?? []).some((p, i) => i === 0 && p.teacher !== 'ta')).length
  const waiting = ws.rules.filter((r) => r.status === 'pending').length + ws.questions.filter((q) => q.status === 'open').length
  const unused = ws.professors.filter((p) => !p.sections && !ws.courses.some((c) => c.pool?.includes(p.name))).length
  const res = shownResult(ws)
  const noTeacher = res?.no_teacher?.length ?? 0
  const tt = !res ? '' : res.status.startsWith('SOLVED') ? (noTeacher ? `Solved · ${noTeacher} no teacher` : 'Solved') : res.status === 'INVALID_INPUT' ? 'Fix input' : 'Conflict'
  const tabs: [Tab, string, string][] = [
    ['planning', 'Planning', ws.planning ? '' : 'not set'],
    ['courses', 'Courses', [ws.term_errors.length && `${ws.term_errors.length} errors`, nobody && `${nobody} without teacher`].filter(Boolean).join(' · ')],
    ['professors', 'Professors', unused ? `${unused} with nothing to teach` : ''],
    ['rules', 'Rules', waiting ? `${waiting} to review` : ''],
    ['timetable', 'Timetable', tt],
  ]
  return (
    <>
      <div className="flex items-center justify-between border-b border-line px-4 py-2">
        <h1 className="m-0 text-[21px] font-medium text-ink">{ws.term_name || 'New term'}</h1>
        <TimeLimit ws={ws} />
      </div>
      <nav className="flex gap-1 border-b border-line bg-strip px-3 pt-2" role="tablist">
        {tabs.map(([id, label, badge]) => (
          <button key={id} role="tab" aria-selected={tab === id} onClick={() => go(id)}
            className={`-mb-px rounded-t-[3px] border px-4 py-1.5 text-[13px] ${tab === id ? 'border-line border-b-white bg-white font-semibold text-ink' : 'border-transparent text-link hover:bg-white/60'}`}>
            {label}{badge && <span className={`ml-2 rounded-full px-1.5 text-[10px] ${badge.startsWith('Solved') && !badge.includes('no teacher') ? 'bg-[#e6f4ea] text-[#1d6b2f]' : 'bg-[#fff1e0] text-[#b35c00]'}`}>{badge}</span>}
          </button>
        ))}
      </nav>
      <main className="min-h-0 flex-1 overflow-y-auto bg-frame p-2">
        {tab === 'planning' && <PlanningTab ws={ws} />}
        {tab === 'courses' && <><SeatsTable ws={ws} /><OfferingPanel ws={ws} /></>}
        {tab === 'professors' && <ProfessorsTab ws={ws} />}
        {tab === 'rules' && <div className="flex flex-col gap-2"><NotesPanel ws={ws} /><RulesPanel ws={ws} /></div>}
        {tab === 'timetable' && <div className="flex h-full min-h-[70vh] flex-col"><DraftBanner ws={ws} /><SolvePanel ws={ws} timetable={<Timetable ws={ws} />} /></div>}
      </main>
    </>
  )
}


function TimeLimit({ ws }: { ws: Workspace }) {
  const change = useChange()
  return (
    <label className="flex items-center gap-2 text-[12px] text-muted">
      Solver time limit
      <select
        className="field"
        value={ws.settings.time_limit}
        onChange={(e) => change.mutate(() => api.PUT('/api/settings', { body: { time_limit: Number(e.target.value) } }))}
      >
        {[10, 30, 60, 120, 300].map((s) => <option key={s} value={s}>{s} s</option>)}
      </select>
    </label>
  )
}

function BottomBar({ ws }: { ws?: Workspace }) {
  const status = useStatus()
  const u = ws?.usage
  const res = ws?.result
  return (
    <footer className="flex h-8 shrink-0 items-center gap-5 border-t border-line bg-[#f4f4f4] px-4 text-[11px] text-foot">
      <span>
        LLM:{' '}
        {status.data?.llm_configured
          ? <span className="text-[#1d6b2f]">ready ({status.data.model})</span>
          : <span className="text-brand">not configured, rules by hand only</span>}
      </span>
      <span>{u?.calls ?? 0} calls · ${(u?.cost_usd ?? 0).toFixed(4)} · {(u?.seconds ?? 0).toFixed(1)} s</span>
      <span>Last solve: {res ? `${res.status} in ${res.stats?.total_seconds ?? '?'} s` : 'none'}</span>
      <span>Checker: {res?.check ? (res.check.passed ? 'PASS' : 'FAIL') : '—'}</span>
      <span className="ml-auto">{ws?.saved_at ? `Saved ${new Date(ws.saved_at).toLocaleTimeString()}` : 'Not saved yet'}</span>
      <Build />
    </footer>
  )
}

/** Which code runs: the UI's commit and the backend's (from /api/health). Red when they differ. */
function Build() {
  const h = useQuery({ queryKey: ['health'], refetchInterval: 30000,
    queryFn: async () => (await api.GET('/api/health' as never)).data as unknown as { commit: string; dirty: boolean; started_at: string } })
  const api_ = h.data?.commit
  const same = api_ === __UI_COMMIT__
  return (
    <span className={`text-[10px] ${api_ && !same ? 'font-semibold text-brand' : 'text-foot'}`}
      title={h.data ? `backend started ${new Date(h.data.started_at).toLocaleString()}${h.data.dirty ? ', with uncommitted changes' : ''}` : 'backend not reachable'}>
      ui {__UI_COMMIT__} · api {api_ ?? '…'}{h.data?.dirty ? '+' : ''}{api_ && !same ? ' (different: restart or rebuild)' : ''}
    </span>
  )
}
