// @vitest-environment node
import { describe, expect, it } from 'vitest'
import {
  capacityOnlyImprovement,
  checkedFamilies,
  compareSchedules,
  crossPlantOrders,
  isMixedLateness,
  lateVerdict,
  methodNote,
  scenarioChanges,
  planCosts,
  planVerdict,
  latenessChanges,
  lateHoursByPriority,
  scheduleFingerprint,
  scoreNote,
  tradeoffRows,
} from './decisionSummaryData'
import type {
  DueDateImpact,
  LateOrder,
  Metrics,
  ScheduledOperation,
  SolverProvenance,
} from './types'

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

const op = (overrides: Partial<ScheduledOperation>): ScheduledOperation => ({
  work_order_id: 'wo-1',
  wo_number: 'WO-1',
  sku_code: 'SKU',
  resource_id: 'M-1',
  resource_name: 'M-1',
  plant: 'Plant-A',
  stage: 'Molding',
  start_hour: 0,
  end_hour: 2,
  batch_id: null,
  is_late: false,
  delay_reason: null,
  ...overrides,
})

const provenance = (overrides: Partial<SolverProvenance> = {}): SolverProvenance => ({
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
})

describe('lateVerdict', () => {
  it('states both lateness measures when they move in opposite directions', () => {
    expect(
      lateVerdict(metrics(), metrics({ late_orders: 15, weighted_tardiness_hours: 1204 })),
    ).toBe('Mixed: 3 more late orders, 14% fewer priority-weighted late hours.')
  })

  it('reports better, worse and unchanged lateness', () => {
    expect(
      lateVerdict(metrics(), metrics({ late_orders: 11, weighted_tardiness_hours: 700 })),
    ).toBe('Better on lateness: 1 fewer late order, 50% fewer priority-weighted late hours.')
    expect(
      lateVerdict(metrics(), metrics({ late_orders: 16, weighted_tardiness_hours: 1400 })),
    ).toBe('Worse on lateness: 4 more late orders, the same priority-weighted late hours.')
    expect(lateVerdict(metrics(), metrics())).toBe(
      'No change in lateness: the same number of late orders, the same priority-weighted late hours.',
    )
  })

  it('uses hours instead of a percentage when the reference had no lateness', () => {
    expect(
      lateVerdict(
        metrics({ late_orders: 0, weighted_tardiness_hours: 0 }),
        metrics({ late_orders: 1, weighted_tardiness_hours: 6 }),
      ),
    ).toBe('Worse on lateness: 1 more late order, 6 more priority-weighted late hours.')
  })
})

describe('planVerdict and planCosts', () => {
  const verdict = (reference: number, proposed: number) =>
    planVerdict(metrics({ late_orders: reference }), metrics({ late_orders: proposed }))

  it('states both late-order counts in plain words', () => {
    expect(verdict(6, 0)).toBe('The proposed plan has no late orders. The FIFO reference has 6.')
    expect(verdict(0, 1)).toBe('The proposed plan has 1 late order. The FIFO reference has none.')
    expect(verdict(3, 3)).toBe('Both plans have 3 late orders.')
    expect(verdict(0, 0)).toBe('Neither plan has late orders.')
    expect(planVerdict(metrics(), { ...metrics(), late_orders: undefined as never })).toBe(
      'Late orders were not reported for both plans.',
    )
  })

  it('names every measure that gets worse and never hides a missing one', () => {
    const before = metrics({ furnace_runs: 29 })
    expect(
      planCosts(before, {
        ...before,
        late_orders: 0,
        makespan_hours: 127,
        avg_wip_age_hours: 46.2,
      }),
    ).toBe(
      'The cost: the last order finishes 3 h later and orders are 6.2 h older on average when they finish.',
    )
    expect(planCosts(before, { ...before, late_orders: 13 })).toBe(
      'The cost: 1 more order is late.',
    )
    expect(planCosts(before, before)).toBe('No measure below is worse than in the FIFO reference.')
    // Furnace loads are unknown here, so "nothing is worse" cannot be claimed.
    expect(planCosts(metrics(), metrics())).toBeNull()
  })
})

describe('latenessChanges', () => {
  const late = (id: string, delay_hours: number, priority: number): LateOrder => ({
    work_order_id: id,
    wo_number: id.toUpperCase(),
    due_date_hours: 10,
    completion_hours: 10 + delay_hours,
    delay_hours,
    priority,
    explanation: '',
  })

  it('separates orders that become late, stay late and recover', () => {
    const changes = latenessChanges(
      [late('a', 5, 5), late('b', 8, 2)],
      [late('b', 3, 2), late('c', 1, 4)],
    )
    expect(changes.map((item) => [item.wo_number, item.change, item.before, item.after])).toEqual([
      ['C', 'becomes', null, 1],
      ['B', 'still', 8, 3],
      ['A', 'recovers', 5, null],
    ])
    expect(lateHoursByPriority(changes)).toEqual([
      { priority: 5, before: { orders: 1, hours: 5 }, after: { orders: 0, hours: 0 } },
      { priority: 4, before: { orders: 0, hours: 0 }, after: { orders: 1, hours: 1 } },
      { priority: 2, before: { orders: 1, hours: 8 }, after: { orders: 1, hours: 3 } },
    ])
  })
})

