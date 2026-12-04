import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, errorText, type Workspace } from './api/client'
import { academicYear, bannerCode, type Season } from './terms'
import { OfferingPanel } from './components/Offering'
import { PlanningTab, SeatsTable } from './components/Planning'
import { NotesPanel, RulesPanel } from './components/Rules'
import { ProfessorsTab } from './components/Professors'
import { SolvePanel, shownResult } from './components/Solve'
import { Timetable } from './components/Timetable'
import { AssistantPanel, DraftBanner } from './components/Assistant'
import { CorePlanCheck, StartReportPanel, StartTermPanel } from './components/NewTerm'
import { SavedDrafts } from './components/Drafts'
import { AssistantProvider, ConfirmProvider, sync, useAssistant, useChange, useConfirm, useStale, useStatus, useWorkspace } from './state'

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
      <Banners />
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
        <TermPicker />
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

type AppSettings = { mode: 'local' | 'cloud'; current_term: { id: string; name: string }; version: number }
type TermRow = { id: string; name: string; current: boolean; has_workspace: boolean }

function useAppSettings() {
  return useQuery({ queryKey: ['app-settings'],
    queryFn: async () => (await api.GET('/api/db/settings')).data as AppSettings | undefined ?? null })
}

/** The term the app shows and edits (stored in the database, the same for every window). */
function TermPicker() {
  const qc = useQueryClient()
  const confirm = useConfirm()
  const terms = useQuery({ queryKey: ['terms'], queryFn: async () => ((await api.GET('/api/db/terms')).data ?? []) as TermRow[] })
  const [error, setError] = useState<string | null>(null)
  const current = terms.data?.find((t) => t.current)
  const [adding, setAdding] = useState(false)
  const pick = async (id: string) => {
    if (id === NEW_TERM) { setAdding(true); setError(null); return }
    const t = terms.data?.find((x) => x.id === id)
    if (!t || t.current) return
    if (!(await confirm(`Switch to ${t.name}?`, <>Every window of the app then shows {t.name}.{t.has_workspace ? '' : ' It has no workspace yet: it starts empty.'}</>, 'Switch term'))) return
    const { data, error: err } = await api.PUT('/api/db/terms/current', { body: { term_id: id } })
    if (!data) { setError(errorText(err)); return }
    const d = data as { id: string; version: number }
    setError(null)
    sync.switched(d.id, d.version)
    await qc.invalidateQueries()
  }
  if (!terms.data?.length) return null
  return (
    <>
      <label className="flex items-center gap-1" title={error ?? 'The term every window shows'}>
        <span className="text-white/75">Term</span>
        <select className="h-7 rounded-[3px] border border-white/40 bg-white/10 px-2 text-white" value={current?.id ?? ''}
          onChange={(e) => pick(e.target.value)} aria-label="Term">
          {terms.data.map((t) => <option key={t.id} value={t.id} className="text-ink">{t.name} ({t.id})</option>)}
          <option value={NEW_TERM} className="text-ink">+ New term…</option>
        </select>
        {error && <span className="text-[#ffd7d7]">{error}</span>}
      </label>
      {adding && <NewTermDialog existing={terms.data.map((t) => t.id)} onClose={() => setAdding(false)} />}
    </>
  )
}

const NEW_TERM = '__new__'

/** "+ New term…": a popup to create a term, then switch to it; it starts empty and offers "Start from another
 *  term" on the Courses tab. A term that already exists cannot be created again ("Exists"). */
