import type { OrderOverride, Resource, WorkOrder } from './types'

export const orderChangeFields = [
  { key: 'quantity', label: 'Scenario quantity', min: 1, max: 2_147_483_647, step: 1 },
  { key: 'due_date_hours', label: 'Scenario due hour', min: -1000, max: 1000, step: 0.25 },
  { key: 'priority', label: 'Scenario priority', min: 1, max: 5, step: 1 },
] as const

type OrderChange = Record<(typeof orderChangeFields)[number]['key'], string>
export type OutageDraft = {
  key: number
  machine: string
  window: { start: string; end: string } | null
}
export type OrderDraft = { key: number; order: string; override: OrderChange | null }
export const firstOutage: OutageDraft = { key: 0, machine: '', window: null }
export const firstOrder: OrderDraft = { key: 0, order: '', override: null }
export const scenarioChangeLimit = 50

export function outageProblems(row: OutageDraft, rows: OutageDraft[], resources: Resource[]) {
  const missing = Boolean(row.machine && !resources.some((resource) => resource.id === row.machine))
  const conflict = Boolean(
    row.machine &&
    rows.some(
      (other) =>
        other.key !== row.key && other.machine === row.machine && (!other.window || !row.window),
    ),
  )
  const start = Number(row.window?.start)
  const end = Number(row.window?.end)
  const invalidWindow = Boolean(
    row.window &&
    (!row.window.start ||
      !row.window.end ||
      !Number.isInteger(start * 4) ||
      !Number.isInteger(end * 4) ||
      start < 0 ||
      end > 1000 ||
      end <= start),
  )
  return { missing, conflict, invalidWindow }
}

export function orderProblems(row: OrderDraft, rows: OrderDraft[], orders: WorkOrder[]) {
  const missing = Boolean(row.order && !orders.some((order) => order.id === row.order))
  const conflict = Boolean(
    row.order && rows.some((other) => other.key !== row.key && other.order === row.order),
  )
  const invalidOverride = Boolean(
    row.override &&
    (orderChangeFields.every(({ key }) => !row.override?.[key]) ||
      orderChangeFields.some(({ key, min, max, step }) => {
        const input = row.override?.[key]
        const value = Number(input)
        return input && (value < min || value > max || !Number.isInteger(value / step))
      })),
  )
  return { missing, conflict, invalidOverride }
}

export function scenarioOverrides(rows: OrderDraft[]) {
  return rows.flatMap(({ order, override }) => {
    if (!order || !override) return []
    const payload: OrderOverride = { work_order_id: order }
    for (const { key } of orderChangeFields) {
      if (override[key]) payload[key] = Number(override[key])
    }
    return [payload]
  })
}
