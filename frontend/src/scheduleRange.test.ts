// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { dayTicks, scheduleEndHour, shortOrderNumbers } from './scheduleRange'

describe('scheduleEndHour', () => {
  it('keeps a minimum 24-hour view and includes the end of a large schedule', () => {
    expect(scheduleEndHour([])).toBe(24)
    const operations = Array.from({ length: 200_000 }, (_, index) => ({ end_hour: index }))
    expect(scheduleEndHour(operations)).toBe(199_999)
  })
})

describe('shortOrderNumbers', () => {
  it('shortens order numbers only while every order stays distinct', () => {
    expect([...shortOrderNumbers(['WO-DEMO-034', 'WO-DEMO-035']).values()]).toEqual(['034', '035'])
    expect([...shortOrderNumbers(['A-034', 'B-034', 'B-035']).values()]).toEqual([
      'A-034',
      'B-034',
      'B-035',
    ])
  })
})

describe('dayTicks', () => {
  it('labels every day of a short plan and thins the labels of a long one', () => {
    expect(dayTicks(127.5)).toEqual({ hours: [0, 24, 48, 72, 96, 120], everyDays: 1 })
    expect(dayTicks(24 * 60).everyDays).toBe(7)
    expect(dayTicks(24 * 60, 4).everyDays).toBe(2)
    expect(dayTicks(200_000).hours.length).toBeLessThanOrEqual(12)
  })
})
