import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { DecisionSummary } from './DecisionSummary'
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
        afterLabel="Proposed"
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
      'Mixed: 3 more late orders, 14% fewer priority-weighted late hours.',
    )
    expect(summary).toHaveTextContent('weighs every late hour by order priority')
    expect(summary).toHaveTextContent('Exact solver (CP-SAT): feasible, not proven optimal')
    expect(summary).toHaveTextContent('Of 37 scheduled orders, 10 finish earlier, 20 finish later')

    const table = within(summary).getByRole('table')
    const batchRow = within(table).getByRole('row', { name: /Furnace batch fill/ })
    expect(batchRow).toHaveTextContent('Better')
    expect(batchRow).toHaveTextContent('+53 pp')
    const lateRow = within(table).getByRole('row', { name: /Late orders/ })
    expect(lateRow).toHaveTextContent('Worse')

    expect(summary).toHaveTextContent(
      'Independent checks passed · 180 operations · 1 rule families',
    )
    expect(summary).toHaveTextContent('Nothing to check in this schedule: Continuous lanes.')
    expect(summary).toHaveTextContent(
      'Releasing a plan to the shop floor requires a named administrator.',
    )
  })

  it('reports identical plans, matching objectives and missing receipts', () => {
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed"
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
    expect(summary).toHaveTextContent('The two plans are identical')
    expect(summary).toHaveTextContent('Same plan as the Prioritize due dates objective')
    expect(summary).toHaveTextContent('Validation receipt not recorded for this run')
    expect(summary).not.toHaveTextContent('weighs every late hour')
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
      'This scenario only removes capacity, yet its model score improved',
    )
    expect(summary).toHaveTextContent(
      'Dispatch heuristic: feasible and checked, not proven near-optimal',
    )
    expect(summary).toHaveTextContent(
      '2 orders change completion or due date. 0 become late and 1 are no longer late.',
    )
    expect(summary).not.toHaveTextContent('requires a named administrator')
    expect(summary).toHaveTextContent('1 order moves between plants in this plan')
  })

  it('warns when the FIFO reference scores better on the minimized objective', () => {
    const summary = (proposed_worse: boolean) => (
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed"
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
    const note = screen.getByText(/scores better on the objective/).closest('[role="note"]')
    expect(note).toHaveTextContent(
      'The FIFO reference scores better on the objective this run minimized',
    )
    expect(note).toHaveTextContent(
      'On the Prioritize due dates objective, the proposed plan scores 5,100,000 and the FIFO reference scores 4,900,000 (lower is better).',
    )
    rerender(summary(false))
    expect(screen.queryByText(/scores better on the objective/)).toBeNull()
  })

  it('shows the real fleet and dock check for cross-plant orders when the API ran one', () => {
    const summary = (transport?: TransportCheck) => (
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed"
        provenance={provenance}
        crossPlant={2}
        transport={transport}
      />
    )
    const caveat = 'Fleet and dock capacity are checked when an administrator releases the plan'
    const { rerender } = render(summary({ status: 'feasible', detail: null, trips: 2 }))
    let note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
    expect(note).toHaveTextContent('Fleet and dock capacity checked: 2 trips fit')
    expect(note).not.toHaveTextContent('planned the trips together')
    expect(note).not.toHaveTextContent(caveat)
    expect(note).not.toHaveClass('caution')

    rerender(summary({ status: 'feasible', detail: null, trips: 1 }))
    expect(screen.getByRole('region', { name: 'Decision summary' })).toHaveTextContent(
      'Fleet and dock capacity checked: 1 trip fits',
    )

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

    for (const status of ['not_configured', 'no_transfers'] as const) {
      rerender(summary({ status, detail: 'not used', trips: 0 }))
      note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
      expect(note).toHaveClass('caution')
      expect(note).toHaveTextContent(caveat)
    }
    rerender(summary({ status: 'not_checked', detail: 'Lane PA-PB has no capacity', trips: 0 }))
    note = screen.getByText(/2 orders move between plants/).closest('[role="note"]')
    expect(note).toHaveClass('caution')
    expect(note).toHaveTextContent(
      'Fleet and dock capacity could not be checked for this plan: Lane PA-PB has no capacity.',
    )
    expect(note).not.toHaveTextContent('capacity checked')
    rerender(summary())
    expect(screen.getByRole('region', { name: 'Decision summary' })).toHaveTextContent(caveat)
  })

  it('says when the solver planned cross-plant trips with manufacturing', () => {
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics({ transport_constrained: true })}
        beforeLabel="FIFO reference"
        afterLabel="Proposed"
        provenance={provenance}
        crossPlant={1}
        transport={{ status: 'feasible', detail: null, trips: 1 }}
      />,
    )
    expect(screen.getByRole('region', { name: 'Decision summary' })).toHaveTextContent(
      'Fleet and dock capacity checked: 1 trip fits. The solver planned the trips together with manufacturing.',
    )
  })

  it('compares the proposed plan with the last released plan', () => {
    render(
      <DecisionSummary
        kind="optimization"
        before={metrics()}
        after={metrics()}
        beforeLabel="FIFO reference"
        afterLabel="Proposed"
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
    expect(screen.getByRole('region', { name: 'Decision summary' })).toHaveTextContent(
      '7 of 10 shared operations keep their machine and time; 2 move in time and 1 move to another machine. 4 operations are new and 5 from the release are no longer planned',
    )
  })
})
