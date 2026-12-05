// Run: npm test  (node --test, Node 22+ runs TypeScript directly)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { SaveQueue, WorkspaceSync } from '../src/sync.ts'

test('the version only moves forward, and every request names the tab', () => {
  const s = new WorkspaceSync('tab-a')
  assert.deepEqual(s.headers(), { 'X-Tessera-Client': 'tab-a' })
  s.seen('202720', 3)
  s.seen('202720', 5)
  s.seen('202720', 4)  // an older answer arriving late
  assert.deepEqual(s.headers(), { 'X-Tessera-Client': 'tab-a', 'X-Workspace-Term': '202720', 'X-Workspace-Version': '5' })
  assert.equal(s.stale, null)
})

test('an answer for another term marks the page stale instead of following it', () => {
  const s = new WorkspaceSync('tab-a')
  let told = 0
  s.subscribe(() => { told++ })
  s.seen('202720', 3)
  s.seen('202810', 1)
  assert.match(s.stale ?? '', /another window/)
  assert.equal(s.term, '202720')
  assert.equal(told, 1)
  s.switched('202810', 1)  // after this tab's own switch it follows the new term
  assert.equal(s.headers()['X-Workspace-Term'], '202810')
})

test("this tab's own term switch is followed, not taken as another window's", () => {
  const s = new WorkspaceSync('tab-a')
  s.answered('GET', '/api/workspace', '202710', 4)
  s.answered('PUT', '/api/db/terms/current', '202810', 0)
  assert.equal(s.stale, null)
  assert.deepEqual([s.term, s.version], ['202810', 0])
  s.answered('GET', '/api/workspace', '202710', 4)  // then another window switched back
  assert.notEqual(s.stale, null)
})

test('20 rapid autosaves: one in flight at a time, only the first and the latest are sent, all settle', async () => {
  const q = new SaveQueue()
  const sent: string[] = []
  let inFlight = 0
  let most = 0
  const save = (v: string) => async () => {
    inFlight++
    most = Math.max(most, inFlight)
    await new Promise((r) => setTimeout(r, 5))
    sent.push(v)
    inFlight--
    return v
  }
  const answers = await Promise.all(Array.from({ length: 20 }, (_, i) => q.run('notes', save(`draft ${i}`))))
  assert.equal(most, 1)
  assert.deepEqual(sent, ['draft 0', 'draft 19'])
  assert.equal(answers[0], 'draft 0')
  assert.deepEqual(new Set(answers.slice(1)), new Set(['draft 19']))
})

test('different kinds of saves are all sent, in order, one at a time', async () => {
  const q = new SaveQueue()
  const sent: string[] = []
  const save = (v: string) => async () => { await new Promise((r) => setTimeout(r, 1)); sent.push(v); return v }
  await Promise.all([q.run('notes', save('n1')), q.run('card:A', save('a1')), q.run('notes', save('n2')), q.run('card:B', save('b1'))])
  assert.deepEqual(sent, ['n1', 'a1', 'n2', 'b1'])
})

test('a failed save rejects its callers and the next one still runs', async () => {
  const q = new SaveQueue()
  const fail = q.run('notes', async () => { throw new Error('409') })
  const ok = q.run('card:A', async () => 'fine')
  await assert.rejects(fail, /409/)
  assert.equal(await ok, 'fine')
  assert.equal(q.inFlight, false)
})
