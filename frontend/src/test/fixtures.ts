import { vi } from 'vitest'
import type { LateOrder, Metrics, SolverProvenance } from '../types'
import type { Operation } from '../workbench'

export const emptyBoard = {
  total_wip_orders: 0,
  avg_wip_age_hours: 0,
  queues: [],
  active_bottleneck_alerts: [],
}

export function mockApi(datasetType = 'empty', seedSafe = true, datasetProfile?: string) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input)
    const body = path.endsWith('/api/flow-board')
      ? emptyBoard
      : path.endsWith('/api/catalog')
        ? { resources: [], work_orders: [] }
        : path.endsWith('/api/factory/metadata')
          ? { dataset_type: datasetType, dataset_profile: datasetProfile, seed_safe: seedSafe }
          : { message: 'Synthetic demo data loaded' }
    return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

type Reply = (init?: RequestInit) => Response | Promise<Response>

/** A factory with one open order. A test names only the answers it cares about. */
export function stubFactory({
  board = { ...emptyBoard, total_wip_orders: 1 },
  catalog = makeCatalog(),
  simulate = () => Response.json(makeSimulation()),
  optimize,
}: {
  board?: object
  catalog?: object | (() => object)
  simulate?: Reply
  optimize?: Reply
} = {}) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input)
    if (path.endsWith('/api/flow-board')) return Response.json(board)
    if (path.endsWith('/api/catalog'))
      return Response.json(typeof catalog === 'function' ? catalog() : catalog)
    if (path.endsWith('/api/schedule/simulate')) return simulate(init)
    if (optimize && path.endsWith('/api/schedule/optimize')) return optimize(init)
    return Response.json({ message: 'ok' })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

export function makeCatalog() {
  return {
    resources: [
      {
        id: 'res-1',
        name: 'Furnace 1',
        plant: 'Example plant',
        stage: 'Sintering',
        status: 'ACTIVE',
      },
    ],
    work_orders: [
      {
        id: 'wo-1',
        wo_number: 'WO-001',
        sku_code: 'SKU-1',
        stage: 'Sintering',
        status: 'QUEUED',
        due_date_hours: 24,
        priority: 2,
      },
    ],
  }
}

export function makeMetrics(overrides: Partial<Metrics> = {}): Metrics {
  return {
    late_orders: 12,
    avg_wip_age_hours: 40,
    throughput: 30,
    throughput_horizon_hours: 168,
    furnace_batch_efficiency_pct: 14,
    makespan_hours: 124,
    bottleneck_resource_id: null,
    resource_busy_hours: {},
    weighted_tardiness_hours: 1400,
    ...overrides,
  }
}

export function makeProvenance(overrides: Partial<SolverProvenance> = {}): SolverProvenance {
  return {
    method: 'CP_SAT',
    solver_status: 'FEASIBLE',
    cp_sat_status: 'FEASIBLE',
    feasible: true,
    solve_elapsed_ms: 1800,
    objective_profile: 'balanced',
    objective_value: 1000,
    optimality_gap_pct: 92.6,
    solver_config: null,
    ...overrides,
  }
}

export function makeLateOrder(wo_number: string, delay_hours: number, priority = 3): LateOrder {
  return {
    work_order_id: wo_number,
    wo_number,
    due_date_hours: 40,
    completion_hours: 40 + delay_hours,
    delay_hours,
    priority,
    explanation: 'Longest wait: 9 h for furnace F-1',
  }
}

export function makeSimulation(
  dueDateImpact: Array<{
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
  }> = [],
) {
  const operation = makeOperations(1)[0]
  return {
    scenario_inputs: { down_resource_ids: [], rush_order_ids: [], demand_spike_pct: 0 },
    reference_metrics: { late_orders: 1, avg_wip_age_hours: 12, throughput: 2 },
    scenario_metrics: { late_orders: 1, avg_wip_age_hours: 12, throughput: 2 },
    delta: {
      late_orders: 0,
      avg_wip_age_hours: 0,
      throughput: 0,
      bottleneck_before: null,
      bottleneck_after: null,
    },
    due_date_impact: dueDateImpact,
    why_late: [],
    gantt: [{ ...operation, batch_id: 'BATCH-1' }],
  }
}

export function makeOperations(count: number): Operation[] {
  return Array.from({ length: count }, (_, index) => ({
    work_order_id: `id-${index}`,
    wo_number: `WO-${String(index + 1).padStart(3, '0')}`,
    sku_code: `SKU-${index + 1}`,
    resource_id: 'machine-1',
    resource_name: 'Molding Cell 1',
    plant: 'Synthetic plant',
    stage: 'Molding',
    batch_id: null,
    start_hour: index * 2,
    end_hour: index * 2 + 1,
    is_late: index === count - 1,
    delay_reason: index === count - 1 ? 'Capacity constraint' : null,
  }))
}
