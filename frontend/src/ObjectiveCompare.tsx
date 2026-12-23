import { useState } from 'react'
import { api, objectiveLabels } from './api'
import { furnaceFill } from './decisionSummaryData'
import { hourNumber, measureNames, planNames, plural, solverStatusLabel } from './format'
import type { CompareMetrics, ObjectiveComparisonResponse, ObjectiveProfile } from './types'
import { SolveProgress } from './ui'

const measures: { key: keyof CompareMetrics; label: string; unit: string; higher?: boolean }[] = [
  { key: 'late_orders', label: measureNames.late_orders, unit: '' },
  { key: 'weighted_tardiness_hours', label: measureNames.weighted_tardiness_hours, unit: ' h' },
  { key: 'furnace_runs', label: measureNames.furnace_runs, unit: '' },
  {
    key: 'furnace_batch_efficiency_pct',
    label: measureNames.furnace_batch_efficiency_pct,
    unit: '%',
    higher: true,
  },
  { key: 'makespan_hours', label: measureNames.makespan_hours, unit: ' h' },
  { key: 'avg_wip_age_hours', label: measureNames.avg_wip_age_hours, unit: ' h' },
  { key: 'throughput', label: measureNames.throughput, unit: '', higher: true },
]

type Option = ObjectiveComparisonResponse['options'][number]
type PlanRow = { key: string; options: Option[]; metrics: CompareMetrics }

const goalName = (profile: string) => objectiveLabels[profile as ObjectiveProfile] ?? profile

/** One row per different plan: goals that gave the same plan share a row. */
function planRows(result: ObjectiveComparisonResponse): PlanRow[] {
  const plans = new Map<string, PlanRow>()
  for (const option of result.options) {
    const plan = plans.get(option.plan_fingerprint)
    if (plan) plan.options.push(option)
    else
      plans.set(option.plan_fingerprint, {
        key: option.plan_fingerprint,
        options: [option],
        metrics: option.metrics,
      })
  }
  return [{ key: 'reference', options: [], metrics: result.reference }, ...plans.values()]
}

const rowName = (row: PlanRow) =>
  row.options.length === 0
    ? planNames.baseline
    : row.options.map((option) => goalName(option.profile)).join(', ')

const metric = (row: PlanRow, key: keyof CompareMetrics) =>
  key === 'furnace_batch_efficiency_pct' ? furnaceFill(row.metrics) : row.metrics[key]

/** The rows holding the best value; none when a value is missing or every row is equal. */
function bestRows(rows: PlanRow[], key: keyof CompareMetrics, higher = false) {
  const values = rows.map((row) => metric(row, key))
  if (values.some((value) => value == null)) return []
  const known = values as number[]
  const best = hourNumber(higher ? Math.max(...known) : Math.min(...known))
  // Values that read the same on screen are a tie.
  const winners = rows.filter((_, i) => hourNumber(known[i]) === best)
  return winners.length === rows.length ? [] : winners
}

