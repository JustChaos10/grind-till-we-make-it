import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from './api'
import { DataDetails } from './DataDetails'
import { hourNumber } from './format'

// Every table row writes three hours, so these calls count the rows drawn.
vi.mock('./format', async (original) => {
  const actual = await original<typeof import('./format')>()
  return { ...actual, hourNumber: vi.fn(actual.hourNumber) }
})
vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  api: vi.fn(),
}))

const provenance = {
  input_snapshot_id: 'sha256:abc',
  planning_step_minutes: 15,
  metric_definition_version: 'schedule-metrics-v1',
  method: 'CP_SAT',
  solver_status: 'FEASIBLE',
  cp_sat_status: 'FEASIBLE',
  solve_elapsed_ms: 10,
  objective_profile: 'balanced',
  solver_config: null,
}
const version = (id: string, changes: object = {}) => ({
  id,
  created_at: '2026-12-22T17:00:00Z',
  archived_at: null,
  mode: 'INDOFLOW_OPTIMIZED',
  metrics: { late_orders: 2, furnace_runs: 15, makespan_hours: 40.25 },
  input_snapshot_id: 'sha256:abc',
  provenance,
  provenance_note: 'Inputs are retained.',
  ...changes,
})
const operation = (id: string, order: string, stage: string, changes: object = {}) => ({
  id,
  work_order_id: order,
  resource_id: stage === 'Sintering' ? 'F-1' : 'M-1',
  stage,
  start_hour: stage === 'Sintering' ? 4 : 0,
  end_hour: stage === 'Sintering' ? 10 : 2,
  batch_id: stage === 'Sintering' ? 'B-1' : null,
  modeled_wait_hours: 0,
  ...changes,
})
const operations = [
  operation('op-1', 'wo-1', 'Molding'),
  operation('op-2', 'wo-1', 'Sintering'),
  operation('op-3', 'wo-2', 'Sintering'),
]
const page = (items: object[]) => ({ items, total: items.length, offset: 0, limit: 50 })
const order = {
  id: 'wo-1',
  wo_number: 'WO-1',
  sku_code: 'SKU-1',
  plant: 'Plant-A',
  status: 'QUALITY_HOLD',
  current_stage: 'Molding',
  route_stages: ['Molding', 'Sintering'],
  quantity: 40,
  due_date_hours: 12.5,
  wip_age_hours: 3,
}

const answers: Record<string, (path: string) => unknown> = {
  '/api/work-orders': () => page([order]),
  '/api/stage-queue-history': () => page([]),
  '/api/schedules': (path) => page([version(path.includes('archived') ? 'old' : 'run-1')]),
  '/api/schedules/run-1': () => ({ ...version('run-1'), operations, time_origin: 'Hour 0.' }),
  '/api/import/freshness': () => ({
    limit: 100,
    batches: [
      {
        id: 'batch-1',
        source: 'erp',
        received_at: '2026-12-22T17:00:00',
        source_timestamp: null,
        created: 3,
        updated: 0,
        unchanged: 0,
        rejected: 1,
      },
    ],
  }),
  '/api/provenance/metrics': () => ({
    metric_definition_version: 'v1',
    time_origin: 'Hour 0.',
    population: 'Orders in the plan.',
    comparison: 'Same inputs.',
    definitions: { late_orders: 'Orders that end after they are due.' },
  }),
}
const paths = () => vi.mocked(api).mock.calls.map(([path]) => path)

function show(changes: Partial<Parameters<typeof DataDetails>[0]> = {}) {
  const props = {
    resources: [
      { id: 'F-1', name: 'Furnace 1', plant: 'Plant-A', stage: 'Sintering', status: 'ACTIVE' },
    ],
    orders: [
      {
        id: 'wo-1',
        wo_number: 'WO-1',
        sku_code: 'SKU-1',
        stage: 'Molding',
        status: 'QUEUED',
        due_date_hours: 12.5,
        priority: 1,
      },
    ],
    canReplay: true,
    onReplay: vi.fn(),
    pins: [],
    freezeWindow: null,
    canEditPins: true,
    onTogglePin: vi.fn(),
    onSetFreezeWindow: vi.fn(),
    onOpenOptimizer: vi.fn(),
    ...changes,
  }
  return { props, view: render(<DataDetails {...props} />) }
}

beforeEach(() => {
  vi.mocked(api).mockImplementation(
    async (path) => answers[String(path).split('?')[0]]!(String(path)) as never,
  )
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
  window.history.replaceState(null, '', '/')
})

