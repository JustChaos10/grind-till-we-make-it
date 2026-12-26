/** API response types mirror frontend/docs/API_CONTRACT_AND_METRICS.md. */
import type { FactoryMetadata } from './workbench'

export type Queue = {
  stage: string
  queue_depth: number
  avg_wip_age_hours?: number | null
}

export type BoardAlert = {
  kind: 'resource_down' | 'stage_queue' | 'modeled_busy_hours'
  title: string
  message: string
  subject_id?: string | null
}

export type Board = {
  total_wip_orders: number
  avg_wip_age_hours?: number | null
  queues: Queue[]
  /** Legacy text alerts; prefer `alerts` when the API provides it. */
  active_bottleneck_alerts: string[]
  alerts?: BoardAlert[]
  route_map?: RouteMap | null
  /** Open orders on quality hold. They are not schedulable, so the due fields leave them out. */
  orders_on_hold?: number
  due_within_72h?: number
  due_next?: DueOrder[]
  /** First items of GET /api/exceptions, so the board agrees with the Needs decision page. */
  needs_decision?: NeedsDecision | null
  /** The body of GET /api/factory/metadata. Older APIs omit it. */
  dataset?: FactoryMetadata | null
}

export type DueOrder = {
  wo_number: string
  stage: string
  plant: string | null
  due_date_hours: number
  priority: number
}

export type NeedsDecision = {
  total: number
  counts_by_kind: Partial<Record<ExceptionKind, number>>
  items: ExceptionItem[]
}

/** Open orders by plant and current stage, and the cross-plant moves still ahead of them. */
export type RouteMap = {
  plants: string[]
  stages: string[]
  cells: { plant: string; stage: string; orders: number }[]
  transfers: { origin: string; destination: string; stage: string; orders: number }[]
  unassigned_orders: number
}

export type ExceptionKind =
  'resource_down' | 'quality_hold' | 'late_risk' | 'stale_data' | 'transfer_awaiting_receipt'

export type ExceptionItem = {
  id: string
  kind: ExceptionKind
  severity: 'high' | 'medium' | 'low'
  title: string
  detail: string
  subject_id: string | null
  /** Hours the condition is known to have lasted; null when the records give no start time. */
  age_hours: number | null
  /** Null target: the step happens in another system, so there is nothing to link to. */
  action: { label: string; target: string | null }
  due_date_hours?: number | null
  priority?: number | null
  quantity?: number | null
}

export type ExceptionsResponse = {
  items: ExceptionItem[]
  total: number
  counts_by_kind: Partial<Record<ExceptionKind, number>>
  dataset_type: string
  generated_at: string
}

export type Resource = {
  id: string
  name: string
  plant: string
  stage: string
  status: string
}

export type WorkOrder = {
  id: string
  wo_number: string
  sku_code: string
  stage: string
  status: string
  due_date_hours: number
  priority: number
  plant?: string | null
}

export type TraceEvent = {
  id: string
  source: string
  external_event_id: string
  event_type: string
  stage: string
  event_at: string
  resource_name: string | null
  lot_id: string | null
  batch_id: string | null
  quantity: number | null
  readings: {
    characteristic: string
    measured_value: number
    unit: string
    nominal_value: number | null
    lower_limit: number | null
    upper_limit: number | null
  }[]
}

/** A work order's latest saved plan beside its recorded production events. */
export type WorkOrderTrace = {
  work_order: {
    id: string
    wo_number: string
    sku_code: string
    part_name: string
    plant: string
    quantity: number
    status: string
    current_stage: string
    due_date_hours: number
    alloy_family: string
    sintering_recipe_id: string
    tool_id: string | null
    process_route: string[]
  }
  schedule: {
    schedule_version_id: string | null
    planning_origin_at: string | null
    operations: {
      stage: string
      resource_name: string | null
      batch_id: string | null
      planned_start_hour: number
      planned_end_hour: number
      planned_start_at: string | null
      planned_end_at: string | null
      actual_start_at: string | null
      actual_completion_at: string | null
      start_variance_hours: number | null
      completion_variance_hours: number | null
      latest_observed_event: string | null
      execution_evidence: string
    }[]
  }
  events: TraceEvent[]
  quality_disposition: string
  automatic_release: boolean
}

