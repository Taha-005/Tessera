import type { Course, Workspace } from './api/client'

export type Component = NonNullable<Course['components']>[number]
export type Section = Course['sections'][number]
type SlotKinds = Workspace['slot_kinds']

const AUB_LECTURE = new Set(['lecture_MWF', 'lecture_TR'])
const num = (sid: string) => Number(sid.split('-').pop()) || 0

export const comps = (c: Course): Component[] =>
  c.components ?? [{ kind: c.component ?? 'lecture', name: c.component ?? 'lecture', slot_kinds: c.slot_kinds ?? [], teacher: 'section' }]

export const partName = (p: Component) => p.name || p.kind

const duration = (m: number) => `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}`.replace(/h00$/, 'h').replace(/^0h/, '') + (m < 60 ? ' min' : '')

/** "Lecture MWF/TR (shared) + Lab 2h45" */
export function structure(c: Course, kinds: SlotKinds): string {
  return comps(c).map((p) => {
    const ks = p.slot_kinds.filter((k) => kinds[k])
    let when = ''
    if (ks.length && ks.every((k) => AUB_LECTURE.has(k))) when = ks.map((k) => kinds[k].day_patterns[0]).join('/')
    else if (ks.length) {
      const k = kinds[ks[0]]
      const single = k.day_patterns.every((d) => d.length === 1)
      when = single ? duration(k.minutes) : `${k.day_patterns.join('/')} ${duration(k.minutes)}`
      if (ks.length > 1) when += ' …'
    }
    const shared = p.groups?.some((g) => g.length > 1) ? ' (shared)' : ''
    return `${p.kind[0].toUpperCase()}${p.kind.slice(1)} ${when}${shared}`.trim()
  }).join(' + ')
}

/** The part whose teacher is the section's instructor (usually the lecture); null = TA-only course. */
export const taughtPart = (c: Course) => comps(c).find((p) => p.teacher !== 'ta') ?? null

/** Sections in teaching units: sections sharing the taught part stay together. */
function units(c: Course): string[][] {
  const part = taughtPart(c)
  const ids = c.sections.map((s) => s.id)
  const out: string[][] = []
  const seen = new Set<string>()
  for (const sid of ids) {
    if (seen.has(sid)) continue
    const g = part?.groups?.find((x) => x.includes(sid)) ?? [sid]
    g.forEach((x) => seen.add(x))
    out.push(g.filter((x) => ids.includes(x)))
  }
  return out
}

/** "Nassar 4 · Farah 3", or "Rizzo" when one person teaches all. */
export function taughtBy(c: Course): string {
  const counts = new Map<string, number>()
  for (const s of c.sections) {
    const who = s.instructor || 'TA'
    counts.set(who, (counts.get(who) ?? 0) + 1)
  }
  if (counts.size === 1) return [...counts.keys()][0]
  return [...counts].map(([w, n]) => `${w} ${n}`).join(' · ')
}

export type Parsed = { ok: true; assign: Record<string, string | null> } | { ok: false; error: string }

/** Parse what the person typed into "taught by" and spread it over the sections, in order. */
export function parseTaughtBy(text: string, c: Course, professors: string[]): Parsed {
  const total = c.sections.length
  const entries = text.split(/[·;,|]/).map((e) => e.trim()).filter(Boolean)
  if (!entries.length) return { ok: false, error: 'Type who teaches, e.g. “Rizzo” or “Nassar 4 · Farah 3”.' }
  const resolve = (name: string): string | null => {
    if (/^(ta|-|—|none)$/i.test(name)) return null
    const low = name.toLowerCase()
    const exact = professors.find((p) => p.toLowerCase() === low)
    if (exact) return exact
    const pre = professors.filter((p) => p.toLowerCase().startsWith(low))
    return pre.length === 1 ? pre[0] : name // a new name becomes a new professor
  }
  const list = entries.map((e) => {
    const m = e.match(/^(.*?)(?:\s+(\d+))?$/)!
    return { who: resolve(m[1].trim()), n: m[2] ? Number(m[2]) : null }
  })
  if (list.length === 1 && list[0].n == null) list[0].n = total
  if (list.some((x) => x.n == null)) return { ok: false, error: 'Give a number after each name, e.g. “Nassar 4 · Farah 3”.' }
  const sum = list.reduce((a, x) => a + (x.n ?? 0), 0)
  if (sum !== total) return { ok: false, error: `The numbers add up to ${sum}, but the course has ${total} sections.` }
  const assign: Record<string, string | null> = {}
  let i = 0
  let left = list[0].n!
  for (const u of units(c)) {
    while (left === 0 && i < list.length - 1) left = list[++i].n!
    if (u.length > left) return { ok: false, error: `Sections ${u.map(num).join(' and ')} share one lecture, so one person must teach both.` }
    u.forEach((sid) => { assign[sid] = list[i].who })
    left -= u.length
  }
  return { ok: true, assign }
}

