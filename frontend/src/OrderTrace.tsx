import { useMemo, useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { fmt } from './api'
import { LoadState } from './DataPage'
import { atHour, hourNumber } from './format'
import { inWords, localTime, timeZoneName } from './labels'
import type { TraceEvent, WorkOrder, WorkOrderTrace } from './types'
import { useLoaded } from './useLoaded'
import './OrderTrace.css'

type PlannedOperation = WorkOrderTrace['schedule']['operations'][number]
type StageLine = {
  key: string
  stage: string
  planned: PlannedOperation | null
  startedAt: string | null
  finishedAt: string | null
  latestEvent: string | null
}

const isTrace = (value: WorkOrderTrace) =>
  Boolean(value?.work_order) &&
  Array.isArray(value.work_order.process_route) &&
  Array.isArray(value.events) &&
  Array.isArray(value.schedule?.operations)

const rangeFormat = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
const timeRange = (start: string, end: string) =>
  rangeFormat.formatRange(new Date(start), new Date(end))

const qualityLabels: Record<string, string> = {
  QUALITY_HOLD_RECORDED: 'Hold recorded',
  QUALITY_RELEASE_EVENT_RECORDED: 'Release recorded',
  INSPECTION_EVIDENCE_RECORDED_NO_DISPOSITION: 'Inspection recorded, no hold or release',
  NO_QUALITY_EVENT_RECORDED: 'None recorded',
}

/** Orders at one of these stages still have several steps ahead. */
const EARLY_STAGES = ['Molding', 'Debinding', 'Sintering']

/** Route stages in order, each with its planned operation and the times recorded for it. */
function stageLines(trace: WorkOrderTrace): StageLine[] {
  const { operations } = trace.schedule
  const route = [
    ...new Set([
      ...trace.work_order.process_route,
      ...operations.map((item) => item.stage),
      // A custom step or an inspection outside the route still has recorded times to show.
      ...trace.events.map((event) => event.stage),
    ]),
  ]
  return route.flatMap((stage): StageLine[] => {
    const planned = operations.filter((operation) => operation.stage === stage)
    if (planned.length)
      return planned.map((operation, index) => ({
        key: `${stage}-${index}`,
        stage,
        planned: operation,
        startedAt: operation.actual_start_at,
        finishedAt: operation.actual_completion_at,
        latestEvent: operation.latest_observed_event,
      }))
    // Not in the plan: use the first start and last completion, as the plan rows do.
    const events = trace.events.filter((event) => event.stage === stage)
    return [
      {
        key: stage,
        stage,
        planned: null,
        startedAt: events.find((event) => event.event_type === 'STARTED')?.event_at ?? null,
        finishedAt: events.findLast((event) => event.event_type === 'COMPLETED')?.event_at ?? null,
        latestEvent: events.at(-1)?.event_type ?? null,
      },
    ]
  })
}

function actualText({ startedAt, finishedAt, latestEvent }: StageLine) {
  if (startedAt && finishedAt && startedAt <= finishedAt) return timeRange(startedAt, finishedAt)
  if (startedAt && finishedAt)
    return `Started ${localTime(startedAt)}, finished ${localTime(finishedAt)}`
  if (startedAt) return `Started ${localTime(startedAt)}`
  if (finishedAt) return `Finished ${localTime(finishedAt)}`
  return latestEvent ? inWords(latestEvent) : 'No event recorded'
}

function lateness(hours: number) {
  const size = hourNumber(Math.abs(hours))
  return size === '0' ? 'on plan' : `${size} h ${hours > 0 ? 'late' : 'early'}`
}

function differenceText(planned: PlannedOperation | null) {
  const parts = [
    planned?.start_variance_hours != null && `started ${lateness(planned.start_variance_hours)}`,
    planned?.completion_variance_hours != null &&
      `finished ${lateness(planned.completion_variance_hours)}`,
  ].filter(Boolean)
  return parts.length ? inWords(parts.join(', ')) : '—'
}

function limitsText({ lower_limit, upper_limit, unit }: TraceEvent['readings'][number]) {
  if (lower_limit !== null && upper_limit !== null)
    return `limits ${lower_limit} to ${upper_limit} ${unit}`
  if (lower_limit !== null) return `limit at least ${lower_limit} ${unit}`
  if (upper_limit !== null) return `limit at most ${upper_limit} ${unit}`
  return 'no limits given'
}

function PlanAndActual({ trace }: { trace: WorkOrderTrace }) {
  const { schedule, events, work_order: order } = trace
  const hasPlan = schedule.operations.length > 0
  const route = order.process_route
  const hasEvents = events.length > 0
  const held = order.status === 'QUALITY_HOLD'
  const hasTimes = hasEvents || (hasPlan && schedule.planning_origin_at !== null)
  return (
    <section className="panel" aria-labelledby="trace-plan-heading">
      <div className="panel-heading">
        <div>
          <h2 id="trace-plan-heading">{hasEvents ? 'Planned and actual' : 'Planned steps'}</h2>
          <p>
            {!schedule.schedule_version_id
              ? 'No proposed plan has been saved yet.'
              : !hasPlan
                ? held
                  ? 'The latest saved plan leaves this order out because it is on quality hold.'
                  : 'The latest saved plan does not include this order.'
                : schedule.planning_origin_at
                  ? `From the latest saved plan, which starts ${localTime(schedule.planning_origin_at)}.`
                  : 'From the latest saved plan. It has no calendar start, so actual times cannot be compared with it.'}
            {held &&
              (hasPlan
                ? ' The order is on quality hold now, so a new plan would leave it out until it is released.'
                : ' It can be planned again once the hold is released.')}
            {hasTimes && ` Times are in your time zone (${timeZoneName()}).`}
            {!schedule.schedule_version_id && (
              <>
                {' '}
                <a href="#optimizer">Open the schedule optimizer</a> to make one.
              </>
            )}
          </p>
        </div>
      </div>
      {!hasPlan && !hasEvents && (
        <p className="trace-route">
          Route: {order.process_route.join(' → ')}. The order is at {order.current_stage} now.
        </p>
      )}
      {(hasPlan || hasEvents) && (
        <div
          className="data-table-wrap"
          role="region"
          aria-label="Planned and actual times by stage"
          tabIndex={0}
        >
          <table className="data-table trace-table">
            <thead>
              <tr>
                <th scope="col">Stage</th>
                {hasPlan && <th scope="col">Machine</th>}
                {hasPlan && <th scope="col">Planned</th>}
                {hasPlan && <th scope="col">Plan hours</th>}
                {hasEvents && <th scope="col">Actual</th>}
                {hasEvents && hasPlan && <th scope="col">Difference</th>}
              </tr>
            </thead>
            <tbody>
              {stageLines(trace).map((line) => {
                const { key, stage, planned } = line
                const current = stage === order.current_stage
                const passed = route.indexOf(stage) < route.indexOf(order.current_stage)
                return (
                  <tr key={key} className={current ? 'trace-current' : undefined}>
                    <th scope="row">
                      {stage}
                      {current && <span className="trace-now">order is here</span>}
                    </th>
                    {hasPlan && <td>{planned?.resource_name ?? '—'}</td>}
                    {hasPlan && (
                      <td>
                        {!planned
                          ? passed && route.includes(stage)
                            ? 'Before this plan'
                            : 'Not in this plan'
                          : planned.planned_start_at && planned.planned_end_at
                            ? timeRange(planned.planned_start_at, planned.planned_end_at)
                            : 'No calendar time'}
                      </td>
                    )}
                    {hasPlan && (
                      <td>
                        {planned
                          ? `${hourNumber(planned.planned_start_hour)} to ${hourNumber(planned.planned_end_hour)}`
                          : '—'}
                      </td>
                    )}
                    {hasEvents && <td>{actualText(line)}</td>}
                    {hasEvents && hasPlan && <td>{differenceText(planned)}</td>}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function EventHistory({ trace }: { trace: WorkOrderTrace }) {
  return (
    <section className="panel" aria-labelledby="trace-events-heading">
      <div className="panel-heading">
        <div>
          <h2 id="trace-events-heading">Shop-floor events</h2>
          <p>
            {trace.events.length
              ? 'What other systems recorded and sent, newest first. This is not a live feed.'
              : 'None recorded for this order. Actual times, holds and inspection readings appear here after production events are imported.'}
          </p>
        </div>
      </div>
      {trace.events.length > 0 && (
        <div className="data-table-wrap" role="region" aria-label="Event history" tabIndex={0}>
          <table className="data-table trace-table">
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">Event</th>
                <th scope="col">Stage</th>
                <th scope="col">Machine</th>
                <th scope="col">Recorded details</th>
                <th scope="col">Source</th>
              </tr>
            </thead>
            <tbody>
              {trace.events.toReversed().map((event) => (
                <tr key={event.id}>
                  <td>
                    <time dateTime={event.event_at}>{localTime(event.event_at)}</time>
                  </td>
                  <th scope="row">{inWords(event.event_type)}</th>
                  <td>{event.stage}</td>
                  <td>{event.resource_name ?? '—'}</td>
                  <td>
                    {[
                      event.quantity !== null && `${fmt(event.quantity, 0)} units`,
                      event.lot_id && `lot ${event.lot_id}`,
                    ]
                      .filter(Boolean)
                      .join(', ') || (event.readings.length ? null : '—')}
                    {event.readings.map((reading, index) => (
                      <span className="trace-reading" key={index}>
                        {reading.characteristic}{' '}
                        <b>
                          {reading.measured_value} {reading.unit}
                        </b>
                        , {limitsText(reading)}
                      </span>
                    ))}
                  </td>
                  <td>{event.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="trace-note">
        IndoFlow stores readings, holds and releases as they were sent. It does not judge whether
        parts conform, and it does not release them.
      </p>
      <details className="disclosure">
        <summary>
          <ChevronRight size={16} aria-hidden="true" />
          Technical details
        </summary>
        <dl className="trace-facts">
          <div>
            <dt>Sintering recipe</dt>
            <dd>{trace.work_order.sintering_recipe_id}</dd>
          </div>
          <div>
            <dt>Mold</dt>
            <dd>{trace.work_order.tool_id ?? 'Not registered'}</dd>
          </div>
          <div>
            <dt>Saved plan ID</dt>
            <dd>{trace.schedule.schedule_version_id ?? '—'}</dd>
          </div>
          {trace.events.length > 0 && (
            <div>
              <dt>Source event IDs</dt>
              <dd>{trace.events.map((event) => event.external_event_id).join(', ')}</dd>
            </div>
          )}
        </dl>
      </details>
    </section>
  )
}

/** The latest saved plan for one order beside the production events other systems recorded. */
export function OrderTrace({
  orders,
  heldOrders = [],
  active = true,
  refreshKey,
}: {
  orders: WorkOrder[]
  /** Orders on quality hold: plans leave them out, but their history can be read here. */
  heldOrders?: WorkOrder[]
  /** False while another page is shown: nothing loads until this page is opened again. */
  active?: boolean
  refreshKey?: number
}) {
  const byDueHour = useMemo(
    () => orders.toSorted((a, b) => a.due_date_hours - b.due_date_hours),
    [orders],
  )
  const heldByDueHour = useMemo(
    () => heldOrders.toSorted((a, b) => a.due_date_hours - b.due_date_hours),
    [heldOrders],
  )
  const [choice, setChoice] = useState('')
  // The first order due is often almost finished, with next to nothing left to follow.
  const early = byDueHour.find((order) => EARLY_STAGES.includes(order.stage))
  const first = early ?? byDueHour[0] ?? heldByDueHour[0]
  // A chosen order stays open after it leaves the list: a finished order still has a history.
  const selected = choice || first?.wo_number
  const listed = [...byDueHour, ...heldByDueHour].some((order) => order.wo_number === selected)
  const path = selected ? `/api/work-orders/${encodeURIComponent(selected)}/traceability` : null
  const { data, dataPath, busy, error, reload } = useLoaded<WorkOrderTrace>(
    active ? path : null,
    isTrace,
    refreshKey,
  )
  // Never show one order's history under another order's number.
  const trace = dataPath === path ? data : null

  const option = (order: WorkOrder) => (
    <option key={order.id} value={order.wo_number}>
      {order.wo_number} · {order.sku_code} · due {atHour(order.due_date_hours)}
    </option>
  )

  return (
    <>
      <div className="page-heading">
        <div>
          <h1 tabIndex={-1}>Order trace</h1>
          <p className="heading-sub">
            Follow one order through its route: what was planned, and what the shop floor recorded.
          </p>
        </div>
      </div>
      {selected ? (
        <div className="trace-page">
          <section className="panel trace-order" aria-label="Order">
            <div>
              <label className="field-label" htmlFor="trace-work-order">
                Work order
              </label>
              <div className="select-wrap">
                <select
                  id="trace-work-order"
                  aria-describedby="trace-order-help"
                  value={selected}
                  onChange={(event) => setChoice(event.target.value)}
                >
                  {!listed && <option value={selected}>{selected} · no longer open</option>}
                  {byDueHour.length > 0 && (
                    <optgroup label="Open orders, first due first">
                      {byDueHour.map(option)}
                    </optgroup>
                  )}
                  {heldByDueHour.length > 0 && (
                    <optgroup label="On quality hold, left out of plans">
                      {heldByDueHour.map(option)}
                    </optgroup>
                  )}
                </select>
                <ChevronDown size={16} aria-hidden="true" />
              </div>
              <p className="trace-help" id="trace-order-help">
                {!choice && early
                  ? 'Shown first: the order due soonest that has not finished sintering, so several steps are still ahead.'
                  : 'The list holds open orders by due hour, then orders on quality hold.'}
              </p>
            </div>
            {trace && (
              <dl className="trace-facts">
                <div>
                  <dt>Part</dt>
                  <dd>{trace.work_order.part_name}</dd>
                </div>
                <div>
                  <dt>Quantity</dt>
                  <dd>{fmt(trace.work_order.quantity, 0)} units</dd>
                </div>
                <div>
                  <dt>Plant</dt>
                  <dd>{trace.work_order.plant}</dd>
                </div>
                <div>
                  <dt>Alloy</dt>
                  <dd>{trace.work_order.alloy_family}</dd>
                </div>
                <div>
                  <dt>Order status</dt>
                  <dd>{inWords(trace.work_order.status)}</dd>
                </div>
                <div>
                  <dt>Quality events</dt>
                  <dd>
                    {qualityLabels[trace.quality_disposition] ?? inWords(trace.quality_disposition)}
                  </dd>
                </div>
              </dl>
            )}
          </section>
          <LoadState
            busy={busy}
            error={error}
            loaded={trace !== null}
            what="order history"
            onRetry={reload}
          />
          {trace && (
            <>
              <PlanAndActual trace={trace} />
              <EventHistory trace={trace} />
            </>
          )}
        </div>
      ) : (
        <section className="panel">
          <p className="trace-note">
            No work orders are loaded. Orders appear here after an import.
          </p>
        </section>
      )}
    </>
  )
}
