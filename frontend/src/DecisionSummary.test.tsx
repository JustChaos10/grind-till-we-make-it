import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CheckedRules, DecisionSummary, MeasuresTable } from './DecisionSummary'
import type { Metrics, SolverProvenance, TransportCheck } from './types'

const metrics = (overrides: Partial<Metrics> = {}): Metrics => ({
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
})

const provenance: SolverProvenance = {
  method: 'CP_SAT',
  solver_status: 'FEASIBLE',
  cp_sat_status: 'FEASIBLE',
  feasible: true,
  solve_elapsed_ms: 1800,
  objective_profile: 'balanced',
  objective_value: 1000,
  optimality_gap_pct: 92.6,
  solver_config: null,
  validation: {
    passed: true,
    validator_version: 2,
    operations_checked: 180,
    orders_checked: 37,
    rule_families: [
      {
        id: 'furnace_batches',
        label: 'Furnace batches',
        description: 'Each batch has one recipe',
        checked: 9,
      },
      {
        id: 'continuous_lanes',
        label: 'Continuous lanes',
        description: 'Feed spacing',
        checked: 0,
      },
    ],
  },
}

afterEach(cleanup)

describe('DecisionSummary', () => {
  it('shows a mixed trade-off with both lateness measures, the method and the checks', () => {
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics({
          late_orders: 15,
          weighted_tardiness_hours: 1204,
          furnace_batch_efficiency_pct: 67,
        })}
        beforeLabel="FIFO reference"
        afterLabel="Proposed plan"
        provenance={provenance}
        changes={{
          orders_compared: 37,
          earlier: 10,
          later: 20,
          unchanged: 7,
          reassigned_orders: 4,
          top_moves: [],
          identical: false,
        }}
      />,
    )
    const summary = screen.getByRole('region', { name: 'Decision summary' })
    expect(summary).toHaveTextContent(
      'The proposed plan has 15 late orders. The FIFO reference has 12.',
    )
    expect(summary).toHaveTextContent('The cost: 3 more orders are late.')
    expect(summary).toHaveTextContent('count each late hour once per priority point')
    expect(summary).toHaveTextContent('Valid plan, not proven best')
    expect(summary).toHaveTextContent('Worse: 3 more')
    expect(summary).toHaveTextContent('Better: 196 h less')
    expect(summary).toHaveTextContent('Average fill 14% to 67%')
    expect(summary).toHaveTextContent(
      '1 independent rule check passed on 180 operations and 37 orders',
    )
    expect(screen.getByRole('region', { name: 'What changed' })).toHaveTextContent(
      'Of 37 planned orders, 10 finish earlier, 20 finish later',
    )
  })

  it('lists each measure and each checked rule in the details', () => {
    render(
      <>
        <MeasuresTable
          before={metrics()}
          after={metrics({ late_orders: 15, furnace_batch_efficiency_pct: 67 })}
          beforeLabel="FIFO reference"
          afterLabel="Proposed plan"
        />
        <CheckedRules validation={provenance.validation} />
      </>,
    )
    const fillRow = screen.getByRole('row', { name: /Average furnace fill/ })
    expect(fillRow).toHaveTextContent('Better+53 points')
    expect(screen.getByRole('row', { name: /Late orders/ })).toHaveTextContent('Worse')
    expect(screen.getByRole('row', { name: /Furnace loads/ })).toHaveTextContent('——Unavailable')
    expect(screen.getByText(/Nothing to check in this plan: Continuous lanes/)).toBeInTheDocument()
  })

  it('says which orders become late, stay late and recover', () => {
    const late = (wo_number: string, delay_hours: number, priority = 3) => ({
      work_order_id: wo_number,
      wo_number,
      due_date_hours: 40,
      completion_hours: 40 + delay_hours,
      delay_hours,
      priority,
      explanation: 'Longest wait: 9 h for furnace F-1',
    })
    const onFocusOrder = vi.fn()
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed plan"
        provenance={provenance}
        whyLate={{
          baseline: [late('WO-1', 5, 5), late('WO-2', 8)],
          optimized: [late('WO-2', 3), late('WO-3', 1)],
        }}
        onFocusOrder={onFocusOrder}
      />,
    )
    const changed = screen.getByRole('region', { name: 'What changed' })
    expect(changed).toHaveTextContent(
      '1 order is no longer late. 1 order becomes late. 1 order is late in both plans.',
    )
    expect(within(changed).getByRole('row', { name: /WO-3/ })).toHaveTextContent(
      'On time1 h lateBecomes late',
    )
    expect(within(changed).getByRole('row', { name: /WO-2/ })).toHaveTextContent('Still late')
    expect(within(changed).getByRole('row', { name: /WO-1/ })).toHaveTextContent('No longer late')
    fireEvent.click(within(changed).getByRole('button', { name: 'WO-3' }))
    expect(onFocusOrder).toHaveBeenCalledWith('WO-3')
  })

  it('reports identical plans, matching objectives and missing receipts', () => {
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed plan"
        provenance={{ ...provenance, validation: undefined }}
        changes={{
          orders_compared: 3,
          earlier: 0,
          later: 0,
          unchanged: 3,
          reassigned_orders: 0,
          top_moves: [],
          identical: true,
        }}
        sameAsProfiles={['Prioritize due dates']}
      />,
    )
    const summary = screen.getByRole('region', { name: 'Decision summary' })
    const changed = screen.getByRole('region', { name: 'What changed' })
    expect(changed).toHaveTextContent('The two plans are identical')
    expect(changed).toHaveTextContent('Same plan as the goal Prioritize due dates')
    expect(summary).toHaveTextContent('No record of the independent checks for this plan')
    expect(summary).not.toHaveTextContent('count each late hour once per priority point')
  })

  it('warns when a capacity-only scenario improves and explains heuristic results', () => {
    render(
      <DecisionSummary
        kind="scenario"
        stacked
        before={metrics()}
        after={metrics({ late_orders: 8, weighted_tardiness_hours: 900 })}
        beforeLabel="Reference"
        afterLabel="Scenario"
        provenance={{
          ...provenance,
          method: 'HEURISTIC',
          solver_status: 'HEURISTIC_SCALE_FALLBACK',
        }}
        scenario={{ changed: 2, newlyLate: 0, recovered: 1, top: [] }}
        capacityNoise
        crossPlant={1}
      />,
    )
    const summary = screen.getByRole('region', { name: 'Decision summary' })
    expect(summary).toHaveTextContent(
      'This scenario only removes capacity, yet its plan scored better',
    )
    expect(summary).toHaveTextContent('Valid plan from dispatch rules, not proven best')
    expect(summary).toHaveTextContent(
      '2 orders change completion or due date. 0 become late and 1 is no longer late.',
    )
    expect(summary).toHaveTextContent('1 order moves between plants in this plan')
  })

  it('warns when the FIFO reference scores better on the minimized objective', () => {
    const summary = (proposed_worse: boolean) => (
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed plan"
        provenance={provenance}
        objective={{
          profile: 'due_dates',
          reference_value: 4_900_000,
          proposed_value: proposed_worse ? 5_100_000 : 4_800_000,
          proposed_worse,
        }}
      />
    )
    const { rerender } = render(summary(true))
    const note = screen.getByText(/scores better on the goal/).closest('[role="note"]')
    expect(note).toHaveTextContent('The FIFO reference scores better on the goal of this run')
    expect(note).toHaveTextContent(
      'On the goal Prioritize due dates, the proposed plan scores 5,100,000 and the FIFO reference scores 4,900,000 (lower is better).',
    )
    rerender(summary(false))
    expect(screen.queryByText(/scores better on the goal/)).toBeNull()
  })

  it('shows the real fleet and dock check for cross-plant orders when the API ran one', () => {
    const summary = (transport?: TransportCheck) => (
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed plan"
        provenance={provenance}
        crossPlant={2}
        transport={transport}
      />
    )
    const caveat = 'Truck and dock capacity are checked when an administrator releases the plan'
    const changed = () => screen.getByRole('region', { name: 'What changed' })
    const { rerender } = render(summary({ status: 'feasible', detail: null, trips: 2 }))
    let note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
    expect(note).toHaveTextContent('Truck and dock capacity checked: 2 trips fit')
    expect(note).not.toHaveTextContent('planned the trips together')
    expect(note).not.toHaveTextContent(caveat)
    expect(note).not.toHaveClass('caution')

    rerender(summary({ status: 'feasible', detail: null, trips: 1 }))
    expect(changed()).toHaveTextContent('Truck and dock capacity checked: 1 trip fits')

    rerender(
      summary({
        status: 'over_capacity',
        detail: 'LOT-1 has too little time before Sintering for its transfer.',
        trips: 1,
      }),
    )
    note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
    expect(note).toHaveClass('caution')
    expect(note).toHaveTextContent('LOT-1 has too little time before Sintering for its transfer.')
    expect(note).not.toHaveTextContent('capacity checked')

    rerender(summary({ status: 'no_transfers', detail: 'not used', trips: 0 }))
    note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
    expect(note).toHaveClass('caution')
    expect(note).toHaveTextContent(caveat)
    // Release is refused while capacity is not set up (main.py), so the note says exactly that.
    rerender(summary({ status: 'not_configured', detail: 'not used', trips: 2 }))
    note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
    expect(note).toHaveTextContent(
      'Truck and dock capacity are not set up, so they were not checked, and the plan cannot be released until they are.',
    )
    expect(note).toHaveClass('caution')
    expect(note).not.toHaveTextContent('capacity checked')
    rerender(summary({ status: 'not_checked', detail: 'Lane PA-PB has no capacity', trips: 0 }))
    note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
    expect(note).toHaveClass('caution')
    expect(note).toHaveTextContent(
      'Truck and dock capacity could not be checked for this plan: Lane PA-PB has no capacity.',
    )
    expect(note).not.toHaveTextContent('capacity checked')
    rerender(summary())
    expect(changed()).toHaveTextContent(caveat)
  })

  it('says when the solver planned cross-plant trips with manufacturing', () => {
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics({ transport_constrained: true })}
        beforeLabel="FIFO reference"
        afterLabel="Proposed plan"
        provenance={provenance}
        crossPlant={1}
        transport={{ status: 'feasible', detail: null, trips: 1 }}
      />,
    )
    expect(screen.getByRole('region', { name: 'What changed' })).toHaveTextContent(
      'Truck and dock capacity checked: 1 trip fits. The solver planned the trips together with production.',
    )
  })

  it('compares the proposed plan with the last released plan', () => {
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed plan"
        provenance={provenance}
        releaseChange={{
          dispatch_id: 3,
          released_at: '2026-12-03T14:00:00Z',
          compared: 10,
          unchanged: 7,
          retimed: 2,
          reassigned: 1,
          added: 4,
          no_longer_planned: 5,
          largest_moves: [],
        }}
      />,
    )
    expect(screen.getByRole('region', { name: 'What changed' })).toHaveTextContent(
      '7 of 10 shared operations keep their machine and time. 2 move in time and 1 move to another machine. 4 are new, and 5 from the release are no longer planned',
    )
  })
})
