import { useState } from 'react'
import { api, fmt } from './api'

type Page<T> = { items: T[]; total: number; offset: number; limit: number }
type PublishedPlan = {
  id: string
  source_system: string
  source_revision: string
  planning_origin: string
}

const statusLabels = {
  earlier: 'Earlier',
  later: 'Later',
  unchanged: 'Same completion',
  published_only: 'Published plan only',
  proposed_only: 'Optimized plan only',
  stage_mismatch: 'Different stage coverage',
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
    <section aria-label="Published plan comparison">
      <h4>Compare with a published plan</h4>
      <button type="button" onClick={() => loadPlans()} disabled={busy}>
        {plans ? 'Refresh published plans' : 'Find published plans'}
      </button>
      {plans?.total === 0 && (
        <p role="status">No published plans are linked to this planning snapshot.</p>
      )}
      {plans && plans.items.length > 0 && (
        <div>
          <label>
            Published plan{' '}
            <select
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
          </label>{' '}
          <button type="button" onClick={() => compare()} disabled={busy || !selected}>
            Compare published plan
          </button>
          {plans.total > plans.limit && (
            <p>
              Plans {plans.offset + 1}–{plans.offset + plans.items.length} of {plans.total}{' '}
              <button
                type="button"
                disabled={busy || plans.offset === 0}
                onClick={() => loadPlans(plans.offset - plans.limit)}
              >
                Previous plans
              </button>{' '}
              <button
                type="button"
                disabled={busy || plans.offset + plans.limit >= plans.total}
                onClick={() => loadPlans(plans.offset + plans.limit)}
              >
                Next plans
              </button>
            </p>
          )}
        </div>
      )}
      {busy && <p role="status">Loading published plan data…</p>}
      {error && <p role="alert">{error}</p>}
      {comparison && (
        <>
          <h5>
            {comparison.plan.source_system} · {comparison.plan.source_revision}
          </h5>
          <p>
            Model hour zero is {comparison.plan.planning_origin}. Completion differences apply to
            orders with matching stage coverage. Negative differences mean earlier completion.
          </p>
          <p role="status">
            {(Object.keys(statusLabels) as Status[])
              .map((status) => `${statusLabels[status]} ${comparison.summary[status]}`)
              .join(' · ')}
          </p>
          <div
            className="late-table"
            role="region"
            aria-label="Order completion differences"
            tabIndex={0}
          >
            <table>
              <thead>
                <tr>
                  <th scope="col">Work order</th>
                  <th scope="col">Result</th>
                  <th scope="col">Published completion (h)</th>
                  <th scope="col">Optimized completion (h)</th>
                  <th scope="col">Difference (h)</th>
                </tr>
              </thead>
              <tbody>
                {comparison.items.map((order) => (
                  <tr key={order.wo_number}>
                    <th scope="row">{order.wo_number}</th>
                    <td>{statusLabels[order.status]}</td>
                    <td>{fmt(order.published_completion_hour, 2)}</td>
                    <td>{fmt(order.proposed_completion_hour, 2)}</td>
                    <td>{fmt(order.delta_hours, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {comparison.total > comparison.limit && (
            <p>
              Orders {comparison.offset + 1}–{comparison.offset + comparison.items.length} of{' '}
              {comparison.total}{' '}
              <button
                type="button"
                disabled={busy || comparison.offset === 0}
                onClick={() => compare(comparison.offset - comparison.limit)}
              >
                Previous orders
              </button>{' '}
              <button
                type="button"
                disabled={busy || comparison.offset + comparison.limit >= comparison.total}
                onClick={() => compare(comparison.offset + comparison.limit)}
              >
                Next orders
              </button>
            </p>
          )}
        </>
      )}
    </section>
  )
}