it('reads a section only when it is opened, and again when the data is refreshed', async () => {
  const { props, view } = show({ refreshKey: 1 })
  await screen.findByRole('button', { name: 'WO-1' })
  expect(paths()).toEqual(['/api/work-orders?offset=0&limit=50'])
  fireEvent.click(screen.getByRole('tab', { name: 'Definitions' }))
  expect(await screen.findByText('Orders that end after they are due.')).toBeVisible()
  expect(screen.getByText('Late orders')).toBeVisible()
  expect(paths()).toHaveLength(2)
  view.rerender(<DataDetails {...props} refreshKey={2} active={false} />)
  expect(paths()).toHaveLength(2)
  view.rerender(<DataDetails {...props} refreshKey={2} />)
  await waitFor(() => expect(paths()).toHaveLength(3))
  expect(paths()[2]).toBe('/api/provenance/metrics')
})

it('moves between sections with the arrow keys', async () => {
  show()
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Work orders' }), { key: 'ArrowRight' })
  const next = screen.getByRole('tab', { name: 'Saved schedules' })
  expect(next).toHaveAttribute('aria-selected', 'true')
  expect(next).toHaveFocus()
  expect(await screen.findByRole('button', { name: /^Open Proposed plan/ })).toBeVisible()
})

it('shows an order in words, its route on request, and searches all orders', async () => {
  show()
  const toggle = await screen.findByRole('button', { name: 'WO-1' })
  expect(screen.getByText('Quality hold')).toBeVisible()
  fireEvent.click(toggle)
  expect(screen.getByText('Molding → Sintering')).toBeVisible()
  expect(await screen.findByText(/No completed queue visits were imported/)).toBeVisible()
  fireEvent.change(screen.getByLabelText('Order number or SKU'), { target: { value: ' wo-9 ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Search' }))
  await waitFor(() => expect(paths()).toContain('/api/work-orders?offset=0&limit=50&query=wo-9'))
})

it('opens and focuses the schedule named in the address, and leaves it for the list', async () => {
  window.history.replaceState(null, '', '/?schedule=run-1#data')
  show()
  const heading = await screen.findByRole('heading', { name: 'Proposed plan' })
  await waitFor(() => expect(heading).toHaveFocus())
  const table = screen.getByRole('region', { name: 'Saved schedule operations' })
  // Known records show their names; a record that is no longer loaded keeps its id.
  expect(within(table).getAllByText('WO-1')).toHaveLength(2)
  expect(within(table).getAllByText('Furnace 1')).toHaveLength(2)
  expect(within(table).getByText('wo-2')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'All saved schedules' }))
  expect(await screen.findByRole('button', { name: /^Open Proposed plan/ })).toBeVisible()
  expect(window.location.search).toBe('')
  fireEvent.click(screen.getByRole('button', { name: 'Archived' }))
  await waitFor(() => expect(paths()).toContain('/api/schedules?offset=0&limit=50&status=archived'))
})

it('pins a whole furnace load and freezes only operations before the cutoff', async () => {
  window.history.replaceState(null, '', '/?schedule=run-1#data')
  const { props } = show()
  const load = await screen.findByRole('button', {
    name: 'Pin furnace load for WO-1 (2 operations)',
  })
  fireEvent.click(load)
  expect(vi.mocked(props.onTogglePin).mock.calls[0]?.[0].map((pin) => pin.id)).toEqual([
    'op-2',
    'op-3',
  ])
  const cutoff = screen.getByLabelText('Freeze before plan hour')
  const freeze = screen.getByRole('button', { name: 'Set freeze window' })
  fireEvent.change(cutoff, { target: { value: '0.1' } })
  expect(freeze).toBeDisabled()
  fireEvent.change(cutoff, { target: { value: '3' } })
  expect(screen.getByText('1 operation starts before the cutoff.')).toBeVisible()
  fireEvent.click(freeze)
  expect(props.onSetFreezeWindow).toHaveBeenCalledWith({ scheduleId: 'run-1', beforeHour: 3 })
})

