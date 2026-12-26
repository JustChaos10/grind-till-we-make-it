import type {
  CatalogResponse,
  ObjectiveProfile,
  ScheduledOperation,
  SolverProvenance,
} from './types'

export function furnaceCycleKey(
  operation: Pick<
    ScheduledOperation,
    'stage' | 'batch_id' | 'resource_id' | 'start_hour' | 'end_hour'
  >,
) {
  if (operation.stage !== 'Sintering' || operation.batch_id == null) return null
  return JSON.stringify([
    operation.batch_id,
    operation.resource_id,
    operation.start_hour,
    operation.end_hour,
  ])
}

export const objectiveLabels: Record<ObjectiveProfile, string> = {
  balanced: 'Balanced',
  due_dates: 'Prioritize due dates',
  earlier_completion: 'Prioritize earlier completion',
  on_time_delivery: 'Maximize on-time orders',
  fewer_furnace_runs: 'Use fewer furnace loads',
}

// Tables call fmt for every cell, and building a formatter costs far more than using one.
const numberFormats = new Map<number, Intl.NumberFormat>()
function numberFormat(digits: number) {
  let format = numberFormats.get(digits)
  if (!format) {
    format = new Intl.NumberFormat(undefined, { maximumFractionDigits: digits })
    numberFormats.set(digits, format)
  }
  return format
}

export const fmt = (value: number | null | undefined, digits = 1) =>
  value == null || !Number.isFinite(value) ? '—' : numberFormat(digits).format(value)

export function solverSummary(run: SolverProvenance) {
  const method =
    { FIFO_BASELINE: 'FIFO baseline', CP_SAT: 'CP-SAT', HEURISTIC: 'Heuristic' }[run.method] ??
    run.method
  const summary = [
    method,
    run.solver_status.replaceAll('_', ' ').toLowerCase(),
    `${fmt(run.solve_elapsed_ms, 2)} ms`,
  ]
  if (run.objective_profile) {
    const label = objectiveLabels[run.objective_profile]
    summary.push(run.objective_value != null ? label : `${label} requested`)
  }
  if (run.objective_value != null && run.objective_lower_bound != null) {
    summary.push(
      `Model score ${fmt(run.objective_value, 2)}, lower bound ${fmt(run.objective_lower_bound, 2)}`,
    )
  }
  if (run.optimality_gap_pct != null) {
    const gap = run.optimality_gap_pct
    const label = run.method === 'CP_SAT' ? 'Optimality gap' : 'Gap upper bound'
    summary.push(`${label} ${gap > 0 && gap < 0.01 ? '<0.01' : fmt(gap, 2)}%`)
  }
  return summary.join(' · ')
}

export class ApiError extends Error {
  detail: unknown

  constructor(message: string, detail: unknown) {
    super(message)
    this.detail = detail
  }
}

/** Sends a request and turns every failure into a message a person can act on. */
async function send(path: string, options?: RequestInit): Promise<Response> {
  let response: Response
  const given = options?.headers
  // Spreading a Headers instance would drop everything in it, so one is sent as it is.
  const headers =
    given instanceof Headers ? given : { 'Content-Type': 'application/json', ...given }
  try {
    response = await fetch(path, { ...options, headers })
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error
    if (error instanceof TypeError) {
      throw new Error('Could not connect to the IndoFlow API. Check the connection and try again.')
    }
    throw error
  }
  if (!response.ok) {
    const apiUnavailable = [502, 503, 504].includes(response.status)
    let message = apiUnavailable
      ? 'The IndoFlow API is unavailable. Try again. If the problem continues, ask your administrator to check the API connection.'
      : `${response.status} ${response.statusText}`
    let detail: unknown
    try {
      const body = await response.json()
      detail = body.detail
      message = describeApiError(body.detail) || body.message || message
    } catch {
      /* keep the fallback message */
    }
    if (response.status === 401 || response.status === 403) {
      const reason = response.status === 401 ? 'Authentication required' : 'Access denied'
      throw new Error(`${reason}. Ask the administrator to check access through the API proxy.`)
    }
    throw new ApiError(message, detail)
  }
  return response
}

async function apiResponse<T>(path: string, options?: RequestInit) {
  const response = await send(path, options)
  let body: unknown
  try {
    body = await response.json()
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error
    throw invalidResponse(path)
  }
  const validate = responseValidators[path.split('?')[0]]
  if (validate && !validate(body)) throw invalidResponse(path)
  return { data: body as T, headers: response.headers }
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  return (await apiResponse<T>(path, options)).data
}

