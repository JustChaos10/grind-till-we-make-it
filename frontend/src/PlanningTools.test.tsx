import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'
import { ObjectiveCompare } from './ObjectiveCompare'
import { OrderPromise } from './OrderPromise'
import { PlanDecisions } from './PlanDecisions'
import type { ObjectiveComparisonResponse, OrderPromiseResponse } from './types'

vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  api: vi.fn(),
}))

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

const quote: OrderPromiseResponse = {
  sku_code: 'SKU-1',
  quantity: 20,
  priority: 5,
  plant: 'Plant-A',
  lots: [12, 8],
  planned_completion_hours: 52.5,
  requested_due_hours: 48,
  on_time: false,
  late_by_hours: 4.5,
  existing_orders: {
    late_before: 12,
    late_after: 14,
    newly_late: 2,
    weighted_lateness_before: 1224,
    weighted_lateness_after: 1310,
    delayed_count: 1,
    delayed: [
      {
        work_order_id: 'w7',
        wo_number: 'WO-7',
        priority: 3,
        due_date_hours: 40,
        before_completion_hours: 38,
        after_completion_hours: 44,
        delay_hours: 6,
        becomes_late: true,
      },
    ],
  },
  method: 'FEASIBLE',
  search_noise_possible: true,
  validation_passed: true,
  dataset_type: 'synthetic',
}

it('quotes a prospective order and lists the orders it delays', async () => {
  vi.mocked(api).mockResolvedValue(quote)
  render(<OrderPromise skus={['SKU-1', 'SKU-2']} plants={['Plant-A', 'Plant-B']} />)
  const button = screen.getByRole('button', { name: 'Quote order' })
  expect(button).toBeDisabled()
  fireEvent.change(screen.getByLabelText('SKU'), { target: { value: 'SKU-1' } })
  fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: '20' } })
  fireEvent.change(screen.getByLabelText('Priority'), { target: { value: '5' } })
  fireEvent.change(screen.getByLabelText('Requested due (model hours)'), {
    target: { value: '48' },
  })
  fireEvent.change(screen.getByLabelText('Starting plant'), { target: { value: 'Plant-A' } })
  fireEvent.click(button)
  expect(
    await screen.findByText('Planned to finish at hour 52.5, 4.5 h after the requested hour 48.'),
  ).toBeInTheDocument()
  expect(vi.mocked(api).mock.calls[0]?.[1]?.body).toBe(
    JSON.stringify({
      sku_code: 'SKU-1',
      quantity: 20,
      priority: 5,
      requested_due_hours: 48,
      plant: 'Plant-A',
    }),
  )
  expect(screen.getByText('12 → 14 (2 newly late)')).toBeInTheDocument()
  expect(screen.getByText(/planned as 2 lots of 12, 8 parts/)).toBeInTheDocument()
  const delayed = screen.getByRole('table', {
    name: 'Existing orders that finish later with the quoted order',
  })
  expect(within(delayed).getByRole('row', { name: /WO-7/ })).toHaveTextContent('6 h · becomes late')
  expect(screen.getByText(/not proven optimal/)).toBeInTheDocument()
  expect(screen.getByText(/synthetic demo data/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Quote order' })).toBeEnabled()
})

