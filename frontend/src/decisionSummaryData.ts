/**
 * Pure derivations for the Decision Summary. Every value comes from an API
 * response or the catalog; nothing here estimates or invents a cause.
 */
import type {
  DueDateImpact,
  LateOrder,
  Metrics,
  ScenarioModifiers,
  ScheduledOperation,
  SolverProvenance,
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

/** Lower is better for every listed metric except throughput and batch fill. */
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

export function tradeoffRows(before: Metrics, after: Metrics): TradeoffRow[] {
  const rows = [
    row('late_orders', 'Late orders (projected)', 'orders', before, after),
    row(
      'weighted_tardiness_hours',
      'Priority-weighted late hours (model)',
      'h',
      before,
      after,
      'Sum of hours late × order priority. This is the lateness term the solver minimizes.',
    ),
    row('makespan_hours', 'Schedule span', 'h', before, after),
    row('avg_wip_age_hours', 'Modeled WIP age through completion', 'h', before, after),
    row('furnace_batch_efficiency_pct', 'Furnace batch fill (model)', '%', before, after),
  ]
  const horizon = before.throughput_horizon_hours
  if (horizon != null && horizon === after.throughput_horizon_hours) {
    rows.splice(
      3,
      0,
      row('throughput', `Orders completed within ${horizon} h`, 'orders', before, after),
    )
  }
  return rows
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

const HEURISTIC_REASONS: Record<string, string> = {
  HEURISTIC_SCALE_FALLBACK:
    'This workload exceeded the exact model budget, so a rule-based dispatch built the plan.',
  HEURISTIC_CONTINUOUS_FURNACE:
    'Continuous furnace lanes are scheduled by a rule-based dispatch, not the exact model.',
  HEURISTIC_FALLBACK:
    'The exact model found no plan within its time limit, so its greedy starting plan is shown.',
}

const HEURISTIC_GREEDY_BATCHING = new Set([
  'HEURISTIC_SCALE_FALLBACK',
  'HEURISTIC_CONTINUOUS_FURNACE',
])

export function methodNote(provenance: SolverProvenance | undefined): MethodNote | null {
  if (!provenance) return null
  const seconds =
    provenance.solve_elapsed_ms != null
      ? ` in ${(provenance.solve_elapsed_ms / 1000).toFixed(1)} s`
      : ''
  if (provenance.method === 'CP_SAT') {
    if (provenance.cp_sat_status === 'OPTIMAL' || provenance.solver_status === 'OPTIMAL') {
      return {
        title: 'Exact solver (CP-SAT): proven optimal for this model',
        detail: `No better plan exists under the modeled constraints and objective. Solved${seconds}.`,
        caution: false,
      }
    }
    const gap = provenance.optimality_gap_pct
    return {
      title: 'Exact solver (CP-SAT): feasible, not proven optimal',
      detail:
        `The search stopped at its time limit${seconds}.` +
        (gap != null
          ? ` The best possible plan could score up to ${Math.round(gap)}% better under this objective.`
          : ''),
      caution: true,
    }
  }
  return {
    title: 'Dispatch heuristic: feasible and checked, not proven near-optimal',
    detail:
      (HEURISTIC_REASONS[provenance.solver_status] ?? 'A rule-based method built the plan.') +
      (HEURISTIC_GREEDY_BATCHING.has(provenance.solver_status)
        ? ' It shares a furnace run only among lots ready before the run starts; it does not hold a furnace to fill a batch.'
        : ''),
    caution: true,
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