/** Saves an attachment exactly as it was sent, and returns the name it was given. */
export async function downloadFile(path: string): Promise<string> {
  const response = await send(path)
  const named = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')
  const link = document.createElement('a')
  link.download = named?.[1] ?? 'indoflow-download'
  link.href = URL.createObjectURL(await response.blob())
  link.click()
  // The browser reads the file after the click, so its address is released a little later.
  window.setTimeout(() => URL.revokeObjectURL(link.href), 60_000)
  return link.download
}

export type BrowserRole = 'planner' | 'reviewer' | 'admin'

export async function readCatalog(
  options?: RequestInit,
): Promise<{ catalog: CatalogResponse; access: BrowserRole | null; hasWorkspaceLinks: boolean }> {
  const { data, headers } = await apiResponse<CatalogResponse>('/api/catalog', options)
  const role = headers?.get('X-IndoFlow-Access')
  return {
    catalog: data,
    access: role === 'planner' || role === 'reviewer' || role === 'admin' ? role : null,
    hasWorkspaceLinks: headers?.get('X-IndoFlow-Workspace-Links') === 'yes',
  }
}

function describeApiError(detail: unknown): string | null {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const messages = detail.map((entry) => {
      if (typeof entry === 'string') return entry
      if (!entry || typeof entry !== 'object') return String(entry)
      const item = entry as { loc?: unknown[]; msg?: unknown }
      const location = Array.isArray(item.loc) ? item.loc.map(String).join(' → ') : ''
      return [location, typeof item.msg === 'string' ? item.msg : 'Invalid value']
        .filter(Boolean)
        .join(': ')
    })
    return messages.join('; ')
  }
  if (detail && typeof detail === 'object') {
    const item = detail as { msg?: unknown; message?: unknown }
    return typeof item.msg === 'string'
      ? item.msg
      : typeof item.message === 'string'
        ? item.message
        : JSON.stringify(detail)
  }
  return null
}

// Validate data at the API boundary before it can replace a usable snapshot.
// Metrics may be absent or null: the UI explicitly renders those as unavailable.
type RecordValue = Record<string, unknown>
const record = (value: unknown): value is RecordValue =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
const number = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value)
const string = (value: unknown) => typeof value === 'string'
const optional = (test: (value: unknown) => boolean) => (value: unknown) =>
  value == null || test(value)
const fields = (value: unknown, names: string[], test: (value: unknown) => boolean) =>
  record(value) && names.every((name) => test(value[name]))
const list = (value: unknown, test: (item: unknown) => boolean) =>
  Array.isArray(value) && value.every(test)
const strings = (value: unknown) => list(value, string)
const metrics = (value: unknown) =>
  record(value) &&
  fields(
    value,
    [
      'late_orders',
      'avg_wip_age_hours',
      'throughput',
      'throughput_horizon_hours',
      'furnace_batch_efficiency_pct',
      'furnace_runs',
      'makespan_hours',
      'weighted_tardiness_hours',
    ],
    optional(number),
  ) &&
  fields(value, ['schedule_version_id', 'bottleneck_resource_id'], optional(string)) &&
  (value.resource_busy_hours == null ||
    (record(value.resource_busy_hours) && Object.values(value.resource_busy_hours).every(number)))
const delta = (value: unknown) =>
  record(value) &&
  fields(
    value,
    ['late_orders', 'avg_wip_age_hours', 'throughput', 'furnace_batch_efficiency_pct'],
    optional(number),
  ) &&
  fields(value, ['bottleneck_before', 'bottleneck_after'], optional(string))
const objectiveComparison = (value: unknown) =>
  record(value) &&
  typeof value.profile === 'string' &&
  value.profile in objectiveLabels &&
  fields(value, ['reference_value', 'proposed_value'], number) &&
  typeof value.proposed_worse === 'boolean'
const transportStatuses = [
  'feasible',
  'over_capacity',
  'not_configured',
  'not_checked',
  'no_transfers',
]
const transportCheck = (value: unknown) =>
  record(value) &&
  typeof value.status === 'string' &&
  transportStatuses.includes(value.status) &&
  (value.detail === null || typeof value.detail === 'string') &&
  number(value.trips) &&
  Number.isInteger(value.trips) &&
  value.trips >= 0
const releaseChange = (value: unknown) =>
  record(value) &&
  fields(
    value,
    ['dispatch_id', 'compared', 'unchanged', 'retimed', 'reassigned', 'added', 'no_longer_planned'],
    number,
  ) &&
  string(value.released_at) &&
  list(
    value.largest_moves,
    (move) =>
      fields(
        move,
        ['wo_number', 'stage', 'released_resource_id', 'proposed_resource_id'],
        string,
      ) && fields(move, ['start_shift_hours'], number),
  )
