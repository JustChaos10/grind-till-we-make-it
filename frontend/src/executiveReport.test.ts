import { describe, expect, it } from 'vitest'
import { executiveReportMarkdown } from './executiveReport'
import type { OptimizeResponse } from './types'

describe('executive report', () => {
  it('summarizes the comparison and clearly labels modeled results and approval limits', () => {
    const result = {
      comparison: {
        baseline: {
          late_orders: 8,
          weighted_tardiness_hours: 20,
          avg_wip_age_hours: 12,
          throughput: 10,
          makespan_hours: 80,
        },
        optimized: {
          late_orders: 6,
          weighted_tardiness_hours: 17,
          avg_wip_age_hours: 11,
          throughput: 11,
          makespan_hours: 77,
          schedule_version_id: 'saved-1',
          provenance: {
            objective_profile: 'on_time_delivery',
            method: 'cp_sat',
            solver_status: 'OPTIMAL',
            validation: { passed: true, operations_checked: 34 },
          },
        },
      },
      why_late: {
        optimized: [
          { wo_number: 'WO-7', delay_hours: 2, priority: 5, explanation: 'Furnace queue' },
        ],
      },
    } as unknown as OptimizeResponse
    const markdown = executiveReportMarkdown(result, 'ERP import', new Date('2026-12-07T10:00:00Z'))

    expect(markdown).toContain('Factory snapshot: ERP import')
    expect(markdown).toContain('| Projected late orders | 8.00 | 6.00 | -2.00 |')
    expect(markdown).toContain('OPTIMAL')
    expect(markdown).toContain('Independent schedule validation: passed (34 operations checked)')
    expect(markdown).toContain('not measured savings')
    expect(markdown).toContain('Planner review and approval are required')
    expect(markdown).toContain('WO-7: 2.00 h projected delay')
  })
})