function NewTermDialog({ existing, onClose }: { existing: string[]; onClose: () => void }) {
  const qc = useQueryClient()
  const [years] = useState(() => [-1, 0, 1, 2].map((k) => new Date().getFullYear() + k))
  const [season, setSeason] = useState<Season>('fall')
  const [start, setStart] = useState(() => years.slice(1).find((y) => !existing.includes(bannerCode('fall', y))) ?? years[1])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const year = academicYear(start)
  const code = bannerCode(season, start)
  const exists = existing.includes(code)
  const label = `${season === 'fall' ? 'Fall' : 'Spring'} ${year}`
  const create = async () => {
    if (exists) return
    setBusy(true); setError(null)
    const made = await api.POST('/api/db/terms', { body: { season, academic_year: year } })
    if (!made.data) { setBusy(false); setError(errorText(made.error)); return }
    const sw = await api.PUT('/api/db/terms/current', { body: { term_id: code } })
    setBusy(false)
    if (!sw.data) { setError(`${code} was created, but the app could not switch to it: ${errorText(sw.error)}`); await qc.invalidateQueries({ queryKey: ['terms'] }); return }
    const d = sw.data as { id: string; version: number }
    sync.switched(d.id, d.version)
    await qc.invalidateQueries()
    onClose()
  }
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30" role="dialog" aria-modal aria-label="New term"
      onKeyDown={(e) => e.key === 'Escape' && !busy && onClose()}>
      <form className="w-[420px] rounded-[3px] bg-white text-body shadow-xl" onSubmit={(e) => { e.preventDefault(); void create() }}>
        <div className="border-b border-line px-4 py-3 text-[14px] font-semibold text-ink">New term</div>
        <div className="flex flex-col gap-3 px-4 py-3 text-[12px] leading-5">
          <div className="flex items-center gap-4">
            <label className="flex items-center gap-2">Season
              <select className="field" value={season} onChange={(e) => { setSeason(e.target.value as Season); setError(null) }} autoFocus>
                <option value="fall">Fall</option>
                <option value="spring">Spring</option>
              </select>
            </label>
            <label className="flex items-center gap-2">Academic year
              <select className="field" value={start} onChange={(e) => { setStart(Number(e.target.value)); setError(null) }}>
                {years.map((y) => <option key={y} value={y}>{academicYear(y)}</option>)}
              </select>
            </label>
          </div>
          <div>
            Banner code: <span className="font-semibold text-ink" aria-label="Banner code">{code}</span>
            <span className="text-muted"> · {exists ? `${label} already exists: pick it in the term list.` : `${label}, empty. Every window of the app then shows it.`}</span>
          </div>
          {error && <div className="text-brand" role="alert">{error}</div>}
        </div>
        <div className="flex justify-end gap-2 border-t border-line bg-strip px-4 py-2">
          <button type="button" className="btn" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className="btn-primary" disabled={busy || exists}>{busy ? 'Creating…' : exists ? 'Exists' : 'Create'}</button>
        </div>
      </form>
    </div>
  )
}

/** Cloud mode (fake data only, always shown) and "reload": someone else changed this term. */
function Banners() {
  const settings = useAppSettings()
  const stale = useStale()
  return (
    <>
      {settings.data?.mode === 'cloud' && (
        <div className="border-b border-[#e0b400] bg-[#fff6cc] px-4 py-1 text-[12px] font-semibold text-[#6b5300]" role="status">
          Cloud: fake data only
        </div>
      )}
      {stale && (
        <div className="flex items-center gap-3 border-b border-brand/30 bg-[#fff4f4] px-4 py-1.5 text-[12px] text-brand" role="alert">
          <span>{stale.replace(/; reload$/, '')}. Your last change was not saved.</span>
          <button className="btn h-6" onClick={() => window.location.reload()}>Reload</button>
        </div>
      )}
    </>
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
        {tab === 'planning' && <><CorePlanCheck ws={ws} /><PlanningTab ws={ws} /></>}
        {tab === 'courses' && <><StartTermPanel ws={ws} /><StartReportPanel ws={ws} /><SeatsTable ws={ws} /><OfferingPanel ws={ws} /></>}
        {tab === 'professors' && <ProfessorsTab ws={ws} />}
        {tab === 'rules' && <div className="flex flex-col gap-2"><NotesPanel ws={ws} /><RulesPanel ws={ws} /></div>}
        {tab === 'timetable' && <div className="flex h-full min-h-[70vh] flex-col"><DraftBanner ws={ws} /><SavedDrafts ws={ws} /><SolvePanel ws={ws} timetable={<Timetable ws={ws} />} /></div>}
      </main>
    </>
  )
}


function TimeLimit({ ws }: { ws: Workspace }) {
  const change = useChange()
  return (
    <div className="text-[12px] text-muted">
    <label className="flex items-center gap-2">
      Solver time limit
      <select
        className="field"
        value={ws.settings.time_limit}
        onChange={(e) => {
          const time_limit = Number(e.target.value)  // read now: by the time the save runs, React has reset the select
          change.mutate(() => api.PUT('/api/settings', { body: { time_limit, solve_mode: ws.settings.solve_mode } }))
        }}
      >
        {[60, 120, 300, 600, 1200].map((s) => <option key={s} value={s}>{s / 60} min</option>)}
      </select>
    </label>
    {change.isError && <div className="text-brand" role="alert">Not saved: {change.error.message}</div>}
    </div>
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
