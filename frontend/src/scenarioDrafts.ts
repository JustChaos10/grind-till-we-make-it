import { hourNumber } from './format'
import type { OrderOverride, PlanningStep, Resource, ScenarioModifiers, WorkOrder } from './types'

export const orderChangeFields = [
  { key: 'quantity', label: 'New quantity', min: 1, max: 2_147_483_647, step: 1 },
  { key: 'due_date_hours', label: 'New due hour', min: -1000, max: 1000, step: 0.25 },
  { key: 'priority', label: 'New priority', min: 1, max: 5, step: 1 },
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
      ? { ...field, label: 'New due minute', min: -60000, ...scenarioTimeField(planningStep) }
      : field,
  )

export function scenarioOutageTime(
  { start_hour, end_hour }: { start_hour: number; end_hour: number },
  planningStep: PlanningStep,
) {
  return planningStep < 15
    ? `from minute ${Math.round(start_hour * 60)} to ${Math.round(end_hour * 60)}`
    : `from hour ${hourNumber(start_hour)} to ${hourNumber(end_hour)}`
}

export function scenarioOrderSummary(change: OrderOverride, planningStep: PlanningStep) {
  return scenarioOrderFields(planningStep)
    .flatMap(({ key, label }) => {
      const value = change[key]
      if (value === undefined) return []
      const displayValue =
        key === 'due_date_hours' && planningStep < 15 ? Math.round(value * 60) : value
      return [`${label.toLowerCase()} ${displayValue}`]
    })
    .join(', ')
}

const listed = (items: string[]) =>
  items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`

/** What a scenario changes, as a lead-in for its verdict and as one full line. */
export function describeScenario(
  inputs: ScenarioModifiers,
  resources: Pick<Resource, 'id' | 'name'>[],
  orders: Pick<WorkOrder, 'id' | 'wo_number'>[],
  planningStep: PlanningStep,
) {
  const machine = (id: string) => resources.find((item) => item.id === id)?.name ?? id
  const order = (id: string) => orders.find((item) => item.id === id)?.wo_number ?? id
  const changes = [
    ...inputs.down_resource_ids.map((id) => ({
      short: `${machine(id)} down`,
      full: `${machine(id)} unavailable for the whole plan`,
    })),
    ...(inputs.resource_outages ?? []).map((outage) => {
      const time = scenarioOutageTime(outage, planningStep)
      return {
        short: `${machine(outage.resource_id)} down ${time}`,
        full: `${machine(outage.resource_id)} unavailable ${time}`,
      }
    }),
    ...inputs.rush_order_ids.map((id) => ({
      short: `${order(id)} rushed`,
      full: `${order(id)} rushed: priority 5, due by hour 24`,
    })),
    ...(inputs.order_overrides ?? []).map((change) => ({
      short: `${order(change.work_order_id)} changed`,
      full: `${order(change.work_order_id)}: ${scenarioOrderSummary(change, planningStep)}`,
    })),
    ...(inputs.demand_spike_pct
      ? [
          {
            short: `${inputs.demand_spike_pct}% more demand`,
            full: `Order quantities raised by ${inputs.demand_spike_pct}%`,
          },
        ]
      : []),
  ]
  return {
    lead:
      changes.length === 0
        ? 'With nothing changed'
        : changes.length > 3
          ? `With these ${changes.length} changes`
          : `With ${listed(changes.map((change) => change.short))}`,
    line: changes.map((change) => change.full).join(' · ') || 'No changes entered',
  }
}

const noMachine = /^No active compatible resource for (.+) at (.+)$/
const lockedMachine = /^locked resource (.+) is unavailable for (.+) at .+$/
const tooSmall = /^No compatible (debinding vessel can hold|furnace has capacity) /

/** The planner found no way to make the plan at all. This is an answer, not a fault. */
export const isNoPlan = (message: string) =>
  [noMachine, lockedMachine, tooSmall].some((pattern) => pattern.test(message))

/**
 * Why no plan exists, in plain words, and whether the entered change can be the cause. The same
 * message comes back when the open orders cannot be planned even without the change.
 */
export function explainNoPlan(
  message: string,
  inputs: ScenarioModifiers | undefined,
  resources: Pick<Resource, 'id' | 'name' | 'stage'>[],
) {
  const down = inputs?.down_resource_ids ?? []
  const larger = Boolean(
    inputs &&
    (inputs.demand_spike_pct > 0 || inputs.order_overrides?.some((row) => row.quantity != null)),
  )
  const locked = lockedMachine.exec(message)
  if (locked) {
    const name = resources.find((item) => item.id === locked[1])?.name ?? locked[1]
    return {
      text: `${locked[2]} must run on ${name}, which is not available.`,
      fromChange: down.includes(locked[1]),
    }
  }
  const missing = noMachine.exec(message)
  if (missing) {
    const [, order, stage] = missing
    const outage = resources.some((item) => down.includes(item.id) && item.stage === stage)
    return {
      text: `No ${outage ? 'other' : 'available'} machine can do the ${stage} step of ${order}${larger ? ' at this quantity' : ''}.`,
      fromChange: outage || larger,
    }
  }
  return {
    text: 'No available machine is large enough for this work.',
    fromChange: down.length > 0 || larger,
  }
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
