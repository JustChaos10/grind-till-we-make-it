import { objectiveLabels } from './api'
import {
  changeAmount,
  crossPlantOrders,
  latenessChanges,
  lateHoursByPriority,
  methodNote,
  planCosts,
  planVerdict,
  scoreNote,
  tradeoffRows,
  transportText,
} from './decisionSummaryData'
import { atHour, hourNumber, hours, planNames, plural } from './format'
import type { LateOrder, OptimizeResponse } from './types'

const escapeHtml = (value: unknown) =>
  String(value).replace(
    /[&<>"']/g,
    (character) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]!,
  )

function table(head: string[], rows: string[][]) {
  const cells = (tag: 'th' | 'td', values: string[]) =>
    values.map((value) => `<${tag}>${escapeHtml(value)}</${tag}>`).join('')
  return `<table><thead><tr>${cells('th', head)}</tr></thead><tbody>${rows
    .map((row) => `<tr>${cells('td', row)}</tr>`)
    .join('')}</tbody></table>`
}

const paragraph = (text: string | null | undefined) => (text ? `<p>${escapeHtml(text)}</p>` : '')

const lateTable = (orders: LateOrder[]) =>
  table(
    ['Order', 'Priority', 'Due', 'Finishes', 'Late by', 'Where the time went'],
    [...orders]
      .sort((a, b) => b.priority * b.delay_hours - a.priority * a.delay_hours)
      .map((order) => [
        order.wo_number,
        String(order.priority),
        atHour(order.due_date_hours),
        atHour(order.completion_hours),
        hours(order.delay_hours),
        order.explanation,
      ]),
  )

const directions = { better: 'Better', worse: 'Worse', same: 'Same', unavailable: 'Unavailable' }
const changeWords = { becomes: 'Becomes late', still: 'Still late', recovers: 'No longer late' }
const lateness = (delay: number | null) => (delay == null ? 'On time' : `${hours(delay)} late`)

const style = `
@page { margin: 16mm; }
body { max-width: 780px; margin: 32px auto; padding: 0 20px; color: #17211d; font: 14px/1.5 system-ui, 'Segoe UI', sans-serif; }
h1 { margin: 0 0 4px; font-size: 26px; }
h2 { margin: 28px 0 6px; font-size: 17px; break-after: avoid; }
.label { margin: 12px 0; padding: 8px 12px; border: 1px solid #a98b2c; font-weight: 600; }
.verdict { margin: 20px 0 4px; font-size: 21px; font-weight: 700; line-height: 1.3; }
.meta { margin: 0; color: #58665d; }
p { margin: 6px 0; }
table { width: 100%; margin: 8px 0; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: 6px 10px 6px 0; border-bottom: 1px solid #d5dbd5; text-align: left; vertical-align: top; }
th, td:not(:last-child) { white-space: nowrap; }
tr { break-inside: avoid; }
thead { display: table-header-group; }
@media print {
  body { max-width: none; margin: 0; padding: 0; font-size: 12px; }
  h2 { margin-top: 20px; }
  table { break-inside: avoid; }
}
`

