// @vitest-environment node
import { expect, it } from 'vitest'
import { atHour, hours, planningDay, plural, solverStatusLabel } from './format'

it('keeps quarter hours exact and rounds averages to one decimal', () => {
  expect(hours(13.25)).toBe('13.25 h')
  expect(hours(127.5)).toBe('127.5 h')
  expect(hours(57)).toBe('57 h')
  expect(hours(70.07)).toBe('70.1 h')
  expect(atHour(113.5)).toBe('hour 113.5')
})

it('shows a missing or non-finite value as unavailable, never as zero', () => {
  expect(hours(null)).toBe('—')
  expect(hours(Number.NaN)).toBe('—')
  expect(atHour(undefined)).toBe('—')
})

it('numbers planning days from the planning start', () => {
  expect(planningDay(0)).toBe('Day 1')
  expect(planningDay(23.75)).toBe('Day 1')
  expect(planningDay(24)).toBe('Day 2')
})

it('uses the singular only for one', () => {
  expect([0, 1, 2].map((count) => plural(count, 'order'))).toEqual([
    '0 orders',
    '1 order',
    '2 orders',
  ])
})

it('claims a proven best plan only for an optimal status', () => {
  expect(solverStatusLabel('OPTIMAL')).toBe('Proven best for this goal')
  expect(solverStatusLabel('FEASIBLE')).toContain('not proven best')
  expect(solverStatusLabel('HEURISTIC_FALLBACK')).toContain('not proven best')
  expect(solverStatusLabel(null)).toBe('Status not recorded')
})