export type ScheduledOperation = {
  /** The saved row's ID, on optimizer timelines. Older retry receipts omit it. */
  operation_id?: string
  operation_key?: string | null
  work_order_id: string
  wo_number: string
  sku_code: string
  resource_id: string
  resource_name: string
  plant: string
  stage: string
  start_hour: number
  end_hour: number
  batch_id: string | null
  is_late: boolean
  delay_reason: string | null
}

export type Metrics = {
  /** True when CP-SAT planned cross-plant trips against fleet and dock capacity. */
  transport_constrained?: boolean
  late_orders: number
  avg_wip_age_hours: number
  throughput: number
  throughput_horizon_hours?: number | null
  furnace_batch_efficiency_pct: number
  furnace_runs?: number
  makespan_hours: number
  bottleneck_resource_id: string | null
  resource_busy_hours: Record<string, number>
  weighted_tardiness_hours: number
  schedule_version_id?: string
}

export type InputProvenance = {
  planning_step_minutes?: PlanningStep
  input_snapshot_id: string
  captured_at: string
  metric_definition_version: string
  time_origin: string
  model_hour_zero?: string
  calendar_coverage_end?: string
  resource_calendar_timezones?: Record<string, string>
  continuous_furnace_resource_ids?: string[]
}

export type ObjectiveProfile =
  'balanced' | 'due_dates' | 'earlier_completion' | 'on_time_delivery' | 'fewer_furnace_runs'

export type ValidationRuleFamily = {
  id: string
  label: string
  description: string
  checked: number
}

/** Present on runs saved with validator version 2 or later. */
export type ValidationReceipt = {
  passed: true
  validator_version: number
  operations_checked: number
  orders_checked: number
  rule_families: ValidationRuleFamily[]
}

export type SolverProvenance = {
  method: string
  solver_status: string
  cp_sat_status: string | null
  feasible: boolean
  validation?: ValidationReceipt
  solve_elapsed_ms: number
  /** True when the same inputs and settings give the same plan again. */
  reproducible?: boolean
  objective_profile?: ObjectiveProfile | null
  objective_value?: number | null
  objective_lower_bound?: number | null
  optimality_gap_pct?: number | null
  operation_pins?: {
    source_schedule_id: string
    source_operation_ids: string[]
    freeze_before_hour?: number
  }
  solver_config: {
    time_limit_seconds: number
    random_seed: number
    search_workers: number
  } | null
}

type SavedMetrics = Metrics & {
  schedule_version_id: string
  provenance?: InputProvenance & SolverProvenance
}

export type LateOrder = {
  work_order_id: string
  wo_number: string
  due_date_hours: number
  completion_hours: number
  delay_hours: number
  priority: number
  explanation: string
}

/** Both plans scored on the objective the solver minimized. Lower is better. */
export type ObjectiveComparison = {
  profile: ObjectiveProfile
  reference_value: number
  proposed_value: number
  proposed_worse: boolean
}

/** Fleet and dock check of the proposed plan, when the plan has cross-plant trips. */
export type TransportCheck = {
  status: 'feasible' | 'over_capacity' | 'not_configured' | 'not_checked' | 'no_transfers'
  detail: string | null
  trips: number
}

/** How a proposed plan differs from the plan last released to the floor. */
export type ReleaseChange = {
  dispatch_id: number
  released_at: string
  compared: number
  unchanged: number
  retimed: number
  reassigned: number
  added: number
  no_longer_planned: number
  largest_moves: {
    wo_number: string
    stage: string
    released_resource_id: string
    proposed_resource_id: string
    start_shift_hours: number
  }[]
}

export type CompareMetrics = Partial<
  Record<
    | 'late_orders'
    | 'weighted_tardiness_hours'
    | 'makespan_hours'
    | 'avg_wip_age_hours'
    | 'throughput'
    | 'furnace_batch_efficiency_pct'
    | 'furnace_runs',
    number | null
  >
>

