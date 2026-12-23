/**
 * Pure derivations for the Decision Summary. Every value comes from an API
 * response or the catalog; nothing here estimates or invents a cause.
 */
import { hourNumber, hours, measureNames, plural, solverStatusLabel } from './format'
import type {
  CompareMetrics,
  DueDateImpact,
  LateOrder,
  Metrics,
  ScenarioModifiers,
  ScheduledOperation,
  SolverProvenance,
  TransportCheck,
  ValidationReceipt,
} from './types'

export type Direction = 'better' | 'worse' | 'same' | 'unavailable'

export type TradeoffRow = {
  id: string
  label: string
  before: number | null
  after: number | null
  delta: number | null
  unit: string
  direction: Direction
  note?: string
}

/** Lower is better for every listed measure except orders completed and furnace fill. */
const HIGHER_IS_BETTER = new Set(['throughput', 'furnace_batch_efficiency_pct'])
const EPSILON = 1e-6

function direction(id: string, before: number | null, after: number | null): Direction {
  if (before == null || after == null || !Number.isFinite(before) || !Number.isFinite(after))
    return 'unavailable'
  const delta = after - before
  if (Math.abs(delta) < EPSILON) return 'same'
  const improved = HIGHER_IS_BETTER.has(id) ? delta > 0 : delta < 0
  return improved ? 'better' : 'worse'
}

function row(
  id: keyof Metrics & string,
  label: string,
  unit: string,
  before: Metrics,
  after: Metrics,
  note?: string,
): TradeoffRow {
  const b = before[id] as number | null | undefined
  const a = after[id] as number | null | undefined
  const beforeValue = b ?? null
  const afterValue = a ?? null
  return {
    id,
    label,
    before: beforeValue,
    after: afterValue,
    delta: beforeValue == null || afterValue == null ? null : afterValue - beforeValue,
    unit,
    direction: direction(id, beforeValue, afterValue),
    note,
  }
}

/** A plan without furnace loads reports a fill of zero, which would read as empty furnaces. */
export const furnaceFill = (metrics: CompareMetrics) =>
  metrics.furnace_runs === 0 ? null : (metrics.furnace_batch_efficiency_pct ?? null)

export function tradeoffRows(before: Metrics, after: Metrics): TradeoffRow[] {
  const horizon = before.throughput_horizon_hours
  return [
    row('late_orders', measureNames.late_orders, 'orders', before, after),
    row(
      'weighted_tardiness_hours',
      measureNames.weighted_tardiness_hours,
      'h',
      before,
      after,
      'Each order’s late hours times its priority, added up.',
    ),
    row('furnace_runs', measureNames.furnace_runs, 'loads', before, after),
    row(
      'furnace_batch_efficiency_pct',
      measureNames.furnace_batch_efficiency_pct,
      '%',
      { ...before, furnace_batch_efficiency_pct: furnaceFill(before) as number },
      { ...after, furnace_batch_efficiency_pct: furnaceFill(after) as number },
      'Planned load as a share of furnace capacity. Not measured utilization.',
    ),
    row('makespan_hours', measureNames.makespan_hours, 'h', before, after),
    // Only comparable when both plans count completions over the same hours.
    ...(horizon != null && horizon === after.throughput_horizon_hours
      ? [
          row(
            'throughput',
            `${measureNames.throughput} within ${horizon} h`,
            'orders',
            before,
            after,
          ),
        ]
      : []),
    row(
      'avg_wip_age_hours',
      measureNames.avg_wip_age_hours,
      'h',
      before,
      after,
      'Age so far plus the planned time until the order finishes.',
    ),
  ]
}

/** A change with its sign and unit: "−1 order", "+15.6 points". */
export function changeAmount({ delta, unit }: TradeoffRow): string {
  const amount = hourNumber(Math.abs(delta ?? 0))
  const words =
    unit === '%' ? 'points' : unit !== 'h' && amount === '1' ? unit.replace(/s$/, '') : unit
  return `${(delta ?? 0) > 0 ? '+' : '−'}${amount} ${words}`
}

