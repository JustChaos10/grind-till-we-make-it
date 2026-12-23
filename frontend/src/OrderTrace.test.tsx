import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'
import { OrderTrace } from './OrderTrace'
import type { WorkOrderTrace } from './types'

vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  api: vi.fn(),
}))

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

const orders = [
  {
    id: 'w1',
    wo_number: 'WO-1',
    sku_code: 'SKU-1',
    stage: 'Molding',
    status: 'QUEUED',
    due_date_hours: 10,
    priority: 3,
    plant: 'Plant-A',
  },
  {
    id: 'w2',
    wo_number: 'WO-2',
    sku_code: 'SKU-2',
    stage: 'Sintering',
    status: 'QUEUED',
    due_date_hours: 20,
    priority: 4,
    plant: 'Plant-B',
  },
]

const trace: WorkOrderTrace = {
  work_order: {
    id: 'w2',
    wo_number: 'WO-2',
    sku_code: 'SKU-2',
    part_name: 'Bracket',
    plant: 'Plant-B',
    quantity: 40,
    status: 'IN_PROGRESS',
    current_stage: 'Sintering',
    due_date_hours: 20,
    alloy_family: '17-4PH',
    sintering_recipe_id: 'R-1',
    tool_id: null,
    process_route: ['Molding', 'Debinding', 'Sintering'],
  },
  schedule: {
    schedule_version_id: 'sv-1',
    planning_origin_at: '2026-12-07T08:00:00Z',
    operations: [
      {
        stage: 'Sintering',
        resource_name: 'F-1',
        batch_id: 'R-1-001',
        planned_start_hour: 4,
        planned_end_hour: 10,
        planned_start_at: '2026-12-07T12:00:00Z',
        planned_end_at: '2026-12-07T18:00:00Z',
        actual_start_at: '2026-12-07T12:30:00Z',
        actual_completion_at: null,
        start_variance_hours: 0.5,
        completion_variance_hours: null,
        latest_observed_event: 'STARTED',
        execution_evidence: 'OBSERVED',
      },
    ],
  },
  events: [
    {
      id: 'e1',
      source: 'mes',
      external_event_id: 'evt-1',
      event_type: 'STARTED',
      stage: 'Sintering',
      event_at: '2026-12-07T12:30:00Z',
      resource_name: 'F-1',
      lot_id: null,
      batch_id: 'R-1-001',
      quantity: 40,
      readings: [
        {
          characteristic: 'Density',
          measured_value: 7.6,
          unit: 'g/cm3',
          nominal_value: 7.7,
          lower_limit: 7.5,
          upper_limit: null,
        },
      ],
    },
  ],
  quality_disposition: 'NO_QUALITY_EVENT',
  automatic_release: false,
}

const traceFor = (wo: string, changes: Partial<WorkOrderTrace> = {}): WorkOrderTrace => ({
  ...trace,
  ...changes,
  work_order: { ...trace.work_order, wo_number: wo },
})

it('loads the first order due, then the chosen order, with plan, events and readings', async () => {
  vi.mocked(api).mockResolvedValue(trace)
  render(<OrderTrace orders={orders.toReversed()} />)
  await screen.findByRole('region', { name: 'Planned and actual times by stage' })
  expect(vi.mocked(api).mock.calls[0]?.[0]).toBe('/api/work-orders/WO-1/traceability')
  fireEvent.change(screen.getByLabelText('Work order'), { target: { value: 'WO-2' } })
  const plan = await screen.findByRole('region', { name: 'Planned and actual times by stage' })
  expect(vi.mocked(api).mock.lastCall?.[0]).toBe('/api/work-orders/WO-2/traceability')
  expect(within(plan).getByRole('row', { name: /Sintering/ })).toHaveTextContent(
    'Started 0.5 h late',
  )
  expect(within(plan).getByRole('row', { name: /Molding/ })).toHaveTextContent('Before this plan')
  const events = screen.getByRole('region', { name: 'Event history' })
  expect(within(events).getByText(/Density/)).toHaveTextContent(
    'Density 7.6 g/cm3, limit at least 7.5 g/cm3',
  )
  expect(screen.getByText('No quality event')).toBeInTheDocument()
})