/** One printable file with the same names and order as the optimizer page. */
export function executiveReportHtml(
  optimization: OptimizeResponse,
  datasetLabel: string,
  createdAt = new Date(),
) {
  const { baseline, optimized, objective, transport } = optimization.comparison
  const late = optimization.why_late
  const provenance = optimized.provenance
  const profile = provenance?.objective_profile
  const validation = provenance?.validation
  const changes = latenessChanges(late.baseline, late.optimized)
  const method = methodNote(provenance)
  const crossPlant = crossPlantOrders(optimization.gantt.optimized)
  const keptSteps = provenance?.operation_pins?.source_operation_ids.length ?? 0
  const amount = (value: number | null, unit: string) =>
    value == null ? '—' : `${hourNumber(value)}${unit === 'h' ? ' h' : unit === '%' ? '%' : ''}`
  const checked = validation?.rule_families?.filter((family) => family.checked > 0).length

  const body = [
    '<h1>IndoFlow planning review</h1>',
    `<p class="meta">Created ${escapeHtml(createdAt.toLocaleString(undefined, { dateStyle: 'long', timeStyle: 'short' }))}. Planning goal: ${escapeHtml(profile ? objectiveLabels[profile] : 'not recorded')}.</p>`,
    `<p class="label">Data: ${escapeHtml(datasetLabel)}</p>`,
    `<p class="verdict">${escapeHtml(planVerdict(baseline, optimized))}</p>`,
    paragraph(
      planCosts(baseline, optimized)?.replace('No measure below', 'No measure in this review'),
    ),
    table(
      ['Measure', planNames.baseline, planNames.optimized, 'Change'],
      tradeoffRows(baseline, optimized).map((row) => [
        row.label,
        amount(row.before, row.unit),
        amount(row.after, row.unit),
        row.direction === 'better' || row.direction === 'worse'
          ? `${directions[row.direction]}, ${changeAmount(row)}`
          : directions[row.direction],
      ]),
    ),
    paragraph(
      objective?.proposed_worse
        ? `The FIFO reference scores better on the goal of this run. On the goal ${objectiveLabels[objective.profile]}, the proposed plan scores ${objective.proposed_value.toLocaleString('en-US')} and the FIFO reference scores ${objective.reference_value.toLocaleString('en-US')}. Lower is better. Find out why before using this plan.`
        : null,
    ),
    paragraph(
      crossPlant > 0
        ? `${plural(crossPlant, 'order moves', 'orders move')} between plants in this plan. ${transportText(transport, optimized.transport_constrained)}`
        : null,
    ),
    paragraph(
      keptSteps > 0
        ? `${plural(keptSteps, 'step was', 'steps were')} kept from a saved plan.`
        : null,
    ),
    paragraph(
      validation?.passed === true
        ? `Independent checks passed: ${checked == null ? '' : `${plural(checked, 'kind')} of rule, `}${plural(validation.operations_checked, 'operation')}.`
        : 'No record of the independent checks for this plan.',
    ),
    paragraph(
      'The FIFO reference is deliberately simple: first come, first served at every stage, sharing a furnace load only when lots are already waiting. It does not describe how any plant runs today.',
    ),
    '<h2>What changed</h2>',
    changes.length === 0
      ? paragraph('No order is late in either plan.')
      : table(
          ['Order', 'Priority', planNames.baseline, planNames.optimized, 'Change'],
          changes.map((change) => [
            change.wo_number,
            String(change.priority),
            lateness(change.before),
            lateness(change.after),
            changeWords[change.change],
          ]),
        ) +
        '<h2>Late hours by priority</h2>' +
        table(
          ['Priority', planNames.baseline, planNames.optimized],
          lateHoursByPriority(changes).map((row) => [
            String(row.priority),
            `${hours(row.before.hours)}, ${plural(row.before.orders, 'order')}`,
            `${hours(row.after.hours)}, ${plural(row.after.orders, 'order')}`,
          ]),
        ),
    '<h2>Late orders and why</h2>',
    late.optimized.length > 0
      ? lateTable(late.optimized)
      : paragraph(
          optimized.late_orders === 0
            ? 'No order is late in the proposed plan.'
            : 'No late-order details were returned for the proposed plan.',
        ),
    late.baseline.length > 0
      ? `<h2>Late orders in the FIFO reference</h2>${lateTable(late.baseline)}`
      : '',
    paragraph(
      late.optimized.length + late.baseline.length > 0
        ? 'The last column shows the longest wait on the order’s route. It is not a proven root cause.'
        : null,
    ),
    '<h2>Method and limits</h2>',
    paragraph(
      method ? `${method.title}. ${method.detail}` : 'The method was not recorded for this plan.',
    ),
    paragraph(scoreNote(provenance)),
    paragraph(
      provenance?.reproducible === true
        ? 'Repeatable: the same data and settings give the same plan.'
        : provenance?.reproducible === false
          ? 'Another run on the same data may give a different plan.'
          : null,
    ),
    paragraph(
      'All values are planned, not measured savings or confirmed customer outcomes. Imported data can be incomplete.',
    ),
    paragraph(
      'This review does not release the plan. Only a named administrator can release a plan to the shop floor.',
    ),
    `<p class="meta">Saved plan ${escapeHtml(optimized.schedule_version_id || 'not saved')}</p>`,
  ].join('\n')

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>IndoFlow planning review</title>
<style>${style}</style>
</head>
<body>
${body}
</body>
</html>
`
}
