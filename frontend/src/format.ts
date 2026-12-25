import type { ObjectiveProfile } from './types'

// toLocaleString with options builds a new formatter on every call, so these are built once.
const oneDecimal = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 })
const twoDecimals = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 })

/** Planning runs on a 15-minute grid: quarter hours keep their decimals, averages get one. */
export function hourNumber(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return '—'
  const rounded = Math.round(value * 100) / 100
  return (Number.isInteger(rounded * 4) ? twoDecimals : oneDecimal).format(rounded)
}

/** A length of time: "13.25 h". */
export const hours = (value: number | null | undefined) =>
  value == null || !Number.isFinite(value) ? '—' : `${hourNumber(value)} h`

/** A point on the planning clock: "hour 57". */
export const atHour = (value: number | null | undefined) =>
  value == null || !Number.isFinite(value) ? '—' : `hour ${hourNumber(value)}`

/** The planning day holding an hour; hour 0 to 24 is day 1. */
export const planningDay = (hour: number) => `Day ${Math.floor(hour / 24) + 1}`

export const plural = (count: number, one: string, many = `${one}s`) =>
  `${count.toLocaleString()} ${count === 1 ? one : many}`

/** One name for each plan and measure, used on every page and in the report. */
export const planNames = { baseline: 'FIFO reference', optimized: 'Proposed plan' } as const

export const measureNames = {
  late_orders: 'Late orders',
  weighted_tardiness_hours: 'Priority-weighted late hours',
  furnace_runs: 'Furnace loads',
  furnace_batch_efficiency_pct: 'Average furnace fill',
  makespan_hours: 'Last order finishes',
  avg_wip_age_hours: 'Average order age at completion',
  throughput: 'Orders completed',
} as const

export const goalNotes: Record<ObjectiveProfile, string> = {
  balanced: 'Weighs late hours by priority, then earlier finishes and fewer furnace loads.',
  due_dates: 'Weighs late hours far more heavily than finish times or furnace loads.',
  earlier_completion: 'Finishes orders sooner. It does not limit the number of furnace loads.',
  on_time_delivery: 'Counts how many orders are late. It does not consider how late they are.',
  fewer_furnace_runs: 'Fills furnaces and runs fewer loads, even if some orders finish late.',
}

export function solverStatusLabel(status: string | null | undefined) {
  if (!status) return 'Status not recorded'
  if (status === 'OPTIMAL') return 'Proven best for this goal'
  if (status === 'FEASIBLE') return 'Valid plan, not proven best'
  if (status.startsWith('HEURISTIC')) return 'Valid plan from dispatch rules, not proven best'
  return status.replaceAll('_', ' ').toLowerCase()
}
