// Run: npm test  (node --test, Node 22+ runs TypeScript directly)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { DraftSync } from '../src/draft.ts'

test('a slow save answer never overwrites text typed after it', () => {
  const d = new DraftSync('')
  d.focused = true
  const s1 = d.edit('hello')        // debounce fires: save #1 sends "hello"
  d.edit('hello wor')                // user keeps typing
  const s3 = d.edit('hello world')
  assert.equal(d.server('hello'), false)  // echo of save #1 arrives: ignored
  d.saved(s1)
  assert.equal(d.value, 'hello world')
  d.focused = false
  assert.equal(d.server('hello'), false)  // still unsaved edits: ignored even when not focused
  d.saved(s3)
  assert.equal(d.server('hello world'), true)
  assert.equal(d.value, 'hello world')
})

test('changes from elsewhere are taken when the box is idle', () => {
  const d = new DraftSync('a')
  assert.equal(d.server('b'), true)
  assert.equal(d.value, 'b')
  d.focused = true
  assert.equal(d.server('c'), false)  // never while the user is in the box
})

test('a failed save still counts as settled, the text stays', () => {
  const d = new DraftSync('')
  const s = d.edit('x')
  d.saved(s)
  assert.equal(d.dirty, false)
  assert.equal(d.value, 'x')
})

test('a card read finishing while the note is edited does not bring the old note back', () => {
  const d = new DraftSync('he gives tr only')  // the card was read with this note
  d.focused = true
  const s = d.edit('he gives tr only, edited')
  assert.equal(d.server('he gives tr only'), false)  // the read's result (old note) arrives: ignored
  d.focused = false
  assert.equal(d.server('he gives tr only'), false)  // the edit is not saved yet: still ignored
  d.saved(s)
  assert.equal(d.server('he gives tr only, edited'), true)
  assert.equal(d.value, 'he gives tr only, edited')
})
