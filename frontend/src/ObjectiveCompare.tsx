import { useState } from 'react'
import { api, fmt, objectiveLabels } from './api'
import type { ObjectiveComparisonResponse, ObjectiveProfile } from './types'
import './PlanningTools.css'

const rows: { key: keyof ObjectiveComparisonResponse['reference']; label: string; unit: string }[] =
  [
    { key: 'late_orders', label: 'Late orders (projected)', unit: '' },
    { key: 'weighted_tardiness_hours', label: 'Priority-weighted late hours (model)', unit: ' h' },
    { key: 'makespan_hours', label: 'Schedule span', unit: ' h' },
    { key: 'avg_wip_age_hours', label: 'Modeled WIP age through completion', unit: ' h' },
    { key: 'throughput', label: 'Orders completed within 168 h', unit: '' },
    { key: 'furnace_batch_efficiency_pct', label: 'Furnace batch fill (model)', unit: ' %' },
  ]

/** Solve once per objective and show the trade-off side by side. Saves nothing. */
export function ObjectiveCompare({ disabled }: { disabled: boolean }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<ObjectiveComparisonResponse | null>(null)

  async function run() {
    setBusy(true)
    setError('')
    try {
      setResult(
        await api<ObjectiveComparisonResponse>('/api/schedule/objectives', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({}),
        }),
      )
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not compare objectives')
    } finally {
      setBusy(false)
    }
  }

  const bestValue = (key: 'late_orders' | 'weighted_tardiness_hours') => {
    if (!result) return null
    const values = result.options
      .map((option) => ({ option, value: option.metrics[key] }))
      .filter(
        (row): row is { option: (typeof result.options)[number]; value: number } =>
          typeof row.value === 'number' && Number.isFinite(row.value),
      )
    if (values.length === 0) return null
    const value = Math.min(...values.map((row) => row.value))
    const profiles = values
      .filter((row) => row.value === value)
      .map((row) => objectiveLabels[row.option.profile as ObjectiveProfile] ?? row.option.profile)
    return { value, profiles }
  }

  return (
    <section className="panel planning-tool" aria-labelledby="objective-compare-heading">
      <div className="panel-heading">
        <div>
          <h2 id="objective-compare-heading">Compare solver objectives</h2>
          <p>
            Solves the current data once per objective so you can see what each one trades off.
            Nothing is saved; run optimization with the objective you choose.
          </p>
        </div>
        <button className="secondary-button" onClick={() => void run()} disabled={disabled || busy}>
          {busy ? 'Solving each objective…' : 'Compare objectives'}
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          <div
            className="planning-table"
            role="region"
            aria-label="Objective comparison"
            tabIndex={0}
          >
            <table>
              <caption className="sr-only">
                Plan metrics for the FIFO reference and each solver objective
              </caption>
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  <th scope="col">FIFO reference</th>
                  {result.options.map((option) => (
                    <th scope="col" key={option.profile}>
                      {objectiveLabels[option.profile as ObjectiveProfile] ?? option.profile}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.key}>
                    <th scope="row">{row.label}</th>
                    <td>
                      {result.reference[row.key] == null
                        ? '—'
                        : `${fmt(result.reference[row.key] as number)}${row.unit}`}
                    </td>
                    {result.options.map((option) => (
                      <td key={option.profile}>
                        {option.metrics[row.key] == null
                          ? '—'
                          : `${fmt(option.metrics[row.key] as number)}${row.unit}`}
                      </td>
                    ))}
                  </tr>
                ))}
                <tr>
                  <th scope="row">Method</th>
                  <td>FIFO</td>
                  {result.options.map((option) => (
                    <td key={option.profile}>{option.solver_status ?? '—'}</td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
          <p className="planning-note">
            {result.distinct_plans === 1
              ? `All ${result.options.length} objectives produced the same plan on this data.`
              : `${result.options.length} objectives produced ${result.distinct_plans} different plans.`}{' '}
            Lower is better for lateness, span and WIP age; higher is better for completions and
            batch fill. Values are model results, not measurements.
          </p>
          {(bestValue('late_orders') || bestValue('weighted_tardiness_hours')) && (
            <p className="objective-winners" role="status">
              {bestValue('late_orders') && (
                <span>
                  Fewest projected late orders this run:{' '}
                  <b>{bestValue('late_orders')?.profiles.join(', ')}</b> (
                  {fmt(bestValue('late_orders')?.value)}).
                </span>
              )}{' '}
              {bestValue('weighted_tardiness_hours') && (
                <span>
                  Lowest priority-weighted delay this run:{' '}
                  <b>{bestValue('weighted_tardiness_hours')?.profiles.join(', ')}</b> (
                  {fmt(bestValue('weighted_tardiness_hours')?.value)} h).
                </span>
              )}{' '}
              These are separate goals; a result is proven optimal only when its method says
              OPTIMAL.
            </p>
          )}
        </>
      )}
    </section>
  )
}