describe('scoreNote', () => {
  it('gives the actual figures and says when no limit was proven', () => {
    expect(scoreNote(provenance({ objective_lower_bound: 74 }))).toBe(
      'This plan scores 1,000 on its goal. Lower is better. The proven limit is 74: no plan in this model can score below it. A better plan, if one exists, could lower the score by at most 92.6%.',
    )
    expect(scoreNote(provenance({ objective_lower_bound: null }))).toContain('No limit was proven')
    expect(scoreNote(undefined)).toBeNull()
  })
})

describe('tradeoffRows', () => {
  it('reports no furnace fill for a plan without furnace loads', () => {
    const none = metrics({ furnace_runs: 0, furnace_batch_efficiency_pct: 0 })
    const fill = tradeoffRows(metrics({ furnace_runs: 5 }), none).find(
      (row) => row.id === 'furnace_batch_efficiency_pct',
    )
    expect(fill).toMatchObject({ after: null, direction: 'unavailable' })
    expect(planCosts(metrics({ furnace_runs: 5 }), none)).toBeNull()
  })

  it('treats batch fill and throughput as higher-is-better and lateness as lower-is-better', () => {
    const rows = tradeoffRows(
      metrics(),
      metrics({ furnace_batch_efficiency_pct: 67, throughput: 28, weighted_tardiness_hours: 1200 }),
    )
    const byId = Object.fromEntries(rows.map((row) => [row.id, row.direction]))
    expect(byId).toMatchObject({
      furnace_batch_efficiency_pct: 'better',
      throughput: 'worse',
      weighted_tardiness_hours: 'better',
      late_orders: 'same',
    })
  })

  it('omits throughput when the horizons differ', () => {
    const rows = tradeoffRows(metrics(), metrics({ throughput_horizon_hours: 72 }))
    expect(rows.map((row) => row.id)).not.toContain('throughput')
  })
})

describe('compareSchedules', () => {
  it('counts earlier, later and reassigned orders and ranks the largest moves', () => {
    const before = [
      op({ work_order_id: 'a', wo_number: 'A', end_hour: 10 }),
      op({ work_order_id: 'b', wo_number: 'B', end_hour: 10 }),
      op({ work_order_id: 'c', wo_number: 'C', end_hour: 10 }),
    ]
    const after = [
      op({ work_order_id: 'a', wo_number: 'A', end_hour: 4 }),
      op({
        work_order_id: 'b',
        wo_number: 'B',
        end_hour: 12,
        resource_id: 'M-2',
        resource_name: 'M-2',
      }),
      op({ work_order_id: 'c', wo_number: 'C', end_hour: 10 }),
    ]
    const summary = compareSchedules(before, after, [
      {
        work_order_id: 'b',
        wo_number: 'B',
        due_date_hours: 11,
        completion_hours: 12,
        delay_hours: 1,
        priority: 3,
        explanation: 'Queue on Molding resource M-2',
      },
    ])
    expect(summary).toMatchObject({
      orders_compared: 3,
      earlier: 1,
      later: 1,
      unchanged: 1,
      reassigned_orders: 1,
      identical: false,
    })
    expect(summary.top_moves.map((move) => move.wo_number)).toEqual(['A', 'B'])
    expect(summary.top_moves[1]).toMatchObject({
      reassigned: [{ stage: 'Molding', from: 'M-1', to: 'M-2' }],
      late_explanation: 'Queue on Molding resource M-2',
    })
  })

  it('recognizes identical plans and produces matching fingerprints', () => {
    const plan = [
      op({}),
      op({ stage: 'Debinding', resource_id: 'D-1', start_hour: 2, end_hour: 8 }),
    ]
    const copy = plan.map((item) => ({ ...item }))
    expect(compareSchedules(plan, copy).identical).toBe(true)
    expect(scheduleFingerprint(plan)).toBe(scheduleFingerprint([...copy].reverse()))
    expect(scheduleFingerprint(plan)).not.toBe(
      scheduleFingerprint([op({ start_hour: 1, end_hour: 3 }), copy[1]]),
    )
  })
})

describe('methodNote', () => {
  it('distinguishes proven optimal, feasible and heuristic results', () => {
    expect(
      methodNote(provenance({ cp_sat_status: 'OPTIMAL', solver_status: 'OPTIMAL' })),
    ).toMatchObject({
      title: 'Proven best for this goal',
      caution: false,
    })
    expect(methodNote(provenance())).toMatchObject({
      title: 'Valid plan, not proven best',
      // The gap is known here, so the page may not say that the distance is unknown.
      detail: 'The solver has not proven that this is the best possible plan.',
    })
    expect(methodNote(provenance({ optimality_gap_pct: null }))?.detail).toBe(
      'The solver has not proven how close this plan is to the best possible one.',
    )
    const dispatch = methodNote(
      provenance({ method: 'HEURISTIC', solver_status: 'HEURISTIC_SCALE_FALLBACK' }),
    )
    expect(dispatch).toMatchObject({
      title: 'Valid plan from dispatch rules, not proven best',
      caution: true,
    })
    expect(dispatch?.detail).toContain('has not proven that this is the best possible plan')
  })
})

