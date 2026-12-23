import { useState } from 'react'
import { api } from './api'
import { Pager } from './DataPage'
import { hourNumber } from './format'
import type { Page } from './useLoaded'

const coverageLabels = {
  matched_stages: 'Same stages',
  stages_differ: 'Different stages',
  selected_only: 'This plan only',
  reference_only: 'Other plan only',
}

type Coverage = keyof typeof coverageLabels
type Comparison = Page<{
  work_order_id: string
  wo_number?: string | null
  coverage: Coverage
  selected_end_hour: number | null
  reference_end_hour: number | null
  completion_delta_hours: number | null
}> & {
  comparable: boolean
  coverage: Record<Coverage, number>
}

export function SavedScheduleComparison({
  reference,
  scheduleId,
  orderName,
}: {
  reference: { id: string; name: string }
  scheduleId: string
  orderName: (id: string) => string
}) {
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function compare(offset: number) {
    setError('')
    setBusy(true)
    try {
      const query = new URLSearchParams({ reference_id: reference.id, offset: String(offset) })
      setComparison(
        await api<Comparison>(`/api/schedules/${encodeURIComponent(scheduleId)}/compare?${query}`),
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not compare saved schedules.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="data-subsection" aria-label="Saved schedule comparison">
      <h3>Compare order by order</h3>
      <p>The other plan is {reference.name}.</p>
      <button
        className="secondary-button"
        type="button"
        disabled={busy}
        onClick={() => void compare(0)}
      >
        {comparison ? 'Compare again' : 'Compare finish times'}
      </button>
      {busy && <p role="status">Comparing saved schedules…</p>}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {comparison && (
        <>
          <p className="comparison-counts" role="status">
            {Object.entries(coverageLabels)
              .map(([key, label]) => `${label} ${comparison.coverage[key as Coverage]}`)
              .join(' · ')}
          </p>
          <p>
            {comparison.comparable
              ? 'A negative difference means this plan finishes the order earlier. Hours count from the plan start.'
              : 'These plans used different factory data or a different start, so finish times cannot be compared.'}
          </p>
          {comparison.items.length > 0 && (
            <div
              className="data-table-wrap bounded-table"
              role="region"
              aria-label="Order differences"
              tabIndex={0}
            >
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Work order</th>
                    <th scope="col">Planned in</th>
                    <th scope="col" className="numeric">
                      Other plan finishes (hour)
                    </th>
                    <th scope="col" className="numeric">
                      This plan finishes (hour)
                    </th>
                    <th scope="col" className="numeric">
                      Difference (h)
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.items.map((order) => (
                    <tr key={order.work_order_id}>
                      <th scope="row">{order.wo_number ?? orderName(order.work_order_id)}</th>
                      <td>{coverageLabels[order.coverage]}</td>
                      <td className="numeric">{hourNumber(order.reference_end_hour)}</td>
                      <td className="numeric">{hourNumber(order.selected_end_hour)}</td>
                      <td className="numeric">{hourNumber(order.completion_delta_hours)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Pager
            page={comparison}
            noun="orders"
            busy={busy}
            onOffset={(offset) => void compare(offset)}
          />
        </>
      )}
    </section>
  )
}