it('reports a quote the factory cannot plan', async () => {
  vi.mocked(api).mockRejectedValue(new Error('IndoFlow cannot plan this order: no furnace'))
  render(<OrderPromise skus={['SKU-1']} plants={['Plant-A']} />)
  fireEvent.change(screen.getByLabelText('SKU'), { target: { value: 'SKU-1' } })
  fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: '5' } })
  fireEvent.change(screen.getByLabelText('Requested due (model hours)'), {
    target: { value: '10' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Quote order' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('no furnace')
  // With the automatic plant, the request leaves the choice to the API.
  expect(vi.mocked(api).mock.calls[0]?.[1]?.body).toBe(
    JSON.stringify({ sku_code: 'SKU-1', quantity: 5, priority: 3, requested_due_hours: 10 }),
  )
})

const objectives: ObjectiveComparisonResponse = {
  reference: { late_orders: 12, weighted_tardiness_hours: 1400 },
  options: [
    {
      profile: 'balanced',
      metrics: { late_orders: 15, weighted_tardiness_hours: 1224 },
      solver_status: 'FEASIBLE',
      objective_value: 1,
      plan_fingerprint: 'a',
    },
    {
      profile: 'due_dates',
      metrics: { late_orders: 13, weighted_tardiness_hours: 1190 },
      solver_status: 'FEASIBLE',
      objective_value: 2,
      plan_fingerprint: 'b',
    },
    {
      profile: 'earlier_completion',
      metrics: { late_orders: 16, weighted_tardiness_hours: 1300 },
      solver_status: 'OPTIMAL',
      objective_value: 3,
      plan_fingerprint: 'b',
    },
    {
      profile: 'on_time_delivery',
      metrics: { late_orders: 12, weighted_tardiness_hours: 1400 },
      solver_status: 'OPTIMAL',
      objective_value: 12,
      plan_fingerprint: 'c',
    },
  ],
  distinct_plans: 3,
}

it('compares the solver objectives side by side', async () => {
  vi.mocked(api).mockResolvedValue(objectives)
  render(<ObjectiveCompare disabled={false} />)
  fireEvent.click(screen.getByRole('button', { name: 'Compare goals' }))
  const table = await screen.findByRole('table', {
    name: 'Measures of the FIFO reference and the plan for each planning goal',
  })
  const rows = within(table).getAllByRole('row').slice(1)
  expect(rows).toHaveLength(4)
  const [reference, balanced, merged, onTime] = rows
  // Two goals share a plan, so they share a row, each with its own solver status.
  expect(within(merged).getByRole('rowheader')).toHaveTextContent(
    'Prioritize due datesValid plan, not proven bestPrioritize earlier completionProven best for this goalThese goals gave the same plan.',
  )
  const cell = (row: HTMLElement, column: string) => {
    const index = within(table)
      .getAllByRole('columnheader')
      .findIndex((header) => header.textContent === column)
    return within(row).getAllByRole('cell')[index - 1]
  }
  expect(rows.map((row) => cell(row, 'Late orders').textContent)).toEqual([
    '12Best, tied',
    '15',
    '13',
    '12Best, tied',
  ])
  expect(cell(merged, 'Priority-weighted late hours')).toHaveTextContent('1,190 hBest')
  expect(cell(balanced, 'Last order finishes')).toHaveTextContent('—')
  expect(reference).toHaveTextContent('First come, first served')
  expect(onTime).toHaveTextContent('Proven best for this goal')
  expect(screen.getByText(/4 goals gave 3 different plans/)).toHaveTextContent(
    'Fewest late orders: 12, a tie between 2 of the 4 plans below.',
  )
})

it('treats values that read the same as a tie and counts completions over the given hours', async () => {
  const option = objectives.options[0]
  vi.mocked(api).mockResolvedValue({
    reference: { makespan_hours: 130, throughput: 36, furnace_runs: 0 },
    options: [
      { ...option, metrics: { makespan_hours: 125.71, throughput: 37 } },
      { ...option, plan_fingerprint: 'b', metrics: { makespan_hours: 125.74, throughput: 37 } },
    ],
    distinct_plans: 2,
  })
  render(<ObjectiveCompare disabled={false} horizonHours={240} />)
  fireEvent.click(screen.getByRole('button', { name: 'Compare goals' }))
  const table = await screen.findByRole('table')
  expect(within(table).getAllByText('125.7 h')).toHaveLength(2)
  // Finish and completions each tie between both goals, and neither goal is called the best alone.
  expect(within(table).getAllByText('Best, tied')).toHaveLength(4)
  expect(within(table).queryByText('Best')).toBeNull()
  expect(
    within(table).getByRole('columnheader', { name: 'Orders completed within 240 h' }),
  ).toBeInTheDocument()
})

it('blocks other searches while goals are compared, also after a failure', async () => {
  vi.mocked(api).mockRejectedValue(new Error('The solver is busy.'))
  const onSolving = vi.fn()
  render(<ObjectiveCompare disabled={false} onSolving={onSolving} />)
  fireEvent.click(screen.getByRole('button', { name: 'Compare goals' }))
  expect(screen.getByRole('button', { name: 'Comparing…' })).toBeDisabled()
  expect(await screen.findByRole('alert')).toHaveTextContent('The solver is busy.')
  expect(onSolving.mock.calls).toEqual([[true], [false]])
})

it('says when the factory data was refreshed after the comparison', async () => {
  vi.mocked(api).mockResolvedValue(objectives)
  const { rerender } = render(<ObjectiveCompare disabled={false} dataVersion={1} />)
  fireEvent.click(screen.getByRole('button', { name: 'Compare goals' }))
  await screen.findByRole('table')
  expect(screen.queryByText(/refreshed after this comparison/)).toBeNull()
  rerender(<ObjectiveCompare disabled={false} dataVersion={2} />)
  expect(screen.getByText(/refreshed after this comparison/)).toBeInTheDocument()
})

it('lists recorded decisions and records a new one with its reason', async () => {
  const existing = {
    id: 1,
    schedule_version_id: 'plan-1',
    decision: 'needs_changes',
    reason: 'Hold CNC-3',
    actor: 'alex',
    decided_at: '2026-12-03T10:00:00Z',
  }
  vi.mocked(api)
    .mockResolvedValueOnce({ decisions: [existing] })
    .mockResolvedValueOnce({ ...existing, id: 2, decision: 'accepted', reason: 'Looks right' })
  render(<PlanDecisions scheduleId="plan-1" canDecide />)
  expect(await screen.findByText('Hold CNC-3')).toBeInTheDocument()
  expect(screen.getByText('Changes requested')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Record another decision' }))
  const record = screen.getByRole('button', { name: 'Record decision' })
  expect(record).toBeDisabled()
  // Nothing is preselected: a reason alone is not a decision.
  for (const option of screen.getAllByRole('radio')) expect(option).not.toBeChecked()
  fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'Looks right' } })
  expect(record).toBeDisabled()
  fireEvent.click(screen.getByRole('radio', { name: 'Accept for release review' }))
  fireEvent.click(record)
  const log = screen.getByRole('list', { name: 'Recorded decisions' })
  expect(await within(log).findByText('Looks right')).toBeInTheDocument()
  expect(within(log).getByText('Accepted for release review')).toBeInTheDocument()
  expect(vi.mocked(api).mock.calls[1]?.[0]).toBe('/api/schedules/plan-1/decisions')
  expect(vi.mocked(api).mock.calls[1]?.[1]?.body).toBe(
    JSON.stringify({ decision: 'accepted', reason: 'Looks right' }),
  )
  expect(
    within(screen.getByRole('list', { name: 'Recorded decisions' })).getAllByRole('listitem'),
  ).toHaveLength(2)
})

