import { useState } from 'react'
import { api } from './api'
import { Pager } from './DataPage'
import { hourNumber } from './format'
import { localTime } from './labels'
import type { Page } from './useLoaded'

type PublishedPlan = {
  id: string
  source_system: string
  source_revision: string
  planning_origin: string
}

const statusLabels = {
  earlier: 'Earlier',
  later: 'Later',
  unchanged: 'Same finish',
  published_only: 'Published plan only',
  proposed_only: 'Proposed plan only',
  stage_mismatch: 'Different stages planned',
}
type Status = keyof typeof statusLabels
type OrderComparison = {
  wo_number: string
  status: Status
  published_completion_hour: number | null
  proposed_completion_hour: number | null
  delta_hours: number | null
}
type Comparison = Page<OrderComparison> & { plan: PublishedPlan; summary: Record<Status, number> }

export function PublishedComparison({ scheduleId }: { scheduleId: string }) {
  const [plans, setPlans] = useState<Page<PublishedPlan> | null>(null)
  const [selected, setSelected] = useState('')
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const query = new URLSearchParams({ schedule_id: scheduleId })

  async function request(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Could not load the published plan.')
    } finally {
      setBusy(false)
    }
  }

  function loadPlans(offset = 0) {
    void request(async () => {
      const results = await api<Page<PublishedPlan>>(
        `/api/published-schedules?${query}&offset=${offset}`,
      )
      setPlans(results)
      setSelected(results.items[0]?.id ?? '')
      setComparison(null)
    })
  }

  function compare(offset = 0) {
    void request(async () => {
      const result = await api<Comparison>(
        `/api/published-schedules/${encodeURIComponent(selected)}/compare?${query}&offset=${offset}`,
      )
      setComparison(result)
    })
  }

  return (
    <section className="data-subsection" aria-label="Published plan comparison">
      <h3>Compare with the plan your factory published</h3>
      <p>Checks this plan against one that your own planning system released, order by order.</p>
      <div className="compare-controls">
        {plans && plans.items.length > 0 && (
          <div className="data-field">
            <label htmlFor="published-plan">Published plan</label>
            <select
              id="published-plan"
              value={selected}
              disabled={busy}
              onChange={(event) => {
                setSelected(event.target.value)
                setComparison(null)
              }}
            >
              {plans.items.map((plan) => (
                <option key={plan.id} value={plan.id}>
                  {plan.source_system} · {plan.source_revision}
                </option>
              ))}
            </select>
          </div>
        )}
        {plans && plans.items.length > 0 && (
          <button
            className="secondary-button"
            type="button"
            onClick={() => compare()}
            disabled={busy || !selected}
          >
            Compare published plan
          </button>
        )}
        <button
          className={plans ? 'text-button' : 'secondary-button'}
          type="button"
          onClick={() => loadPlans()}
          disabled={busy}
        >
          {plans ? 'Refresh published plans' : 'Find published plans'}
        </button>
      </div>
      {plans?.total === 0 && (
        <p role="status">No published plan was imported for the data this plan used.</p>
      )}
      {plans && plans.total > plans.limit && (
        <Pager page={plans} noun="plans" busy={busy} onOffset={loadPlans} />
      )}
      {busy && <p role="status">Loading published plan data…</p>}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {comparison && (
        <>
          <h4>
            {comparison.plan.source_system} · {comparison.plan.source_revision}
          </h4>
          <p>
            Hours count from {localTime(comparison.plan.planning_origin)}. A difference is shown
            only when both plans cover the same stages of an order. A negative difference means the
            proposed plan finishes it earlier.
          </p>
          <p className="comparison-counts" role="status">
            {(Object.keys(statusLabels) as Status[])
              .map((status) => `${statusLabels[status]} ${comparison.summary[status]}`)
              .join(' · ')}
          </p>
          <div
            className="data-table-wrap bounded-table"
            role="region"
            aria-label="Order completion differences"
            tabIndex={0}
          >
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Work order</th>
                  <th scope="col">Result</th>
                  <th scope="col" className="numeric">
                    Published finish (hour)
                  </th>
                  <th scope="col" className="numeric">
                    Proposed finish (hour)
                  </th>
                  <th scope="col" className="numeric">
                    Difference (h)
                  </th>
                </tr>
              </thead>
              <tbody>
                {comparison.items.map((order) => (
                  <tr key={order.wo_number}>
                    <th scope="row">{order.wo_number}</th>
                    <td>{statusLabels[order.status]}</td>
                    <td className="numeric">{hourNumber(order.published_completion_hour)}</td>
                    <td className="numeric">{hourNumber(order.proposed_completion_hour)}</td>
                    <td className="numeric">{hourNumber(order.delta_hours)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={comparison} noun="orders" busy={busy} onOffset={compare} />
        </>
      )}
    </section>
  )
}
