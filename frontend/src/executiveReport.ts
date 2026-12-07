import { objectiveLabels, solverSummary } from './api'
import type { ObjectiveProfile, OptimizeResponse } from './types'

const number = (value: number | null | undefined) =>
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : 'Not available'

function change(before: number | null | undefined, after: number | null | undefined) {
  if (typeof before !== 'number' || typeof after !== 'number') return 'Not available'
  const delta = after - before
  return `${delta > 0 ? '+' : ''}${number(delta)}`
}

export function executiveReportMarkdown(
  optimization: OptimizeResponse,
  datasetLabel: string,
  createdAt = new Date(),
) {
  const { baseline, optimized } = optimization.comparison
  const profile = optimized.provenance?.objective_profile as ObjectiveProfile | undefined
  const validation = optimized.provenance?.validation
  const topLate = optimization.why_late.optimized.slice(0, 10)
  const rows = [
    ['Projected late orders', baseline.late_orders, optimized.late_orders],
    [
      'Priority-weighted late hours',
      baseline.weighted_tardiness_hours,
      optimized.weighted_tardiness_hours,
    ],
    ['Modeled average WIP age (hours)', baseline.avg_wip_age_hours, optimized.avg_wip_age_hours],
    ['Modeled throughput', baseline.throughput, optimized.throughput],
    ['Modeled makespan (hours)', baseline.makespan_hours, optimized.makespan_hours],
  ]
  return [
    '# IndoFlow planning review',
    '',
    `Generated: ${createdAt.toISOString()}`,
    `Factory snapshot: ${datasetLabel}`,
    `Objective: ${profile ? objectiveLabels[profile] : 'Not recorded'}`,
    `Proposed schedule: ${optimized.schedule_version_id ?? 'Not saved'}`,
    '',
    '## Reference comparison',
    '',
    '| Measure | FIFO reference | Proposed model | Change (proposed − reference) |',
    '|---|---:|---:|---:|',
    ...rows.map(
      ([label, before, after]) =>
        `| ${label} | ${number(before as number)} | ${number(after as number)} | ${change(before as number, after as number)} |`,
    ),
    '',
    '## Evidence and limits',
    '',
    `- Proposed solver: ${optimized.provenance ? solverSummary(optimized.provenance) : 'not recorded'}.`,
    `- Solver status: ${optimized.provenance?.solver_status ?? 'not recorded'}.`,
    `- Independent schedule validation: ${validation?.passed === true ? `passed (${validation.operations_checked} operations checked)` : 'not recorded'}.`,
    `- Dataset label: ${datasetLabel}. Imported data may still be incomplete or unverified.`,
    '- Metrics are model projections from the current factory snapshot, not measured savings or confirmed customer outcomes.',
    '- The FIFO comparison is a simple reference plan, not a claim about the factory’s current operating practice.',
    '- Planner review and approval are required before any plan is released to ERP or MES.',
    '',
    '## Projected late orders',
    '',
    ...(topLate.length
      ? topLate.map(
          (order) =>
            `- ${order.wo_number}: ${number(order.delay_hours)} h projected delay; priority ${order.priority}. ${order.explanation}`,
        )
      : ['- No projected late orders were returned for this plan.']),
    '',
  ].join('\n')
}
