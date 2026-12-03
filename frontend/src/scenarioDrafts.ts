import type { OrderOverride, PlanningStep, Resource, WorkOrder } from './types'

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

export const scenarioTimeField = (planningStep: PlanningStep) =>
  planningStep < 15 ? { max: 60000, step: planningStep } : { max: 1000, step: 0.25 }

export const scenarioHour = (value: string, planningStep: PlanningStep) =>
  planningStep < 15 ? Number((Number(value) / 60).toFixed(9)) : Number(value)

export const scenarioOrderFields = (planningStep: PlanningStep) =>
  orderChangeFields.map((field) =>
    field.key === 'due_date_hours' && planningStep < 15
      ? { ...field, label: 'Scenario due minute', min: -60000, ...scenarioTimeField(planningStep) }
      : field,
  )

export function scenarioOutageTime(
  { start_hour, end_hour }: { start_hour: number; end_hour: number },
  planningStep: PlanningStep,
) {
  return planningStep < 15
    ? `minutes ${Math.round(start_hour * 60)}–${Math.round(end_hour * 60)}`
    : `hours ${start_hour}–${end_hour}`
}

export function scenarioOrderSummary(change: OrderOverride, planningStep: PlanningStep) {
  return scenarioOrderFields(planningStep)
    .flatMap(({ key, label }) => {
      const value = change[key]
      if (value === undefined) return []
      const displayValue =
        key === 'due_date_hours' && planningStep < 15 ? Math.round(value * 60) : value
      return [`${label} ${displayValue}`]
    })
    .join(' · ')
}

export function outageProblems(
  row: OutageDraft,
  rows: OutageDraft[],
  resources: Resource[],
  planningStep: PlanningStep,
) {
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
  const { max, step } = scenarioTimeField(planningStep)
  const invalidWindow = Boolean(
    row.window &&
    (!row.window.start ||
      !row.window.end ||
      !Number.isInteger(start / step) ||
      !Number.isInteger(end / step) ||
      start < 0 ||
      end > max ||
      end <= start),
  )
  return { missing, conflict, invalidWindow }
}

export function orderProblems(
  row: OrderDraft,
  rows: OrderDraft[],
  orders: WorkOrder[],
  planningStep: PlanningStep,
) {
  const missing = Boolean(row.order && !orders.some((order) => order.id === row.order))
  const conflict = Boolean(
    row.order && rows.some((other) => other.key !== row.key && other.order === row.order),
  )
  const invalidOverride = Boolean(
    row.override &&
    (orderChangeFields.every(({ key }) => !row.override?.[key]) ||
      scenarioOrderFields(planningStep).some(({ key, min, max, step }) => {
        const input = row.override?.[key]
        const value = Number(input)
        return input && (value < min || value > max || !Number.isInteger(value / step))
      })),
  )
  return { missing, conflict, invalidOverride }
}

export function scenarioOverrides(rows: OrderDraft[], planningStep: PlanningStep) {
  return rows.flatMap(({ order, override }) => {
    if (!order || !override) return []
    const payload: OrderOverride = { work_order_id: order }
    for (const { key } of orderChangeFields) {
      if (override[key]) {
        payload[key] =
          key === 'due_date_hours'
            ? scenarioHour(override[key], planningStep)
            : Number(override[key])
      }
    }
    return [payload]
  })
}
