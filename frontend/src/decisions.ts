import { atHour, hours } from './format'
import type { ExceptionItem, ExceptionKind } from './types'

/** Filter label, then how the kind reads after a count of one and of many. */
export const decisionKinds: Record<ExceptionKind, [label: string, one: string, many: string]> = {
  resource_down: ['Machine down', 'machine down', 'machines down'],
  quality_hold: ['Quality hold', 'order on quality hold', 'orders on quality hold'],
  late_risk: ['Late risk', 'order late or at risk', 'orders late or at risk'],
  stale_data: ['Shift calendar ended', 'ended shift calendar', 'ended shift calendars'],
  transfer_awaiting_receipt: [
    'Awaiting receipt',
    'transfer awaiting receipt',
    'transfers awaiting receipt',
  ],
}

/** Due hours count from hour 0, the start of the plan, so a negative one has already passed. */
export const dueText = (hour: number | null | undefined) =>
  hour != null && hour < 0 ? `${hours(-hour)} past due` : atHour(hour)

/** How long the condition has lasted, in the terms the record supports. */
export function heldFact(item: ExceptionItem): { label: string; value: string } {
  if (item.age_hours == null) return { label: 'Start time', value: 'not recorded' }
  const value = hours(item.age_hours)
  switch (item.kind) {
    case 'quality_hold':
      return { label: 'On hold', value }
    case 'transfer_awaiting_receipt':
      return { label: 'Awaiting receipt', value }
    case 'stale_data':
      return { label: 'Ended', value: `${value} ago` }
    case 'late_risk':
      return (item.due_date_hours ?? 0) < 0
        ? { label: 'Past due', value }
        : { label: 'Order age', value }
    default:
      return { label: 'Lasted', value }
  }
}

/** Records carry exact timestamps; people read dates in their own time zone. */
export const readableTimes = (text: string) =>
  text.replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:[\d.]+)?(Z|[+-]\d{2}:\d{2})/g, (stamp) => {
    const time = new Date(stamp)
    return Number.isNaN(time.getTime())
      ? stamp
      : time.toLocaleString(undefined, {
          day: 'numeric',
          month: 'short',
          year: time.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
          hour: 'numeric',
          minute: '2-digit',
        })
  })
