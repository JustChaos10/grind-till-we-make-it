import { useState } from 'react'
import { api } from './api'
import { pageSize, jsonRequest, useAction, Feedback } from './AdminShared'
import { plural } from './format'
import { inWords } from './labels'
import { ObservedTimestamp } from './PlanningClock'
import type { PlanDecision } from './types'
import { useLoaded } from './useLoaded'

export type DispatchSummary = {
  id: number
  source: string
  released_by: string
  operation_count: number
}

export type DispatchStatus = DispatchSummary & {
  events: { id: number; operation_id: string; status: string; occurred_at: string }[]
  next_after_id: number
  has_more: boolean
}

export type ReleasePreview = {
  schedule_version_id: string
  latest_decision: PlanDecision | null
  override_reason_required: boolean
}

const verdicts: Record<PlanDecision['decision'], string> = {
  accepted: 'accepted this plan',
  rejected: 'rejected this plan',
  needs_changes: 'asked for changes to this plan',
}

const isPreview = (value: ReleasePreview) => typeof value?.schedule_version_id === 'string'

export function ScheduleDispatch() {
  const action = useAction<DispatchSummary | DispatchStatus>()
  const [schedule, setSchedule] = useState('')
  const [origin, setOrigin] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [overrideReason, setOverrideReason] = useState('')
  // The plan whose recorded decision is read. A newer ID cancels the check of an older one.
  const [checked, setChecked] = useState('')
  const path = '/api/admin/schedule-dispatch'
  const preview = useLoaded<ReleasePreview>(
    checked ? `${path}/preview?${new URLSearchParams({ schedule_version_id: checked })}` : null,
    isPreview,
  )
  const review = preview.data?.schedule_version_id === schedule.trim() ? preview.data : null
  const overrideRequired = review?.override_reason_required ?? false

  function loadDecision() {
    if (schedule.trim() === checked) preview.reload()
    else setChecked(schedule.trim())
  }

  function loadStatus(after = 0) {
    const params = new URLSearchParams({
      schedule_version_id: schedule.trim(),
      after_id: String(after),
    })
    void action.run(() => api<DispatchStatus>(`${path}?${params}`))
  }

  function clearConfirmation() {
    setConfirmed(false)
    action.clear()
  }

  const status = action.result && 'events' in action.result ? action.result : null
  return (
    <section aria-labelledby="dispatch-heading">
      <h3 id="dispatch-heading">Release schedule to ERP or MES</h3>
      <p>The schedule ID is under Technical details when a plan is open in Factory data.</p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (!confirmed) return
          setConfirmed(false)
          void action
            .run(() =>
              api<DispatchSummary>(
                path,
                jsonRequest('POST', {
                  schedule_version_id: schedule.trim(),
                  planning_origin: origin.trim(),
                  ...(overrideRequired && { override_reason: overrideReason.trim() }),
                }),
              ),
            )
            // A decision recorded since the schedule ID was entered can be why it was refused.
            .then((released) => released || loadDecision())
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Optimized schedule ID
            <input
              value={schedule}
              maxLength={80}
              required
              onChange={(event) => {
                setSchedule(event.target.value)
                setOverrideReason('')
                clearConfirmation()
              }}
              onBlur={() => setChecked(schedule.trim())}
            />
          </label>
          <button type="button" disabled={!schedule.trim()} onClick={() => loadStatus()}>
            Load execution updates
          </button>
          <label>
            Planning start with time zone
            <input
              value={origin}
              required
              placeholder="2026-12-03T08:00:00-06:00"
              onChange={(event) => {
                setOrigin(event.target.value)
                clearConfirmation()
              }}
            />
          </label>
          {review?.latest_decision && (
            <p>
              {review.latest_decision.actor} {verdicts[review.latest_decision.decision]}:{' '}
              {review.latest_decision.reason}
            </p>
          )}
          {preview.error && checked === schedule.trim() && !action.error && (
            <p role="alert">Could not read the recorded decision: {preview.error}</p>
          )}
          {overrideRequired && (
            <label>
              Override reason
              <textarea
                value={overrideReason}
                maxLength={500}
                required
                onChange={(event) => {
                  setOverrideReason(event.target.value)
                  setConfirmed(false)
                }}
              />
            </label>
          )}
          <label className="admin-confirm">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={!schedule.trim() || !origin.trim()}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            Confirm release to the configured dispatch feed
          </label>
          <button
            className="primary-button"
            type="submit"
            disabled={!confirmed || (overrideRequired && overrideReason.trim().length < 3)}
          >
            Release schedule
          </button>
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && (
          <p>
            Release {action.result.id} contains {plural(action.result.operation_count, 'operation')}{' '}
            for {action.result.source}.
          </p>
        )}
      </Feedback>
      {status && (
        <div>
          {status.events.length === 0 ? (
            <p>No execution updates on this page.</p>
          ) : (
            <ul aria-label="Execution updates">
              {status.events.map((event) => (
                <li key={event.id}>
                  {inWords(event.status)} · <ObservedTimestamp value={event.occurred_at} /> ·
                  operation <code>{event.operation_id}</code>
                </li>
              ))}
            </ul>
          )}
          {status.has_more && (
            <button type="button" onClick={() => loadStatus(status.next_after_id)}>
              Next execution updates
            </button>
          )}
        </div>
      )}
    </section>
  )
}

