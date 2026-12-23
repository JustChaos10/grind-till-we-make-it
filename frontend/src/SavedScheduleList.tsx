import { useState } from 'react'
import { LoadState, Pager } from './DataPage'
import { fmt, objectiveLabels } from './api'
import { atHour, solverStatusLabel } from './format'
import { localTime } from './labels'
import { planName, type Version } from './savedSchedules'
import { isPage, useLoaded, type Page } from './useLoaded'

type Status = 'active' | 'archived'

export function SavedScheduleList({
  active,
  refreshKey,
  reference,
  onClearReference,
  onOpen,
}: {
  active: boolean
  refreshKey?: number
  reference: string
  onClearReference: () => void
  onOpen: (id: string) => void
}) {
  const [request, setRequest] = useState<{ status: Status; offset: number }>({
    status: 'active',
    offset: 0,
  })
  const path = `/api/schedules?offset=${request.offset}&limit=50&status=${request.status}`
  const { data, dataPath, busy, error, reload } = useLoaded<Page<Version>>(
    active ? path : null,
    isPage,
    refreshKey,
  )
  // Archived plans must never be read as active ones while the other list loads.
  const list = dataPath?.endsWith(`status=${request.status}`) ? data : null

  return (
    <section className="panel" aria-labelledby="schedules-heading">
      <div className="panel-heading data-heading">
        <div>
          <h2 id="schedules-heading">
            {request.status === 'archived' ? 'Archived schedules' : 'Saved schedules'}
          </h2>
          <p>Every plan is kept with the inputs and settings that produced it. Newest first.</p>
        </div>
        <div className="segmented" role="group" aria-label="Schedules to list">
          {(['active', 'archived'] as const).map((status) => (
            <button
              key={status}
              type="button"
              aria-pressed={request.status === status}
              onClick={() => setRequest({ status, offset: 0 })}
            >
              {status === 'active' ? 'Active' : 'Archived'}
            </button>
          ))}
        </div>
      </div>
      {reference && (
        <p className="reference-note" role="status">
          Open another plan to compare it with <b>{reference}</b>.{' '}
          <button className="link-button" type="button" onClick={onClearReference}>
            Stop comparing
          </button>
        </p>
      )}
      <LoadState
        busy={busy}
        error={error}
        loaded={list !== null}
        what={request.status === 'archived' ? 'archived schedules' : 'saved schedules'}
        onRetry={reload}
      />
      {list?.total === 0 && (
        <p className="data-empty" role="status">
          {request.status === 'archived'
            ? 'No schedules are archived.'
            : 'No schedules are saved yet. Each run in the schedule optimizer or the scenario lab that produces a plan is listed here.'}
        </p>
      )}
      {list && list.items.length > 0 && (
        <>
          <div className="data-table-wrap page-table">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Plan</th>
                  <th scope="col">Saved</th>
                  <th scope="col">Goal</th>
                  <th scope="col">Result</th>
                  <th scope="col" className="numeric">
                    Late orders
                  </th>
                  <th scope="col" className="numeric">
                    Furnace loads
                  </th>
                  <th scope="col" className="numeric">
                    Last order finishes
                  </th>
                </tr>
              </thead>
              <tbody>
                {list.items.map((version) => (
                  <tr key={version.id}>
                    <th scope="row">
                      <button
                        className="row-link"
                        type="button"
                        aria-label={`Open ${planName(version)}, saved ${localTime(version.created_at)}`}
                        onClick={() => onOpen(version.id)}
                      >
                        {planName(version)}
                      </button>
                    </th>
                    <td>
                      <time dateTime={version.created_at}>{localTime(version.created_at)}</time>
                    </td>
                    <td>
                      {version.provenance?.objective_profile
                        ? objectiveLabels[version.provenance.objective_profile]
                        : version.mode === 'NAIVE_ERP'
                          ? 'First in, first out'
                          : '—'}
                    </td>
                    <td>{solverStatusLabel(version.provenance?.solver_status)}</td>
                    <td className="numeric">{fmt(version.metrics?.late_orders, 0)}</td>
                    <td className="numeric">{fmt(version.metrics?.furnace_runs, 0)}</td>
                    <td className="numeric">{atHour(version.metrics?.makespan_hours)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager
            page={list}
            noun="schedules"
            busy={busy}
            onOffset={(offset) => setRequest({ ...request, offset })}
          />
        </>
      )}
    </section>
  )
}