/** Solve once per planning goal and show what each one gives up. Saves nothing. */
export function ObjectiveCompare({
  disabled,
  onSolving,
  shownProfile,
  horizonHours,
  dataVersion,
  keepsSavedSteps = false,
}: {
  disabled: boolean
  /** Tells the app that a search is running, so no other search can start. */
  onSolving?: (solving: boolean) => void
  /** Goal of the plan shown on the page. */
  shownProfile?: ObjectiveProfile | null
  /** Hours in which completed orders are counted. */
  horizonHours?: number | null
  /** Changes when the factory data is refreshed, which makes a comparison out of date. */
  dataVersion?: unknown
  /** Pins or a freeze window are set; this comparison does not apply them. */
  keepsSavedSteps?: boolean
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [run, setRun] = useState<{ result: ObjectiveComparisonResponse; version: unknown } | null>(
    null,
  )
  const goals = Object.keys(objectiveLabels).length

  async function compare() {
    setBusy(true)
    onSolving?.(true)
    setError('')
    try {
      const result = await api<ObjectiveComparisonResponse>('/api/schedule/objectives', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      })
      setRun({ result, version: dataVersion })
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not compare the planning goals.')
    } finally {
      setBusy(false)
      onSolving?.(false)
    }
  }

  const result = run?.result
  const rows = result ? planRows(result) : []
  // Completions are the same in most comparisons; the column only appears when they differ.
  const shownMeasures = measures.filter(
    ({ key }) =>
      key !== 'throughput' || rows.some((row) => row.metrics[key] !== rows[0].metrics[key]),
  )
  const best = new Map(
    shownMeasures.map((measure) => [measure.key, bestRows(rows, measure.key, measure.higher)]),
  )
  const lateValues = rows.map((row) => row.metrics.late_orders)
  const fewestLate = lateValues.every((value) => value != null)
    ? Math.min(...(lateValues as number[]))
    : null
  const fewest = rows.filter((row) => row.metrics.late_orders === fewestLate)

  return (
    <section className="panel goal-compare" aria-labelledby="objective-compare-heading">
      <div className="panel-heading">
        <div>
          <h2 id="objective-compare-heading">Compare planning goals</h2>
          <p>
            Plans the current data once for each of the {goals} goals, to show what each one gives
            up. Nothing is saved.
            {keepsSavedSteps && ' Pinned steps and the freeze window are not used here.'}
          </p>
        </div>
        <button
          className="secondary-button"
          onClick={() => void compare()}
          disabled={disabled || busy}
        >
          {busy ? 'Comparing…' : 'Compare goals'}
        </button>
      </div>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <p className="sr-only" role="status" aria-label="Goal comparison status">
        {busy ? 'Comparing planning goals.' : result ? 'Goal comparison ready.' : ''}
      </p>
      {busy && (
        <SolveProgress title={`Planning ${goals} goals`}>
          One search for each goal, on the same orders and machines.
        </SolveProgress>
      )}
      {result && (
        <div className={busy ? 'goal-result dimmed' : 'goal-result'}>
          {run.version !== dataVersion && (
            <p className="plan-notice" role="status">
              Factory data was refreshed after this comparison. Compare again to use the current
              data.
            </p>
          )}
          <p className="goal-summary">
            {result.distinct_plans === 1
              ? `All ${result.options.length} goals gave the same plan on this data.`
              : `${result.options.length} goals gave ${plural(result.distinct_plans, 'different plan')}.`}{' '}
            {fewestLate != null && (
              <>
                Fewest late orders: <b>{fewestLate}</b>,{' '}
                {fewest.length === rows.length
                  ? 'the same in every plan'
                  : fewest.length > 1
                    ? `a tie between ${fewest.length} of the ${rows.length} plans below`
                    : rowName(fewest[0])}
                .
              </>
            )}
          </p>
          <div
            className="data-table-wrap"
            role="region"
            aria-label="Planning goal comparison"
            tabIndex={0}
          >
            <table className="data-table goal-table">
              <caption className="sr-only">
                Measures of the FIFO reference and the plan for each planning goal
              </caption>
              <thead>
                <tr>
                  <th scope="col">Planning goal</th>
                  {shownMeasures.map((measure) => (
                    <th scope="col" className="numeric" key={measure.key}>
                      {measure.label}
                      {measure.key === 'throughput' &&
                        horizonHours != null &&
                        ` within ${horizonHours} h`}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.key}>
                    <th scope="row">
                      {row.options.length === 0 && (
                        <span>
                          {planNames.baseline}
                          <small>First come, first served</small>
                        </span>
                      )}
                      {row.options.map((option) => (
                        <span key={option.profile}>
                          {goalName(option.profile)}
                          <small>{solverStatusLabel(option.solver_status)}</small>
                          {option.profile === shownProfile && <small>Goal of the plan above</small>}
                        </span>
                      ))}
                      {row.options.length > 1 && <small>These goals gave the same plan.</small>}
                    </th>
                    {shownMeasures.map((measure) => {
                      const value = metric(row, measure.key)
                      const winners = best.get(measure.key) ?? []
                      return (
                        <td className="numeric" key={measure.key}>
                          {value == null ? '—' : `${hourNumber(value)}${measure.unit}`}
                          {winners.includes(row) && (
                            <small className="goal-best">
                              {winners.length > 1 ? 'Best, tied' : 'Best'}
                            </small>
                          )}
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="goal-footnote">
            “Best” compares only the plans in this table. Lower is better, except for furnace fill
            {shownMeasures.some(({ key }) => key === 'throughput') && ' and orders completed'}. A
            plan is proven best for its goal only where its status says so.
            {result.reproducible === false &&
              ' Another run on the same data may give different plans.'}
          </p>
        </div>
      )}
    </section>
  )
}
