import { useState } from 'react'
import { api, fmt } from './api'

const coverageLabels = {
  matched_stages: 'Matching stages',
  stages_differ: 'Different stages',
  selected_only: 'Open schedule only',
  reference_only: 'Reference schedule only',
}

type Coverage = keyof typeof coverageLabels
type Comparison = {
  comparable: boolean
  coverage: Record<Coverage, number>
  items: {
    work_order_id: string
    coverage: Coverage
    selected_end_hour: number | null
    reference_end_hour: number | null
    completion_delta_hours: number | null
  }[]
  total: number
  offset: number
  limit: number
}

export function SavedScheduleComparison({
  referenceId,
  scheduleId,
}: {
  referenceId: string
  scheduleId: string
}) {
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function compare(offset: number) {
    setError('')
    setBusy(true)
    try {
      const query = new URLSearchParams({ reference_id: referenceId, offset: String(offset) })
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
    <section aria-label="Saved schedule comparison">
      <h4>Compare saved schedules</h4>
      <p>Reference schedule {referenceId}</p>
      <button className="secondary-button" disabled={busy} onClick={() => void compare(0)}>
        Compare with reference schedule
      </button>
      {busy && <p role="status">Comparing saved schedules…</p>}
      {error && <p role="alert">{error}</p>}
      {comparison && (
        <>
          <p role="status">
            {Object.entries(coverageLabels)
              .map(([key, label]) => `${label} ${comparison.coverage[key as Coverage]}`)
              .join(' · ')}
          </p>
          <p>
            {comparison.comparable
              ? 'A negative completion difference means the open schedule finishes the order earlier. Hours use the model planning origin.'
              : 'Completion differences require matching input fingerprints and a shared model planning origin.'}
          </p>
          {comparison.items.length > 0 && (
            <div className="late-table" role="region" aria-label="Order differences" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">Work order ID</th>
                    <th scope="col">Coverage</th>
                    <th scope="col">Reference end h</th>
                    <th scope="col">Open schedule end h</th>
                    <th scope="col">Difference h</th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.items.map((order) => (
                    <tr key={order.work_order_id}>
                      <th scope="row">{order.work_order_id}</th>
                      <td>{coverageLabels[order.coverage]}</td>
                      <td>{fmt(order.reference_end_hour, 4)}</td>
                      <td>{fmt(order.selected_end_hour, 4)}</td>
                      <td>{fmt(order.completion_delta_hours, 4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p>
            Showing {comparison.items.length ? comparison.offset + 1 : 0}–
            {comparison.offset + comparison.items.length} of {comparison.total}
          </p>
          <div className="scenario-actions">
            <button
              className="secondary-button"
              disabled={busy || comparison.offset === 0}
              onClick={() => void compare(Math.max(0, comparison.offset - comparison.limit))}
            >
              Previous orders
            </button>
            <button
              className="secondary-button"
              disabled={busy || comparison.offset + comparison.limit >= comparison.total}
              onClick={() => void compare(comparison.offset + comparison.limit)}
            >
              Next orders
            </button>
          </div>
        </>
      )}
    </section>
  )
}