export type TransportResult = {
  status: 'feasible' | 'infeasible' | 'inconclusive'
  detail: string | null
  model_hour_zero: string | null
  transfer_count: number
  trips: {
    work_order_id: string
    work_order_number: string
    stage: string
    origin: string
    destination: string
    load_start_hour: number
    depart_hour: number
    arrive_hour: number
    unload_end_hour: number
    fleet?: { name: string; home_plant: string; start_hour: number; return_hour: number }
  }[]
}

const modelHour = new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 })

export type AdherenceReport = {
  dispatch_id: number
  released_at: string
  tolerance_minutes: number
  counts: {
    operations: number
    not_started: number
    in_progress: number
    completed: number
    canceled: number
    started_on_time: number
    completed_on_time: number
    overdue_to_start: number
  }
  operations: {
    operation_id: string
    wo_number: string
    stage: string
    resource_id: string
    state: string
    planned_start: string
    start_delay_minutes: number | null
    end_delay_minutes: number | null
  }[]
  total_operations: number
}

function delayText(minutes: number | null) {
  if (minutes == null) return '—'
  if (minutes === 0) return 'on plan'
  const size = Math.abs(minutes)
  const length = size < 120 ? `${size} min` : `${modelHour.format(Math.round(size / 6) / 10)} h`
  return `${length} ${minutes > 0 ? 'late' : 'early'}`
}

