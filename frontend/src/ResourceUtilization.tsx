import { useId, useState } from 'react'
import { fmt } from './api'
import { LoadState, Pager } from './DataPage'
import { ObservedTimestamp } from './PlanningClock'
import type { Resource } from './types'
import { isPage, useLoaded, type Page } from './useLoaded'

type Measurement = {
  source: string
  window_id: string
  calendar_reference: string
  coverage_start: string
  coverage_end: string
  scheduled_hours: number
  running_hours: number
  running_in_schedule_hours: number
  running_outside_schedule_hours: number
  utilization_pct: number | null
}

function ResourceMeasurements({
  resourceId,
  refreshKey,
}: {
  resourceId: string
  refreshKey?: number
}) {
  const [offset, setOffset] = useState(0)
  const query = new URLSearchParams({
    resource_id: resourceId,
    offset: String(offset),
    limit: '10',
  })
  const { data, busy, error, reload } = useLoaded<Page<Measurement>>(
    `/api/resource-utilization?${query}`,
    isPage,
    refreshKey,
  )

  return (
    <>
      <LoadState
        busy={busy}
        error={error}
        loaded={data !== null}
        what="machine measurements"
        onRetry={reload}
      />
      {data?.total === 0 && (
        <p role="status">No measured machine time was imported for this machine.</p>
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Period</th>
                  <th scope="col" className="numeric">
                    Utilization
                  </th>
                  <th scope="col" className="numeric">
                    Scheduled (h)
                  </th>
                  <th scope="col" className="numeric">
                    Ran in schedule (h)
                  </th>
                  <th scope="col" className="numeric">
                    Ran outside it (h)
                  </th>
                  <th scope="col" className="numeric">
                    Ran in total (h)
                  </th>
                  <th scope="col">Recorded by</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((window) => (
                  <tr key={JSON.stringify([window.source, window.window_id])}>
                    <th scope="row">
                      <ObservedTimestamp value={window.coverage_start} /> to
                      <br />
                      <ObservedTimestamp value={window.coverage_end} />
                    </th>
                    <td className="numeric">
                      {window.utilization_pct === null
                        ? 'No scheduled time'
                        : `${fmt(window.utilization_pct, 2)}%`}
                    </td>
                    <td className="numeric">{fmt(window.scheduled_hours, 3)}</td>
                    <td className="numeric">{fmt(window.running_in_schedule_hours, 3)}</td>
                    <td className="numeric">{fmt(window.running_outside_schedule_hours, 3)}</td>
                    <td className="numeric">{fmt(window.running_hours, 3)}</td>
                    <td>
                      {window.source}, window {window.window_id}, calendar{' '}
                      {window.calendar_reference}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={data} noun="periods" busy={busy} onOffset={setOffset} />
        </>
      )}
    </>
  )
}

export function ResourceUtilization({
  resources,
  refreshKey,
}: {
  resources: Resource[]
  refreshKey?: number
}) {
  const selectId = useId()
  const [selection, setSelection] = useState('')
  const resource = resources.find(({ id }) => id === selection)

  return (
    <section className="data-subsection" aria-labelledby={`${selectId}-heading`}>
      <h3 id={`${selectId}-heading`}>Measured machine use</h3>
      <p>
        Running time that another system measured and sent to IndoFlow. Planned hours are not
        included.
      </p>
      {resources.length === 0 ? (
        <p>No machines are registered.</p>
      ) : (
        <div className="data-field">
          <label htmlFor={selectId}>Machine</label>
          <select
            id={selectId}
            value={resource?.id ?? ''}
            onChange={(event) => setSelection(event.target.value)}
          >
            <option value="">Choose a machine</option>
            {resources.map(({ id, name, plant, stage }) => (
              <option key={id} value={id}>
                {name} · {plant} · {stage}
              </option>
            ))}
          </select>
        </div>
      )}
      {resource && (
        <ResourceMeasurements key={resource.id} resourceId={resource.id} refreshKey={refreshKey} />
      )}
    </section>
  )
}
