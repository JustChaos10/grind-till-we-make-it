import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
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

it('loads the chosen order and shows plan, events and readings', async () => {
  vi.mocked(api).mockResolvedValue(trace)
  render(<OrderTrace orders={orders} />)
  expect(screen.getByText('Connect the plan to factory evidence.')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Work order'), { target: { value: 'WO-2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Load order trace' }))
  const plan = await screen.findByRole('table')
  expect(vi.mocked(api).mock.calls[0]?.[0]).toBe('/api/work-orders/WO-2/traceability')
  expect(within(plan).getByRole('row', { name: /Sintering/ })).toHaveTextContent('+0.5h start')
  expect(screen.getByText('Density')).toBeInTheDocument()
  expect(screen.getByText('Recorded limits 7.5 to — g/cm3')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'NO QUALITY EVENT' })).toBeInTheDocument()
})

it('reports a failed or malformed trace', async () => {
  vi.mocked(api).mockResolvedValueOnce({ unexpected: true })
  render(<OrderTrace orders={orders} />)
  fireEvent.click(screen.getByRole('button', { name: 'Load order trace' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('unexpected order trace')
})