it('cancels a slower earlier order and never shows it under the newer one', async () => {
  const waiting = new Map<string, { answer: (value: unknown) => void; signal: AbortSignal }>()
  vi.mocked(api).mockImplementation(
    (path, options) =>
      new Promise((answer) => {
        waiting.set(String(path), {
          answer: answer as (value: unknown) => void,
          signal: options!.signal!,
        })
      }) as never,
  )
  render(<OrderTrace orders={orders} />)
  fireEvent.change(screen.getByLabelText('Work order'), { target: { value: 'WO-2' } })
  const first = waiting.get('/api/work-orders/WO-1/traceability')!
  const second = waiting.get('/api/work-orders/WO-2/traceability')!
  expect(first.signal.aborted).toBe(true)
  await act(async () => second.answer(traceFor('WO-2')))
  await act(async () =>
    first.answer({ ...trace, work_order: { ...trace.work_order, part_name: 'Wrong part' } }),
  )
  expect(screen.getByText('Bracket')).toBeInTheDocument()
  expect(screen.queryByText('Wrong part')).toBeNull()
})

it('says when there is no saved plan and no recorded event', async () => {
  vi.mocked(api).mockResolvedValue(
    traceFor('WO-1', {
      schedule: { schedule_version_id: null, planning_origin_at: null, operations: [] },
      events: [],
    }),
  )
  render(<OrderTrace orders={orders} />)
  expect(await screen.findByText(/No proposed plan has been saved yet/)).toBeInTheDocument()
  expect(screen.getByText(/None recorded for this order/)).toBeInTheDocument()
  expect(screen.queryByRole('table')).toBeNull()
})

it('reports a failed or malformed trace and lets the reader try again', async () => {
  vi.mocked(api).mockResolvedValueOnce({ unexpected: true }).mockResolvedValueOnce(trace)
  render(<OrderTrace orders={orders} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('unexpected answer')
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText('Bracket')).toBeInTheDocument()
})

it('starts with the first order due that has not finished sintering, and says so', async () => {
  vi.mocked(api).mockResolvedValue(trace)
  const nearlyDone = { ...orders[0], id: 'w0', wo_number: 'WO-0', stage: 'Finishing' }
  const { rerender } = render(
    <OrderTrace orders={[{ ...nearlyDone, due_date_hours: 1 }, ...orders]} />,
  )
  const select = screen.getByLabelText('Work order')
  expect(select).toHaveValue('WO-1')
  expect(select).toHaveAccessibleDescription(/due soonest that has not finished sintering/)
  expect(within(select).getAllByRole('option')[0]).toHaveTextContent('WO-0')
  rerender(<OrderTrace orders={[nearlyDone]} />)
  expect(select).toHaveValue('WO-0')
  expect(select).not.toHaveAccessibleDescription(/sintering/)
  expect(await screen.findByText('Bracket')).toBeInTheDocument()
})

it('opens an order on quality hold and says why plans leave it out', async () => {
  const held = { ...orders[1], id: 'w9', wo_number: 'WO-9', status: 'QUALITY_HOLD' }
  vi.mocked(api).mockImplementation(async (path) => {
    if (!String(path).includes('WO-9')) return trace as never
    const answer = traceFor('WO-9', { schedule: { ...trace.schedule, operations: [] } })
    return { ...answer, work_order: { ...answer.work_order, status: 'QUALITY_HOLD' } } as never
  })
  render(<OrderTrace orders={orders} heldOrders={[held]} />)
  const group = screen.getByRole('group', { name: /On quality hold/ })
  expect(within(group).getByRole('option')).toHaveTextContent('WO-9')
  fireEvent.change(screen.getByLabelText('Work order'), { target: { value: 'WO-9' } })
  expect(
    await screen.findByText(/leaves this order out because it is on quality hold/),
  ).toBeVisible()
})

it('keeps the chosen order open after it leaves the list of open orders', async () => {
  vi.mocked(api).mockResolvedValue(trace)
  const { rerender } = render(<OrderTrace orders={orders} />)
  const select = screen.getByLabelText('Work order')
  fireEvent.change(select, { target: { value: 'WO-2' } })
  rerender(<OrderTrace orders={[orders[0]]} />)
  expect(select).toHaveValue('WO-2')
  expect(screen.getByRole('option', { name: 'WO-2 · no longer open' })).toBeInTheDocument()
  expect(await screen.findByText('Bracket')).toBeInTheDocument()
})