/** The answer in one or two sentences, from the late-order counts alone. */
export function planVerdict(before: Metrics, after: Metrics): string {
  const reference = before.late_orders as number | null | undefined
  const proposed = after.late_orders as number | null | undefined
  if (reference == null || proposed == null) return 'Late orders were not reported for both plans.'
  if (reference === proposed)
    return proposed === 0
      ? 'Neither plan has late orders.'
      : `Both plans have ${plural(proposed, 'late order')}.`
  return `The proposed plan has ${proposed === 0 ? 'no late orders' : plural(proposed, 'late order')}. The FIFO reference has ${reference === 0 ? 'none' : reference}.`
}

export const joinWords = (parts: string[]) =>
  parts.length < 2 ? parts.join('') : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`

/** What the proposed plan gives up, or null when a missing measure leaves that unknown. */
export function planCosts(before: Metrics, after: Metrics): string | null {
  const rows = tradeoffRows(before, after)
  const phrases: Record<string, (amount: number) => string> = {
    late_orders: (n) => `${plural(n, 'more order is', 'more orders are')} late`,
    weighted_tardiness_hours: (n) => `priority-weighted late hours rise by ${hours(n)}`,
    furnace_runs: (n) => `it runs ${plural(n, 'more furnace load')}`,
    furnace_batch_efficiency_pct: (n) => `average furnace fill drops by ${hourNumber(n)} points`,
    makespan_hours: (n) => `the last order finishes ${hours(n)} later`,
    throughput: (n) =>
      `${plural(n, 'fewer order finishes', 'fewer orders finish')} within ${before.throughput_horizon_hours} h`,
    avg_wip_age_hours: (n) => `orders are ${hours(n)} older on average when they finish`,
  }
  const costs = rows
    .filter((item) => item.direction === 'worse')
    .map((item) => phrases[item.id](Math.abs(item.delta ?? 0)))
  if (costs.length > 0) return `The cost: ${joinWords(costs)}.`
  return rows.some((item) => item.direction === 'unavailable')
    ? null
    : 'No measure below is worse than in the FIFO reference.'
}

export type LatenessChange = {
  work_order_id: string
  wo_number: string
  priority: number
  /** Hours late in each plan; null means on time. */
  before: number | null
  after: number | null
  change: 'becomes' | 'still' | 'recovers'
}

/** Every order that is late in either plan: newly late first, then by priority and hours late. */
export function latenessChanges(before: LateOrder[], after: LateOrder[]): LatenessChange[] {
  const lateBefore = new Map(before.map((order) => [order.work_order_id, order]))
  const lateAfter = new Map(after.map((order) => [order.work_order_id, order]))
  const rank = { becomes: 0, still: 1, recovers: 2 }
  return [...new Map([...lateBefore, ...lateAfter]).values()]
    .map((order): LatenessChange => {
      const was = lateBefore.get(order.work_order_id)
      const is = lateAfter.get(order.work_order_id)
      return {
        work_order_id: order.work_order_id,
        wo_number: order.wo_number,
        priority: order.priority,
        before: was?.delay_hours ?? null,
        after: is?.delay_hours ?? null,
        change: !was ? 'becomes' : is ? 'still' : 'recovers',
      }
    })
    .sort(
      (a, b) =>
        rank[a.change] - rank[b.change] ||
        b.priority - a.priority ||
        (b.after ?? b.before ?? 0) - (a.after ?? a.before ?? 0) ||
        a.wo_number.localeCompare(b.wo_number),
    )
}

export function lateHoursByPriority(changes: LatenessChange[]) {
  const byPriority = new Map<
    number,
    { before: { orders: number; hours: number }; after: { orders: number; hours: number } }
  >()
  for (const change of changes) {
    const totals = byPriority.get(change.priority) ?? {
      before: { orders: 0, hours: 0 },
      after: { orders: 0, hours: 0 },
    }
    for (const plan of ['before', 'after'] as const) {
      const late = change[plan]
      if (late == null) continue
      totals[plan].orders += 1
      totals[plan].hours += late
    }
    byPriority.set(change.priority, totals)
  }
  return [...byPriority]
    .map(([priority, totals]) => ({ priority, ...totals }))
    .sort((a, b) => b.priority - a.priority)
}

const pct = (before: number, after: number) => Math.round((Math.abs(after - before) / before) * 100)

const sign = (value: number) => (Math.abs(value) < EPSILON ? 0 : Math.sign(value))

/** Late-order count and priority-weighted lateness moved in opposite directions. */
export function isMixedLateness(before: Metrics, after: Metrics): boolean {
  return (
    sign(after.late_orders - before.late_orders) *
      sign(after.weighted_tardiness_hours - before.weighted_tardiness_hours) <
    0
  )
}

/** One sentence that always states both lateness measures. */
export function lateVerdict(before: Metrics, after: Metrics): string {
  const countDelta = after.late_orders - before.late_orders
  const weightedBefore = before.weighted_tardiness_hours
  const weightedAfter = after.weighted_tardiness_hours
  const weightedDelta = weightedAfter - weightedBefore
  const count =
    countDelta === 0
      ? 'the same number of late orders'
      : `${Math.abs(countDelta)} ${countDelta > 0 ? 'more' : 'fewer'} late order${Math.abs(countDelta) === 1 ? '' : 's'}`
  const weighted =
    Math.abs(weightedDelta) < EPSILON
      ? 'the same priority-weighted late hours'
      : weightedBefore > 0
        ? `${pct(weightedBefore, weightedAfter)}% ${weightedDelta > 0 ? 'more' : 'fewer'} priority-weighted late hours`
        : `${Math.round(Math.abs(weightedDelta))} ${weightedDelta > 0 ? 'more' : 'fewer'} priority-weighted late hours`
  const signs = [sign(countDelta), sign(weightedDelta)]
  const prefix =
    signs[0] * signs[1] < 0
      ? 'Mixed'
      : signs.every((sign) => sign <= 0) && signs.some((sign) => sign < 0)
        ? 'Better on lateness'
        : signs.every((sign) => sign >= 0) && signs.some((sign) => sign > 0)
          ? 'Worse on lateness'
          : 'No change in lateness'
  return `${prefix}: ${count}, ${weighted}.`
}

export type OrderMove = {
  work_order_id: string
  wo_number: string
  before_completion: number
  after_completion: number
  completion_delta: number
  reassigned: { stage: string; from: string; to: string }[]
  late_explanation?: string
}

export type ChangeSummary = {
  orders_compared: number
  earlier: number
  later: number
  unchanged: number
  reassigned_orders: number
  top_moves: OrderMove[]
  identical: boolean
}

const operationKey = (op: ScheduledOperation) =>
  op.operation_key ?? `${op.work_order_id}|${op.stage}`

/** Compare two full timelines order by order. */
export function compareSchedules(
  before: ScheduledOperation[],
  after: ScheduledOperation[],
  lateAfter: LateOrder[] = [],
  limit = 3,
): ChangeSummary {
  const completion = (operations: ScheduledOperation[]) => {
    const byOrder = new Map<string, { end: number; wo: string }>()
    for (const op of operations) {
      const current = byOrder.get(op.work_order_id)
      if (!current || op.end_hour > current.end)
        byOrder.set(op.work_order_id, { end: op.end_hour, wo: op.wo_number })
    }
    return byOrder
  }
  const beforeEnd = completion(before)
  const afterEnd = completion(after)
  const beforeOps = new Map(before.map((op) => [operationKey(op), op]))
  const reassignedBy = new Map<string, OrderMove['reassigned']>()
  let identical = before.length === after.length
  for (const op of after) {
    const previous = beforeOps.get(operationKey(op))
    if (
      !previous ||
      previous.resource_id !== op.resource_id ||
      Math.abs(previous.start_hour - op.start_hour) > EPSILON ||
      Math.abs(previous.end_hour - op.end_hour) > EPSILON
    )
      identical = false
    if (previous && previous.resource_id !== op.resource_id) {
      const list = reassignedBy.get(op.work_order_id) ?? []
      list.push({ stage: op.stage, from: previous.resource_name, to: op.resource_name })
      reassignedBy.set(op.work_order_id, list)
    }
  }
  const explanations = new Map(lateAfter.map((late) => [late.work_order_id, late.explanation]))
  const moves: OrderMove[] = []
  let earlier = 0
  let later = 0
  let unchanged = 0
  for (const [orderId, afterValue] of afterEnd) {
    const beforeValue = beforeEnd.get(orderId)
    if (!beforeValue) continue
    const delta = afterValue.end - beforeValue.end
    if (Math.abs(delta) < EPSILON) unchanged += 1
    else if (delta < 0) earlier += 1
    else later += 1
    moves.push({
      work_order_id: orderId,
      wo_number: afterValue.wo,
      before_completion: beforeValue.end,
      after_completion: afterValue.end,
      completion_delta: delta,
      reassigned: reassignedBy.get(orderId) ?? [],
      late_explanation: explanations.get(orderId),
    })
  }
  moves.sort(
    (a, b) =>
      Math.abs(b.completion_delta) - Math.abs(a.completion_delta) ||
      a.wo_number.localeCompare(b.wo_number),
  )
  return {
    orders_compared: moves.length,
    earlier,
    later,
    unchanged,
    reassigned_orders: reassignedBy.size,
    top_moves: moves.filter((move) => Math.abs(move.completion_delta) >= EPSILON).slice(0, limit),
    identical,
  }
}

/** A stable fingerprint for "did another objective return this same plan?". */
export function scheduleFingerprint(operations: ScheduledOperation[]): string {
  return operations
    .map((op) => `${operationKey(op)}@${op.resource_id}:${op.start_hour}-${op.end_hour}`)
    .sort()
    .join(';')
}

export type MethodNote = { title: string; detail: string; caution: boolean }

/** Why dispatch rules, not the exact solver, built this plan. */
function dispatchReason(provenance: SolverProvenance): string {
  if (provenance.solver_status === 'HEURISTIC_CONTINUOUS_FURNACE')
    return 'Dispatch rules built this plan because it uses continuous furnaces. The exact solver was not run.'
  if (provenance.solver_status === 'HEURISTIC_SCALE_FALLBACK')
    return provenance.operation_pins
      ? 'Dispatch rules built this plan. The exact solver was not run, because of the size of the workload or the steps kept from a saved plan.'
      : 'Dispatch rules built this plan because the workload is above the exact solver’s size limit.'
  if (provenance.solver_status === 'HEURISTIC_FALLBACK')
    return provenance.cp_sat_status === 'FEASIBLE' || provenance.cp_sat_status === 'OPTIMAL'
      ? 'Dispatch rules built this plan. The exact solver also returned one, but it scored worse or did not pass the independent checks.'
      : 'Dispatch rules built this plan because the exact solver found none within its search limit.'
  return 'Dispatch rules built this plan.'
}

export function methodNote(provenance: SolverProvenance | undefined): MethodNote | null {
  if (!provenance) return null
  const title = solverStatusLabel(provenance.solver_status)
  if (provenance.solver_status === 'OPTIMAL')
    return {
      title,
      detail: 'The solver proved that no valid plan in this model scores better on this goal.',
      caution: false,
    }
  // With a proven limit the distance is known (see scoreNote), so only "best" stays unproven.
  const unproven =
    provenance.optimality_gap_pct == null
      ? 'The solver has not proven how close this plan is to the best possible one.'
      : 'The solver has not proven that this is the best possible plan.'
  return provenance.method === 'HEURISTIC'
    ? { title, detail: `${dispatchReason(provenance)} ${unproven}`, caution: true }
    : { title, detail: unproven, caution: false }
}

/** The score behind the status, for the method disclosure. */
export function scoreNote(provenance: SolverProvenance | undefined): string | null {
  if (provenance?.objective_value == null) return null
  const score = `This plan scores ${hourNumber(provenance.objective_value)} on its goal. Lower is better.`
  if (provenance.objective_lower_bound == null)
    return `${score} No limit was proven for the best possible score.`
  const gap = provenance.optimality_gap_pct
  return `${score} The proven limit is ${hourNumber(provenance.objective_lower_bound)}: no plan in this model can score below it.${
    gap != null && provenance.solver_status !== 'OPTIMAL'
      ? ` A better plan, if one exists, could lower the score by ${gap < 0.1 ? 'less than 0.1' : `at most ${hourNumber(Math.ceil(gap * 10) / 10)}`}%.`
      : ''
  }`
}

/** What is known about trucks and docks for a plan that moves orders between plants. */
export function transportText(
  transport: TransportCheck | undefined,
  constrained: boolean | undefined,
): string {
  switch (transport?.status) {
    case 'feasible':
      return `Truck and dock capacity checked: ${plural(transport.trips, 'trip fits', 'trips fit')}.${constrained ? ' The solver planned the trips together with production.' : ''} An administrator still confirms capacity when releasing the plan.`
    case 'over_capacity':
      return `Truck and dock capacity do not fit this plan. ${transport.detail ?? ''} Releasing it is blocked until capacity changes or the plan is optimized again.`
    case 'not_checked':
      return `Truck and dock capacity could not be checked for this plan${transport.detail ? `: ${transport.detail}` : ''}. An administrator checks capacity when releasing the plan.`
    case 'not_configured':
      return 'Transfer time is planned. Truck and dock capacity are not set up, so they were not checked, and the plan cannot be released until they are.'
    default:
      return 'Transfer time is planned. Truck and dock capacity are checked when an administrator releases the plan, not in this comparison.'
  }
}

/** Removing capacity cannot improve the best possible plan. */
export function capacityOnlyImprovement(
  inputs: ScenarioModifiers | undefined,
  reference: SolverProvenance | undefined,
  scenario: SolverProvenance | undefined,
): boolean {
  if (!inputs || !reference || !scenario) return false
  const capacityOnly =
    (inputs.down_resource_ids.length > 0 || (inputs.resource_outages?.length ?? 0) > 0) &&
    inputs.rush_order_ids.length === 0 &&
    (inputs.order_overrides?.length ?? 0) === 0 &&
    inputs.demand_spike_pct === 0
  return (
    capacityOnly &&
    reference.objective_profile === scenario.objective_profile &&
    reference.objective_value != null &&
    scenario.objective_value != null &&
    scenario.objective_value < reference.objective_value
  )
}

export function checkedFamilies(receipt: ValidationReceipt | undefined) {
  if (!receipt) return null
  return {
    applied: receipt.rule_families.filter((family) => family.checked > 0),
    notApplicable: receipt.rule_families.filter((family) => family.checked === 0),
  }
}

export type ScenarioChange = {
  changed: number
  newlyLate: number
  recovered: number
  top: DueDateImpact[]
}

export function scenarioChanges(impact: DueDateImpact[], limit = 3): ScenarioChange {
  return {
    changed: impact.length,
    newlyLate: impact.filter((item) => item.late_scenario && !item.late_before).length,
    recovered: impact.filter((item) => item.late_before && !item.late_scenario).length,
    top: [...impact]
      .sort(
        (a, b) =>
          Math.abs(b.completion_delta_hours) - Math.abs(a.completion_delta_hours) ||
          a.wo_number.localeCompare(b.wo_number),
      )
      .slice(0, limit),
  }
}

/** Orders whose operations run at more than one plant in this plan. */
export function crossPlantOrders(operations: ScheduledOperation[]): number {
  const plants = new Map<string, Set<string>>()
  for (const op of operations) {
    const set = plants.get(op.work_order_id) ?? new Set<string>()
    set.add(op.plant)
    plants.set(op.work_order_id, set)
  }
  return [...plants.values()].filter((set) => set.size > 1).length
}
