// @vitest-environment node
import { expect, it } from 'vitest'
import { inWords, localTime } from './labels'

it('turns status codes into sentence-case words', () => {
  expect(inWords('QUALITY_HOLD')).toBe('Quality hold')
})

it('reads a time without an offset as UTC and an unknown time as an em dash', () => {
  expect(localTime('2026-12-22T17:00:00')).toBe(localTime('2026-12-22T17:00:00Z'))
  expect(localTime('2026-12-22T11:00:00-06:00')).toBe(localTime('2026-12-22T17:00:00Z'))
  expect(localTime(null)).toBe('—')
  expect(localTime('soon')).toBe('—')
})
