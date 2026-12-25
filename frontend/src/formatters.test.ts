import { expect, it, vi } from 'vitest'
import { fmt } from './api'
import { hourNumber } from './format'
import { localTime, timeZoneName } from './labels'

const numbers = [
  0,
  -0,
  0.004,
  0.005,
  -0.005,
  1.005,
  2.675,
  13.25,
  70.07,
  -1234.5,
  1e6,
  123456789.125,
  Number.MAX_SAFE_INTEGER,
  -Number.MAX_SAFE_INTEGER,
  1e21,
  Number.MAX_VALUE,
  Number.MIN_VALUE,
]

/** The minutes around the spring and autumn clock changes in North America and Europe. */
const moments = [
  '2026-03-08T07:59:00Z',
  '2026-03-08T08:00:00Z',
  '2026-03-29T00:59:00Z',
  '2026-03-29T01:00:00Z',
  '2026-10-25T00:59:00Z',
  '2026-10-25T01:00:00Z',
  '2026-11-01T06:59:00Z',
  '2026-11-01T07:00:00Z',
  '1969-12-31T23:59:59Z',
  '2026-12-31T23:59:59.999Z',
]

it('writes numbers exactly as toLocaleString did', () => {
  for (const value of numbers) {
    for (const digits of [0, 1, 2, 3]) {
      expect(fmt(value, digits)).toBe(
        value.toLocaleString(undefined, { maximumFractionDigits: digits }),
      )
    }
    const rounded = Math.round(value * 100) / 100
    expect(hourNumber(value)).toBe(
      rounded.toLocaleString(undefined, {
        maximumFractionDigits: Number.isInteger(rounded * 4) ? 2 : 1,
      }),
    )
  }
})

it('still shows a missing or non-finite number as an em dash', () => {
  for (const value of [null, undefined, Number.NaN, Infinity, -Infinity]) {
    expect(fmt(value)).toBe('—')
    expect(hourNumber(value)).toBe('—')
  }
})

it('writes local times exactly as toLocaleString did, and names their zone', () => {
  for (const moment of moments) {
    expect(localTime(moment)).toBe(
      new Date(moment).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }),
    )
  }
  expect(timeZoneName()).toBe(new Intl.DateTimeFormat().resolvedOptions().timeZone)
})

it('builds a handful of formatters however many values are shown', async () => {
  const numberFormats = vi.spyOn(Intl, 'NumberFormat')
  const dateFormats = vi.spyOn(Intl, 'DateTimeFormat')
  // toLocaleString with options builds a formatter of its own on every call, without using Intl.
  const numberStrings = vi.spyOn(Number.prototype, 'toLocaleString')
  const dateStrings = vi.spyOn(Date.prototype, 'toLocaleString')
  vi.resetModules()
  const api = await import('./api')
  const format = await import('./format')
  const labels = await import('./labels')

  for (let i = 0; i < 500; i++) {
    api.fmt(i / 3)
    api.fmt(i, 0)
    api.fmt(i / 7, 2)
    format.hourNumber(i / 4)
    format.hourNumber(i / 7)
    labels.localTime(new Date(Date.UTC(2026, 0, 1, i)).toISOString())
    labels.timeZoneName()
  }

  const withOptions = (calls: unknown[][]) => calls.filter((call) => call[1]).length
  const built =
    numberFormats.mock.calls.length +
    dateFormats.mock.calls.length +
    withOptions(numberStrings.mock.calls) +
    withOptions(dateStrings.mock.calls)
  // One for each of the three digit counts, two for hours and one for local times.
  expect(built).toBe(6)
})