it('keeps pins, freezes and replay closed to a read-only reader', async () => {
  answers['/api/schedules/run-2'] = () => ({
    ...version('run-2', {
      provenance: { ...provenance, scenario_name: 'Furnace out', replay_snapshot_version: 1 },
    }),
    operations,
    time_origin: 'Hour 0.',
  })
  window.history.replaceState(null, '', '/?schedule=run-2#data')
  show({ canEditPins: false, canReplay: false })
  expect(await screen.findByRole('button', { name: 'Replay original inputs' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Pin Molding for WO-1' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Freeze before plan hour'), { target: { value: '3' } })
  expect(screen.getByRole('button', { name: 'Set freeze window' })).toBeDisabled()
})

it('compares two saved schedules after one is chosen as the reference', async () => {
  answers['/api/schedules/run-1/compare'] = () => ({
    ...page([
      {
        work_order_id: 'wo-1',
        coverage: 'matched_stages',
        selected_end_hour: 10,
        reference_end_hour: 12.25,
        completion_delta_hours: -2.25,
      },
    ]),
    comparable: true,
    coverage: { matched_stages: 1, stages_differ: 0, selected_only: 0, reference_only: 0 },
  })
  answers['/api/schedules/fifo'] = () => ({
    ...version('fifo', { mode: 'NAIVE_ERP' }),
    operations,
    time_origin: 'Hour 0.',
  })
  answers['/api/schedules'] = () => page([version('run-1'), version('fifo', { mode: 'NAIVE_ERP' })])
  window.history.replaceState(null, '', '/?schedule=fifo#data')
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Compare with another plan' }))
  fireEvent.click(screen.getByRole('button', { name: 'Choose a plan' }))
  fireEvent.click(await screen.findByRole('button', { name: /^Open Proposed plan/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Compare finish times' }))
  const table = await screen.findByRole('region', { name: 'Order differences' })
  expect(within(table).getByRole('row', { name: /WO-1/ })).toHaveTextContent('-2.25')
  expect(paths()).toContain('/api/schedules/run-1/compare?reference_id=fifo&offset=0')
})

it('lists imports with readable values and keeps the batch id for support', async () => {
  show()
  fireEvent.click(screen.getByRole('tab', { name: 'Imports' }))
  const row = await screen.findByRole('row', { name: /ERP work orders/ })
  expect(row).toHaveTextContent('Not given')
  expect(row).not.toHaveTextContent('\uFFFD')
  expect(row).not.toHaveTextContent('2026-12-22T')
  expect(within(row).getByText('batch-1')).not.toBeVisible()
})

it('offers a retry when a section cannot be read', async () => {
  vi.mocked(api).mockRejectedValueOnce(new Error('Offline'))
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('Offline')
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('button', { name: 'WO-1' })).toBeVisible()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('names an order the plan still knows after it closed, and opens an earlier plan in place', async () => {
  answers['/api/schedules/run-3'] = () => ({
    ...version('run-3', {
      provenance: {
        ...provenance,
        operation_pins: { source_schedule_id: 'run-1', source_operation_ids: ['op-1'] },
      },
    }),
    operations: [{ ...operation('op-9', 'gone', 'Molding'), wo_number: 'WO-CLOSED' }],
    time_origin: 'Hour 0.',
  })
  window.history.replaceState(null, '', '/?schedule=run-3#data')
  show()
  expect(await screen.findByRole('rowheader', { name: 'WO-CLOSED' })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Open the earlier plan' }))
  await waitFor(() => expect(paths()).toContain('/api/schedules/run-1'))
  expect(window.location.search).toBe('?schedule=run-1')
  const heading = await screen.findByRole('heading', { name: 'Proposed plan' })
  await waitFor(() => expect(heading).toHaveFocus())
})

it('keeps the page buttons when the list became shorter than the page shown', async () => {
  answers['/api/work-orders'] = (path) =>
    path.includes('offset=50')
      ? { items: [], total: 60, offset: 50, limit: 50 }
      : { items: [order], total: 60, offset: 0, limit: 50 }
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Next work orders' }))
  const back = screen.getByRole('button', { name: 'Previous work orders' })
  await waitFor(() => expect(back).toBeEnabled())
  fireEvent.click(back)
  expect(await screen.findByRole('button', { name: 'WO-1' })).toBeVisible()
})

it('redraws only the pinned row, and the other rows still use the newest handler', async () => {
  answers['/api/schedules/run-long'] = () => ({
    ...version('run-long'),
    operations: Array.from({ length: 60 }, (_, index) =>
      operation(`op-${index}`, `wo-${index}`, 'Molding'),
    ),
    time_origin: 'Hour 0.',
  })
  window.history.replaceState(null, '', '/?schedule=run-long#data')
  const { props, view } = show()
  const first = await screen.findByRole('button', { name: 'Pin Molding for wo-2' })
  expect(first).toHaveAttribute('aria-pressed', 'false')

  // The app hands over a new handler and a new list of pins on every change.
  const newest = vi.fn()
  vi.mocked(hourNumber).mockClear()
  view.rerender(
    <DataDetails
      {...props}
      pins={[{ ...operation('op-2', 'wo-2', 'Molding'), scheduleId: 'run-long' }]}
      onTogglePin={(group) => newest(group)}
    />,
  )
  expect(first).toHaveAttribute('aria-pressed', 'true')
  // All 60 rows would write 180.
  expect(vi.mocked(hourNumber).mock.calls.length).toBeLessThan(30)
  fireEvent.click(screen.getByRole('button', { name: 'Pin Molding for wo-3' }))
  expect(newest).toHaveBeenCalledTimes(1)
  expect(props.onTogglePin).not.toHaveBeenCalled()
})
