import { useState, type Ref } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Boxes,
  ChevronDown,
  Clock3,
  History,
  ShieldCheck,
} from 'lucide-react'
import { api, fmt } from './api'
import type { WorkOrder, WorkOrderTrace } from './types'
import './OrderTrace.css'

const fmtDate = (value: string | null | undefined) =>
  value
    ? new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
    : '—'

const signed = (hours: number) => `${hours > 0 ? '+' : ''}${fmt(hours)}h`

/** Saved plan beside timestamped production and inspection events for one work order. */
export function OrderTrace({
  orders,
  headingRef,
}: {
  orders: WorkOrder[]
  headingRef?: Ref<HTMLHeadingElement>
}) {
  const [woNumber, setWoNumber] = useState(orders[0]?.wo_number ?? '')
  const [trace, setTrace] = useState<WorkOrderTrace | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function load() {
    if (!woNumber) return
    setBusy(true)
    setError('')
    try {
      const result = await api<WorkOrderTrace>(
        `/api/work-orders/${encodeURIComponent(woNumber)}/traceability`,
      )
      // Per-order paths have no registered response validator, so check the shape here.
      if (!result?.work_order || !Array.isArray(result.events) || !result.schedule) {
        throw new Error('The API returned an unexpected order trace')
      }
      setTrace(result)
    } catch (failure) {
      setTrace(null)
      setError(failure instanceof Error ? failure.message : 'Could not load the work-order trace.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            EXECUTION EVIDENCE <span>·</span> PLANNED VS OBSERVED
          </p>
          <h1 ref={headingRef} tabIndex={-1}>
            Order trace
          </h1>
          <p className="heading-sub">
            Follow the saved plan alongside timestamped production and inspection events.
          </p>
        </div>
        <span className="read-only-tag">
          <ShieldCheck size={14} /> Events never change ERP order state
        </span>
      </div>
      <div className="trace-select panel">
        <label className="field-label" htmlFor="trace-work-order">
          Work order
        </label>
        <div className="select-wrap">
          <Boxes size={16} aria-hidden="true" />
          <select
            id="trace-work-order"
            required
            value={woNumber}
            onChange={(event) => {
              setWoNumber(event.target.value)
              setTrace(null)
            }}
          >
            {orders.map((order) => (
              <option key={order.id} value={order.wo_number}>
                {order.wo_number} · {order.sku_code}
                {order.plant ? ` · ${order.plant}` : ''}
              </option>
            ))}
          </select>
          <ChevronDown size={15} aria-hidden="true" />
        </div>
        <button className="primary-button" onClick={() => void load()} disabled={busy || !woNumber}>
          <History size={15} aria-hidden="true" />
          {busy ? 'Loading trace…' : 'Load order trace'}
          <ArrowRight size={15} aria-hidden="true" />
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {trace ? (
        <>
          <div className="trace-order-heading">
            <div>
              <h2>
                {trace.work_order.wo_number} <span>·</span> {trace.work_order.sku_code}
              </h2>
              <p>
                {trace.work_order.part_name} · {trace.work_order.plant} ·{' '}
                {trace.work_order.quantity} units
              </p>
            </div>
            <span className="read-only-tag">
              {trace.work_order.status} · currently {trace.work_order.current_stage}
            </span>
          </div>
          <div className="trace-meta panel">
            <div>
              <small>Alloy</small>
              <b>{trace.work_order.alloy_family}</b>
            </div>
            <div>
              <small>Sintering recipe</small>
              <b>{trace.work_order.sintering_recipe_id}</b>
            </div>
            <div>
              <small>Shared tool</small>
              <b>{trace.work_order.tool_id ?? 'Not registered'}</b>
            </div>
            <div>
              <small>Execution events</small>
              <b>{trace.events.length}</b>
            </div>
          </div>
          <section className="panel trace-plan-panel" aria-labelledby="trace-plan-heading">
            <div className="panel-heading">
              <div>
                <h2 id="trace-plan-heading">Planned vs observed</h2>
                <p>
                  {trace.schedule.schedule_version_id
                    ? `Plan ${trace.schedule.schedule_version_id} · origin ${fmtDate(trace.schedule.planning_origin_at)}`
                    : 'No optimized schedule has been saved yet.'}
                </p>
              </div>
            </div>
            {trace.schedule.operations.length ? (
              <div
                className="trace-plan-table-wrap"
                role="region"
                aria-label="Planned versus observed operations"
                tabIndex={0}
              >
                <table className="trace-plan-table">
                  <thead>
                    <tr>
                      <th scope="col">Stage</th>
                      <th scope="col">Resource / batch</th>
                      <th scope="col">Planned window</th>
                      <th scope="col">Actual window</th>
                      <th scope="col">Variance</th>
                      <th scope="col">Evidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {trace.schedule.operations.map((operation) => (
                      <tr key={`${operation.stage}-${operation.batch_id ?? ''}`}>
                        <th scope="row">{operation.stage}</th>
                        <td>
                          {operation.resource_name ?? '—'}
                          <small>
                            {operation.batch_id
                              ? `Batch ${operation.batch_id}`
                              : 'Discrete operation'}
                          </small>
                        </td>
                        <td>
                          {fmt(operation.planned_start_hour)}–{fmt(operation.planned_end_hour)}h
                          <small>{fmtDate(operation.planned_start_at)}</small>
                        </td>
                        <td>
                          {fmtDate(operation.actual_start_at)}
                          <small>
                            {operation.actual_completion_at
                              ? `Completed ${fmtDate(operation.actual_completion_at)}`
                              : (operation.latest_observed_event ?? 'No event received')}
                          </small>
                        </td>
                        <td>
                          {operation.start_variance_hours !== null
                            ? `${signed(operation.start_variance_hours)} start`
                            : '—'}
                          <small>
                            {operation.completion_variance_hours !== null
                              ? `${signed(operation.completion_variance_hours)} finish`
                              : 'No actual completion'}
                          </small>
                        </td>
                        <td>
                          <span
                            className={
                              operation.execution_evidence === 'OBSERVED'
                                ? 'trace-evidence observed'
                                : 'trace-evidence'
                            }
                          >
                            {operation.execution_evidence === 'OBSERVED'
                              ? operation.latest_observed_event
                              : 'NO EVENTS'}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="empty-alert">
                <span>
                  <AlertTriangle size={17} aria-hidden="true" />
                </span>
                <div>
                  <b>Schedule plan unavailable</b>
                  <small>
                    Run the schedule optimizer to save a plan for comparison. This trace does not
                    create one.
                  </small>
                </div>
              </div>
            )}
          </section>
          <div className="trace-lower-grid">
            <section className="panel impact-panel" aria-labelledby="trace-events-heading">
              <div className="panel-heading">
                <div>
                  <h2 id="trace-events-heading">Production event history</h2>
                  <p>Ordered source records; retries are deduplicated</p>
                </div>
              </div>
              {trace.events.length ? (
                <div className="trace-event-list">
                  {trace.events
                    .slice()
                    .reverse()
                    .map((event) => (
                      <article className="trace-event" key={event.id}>
                        <span className="trace-event-mark">
                          <History size={14} aria-hidden="true" />
                        </span>
                        <div className="trace-event-body">
                          <div>
                            <b>{event.event_type.replaceAll('_', ' ')}</b>
                            <time dateTime={event.event_at}>{fmtDate(event.event_at)}</time>
                          </div>
                          <p>
                            {event.stage}
                            {event.resource_name ? ` · ${event.resource_name}` : ''}
                            {event.quantity ? ` · ${event.quantity} units` : ''}
                          </p>
                          <small>
                            Source {event.source} · event {event.external_event_id}
                            {event.lot_id ? ` · lot ${event.lot_id}` : ''}
                            {event.batch_id ? ` · batch ${event.batch_id}` : ''}
                          </small>
                          {event.readings.map((reading, index) => (
                            <div className="trace-reading" key={`${event.id}-${index}`}>
                              <span>{reading.characteristic}</span>
                              <b>
                                {reading.measured_value} {reading.unit}
                              </b>
                              <small>
                                {reading.lower_limit !== null || reading.upper_limit !== null
                                  ? `Recorded limits ${reading.lower_limit ?? '—'} to ${reading.upper_limit ?? '—'} ${reading.unit}`
                                  : 'No limits provided'}
                              </small>
                            </div>
                          ))}
                        </div>
                      </article>
                    ))}
                </div>
              ) : (
                <div className="empty-alert">
                  <span>
                    <Clock3 size={17} aria-hidden="true" />
                  </span>
                  <div>
                    <b>No execution events received</b>
                    <small>
                      Once an ERP/MES adapter sends timestamped events, this order&apos;s actual
                      progress will appear here.
                    </small>
                  </div>
                </div>
              )}
            </section>
            <aside className="trace-quality panel" aria-labelledby="trace-quality-heading">
              <p className="eyebrow">QUALITY EVIDENCE</p>
              <h2 id="trace-quality-heading">{trace.quality_disposition.replaceAll('_', ' ')}</h2>
              <p>
                IndoFlow records submitted readings and hold/release events. It does not decide
                conformance or release product.
              </p>
              <div className="trace-route">
                <small>Registered process route</small>
                <b>{trace.work_order.process_route.join(' → ')}</b>
              </div>
            </aside>
          </div>
        </>
      ) : (
        <div className="scenario-placeholder panel trace-empty">
          <span className="placeholder-orbit">
            <History size={23} aria-hidden="true" />
          </span>
          <h2>Connect the plan to factory evidence.</h2>
          <p>
            Load a work order to see its latest saved plan. Post normalized production events to the
            admin import endpoint to add actual starts, completions, holds, and inspection
            measurements.
          </p>
        </div>
      )}
    </>
  )
}