const compareMetrics = (value: unknown) =>
  record(value) && Object.values(value).every((item) => item == null || number(item))
const operation = (value: unknown) =>
  record(value) &&
  fields(
    value,
    ['work_order_id', 'wo_number', 'sku_code', 'resource_id', 'resource_name', 'plant', 'stage'],
    string,
  ) &&
  fields(value, ['start_hour', 'end_hour'], number) &&
  number(value.start_hour) &&
  number(value.end_hour) &&
  value.end_hour >= value.start_hour &&
  fields(value, ['batch_id', 'delay_reason'], optional(string)) &&
  typeof value.is_late === 'boolean'
const lateOrder = (value: unknown) =>
  record(value) &&
  fields(value, ['work_order_id', 'wo_number', 'explanation'], string) &&
  fields(value, ['due_date_hours', 'completion_hours', 'delay_hours', 'priority'], number)
const paired = (value: unknown, test: (item: unknown) => boolean) =>
  record(value) && list(value.baseline, test) && list(value.optimized, test)
const impact = (value: unknown) =>
  record(value) &&
  fields(value, ['work_order_id', 'wo_number'], string) &&
  fields(
    value,
    [
      'due_date_before_hours',
      'due_date_scenario_hours',
      'completion_before_hours',
      'completion_scenario_hours',
      'completion_delta_hours',
      'delay_delta_hours',
    ],
    number,
  ) &&
  typeof value.late_before === 'boolean' &&
  typeof value.late_scenario === 'boolean' &&
  optional(string)(value.plant) &&
  optional(number)(value.priority)

const exceptionKinds = [
  'resource_down',
  'quality_hold',
  'late_risk',
  'stale_data',
  'transfer_awaiting_receipt',
]

const exceptionItem = (item: unknown) =>
  fields(item, ['id', 'title', 'detail'], string) &&
  record(item) &&
  typeof item.kind === 'string' &&
  exceptionKinds.includes(item.kind) &&
  typeof item.severity === 'string' &&
  ['high', 'medium', 'low'].includes(item.severity) &&
  optional(string)(item.subject_id) &&
  fields(item, ['age_hours', 'due_date_hours', 'priority', 'quantity'], optional(number)) &&
  record(item.action) &&
  string(item.action.label) &&
  optional(string)(item.action.target)
const kindCounts = (value: unknown) => record(value) && Object.values(value).every(number)

const workOrder = (order: unknown) =>
  fields(order, ['id', 'wo_number', 'sku_code', 'stage', 'status'], string) &&
  fields(order, ['due_date_hours', 'priority'], number)

