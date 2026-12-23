import { furnaceCycleKey } from './api'
import { hourNumber, hours } from './format'
import { stages } from './stages'
import type { ScheduledOperation } from './types'

/** Determine the timeline extent without spreading an unbounded operation list into a call. */
export function scheduleEndHour(operations: readonly { end_hour: number }[]): number {
  return operations.reduce((maximum, operation) => Math.max(maximum, operation.end_hour), 24)
}

export type TimelineOperation = Omit<ScheduledOperation, 'is_late'> & { is_late: boolean | null }
export type Machine = { id: string; name: string; plant: string; stage: string }

/** One drawn bar: a single operation, or every operation that shares one furnace load. */
export type Mark<T> = { key: string; items: T[] }

export const rowHeight = 25
export const headingHeight = 23

type TimeInterval = { start_hour: number; end_hour: number }

export function layoutScheduleRow<T extends TimeInterval>(items: readonly T[], maxHour: number) {
  const laneEnds: number[] = []
  const bars = [...items]
    .sort((a, b) => a.start_hour - b.start_hour || a.end_hour - b.end_hour)
    .map((item) => {
      const availableLane = laneEnds.findIndex((end) => end <= item.start_hour)
      const slot = availableLane === -1 ? laneEnds.length : availableLane
      laneEnds[slot] = item.end_hour
      const left = Math.max(0, (item.start_hour / maxHour) * 100)
      const width = (Math.max(0, item.end_hour - item.start_hour) / maxHour) * 100
      return { item, slot, left, width: Math.min(width, 100 - left) }
    })

  return { bars, laneCount: laneEnds.length }
}

/** Group operations into bars. Keys do not depend on the plan, except for shared furnace loads. */
export function timelineMarks<T extends TimelineOperation>(operations: readonly T[]): Mark<T>[] {
  const loads = new Map<string, Mark<T>>()
  const seen = new Map<string, number>()
  const marks: Mark<T>[] = []
  for (const item of operations) {
    const loadKey = furnaceCycleKey(item)
    const load = loadKey && loads.get(loadKey)
    if (load) {
      load.items.push(item)
      continue
    }
    const step = `${item.work_order_id}|${item.stage}`
    const repeat = seen.get(step) ?? 0
    seen.set(step, repeat + 1)
    const mark = { key: `${step}|${repeat}`, items: [item] }
    if (loadKey) loads.set(loadKey, mark)
    marks.push(mark)
  }
  return marks
}

const routeIndex = (stage: string) => {
  const index = stages.findIndex((item) => item.name === stage)
  return index === -1 ? stages.length : index
}

export type TimelineRow<T> = Machine & {
  y: number
  height: number
  bars: {
    mark: Mark<T>
    slot: number
    left: number
    width: number
    /** Free space beside the bar, for a label that must not cover other work. */
    before: number
    after: number
  }[]
}
export type TimelineGroup<T> = { stage: string; y: number; rows: TimelineRow<T>[] }

/** Rows in route order, then plant, then machine. Positions are pixels down and percent across. */
export function timelineRows<T extends TimelineOperation>(
  marks: readonly Mark<T>[],
  maxHour: number,
  idleMachines: readonly Machine[] = [],
): { groups: TimelineGroup<T>[]; height: number } {
  const rows = new Map<string, { machine: Machine; marks: Mark<T>[] }>()
  const rowFor = (machine: Machine) => {
    const key = `${machine.stage}|${machine.id}`
    const row = rows.get(key) ?? { machine, marks: [] }
    rows.set(key, row)
    return row
  }
  for (const mark of marks) {
    const { resource_id: id, resource_name: name, plant, stage } = mark.items[0]
    rowFor({ id, name, plant, stage }).marks.push(mark)
  }
  idleMachines.forEach(rowFor)

  const order = new Intl.Collator(undefined, { numeric: true }).compare
  const sorted = [...rows.values()].sort(
    ({ machine: a }, { machine: b }) =>
      routeIndex(a.stage) - routeIndex(b.stage) ||
      order(a.stage, b.stage) ||
      order(a.plant, b.plant) ||
      order(a.name, b.name),
  )
  const groups: TimelineGroup<T>[] = []
  let y = 0
  for (const { machine, marks: rowMarks } of sorted) {
    let group = groups.at(-1)
    if (group?.stage !== machine.stage) {
      group = { stage: machine.stage, y, rows: [] }
      groups.push(group)
      y += headingHeight
    }
    const { bars, laneCount } = layoutScheduleRow(
      rowMarks.map((mark) => ({
        mark,
        start_hour: mark.items[0].start_hour,
        end_hour: mark.items[0].end_hour,
      })),
      maxHour,
    )
    const height = Math.max(1, laneCount) * rowHeight
    group.rows.push({
      ...machine,
      y,
      height,
      bars: bars.map(({ item, slot, left, width }, index) => {
        const next = bars.slice(index + 1).find((bar) => bar.slot === slot)
        const previous = bars.slice(0, index).findLast((bar) => bar.slot === slot)
        return {
          mark: item.mark,
          slot,
          left,
          width,
          before: Math.max(0, left - (previous ? previous.left + previous.width : 0)),
          after: Math.max(0, (next?.left ?? 100) - left - width),
        }
      }),
    })
    y += height
  }
  return { groups, height: y }
}

/** "WO-DEMO-034" becomes "034" when that is enough to tell every order in the plan apart. */
export function shortOrderNumbers(numbers: Iterable<string>): Map<string, string> {
  const full = [...new Set(numbers)]
  const short = full.map((number) => /[^-_/\s]+$/.exec(number)?.[0] ?? number)
  const clear = new Set(short).size === full.length
  return new Map(full.map((number, index) => [number, clear ? short[index] : number]))
}

/** Hours where a day label is drawn: every day, or fewer when the labels would touch. */
export function dayTicks(maxHour: number, zoom = 1): { hours: number[]; everyDays: number } {
  const days = Math.ceil(maxHour / 24)
  const room = 12 * zoom
  const everyDays =
    [1, 2, 7, 14, 28].find((step) => days / step <= room) ?? 28 * Math.ceil(days / 28 / room)
  return {
    hours: Array.from(
      { length: Math.ceil(days / everyDays) },
      (_, index) => index * everyDays * 24,
    ),
    everyDays,
  }
}

/** How an order ends. Hours are null unless the order is late and its due hour is known. */
export type OrderResult = { late: boolean | null; hoursLate: number | null }

export function lateWords({ late, hoursLate }: OrderResult) {
  if (late === null) return 'Status unavailable'
  if (!late) return 'On time'
  return hoursLate === null ? 'Late' : `${hours(hoursLate)} late`
}

export function timeRange({ start_hour, end_hour }: { start_hour: number; end_hour: number }) {
  return `Hour ${hourNumber(start_hour)} to ${hourNumber(end_hour)}`
}
