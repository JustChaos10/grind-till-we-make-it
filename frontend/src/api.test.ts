// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'

afterEach(() => vi.unstubAllGlobals())

it.each([
  [401, 'Authentication required'],
  [403, 'Access denied'],
])('explains HTTP %i even when the API returns detail text', async (status, reason) => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(Response.json({ detail: 'Valid bearer token required' }, { status })),
  )
  await expect(api('/api/catalog')).rejects.toThrow(
    `${reason}. Ask the administrator to check access through the API proxy.`,
  )
})

const board = {
  total_wip_orders: 0,
  avg_wip_age_hours: null,
  queues: [],
  active_bottleneck_alerts: [],
}
const catalog = { resources: [], work_orders: [] }
const optimize = {
  comparison: { baseline: { throughput: null }, optimized: {}, delta: { late_orders: null } },
  gantt: { baseline: [], optimized: [] },
  why_late: { baseline: [], optimized: [] },
}
const simulate = {
  scenario_inputs: { down_resource_ids: [], rush_order_ids: [], demand_spike_pct: 0 },
  reference_metrics: {},
  scenario_metrics: { throughput: null },
  delta: {},
  due_date_impact: [],
  why_late: [],
  gantt: [],
}

it.each([
  ['/api/flow-board', board],
  ['/api/catalog', catalog],
  ['/api/schedule/optimize', optimize],
  ['/api/schedule/simulate', simulate],
])('accepts valid %s data including unavailable metrics', async (path, body) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(body)))
  await expect(api(path)).resolves.toEqual(body)
})

it.each([
  ['/api/flow-board', { ...board, queues: [{ stage: 'Molding', queue_depth: '3' }] }],
  ['/api/catalog', { ...catalog, resources: [{ id: 'r1' }] }],
  ['/api/schedule/optimize', { ...optimize, gantt: { baseline: [{}], optimized: [] } }],
  ['/api/schedule/simulate', { ...simulate, scenario_metrics: { throughput: 'many' } }],
])('rejects malformed successful %s responses with an actionable error', async (path, body) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(body)))
  await expect(api(path)).rejects.toThrow(
    `The API response contains invalid data for ${path}. Retry`,
  )
})

it.each([
  { status: 'feasible', detail: null, trips: 2 },
  {
    status: 'over_capacity',
    detail: 'The transfers cannot fit the available fleet and docks.',
    trips: 3,
  },
  { status: 'not_configured', detail: null, trips: 0 },
  { status: 'no_transfers', detail: null, trips: 0 },
])('accepts a well-formed transport check %o', async (transport) => {
  const body = { ...optimize, comparison: { ...optimize.comparison, transport } }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(body)))
  await expect(api('/api/schedule/optimize')).resolves.toEqual(body)
})

it.each([
  { status: 'maybe', detail: null, trips: 1 },
  { status: 'feasible', detail: 4, trips: 1 },
  { status: 'feasible', detail: null, trips: '1' },
  { status: 'feasible', detail: null, trips: -1 },
  'feasible',
])('rejects a malformed transport check %o', async (transport) => {
  const body = { ...optimize, comparison: { ...optimize.comparison, transport } }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(body)))
  await expect(api('/api/schedule/optimize')).rejects.toThrow(
    'The API response contains invalid data for /api/schedule/optimize',
  )
})

it('reports a successful response containing invalid JSON', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>', { status: 200 })))
  await expect(api('/api/catalog')).rejects.toThrow(
    'The API response contains invalid data for /api/catalog',
  )
})

const releaseChange = {
  dispatch_id: 3,
  released_at: '2026-12-03T14:00:00+00:00',
  compared: 10,
  unchanged: 7,
  retimed: 2,
  reassigned: 1,
  added: 0,
  no_longer_planned: 1,
  largest_moves: [
    {
      wo_number: 'WO-1',
      stage: 'Molding',
      released_resource_id: 'M-1',
      proposed_resource_id: 'M-2',
      start_shift_hours: 1.5,
    },
  ],
}

it('accepts a release change and rejects a malformed one', async () => {
  const good = {
    ...optimize,
    comparison: { ...optimize.comparison, release_change: releaseChange },
  }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(good)))
  await expect(api('/api/schedule/optimize')).resolves.toEqual(good)
  const bad = {
    ...optimize,
    comparison: { ...optimize.comparison, release_change: { ...releaseChange, unchanged: '7' } },
  }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(bad)))
  await expect(api('/api/schedule/optimize')).rejects.toThrow('invalid data')
})

it('validates order quotes and objective comparisons', async () => {
  const quote = {
    sku_code: 'S',
    plant: 'Plant-A',
    lots: [1],
    dataset_type: 'synthetic',
    quantity: 1,
    priority: 3,
    planned_completion_hours: 10,
    requested_due_hours: 12,
    late_by_hours: 0,
    on_time: true,
    search_noise_possible: false,
    validation_passed: true,
    method: 'OPTIMAL',
    existing_orders: {
      late_before: 0,
      late_after: 0,
      newly_late: 0,
      weighted_lateness_before: 0,
      weighted_lateness_after: 0,
      delayed_count: 0,
      delayed: [],
    },
  }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(quote)))
  await expect(api('/api/schedule/promise')).resolves.toEqual(quote)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ ...quote, on_time: 'yes' })))
  await expect(api('/api/schedule/promise')).rejects.toThrow('invalid data')

  const objectives = {
    reference: { late_orders: 1 },
    options: [{ profile: 'balanced', plan_fingerprint: 'x', metrics: { late_orders: null } }],
    distinct_plans: 1,
  }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(objectives)))
  await expect(api('/api/schedule/objectives')).resolves.toEqual(objectives)
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(Response.json({ ...objectives, reference: { late_orders: '1' } })),
  )
  await expect(api('/api/schedule/objectives')).rejects.toThrow('invalid data')
})
