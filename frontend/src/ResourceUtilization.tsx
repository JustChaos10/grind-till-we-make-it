import { useId, useState } from 'react'
import { fmt } from './api'
import { ObservedTimestamp } from './PlanningClock'
import type { Resource } from './types'
import { useObservedPage } from './useObservedPage'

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

function ResourceMeasurements({ resourceId }: { resourceId: string }) {
  const { page, failedOffset, busy, load } = useObservedPage<Measurement>(
    '/api/resource-utilization',
    { resource_id: resourceId },
  )

  return (
    <div>
      {!page && failedOffset === null && (
        <button disabled={busy} onClick={() => void load(0)}>
          Load utilization history
        </button>
      )}
      {busy && <p role="status">Loading utilization history…</p>}
      {failedOffset !== null && (
        <>
          <p role="alert">Could not load utilization history.</p>
          <button onClick={() => void load(failedOffset)}>Retry utilization history</button>
        </>
      )}
      {page &&
        (page.total === 0 ? (
          <p role="status">No utilization observations were imported for this resource.</p>
        ) : (
          <>
            <p role="status">
              Utilization windows {page.offset + 1}–{page.offset + page.items.length} of{' '}
              {page.total}
            </p>
            <ul>
              {page.items.map((window) => (
                <li key={JSON.stringify([window.source, window.window_id])}>
                  <strong>
                    {window.utilization_pct === null
                      ? 'Utilization unavailable (no scheduled time)'
                      : `${fmt(window.utilization_pct, 2)}% utilization from imported observations`}
                  </strong>
                  <br />
                  <ObservedTimestamp value={window.coverage_start} /> to{' '}
                  <ObservedTimestamp value={window.coverage_end} />
                  <br />
                  {fmt(window.scheduled_hours, 3)} h scheduled · {fmt(window.running_hours, 3)} h
                  running ({fmt(window.running_in_schedule_hours, 3)} h during the schedule and{' '}
                  {fmt(window.running_outside_schedule_hours, 3)} h outside it)
                  <br />
                  Source {window.source} · Window {window.window_id} · Reported calendar{' '}
                  {window.calendar_reference}
                </li>
              ))}
            </ul>
            <button
              disabled={busy || page.offset === 0}
              onClick={() => void load(page.offset - page.limit)}
            >
              Previous utilization windows
            </button>{' '}
            <button
              disabled={busy || page.offset + page.items.length >= page.total}
              onClick={() => void load(page.offset + page.limit)}
            >
              Next utilization windows
            </button>
          </>
        ))}
    </div>
  )
}

export function ResourceUtilization({ resources }: { resources: Resource[] }) {
  const selectId = useId()
  const [selection, setSelection] = useState('')
  const resource = resources.find(({ id }) => id === selection)

  return (
    <details>
      <summary>Measured resource utilization</summary>
      {resources.length === 0 ? (
        <p>No resources are available.</p>
      ) : (
        <p>
          <label htmlFor={selectId}>Resource </label>
          <select
            id={selectId}
            value={resource?.id ?? ''}
            onChange={(event) => setSelection(event.target.value)}
          >
            <option value="">Select a resource</option>
            {resources.map(({ id, name, plant, stage }) => (
              <option key={id} value={id}>
                {name} · {plant} · {stage}
              </option>
            ))}
          </select>
        </p>
      )}
      {resource && <ResourceMeasurements key={resource.id} resourceId={resource.id} />}
    </details>
  )
}