/** More or fewer sections; new ones copy the last section's teacher and get their own meetings. */
export function setSectionCount(c: Course, n: number): Course {
  let sections = [...c.sections]
  if (n > sections.length) {
    let k = Math.max(0, ...sections.map((s) => num(s.id)))
    const last = sections[sections.length - 1]
    while (sections.length < n) sections.push({ id: `${c.id}-${++k}`, instructor: last?.instructor ?? null })
  } else sections = sections.slice(0, Math.max(1, n))
  const ids = new Set(sections.map((s) => s.id))
  const components = comps(c).map((p) => {
    if (!p.groups) return p
    const groups = p.groups.map((g) => g.filter((x) => ids.has(x))).filter((g) => g.length)
    const inGroups = new Set(groups.flat())
    sections.forEach((s) => { if (!inGroups.has(s.id) && (s.parts ?? [partName(p)]).includes(partName(p))) groups.push([s.id]) })
    return { ...p, groups }
  })
  return { ...c, components, sections }
}

/** Rename a course: sections, groups and parts follow ("EECE 310-3" -> "EECE 311-3"). */
export function renameCourse(c: Course, id: string): Course {
  const map = (sid: string) => (sid.startsWith(c.id + '-') ? id + sid.slice(c.id.length) : sid)
  return {
    ...c, id,
    sections: c.sections.map((s) => ({ ...s, id: map(s.id) })),
    components: comps(c).map((p) => (p.groups ? { ...p, groups: p.groups.map((g) => g.map(map)) } : p)),
  }
}

/** "1+8, 2+9" <-> groups */
export const groupsText = (p: Component) =>
  (p.groups ?? []).filter((g) => g.length > 1).map((g) => g.map(num).join('+')).join(', ')

export function parseGroups(text: string, c: Course, p: Component): string[][] | string {
  const byNum = new Map(c.sections.map((s) => [String(num(s.id)), s.id]))
  const attending = c.sections.filter((s) => (s.parts ?? [partName(p)]).includes(partName(p))).map((s) => s.id)
  const groups: string[][] = []
  const used = new Set<string>()
  for (const chunk of text.split(',').map((x) => x.trim()).filter(Boolean)) {
    const g = chunk.split('+').map((x) => byNum.get(x.trim()))
    if (g.some((x) => !x)) return `Unknown section number in “${chunk}”.`
    if (g.some((x) => used.has(x!))) return `A section appears twice in “${chunk}”.`
    g.forEach((x) => used.add(x!))
    groups.push(g as string[])
  }
  attending.filter((x) => !used.has(x)).forEach((x) => groups.push([x]))
  return groups
}

export function newCourse(n: number, kinds: SlotKinds): Course {
  const id = `NEW ${n}`
  return {
    id, title: '',
    components: [{ kind: 'lecture', name: 'lecture', teacher: 'section', slot_kinds: Object.keys(kinds).filter((k) => AUB_LECTURE.has(k)) }],
    sections: [{ id: `${id}-1`, instructor: null }],
  }
}

// ------------------------------------------------------------------ plain words for the department

const hm = (m: number) => `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}`

/** "MWF 50 min", "TR 75 min", "MW 75 min", "once a week 1h45" */
export function slotLabel(k: { day_patterns: string[]; minutes: number }): string {
  const once = k.day_patterns.every((d) => d.length === 1)
  if (once) return `once a week ${k.minutes >= 60 ? hm(k.minutes) : `${k.minutes} min`}`
  return `${k.day_patterns.join('/')} ${k.minutes} min`
}

const unitWord = (kind: string) => (kind === 'lecture' ? 'lecture' : kind === 'lab' ? 'lab' : 'session')

/** Section-group sizes of a part, e.g. [2, 2, 3]; [] when every section has its own. */
export const groupSizes = (p: Component) => (p.groups ?? []).filter((g) => g.length > 1).map((g) => g.length)

/** "Lecture · MWF 50 min or TR 75 min · professor · 2 sections per lecture" */
export function partSentence(c: Course, p: Component, kinds: SlotKinds): string {
  const when = p.slot_kinds.filter((k) => kinds[k]).map((k) => slotLabel(kinds[k]))
  const who = p.teacher === 'ta' && !(c.pool?.length && comps(c)[0] === p) ? 'TA' : 'professor'
  const sizes = groupSizes(p)
  const lo = Math.min(...sizes), hi = Math.max(...sizes)
  const share = sizes.length === 0 ? 'each section on its own'
    : `${lo === hi ? lo : `${lo}–${hi}`} sections per ${unitWord(p.kind)}`
  return [`${p.kind[0].toUpperCase()}${p.kind.slice(1)}`, when.join(' or ') || 'no time chosen', who, share].join(' · ')
}

/** Shared by N: groups made automatically from the section order (1+2, 3+4, …); the exact
 *  groups (e.g. 1+8, 2+9 from last year) stay editable under Advanced. */
export function makeGroups(c: Course, p: Component, n: number): string[][] | null {
  if (n <= 1) return null
  const ids = c.sections.filter((s) => (s.parts ?? [partName(p)]).includes(partName(p))).map((s) => s.id)
  const out: string[][] = []
  for (let i = 0; i < ids.length; i += n) out.push(ids.slice(i, i + n))
  return out
}