export function ExecutionAdherence() {
  const action = useAction<AdherenceReport>()
  const [dispatchId, setDispatchId] = useState('')
  const validId = /^[1-9][0-9]{0,9}$/.test(dispatchId.trim())
  const report = action.result
  return (
    <section aria-labelledby="adherence-heading">
      <h3 id="adherence-heading">Plan versus actual</h3>
      <p>
        Compares each released operation's planned start and finish with the execution receipts the
        MES recorded. Delays within one planning step count as on time.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void action.run(() =>
            api<AdherenceReport>(
              `/api/admin/execution-adherence?dispatch_id=${encodeURIComponent(dispatchId.trim())}`,
            ),
          )
        }}
      >
        <label htmlFor="adherence-dispatch">Release ID</label>
        <input
          id="adherence-dispatch"
          inputMode="numeric"
          value={dispatchId}
          onChange={(event) => {
            setDispatchId(event.target.value)
            action.clear()
          }}
          disabled={action.busy}
          required
        />
        <button disabled={action.busy || !validId}>Check plan versus actual</button>
      </form>
      <Feedback busy={action.busy} error={action.error}>
        {null}
      </Feedback>
      {report && (
        <>
          <p>
            {plural(report.counts.operations, 'operation')}: {report.counts.completed} completed (
            {report.counts.completed_on_time} on time), {report.counts.in_progress} in progress,{' '}
            {report.counts.not_started} not started ({report.counts.overdue_to_start} past their
            planned start), {report.counts.canceled} canceled. {report.counts.started_on_time}{' '}
            started on time.
          </p>
          <div className="admin-table" role="region" aria-label="Operation adherence" tabIndex={0}>
            <table>
              <caption className="sr-only">Planned versus recorded execution by operation</caption>
              <thead>
                <tr>
                  <th scope="col">Order</th>
                  <th scope="col">Stage</th>
                  <th scope="col">Machine</th>
                  <th scope="col">State</th>
                  <th scope="col">Planned start</th>
                  <th scope="col">Start</th>
                  <th scope="col">Finish</th>
                </tr>
              </thead>
              <tbody>
                {report.operations.slice(0, 50).map((row) => (
                  <tr key={row.operation_id}>
                    <th scope="row">{row.wo_number}</th>
                    <td>{row.stage}</td>
                    <td>{row.resource_id}</td>
                    <td>{inWords(row.state)}</td>
                    <td>
                      <ObservedTimestamp value={row.planned_start} />
                    </td>
                    <td>{delayText(row.start_delay_minutes)}</td>
                    <td>{delayText(row.end_delay_minutes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {report.total_operations > 50 && (
            <p>Showing the 50 operations furthest behind plan of {report.total_operations}.</p>
          )}
        </>
      )}
    </section>
  )
}

export function TransportPreview() {
  const action = useAction<TransportResult>()
  const [schedule, setSchedule] = useState('')
  const [page, setPage] = useState(0)
  const result = action.result
  const firstTrip = page * pageSize

  return (
    <section aria-labelledby="transport-heading">
      <h3 id="transport-heading">Check fleet and dock capacity</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          setPage(0)
          const params = new URLSearchParams({ schedule_id: schedule.trim() })
          void action.run(() =>
            api<TransportResult>(`/api/admin/transport-preview?${params}`, { method: 'POST' }),
          )
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Transport schedule ID
            <input
              value={schedule}
              maxLength={80}
              pattern={'[A-Za-z0-9_\\-]+'}
              required
              onChange={(event) => {
                setSchedule(event.target.value)
                action.clear()
              }}
            />
          </label>
          <button type="submit" disabled={!schedule.trim()}>
            Check transport capacity
          </button>
        </fieldset>
      </form>
      <Feedback {...action}>
        {result && (
          <p>
            {result.detail ??
              (result.transfer_count
                ? `${plural(result.transfer_count, 'transfer')} ${result.transfer_count === 1 ? 'fits' : 'fit'} the available fleet and docks.`
                : 'No transfers between plants are scheduled.')}
          </p>
        )}
      </Feedback>
      {result && result.trips.length > 0 && (
        <>
          <p>
            Times are in hours from{' '}
            {result.model_hour_zero ? (
              <ObservedTimestamp value={result.model_hour_zero} />
            ) : (
              'the schedule start'
            )}
            .
          </p>
          <ol aria-label="Planned transfers" start={firstTrip + 1}>
            {result.trips.slice(firstTrip, firstTrip + pageSize).map((trip) => (
              <li key={`${trip.work_order_id}-${trip.stage}`}>
                <b>
                  {trip.work_order_number} before {trip.stage}
                </b>{' '}
                · {trip.origin} to {trip.destination}
                <br />
                Load {modelHour.format(trip.load_start_hour)} · Depart{' '}
                {modelHour.format(trip.depart_hour)} · Arrive {modelHour.format(trip.arrive_hour)} ·
                Unloaded {modelHour.format(trip.unload_end_hour)}
                {trip.fleet && (
                  <>
                    <br />
                    {trip.fleet.name} from {trip.fleet.home_plant} · Reserved{' '}
                    {modelHour.format(trip.fleet.start_hour)} to{' '}
                    {modelHour.format(trip.fleet.return_hour)}
                  </>
                )}
              </li>
            ))}
          </ol>
          {page > 0 && (
            <button type="button" onClick={() => setPage(page - 1)}>
              Previous transfers
            </button>
          )}
          {firstTrip + pageSize < result.trips.length && (
            <button type="button" onClick={() => setPage(page + 1)}>
              Next transfers
            </button>
          )}
        </>
      )}
    </section>
  )
}
