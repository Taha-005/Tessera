// Run: npm test
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { academicYear, bannerCode } from '../src/terms.ts'

test('Banner code uses the second calendar year', () => {
  assert.equal(bannerCode('fall', 2026), '202710')
  assert.equal(bannerCode('spring', 2026), '202720')
  assert.equal(bannerCode('fall', 2027), '202810')
})

test('academic year label', () => {
  assert.equal(academicYear(2026), '2026-27')
  assert.equal(academicYear(2099), '2099-00')
})