it('shows decisions read-only to reviewers', async () => {
  vi.mocked(api).mockResolvedValue({ decisions: [] })
  render(<PlanDecisions scheduleId="plan-1" canDecide={false} />)
  expect(await screen.findByText('No decision recorded for this plan yet.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Record decision' })).toBeNull()
})

it('does not claim that no decision exists while the log is loading or unreadable', async () => {
  let fail: (reason: Error) => void = () => {}
  vi.mocked(api).mockReturnValue(new Promise((_, reject) => (fail = reject)))
  render(<PlanDecisions scheduleId="plan-1" canDecide />)
  expect(screen.getByText('Checking for recorded decisions…')).toBeInTheDocument()
  expect(screen.queryByText('No decision recorded for this plan yet.')).toBeNull()
  fail(new Error('Connection lost.'))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Earlier decisions are not shown. Connection lost.',
  )
  expect(screen.queryByText('No decision recorded for this plan yet.')).toBeNull()
})

it('starts an empty form for another plan and never invents a name', async () => {
  vi.mocked(api).mockResolvedValue({ decisions: [] })
  const { rerender } = render(<PlanDecisions scheduleId="plan-1" canDecide />)
  fireEvent.click(await screen.findByRole('radio', { name: 'Reject' }))
  vi.mocked(api).mockResolvedValue({
    decisions: [
      {
        id: 3,
        schedule_version_id: 'plan-2',
        decision: 'rejected',
        reason: 'Too late',
        actor: 'api-client',
        decided_at: '2026-12-03T10:00:00Z',
      },
    ],
  })
  rerender(<PlanDecisions scheduleId="plan-2" canDecide />)
  expect(await screen.findByText(/Not signed in \(local demo\)/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Record another decision' }))
  expect(screen.getByRole('radio', { name: 'Reject' })).not.toBeChecked()
})
