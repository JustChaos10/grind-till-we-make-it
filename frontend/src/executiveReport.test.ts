// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { executiveReportHtml } from './executiveReport'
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
            validation: { passed: true, operations_checked: 34, rule_families: [] },
          },
        },
        objective: {
          profile: 'on_time_delivery',
          reference_value: 8,
          proposed_value: 9,
          proposed_worse: true,
        },
        transport: { status: 'not_configured', detail: null, trips: 1 },
      },
      gantt: {
        baseline: [],
        optimized: [
          { work_order_id: 'w7', plant: 'Plant-A' },
          { work_order_id: 'w7', plant: 'Plant-B' },
        ],
      },
      why_late: {
        baseline: [],
        optimized: [
          {
            work_order_id: 'w7',
            wo_number: 'WO-7',
            due_date_hours: 40,
            completion_hours: 42,
            delay_hours: 2,
            priority: 5,
            explanation: 'Longest wait: 3 h for <furnace> F-1',
          },
        ],
      },
    } as unknown as OptimizeResponse
    const html = executiveReportHtml(
      result,
      'Imported & unverified',
      new Date('2026-12-07T10:00:00Z'),
    )

    expect(html).toContain('Data: Imported &amp; unverified')
    expect(html).toContain('The proposed plan has 6 late orders. The FIFO reference has 8.')
    expect(html).toContain('<td>Late orders</td><td>8</td><td>6</td><td>Better, −2 orders</td>')
    expect(html).toContain('<td>Furnace loads</td><td>—</td><td>—</td><td>Unavailable</td>')
    expect(html).toContain('Proven best for this goal')
    expect(html).toContain('Independent checks passed')
    expect(html).toContain('34 operations')
    // Warnings on the page must not get lost in the printed version.
    expect(html).toContain('The FIFO reference scores better on the goal of this run.')
    expect(html).toContain('1 order moves between plants in this plan.')
    expect(html).toContain('the plan cannot be released until they are')
    expect(html).toContain('not measured savings')
    expect(html).toContain('Only a named administrator can release a plan')
    expect(html).not.toMatch(/approval/i)
    expect(html).toContain('<td>WO-7</td><td>5</td><td>hour 40</td><td>hour 42</td><td>2 h</td>')
    expect(html).toContain('for &lt;furnace&gt; F-1')
  })
})