const responseValidators: Record<string, (value: unknown) => boolean> = {
  '/api/flow-board': (value) =>
    record(value) &&
    number(value.total_wip_orders) &&
    optional(number)(value.avg_wip_age_hours) &&
    list(
      value.queues,
      (queue) =>
        record(queue) &&
        string(queue.stage) &&
        number(queue.queue_depth) &&
        optional(number)(queue.avg_wip_age_hours),
    ) &&
    strings(value.active_bottleneck_alerts) &&
    optional((alerts) =>
      list(
        alerts,
        (alert) =>
          fields(alert, ['kind', 'title', 'message'], string) &&
          record(alert) &&
          (alert.subject_id == null || string(alert.subject_id)),
      ),
    )(value.alerts) &&
    optional(
      (map) =>
        record(map) &&
        strings(map.plants) &&
        strings(map.stages) &&
        number(map.unassigned_orders) &&
        list(
          map.cells,
          (cell) => fields(cell, ['plant', 'stage'], string) && fields(cell, ['orders'], number),
        ) &&
        list(
          map.transfers,
          (move) =>
            fields(move, ['origin', 'destination', 'stage'], string) &&
            fields(move, ['orders'], number),
        ),
    )(value.route_map) &&
    fields(value, ['orders_on_hold', 'due_within_72h'], optional(number)) &&
    optional((orders) =>
      list(
        orders,
        (order) =>
          fields(order, ['wo_number', 'stage'], string) &&
          fields(order, ['plant'], optional(string)) &&
          fields(order, ['due_date_hours', 'priority'], number),
      ),
    )(value.due_next) &&
    optional(
      (decisions) =>
        record(decisions) &&
        number(decisions.total) &&
        kindCounts(decisions.counts_by_kind) &&
        list(decisions.items, exceptionItem),
    )(value.needs_decision) &&
    optional(
      (dataset) =>
        record(dataset) && string(dataset.dataset_type) && typeof dataset.seed_safe === 'boolean',
    )(value.dataset),
  '/api/exceptions': (value) =>
    record(value) &&
    number(value.total) &&
    string(value.dataset_type) &&
    string(value.generated_at) &&
    kindCounts(value.counts_by_kind) &&
    list(value.items, exceptionItem),
  '/api/catalog': (value) =>
    record(value) &&
    list(value.resources, (resource) =>
      fields(resource, ['id', 'name', 'plant', 'stage', 'status'], string),
    ) &&
    list(value.work_orders, workOrder) &&
    optional((orders) => list(orders, workOrder))(value.held_work_orders),
  '/api/schedule/optimize': (value) =>
    record(value) &&
    record(value.comparison) &&
    metrics(value.comparison.baseline) &&
    metrics(value.comparison.optimized) &&
    delta(value.comparison.delta) &&
    optional(objectiveComparison)(value.comparison.objective) &&
    optional(transportCheck)(value.comparison.transport) &&
    optional(releaseChange)(value.comparison.release_change) &&
    paired(value.gantt, operation) &&
    paired(value.why_late, lateOrder),
  '/api/schedule/promise': (value) =>
    record(value) &&
    fields(value, ['sku_code', 'plant', 'dataset_type'], string) &&
    fields(
      value,
      ['quantity', 'priority', 'planned_completion_hours', 'requested_due_hours', 'late_by_hours'],
      number,
    ) &&
    fields(
      value,
      ['on_time', 'search_noise_possible', 'validation_passed'],
      (item) => typeof item === 'boolean',
    ) &&
    list(value.lots, number) &&
    record(value.existing_orders) &&
    fields(
      value.existing_orders,
      [
        'late_before',
        'late_after',
        'newly_late',
        'weighted_lateness_before',
        'weighted_lateness_after',
        'delayed_count',
      ],
      number,
    ) &&
    list(
      value.existing_orders.delayed,
      (row) =>
        fields(row, ['work_order_id', 'wo_number'], string) &&
        fields(
          row,
          [
            'priority',
            'due_date_hours',
            'before_completion_hours',
            'after_completion_hours',
            'delay_hours',
          ],
          number,
        ) &&
        record(row) &&
        typeof row.becomes_late === 'boolean',
    ),
  '/api/schedule/objectives': (value) =>
    record(value) &&
    compareMetrics(value.reference) &&
    number(value.distinct_plans) &&
    list(
      value.options,
      (option) =>
        fields(option, ['profile', 'plan_fingerprint'], string) &&
        record(option) &&
        compareMetrics(option.metrics),
    ),
  '/api/schedule/simulate': (value) =>
    record(value) &&
    (value.saved_scenario === undefined ||
      fields(value.saved_scenario, ['id', 'name', 'reference_id'], string)) &&
    record(value.scenario_inputs) &&
    strings(value.scenario_inputs.down_resource_ids) &&
    (value.scenario_inputs.resource_outages === undefined ||
      list(
        value.scenario_inputs.resource_outages,
        (outage) =>
          fields(outage, ['resource_id'], string) &&
          fields(outage, ['start_hour', 'end_hour'], number),
      )) &&
    strings(value.scenario_inputs.rush_order_ids) &&
    (value.scenario_inputs.order_overrides === undefined ||
      list(
        value.scenario_inputs.order_overrides,
        (change) =>
          record(change) &&
          string(change.work_order_id) &&
          ['quantity', 'due_date_hours', 'priority'].every(
            (field) => change[field] === undefined || number(change[field]),
          ),
      )) &&
    number(value.scenario_inputs.demand_spike_pct) &&
    metrics(value.reference_metrics) &&
    metrics(value.scenario_metrics) &&
    delta(value.delta) &&
    list(value.due_date_impact, impact) &&
    list(value.why_late, lateOrder) &&
    list(value.gantt, operation),
  '/api/schedule/replay': (value) =>
    responseValidators['/api/schedule/simulate'](value) &&
    record(value) &&
    fields(value.replayed_scenario, ['id', 'name'], string) &&
    fields(value.replayed_scenario, ['same_snapshot'], (item) => typeof item === 'boolean') &&
    fields(
      value.replayed_scenario,
      ['source'],
      (item) => item === undefined || item === 'saved' || item === 'current' || item === 'verified',
    ) &&
    record(value.replayed_scenario) &&
    (value.replayed_scenario.source === 'verified'
      ? value.replayed_scenario.verified_result === true
      : value.replayed_scenario.verified_result === undefined),
}

function invalidResponse(path: string) {
  return new ApiError(
    `The API response contains invalid data for ${path.split('?')[0]}. Retry, then contact the API administrator if the problem continues.`,
    undefined,
  )
}