export type ObjectiveComparisonResponse = {
  reference: CompareMetrics
  options: {
    profile: string
    metrics: CompareMetrics
    solver_status: string | null
    objective_value: number | null
    plan_fingerprint: string
    reproducible?: boolean
  }[]
  distinct_plans: number
  reproducible?: boolean
}

export type OrderPromiseResponse = {
  sku_code: string
  quantity: number
  priority: number
  plant: string
  /** Lot sizes when the order exceeds furnace or vessel capacity; one entry otherwise. */
  lots: number[]
  planned_completion_hours: number
  requested_due_hours: number
  on_time: boolean
  late_by_hours: number
  existing_orders: {
    late_before: number
    late_after: number
    newly_late: number
    weighted_lateness_before: number
    weighted_lateness_after: number
    delayed_count: number
    delayed: {
      work_order_id: string
      wo_number: string
      priority: number
      due_date_hours: number
      before_completion_hours: number
      after_completion_hours: number
      delay_hours: number
      becomes_late: boolean
    }[]
  }
  method: string | null
  search_noise_possible: boolean
  reproducible?: boolean
  validation_passed: boolean
  dataset_type: string
}

export type PlanDecision = {
  id: number
  schedule_version_id: string
  decision: 'accepted' | 'rejected' | 'needs_changes'
  reason: string
  actor: string
  decided_at: string
}

export type OptimizeResponse = {
  comparison: {
    baseline: SavedMetrics
    optimized: SavedMetrics
    delta: {
      late_orders: number
      avg_wip_age_hours: number
      throughput: number
      furnace_batch_efficiency_pct: number
    }
    objective?: ObjectiveComparison
    transport?: TransportCheck
    release_change?: ReleaseChange
  }
  gantt: { baseline: ScheduledOperation[]; optimized: ScheduledOperation[] }
  why_late: { baseline: LateOrder[]; optimized: LateOrder[] }
}

export type ResourceOutage = { resource_id: string; start_hour: number; end_hour: number }

export type OrderOverride = {
  work_order_id: string
  quantity?: number
  due_date_hours?: number
  priority?: number
}

export type ScenarioRequest = {
  down_resource_ids: string[]
  resource_outages?: ResourceOutage[]
  rush_order_ids: string[]
  order_overrides?: OrderOverride[]
  demand_spike_pct: number
  time_limit_seconds: number
  objective_profile?: ObjectiveProfile
}

export type DueDateImpact = {
  work_order_id: string
  wo_number: string
  due_date_before_hours: number
  due_date_scenario_hours: number
  completion_before_hours: number
  completion_scenario_hours: number
  completion_delta_hours: number
  late_before: boolean
  late_scenario: boolean
  delay_delta_hours: number
  plant?: string | null
  priority?: number
}

export type ScenarioModifiers = {
  down_resource_ids: string[]
  resource_outages?: ResourceOutage[]
  rush_order_ids: string[]
  order_overrides?: OrderOverride[]
  demand_spike_pct: number
}

export type ScenarioResponse = {
  provenance?: InputProvenance & {
    reference: SolverProvenance
    scenario: SolverProvenance
  }
  scenario_inputs: ScenarioModifiers
  saved_scenario?: { id: string; name: string; reference_id: string }
  replayed_scenario?: {
    id: string
    name: string
    same_snapshot: boolean
    source?: 'saved' | 'current' | 'verified'
    verified_result?: true
  }
  reference_metrics: Metrics
  scenario_metrics: Metrics
  delta: {
    late_orders: number
    avg_wip_age_hours: number
    throughput: number
    bottleneck_before: string | null
    bottleneck_after: string | null
  }
  due_date_impact: DueDateImpact[]
  why_late: LateOrder[]
  gantt: ScheduledOperation[]
}

export type PlanningStep = 1 | 5 | 15
export type CatalogResponse = {
  resources: Resource[]
  work_orders: WorkOrder[]
  /** Orders on quality hold. Plans leave them out, so they are never a planning choice. */
  held_work_orders?: WorkOrder[]
  planning_step_minutes?: PlanningStep
}