describe('capacityOnlyImprovement', () => {
  const outage = {
    down_resource_ids: ['CNC-1'],
    rush_order_ids: [],
    demand_spike_pct: 0,
  }

  it('flags a better model score after only removing capacity', () => {
    expect(
      capacityOnlyImprovement(outage, provenance(), provenance({ objective_value: 900 })),
    ).toBe(true)
  })

  it('does not flag worse scores, other changes or different objectives', () => {
    expect(
      capacityOnlyImprovement(outage, provenance(), provenance({ objective_value: 1100 })),
    ).toBe(false)
    expect(
      capacityOnlyImprovement(
        { ...outage, rush_order_ids: ['wo-1'] },
        provenance(),
        provenance({ objective_value: 900 }),
      ),
    ).toBe(false)
    expect(
      capacityOnlyImprovement(
        outage,
        provenance(),
        provenance({ objective_value: 900, objective_profile: 'due_dates' }),
      ),
    ).toBe(false)
  })
})

describe('checkedFamilies and scenarioChanges', () => {
  it('splits applied and not-applicable rule families', () => {
    const families = checkedFamilies({
      passed: true,
      validator_version: 2,
      operations_checked: 4,
      orders_checked: 1,
      rule_families: [
        { id: 'routes_precedence', label: 'Routes', description: '', checked: 1 },
        { id: 'continuous_lanes', label: 'Continuous lanes', description: '', checked: 0 },
      ],
    })
    expect(families?.applied.map((family) => family.id)).toEqual(['routes_precedence'])
    expect(families?.notApplicable.map((family) => family.id)).toEqual(['continuous_lanes'])
    expect(checkedFamilies(undefined)).toBeNull()
  })

  it('summarizes scenario due-date impact', () => {
    const impact = (id: string, delta: number, before: boolean, after: boolean): DueDateImpact => ({
      work_order_id: id,
      wo_number: id.toUpperCase(),
      due_date_before_hours: 50,
      due_date_scenario_hours: 50,
      completion_before_hours: 40,
      completion_scenario_hours: 40 + delta,
      completion_delta_hours: delta,
      late_before: before,
      late_scenario: after,
      delay_delta_hours: delta,
    })
    const result = scenarioChanges([impact('a', 20, false, true), impact('b', -12, true, false)])
    expect(result).toMatchObject({ changed: 2, newlyLate: 1, recovered: 1 })
    expect(result.top.map((item) => item.wo_number)).toEqual(['A', 'B'])
  })
})

describe('review follow-ups', () => {
  it('explains each heuristic by its actual reason', () => {
    const detail = (solver_status: string, rest: Partial<SolverProvenance> = {}) =>
      methodNote(provenance({ method: 'HEURISTIC', solver_status, ...rest }))?.detail ?? ''
    expect(detail('HEURISTIC_SCALE_FALLBACK')).toContain('above the exact solver’s size limit')
    // With pins the solver may also be skipped on a small workload.
    expect(
      detail('HEURISTIC_SCALE_FALLBACK', {
        operation_pins: { source_schedule_id: 's', source_operation_ids: ['1'] },
      }),
    ).toContain('steps kept from a saved plan')
    expect(detail('HEURISTIC_CONTINUOUS_FURNACE')).toContain('continuous furnaces')
    expect(detail('HEURISTIC_CONTINUOUS_FURNACE')).not.toContain('size limit')
    expect(detail('HEURISTIC_FALLBACK', { cp_sat_status: 'UNKNOWN' })).toContain(
      'found none within its search limit',
    )
    expect(detail('HEURISTIC_FALLBACK', { cp_sat_status: 'FEASIBLE' })).toContain('scored worse')
  })

  it('ignores float noise when deciding whether lateness is mixed', () => {
    const before = metrics()
    expect(
      isMixedLateness(before, metrics({ late_orders: 11, weighted_tardiness_hours: 1400 + 1e-9 })),
    ).toBe(false)
    expect(
      isMixedLateness(before, metrics({ late_orders: 13, weighted_tardiness_hours: 1300 })),
    ).toBe(true)
  })
})

describe('crossPlantOrders', () => {
  it('counts orders that run at more than one plant', () => {
    expect(
      crossPlantOrders([
        op({ work_order_id: 'a', plant: 'Plant-A' }),
        op({ work_order_id: 'a', plant: 'Plant-B', stage: 'CNC Machining' }),
        op({ work_order_id: 'b', plant: 'Plant-A' }),
      ]),
    ).toBe(1)
  })
})
