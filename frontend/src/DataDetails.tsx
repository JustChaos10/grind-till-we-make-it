import { verifiableReplay } from './appHelpers'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, fmt, furnaceCycleKey, solverSummary } from './api'
import { PublishedComparison } from './PublishedComparison'
import { SavedScheduleComparison } from './SavedScheduleComparison'
import { LocalOperationTime, PlanningClock } from './PlanningClock'
import { StageQueueHistory } from './StageQueueHistory'
import { ResourceUtilization } from './ResourceUtilization'
import { FactoryReadiness } from './FactoryReadiness'
import type { InputProvenance, Resource, ScenarioModifiers, SolverProvenance } from './types'

const MAX_OPERATION_PINS = 100
const MAX_FREEZE_OPERATIONS = 3000

type Order = {
  id: string
  wo_number: string
  source_order_number?: string | null
  sku_code: string
  plant: string
  status: string
  current_stage: string
  route_stages: string[]
  stage_transfers?: Record<
    string,
    {
      plant: string
      hours: number
      loading_minutes?: number
      unloading_minutes?: number
    }
  > | null
  quantity: number
  due_date_hours: number
  wip_age_hours: number
  queue_entered_at?: string | null
  latest_quality_release?: { code: string; released_at: string; resulting_status: string } | null
}
type Version = {
  id: string
  created_at: string
  archived_at: string | null
  mode: string
  input_snapshot_id: string | null
  provenance:
    | (InputProvenance &
        SolverProvenance & {
          scenario_name?: string
          scenario_inputs?: ScenarioModifiers
          reference_schedule_version_id?: string
          replay_snapshot_version?: number
          replay_verification?: { version: number; reproducible?: boolean } | null
        })
    | null
  provenance_note: string
}
type Operation = {
  id: string
  work_order_id: string
  resource_id: string
  stage: string
  start_hour: number
  end_hour: number
  batch_id: string | null
  modeled_wait_hours: number
}
export type OperationPin = Operation & { scheduleId: string }
export type FreezeWindow = { scheduleId: string; beforeHour: number }
type Page<T> = { items: T[]; total: number; offset: number; limit: number }
type ScheduleHistory = Page<Version> & { status: 'active' | 'archived' }
type Batch = {
  id: string
  source: string
  received_at: string
  source_timestamp: string | null
  actor_id?: string | null
  created: number
  updated: number
  unchanged: number
  rejected: number
}
type Definitions = {
  metric_definition_version: string
  time_origin: string
  population: string
  definitions: Record<string, string>
  comparison: string
}

type ScheduleDetail = Version & { operations: Operation[]; time_origin: string }

function SavedScenarioInputs({ inputs }: { inputs: ScenarioModifiers }) {
  return (
    <div>
      <h4>Saved scenario inputs</h4>
      <ul>
        <li>Demand increase {fmt(inputs.demand_spike_pct)}%</li>
        {inputs.down_resource_ids.map((id) => (
          <li key={id}>Unavailable machine {id}</li>
        ))}
        {inputs.rush_order_ids.map((id) => (
          <li key={id}>Rush order {id}</li>
        ))}
        {inputs.resource_outages?.map((outage) => (
          <li key={`${outage.resource_id}/${outage.start_hour}`}>
            Machine {outage.resource_id} outage from hour {fmt(outage.start_hour)} to{' '}
            {fmt(outage.end_hour)}
          </li>
        ))}
        {inputs.order_overrides?.map((change) => (
          <li key={change.work_order_id}>
            Work order {change.work_order_id}
            {change.quantity !== undefined && ` · Quantity ${change.quantity}`}
            {change.due_date_hours !== undefined && ` · Due hour ${fmt(change.due_date_hours)}`}
            {change.priority !== undefined && ` · Priority ${change.priority}`}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function DataDetails({
  resources,
  canReplay,
  onReplay,
  pins,
  freezeWindow,
  canEditPins,
  onTogglePin,
  onSetFreezeWindow,
  onOpenOptimizer,
}: {
  resources: Resource[]
  canReplay: boolean
  onReplay: (id: string, verify?: boolean) => void
  pins: OperationPin[]
  freezeWindow: FreezeWindow | null
  canEditPins: boolean
  onTogglePin: (group: OperationPin[]) => void
  onSetFreezeWindow: (window: FreezeWindow) => void
  onOpenOptimizer: () => void
}) {
  const [linkedId] = useState(() => new URLSearchParams(window.location.search).get('schedule'))
  const [orders, setOrders] = useState<Page<Order> | null>(null)
  const [orderSearch, setOrderSearch] = useState('')
  const [appliedOrderSearch, setAppliedOrderSearch] = useState('')
  const [versions, setVersions] = useState<ScheduleHistory | null>(null)
  const [detail, setDetail] = useState<ScheduleDetail | null>(null)
  const [freezeCutoff, setFreezeCutoff] = useState('')
  const furnaceCycles = useMemo(() => {
    const cycles = new Map<string, Operation[]>()
    for (const operation of detail?.operations ?? []) {
      const key = furnaceCycleKey(operation)
      if (key === null) continue
      const members = cycles.get(key)
      if (members) members.push(operation)
      else cycles.set(key, [operation])
    }
    return cycles
  }, [detail])
  const pinnedIds = new Set(pins.map((pin) => pin.id))
  const canPinSchedule = Boolean(
    detail?.input_snapshot_id && ['NAIVE_ERP', 'INDOFLOW_OPTIMIZED'].includes(detail.mode),
  )
  const cutoffStep = detail?.provenance?.planning_step_minutes ?? 15
  const minuteCutoff = cutoffStep < 15
  const cutoffMinutes = Number(freezeCutoff) * (minuteCutoff ? 1 : 60)
  const beforeHour = Math.round((cutoffMinutes / 60) * 1e9) / 1e9
  const validCutoff =
    cutoffMinutes > 0 && cutoffMinutes <= 60000 && Number.isInteger(cutoffMinutes / cutoffStep)
  const freezeOperations = validCutoff
    ? (detail?.operations.filter((operation) => operation.start_hour < beforeHour) ?? [])
    : []
  const freezeHasInvalidBatch = freezeOperations.some(
    (operation) =>
      (operation.batch_id !== null) !==
      (operation.stage === 'Sintering' &&
        !detail?.provenance?.continuous_furnace_resource_ids?.includes(operation.resource_id)),
  )
  const canSetFreeze =
    canEditPins &&
    pins.length === 0 &&
    freezeOperations.length > 0 &&
    freezeOperations.length <= MAX_FREEZE_OPERATIONS &&
    !freezeHasInvalidBatch
  const [referenceId, setReferenceId] = useState('')
  const [definitions, setDefinitions] = useState<Definitions | null>(null)
  const [batches, setBatches] = useState<Batch[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(Boolean(linkedId))
  const linkedHeading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    if (!linkedId) return
    const controller = new AbortController()
    void api<ScheduleDetail>(`/api/schedules/${encodeURIComponent(linkedId)}`, {
      signal: controller.signal,
      cache: 'no-store',
    })
      .then((value) => {
        if (controller.signal.aborted) return
        setDetail(value)
        setFreezeCutoff('')
        setReferenceId(value.provenance?.reference_schedule_version_id ?? '')
      })
      .catch((e: unknown) => {
        if (!controller.signal.aborted)
          setError(e instanceof Error ? e.message : 'Could not open the linked schedule.')
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false)
      })
    return () => controller.abort()
  }, [linkedId])
  useEffect(() => {
    if (detail && detail.id === linkedId) linkedHeading.current?.focus()
  }, [detail, linkedId])
  async function load<T>(path: string, apply: (value: T) => void) {
    setBusy(true)
    setError('')
    try {
      apply(await api<T>(path))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load details.')
    } finally {
      setBusy(false)
    }
  }
  function loadOrders(offset: number, query = appliedOrderSearch) {
    const params = new URLSearchParams({ offset: String(offset), limit: '50' })
    if (query) params.set('query', query)
    void load<Page<Order>>(`/api/work-orders?${params}`, (page) => {
      setOrders(page)
      setAppliedOrderSearch(query)
    })
  }
  const loadVersions = (offset: number, status: ScheduleHistory['status']) =>
    void load<ScheduleHistory>(
      `/api/schedules?offset=${offset}&limit=50&status=${status}`,
      setVersions,
    )
  return (
    <section className="panel data-details" aria-label="Data details">
      <h2>Data details</h2>
      <p>Inspect recorded orders, stored schedule outputs, and metric definitions.</p>
      <FactoryReadiness />
      <div className="scenario-actions">
        <button
          className="secondary-button"
          disabled={busy}
          onClick={() =>
            void load<{ batches: Batch[] }>('/api/import/freshness', (value) =>
              setBatches(value.batches),
            )
          }
        >
          Load import freshness
        </button>
        <button className="secondary-button" disabled={busy} onClick={() => loadOrders(0)}>
          Load work orders
        </button>
        <button
          className="secondary-button"
          disabled={busy}
          onClick={() => loadVersions(0, 'active')}
        >
          Load saved schedules
        </button>
        <button
          className="secondary-button"
          disabled={busy}
          onClick={() => loadVersions(0, 'archived')}
        >
          Load archived schedules
        </button>
        <button
          className="secondary-button"
          disabled={busy}
          onClick={() => void load<Definitions>('/api/provenance/metrics', setDefinitions)}
        >
          Load metric definitions
        </button>
      </div>
      {busy && <p role="status">Loading details…</p>}
      {error && <p role="alert">{error}</p>}
      <ResourceUtilization resources={resources} />
      {batches && (
        <div>
          <h3>Import freshness</h3>
          <p>
            Receipt time records when the import arrived; it does not establish the age of the
            source data.
          </p>
          {batches.length === 0 ? (
            <p>No imports recorded.</p>
          ) : (
            batches.map((batch) => (
              <p key={batch.id}>
                {batch.source} � Received: {batch.received_at} � Source time:{' '}
                {batch.source_timestamp ?? 'Unknown'} � Created: {batch.created}, updated:{' '}
                {batch.updated}, unchanged: {batch.unchanged}, rejected: {batch.rejected}. Batch ID{' '}
                <code>{batch.id}</code>. Imported by {batch.actor_id ?? 'Unknown'}.
              </p>
            ))
          )}
        </div>
      )}
      {orders && (
        <div>
          <h3>Work orders ({orders.total})</h3>
          <p>All statuses. Due hours use the model origin.</p>
          <form
            className="scenario-actions"
            onSubmit={(event) => {
              event.preventDefault()
              if (!busy) loadOrders(0, orderSearch.trim())
            }}
          >
            <label>
              Order number or SKU{' '}
              <input
                type="search"
                maxLength={128}
                value={orderSearch}
                onChange={(event) => setOrderSearch(event.target.value)}
              />
            </label>
            <button className="secondary-button" disabled={busy} type="submit">
              Search work orders
            </button>
            <button
              className="secondary-button"
              disabled={busy}
              type="button"
              onClick={() => {
                setOrderSearch('')
                loadOrders(0, '')
              }}
            >
              Clear work order search
            </button>
          </form>
          {orders.items.map((o) => (
            <details key={o.id}>
              <summary>
                {o.wo_number} · {o.sku_code} · {o.status}
              </summary>
              <p>
                Plant: {o.plant} · Quantity: {o.quantity} · Current stage: {o.current_stage} · Due:{' '}
                {fmt(o.due_date_hours)} h · Recorded WIP age: {fmt(o.wip_age_hours)} h
              </p>
              <p>Route: {o.route_stages.join(' → ')}</p>
              {Object.entries(o.stage_transfers ?? {}).map(([stage, transfer]) => (
                <p key={stage}>
                  Transfer before {stage} to {transfer.plant} · {fmt(transfer.hours)} h
                  {transfer.loading_minutes && ` · ${transfer.loading_minutes} min loading`}
                  {transfer.unloading_minutes && ` · ${transfer.unloading_minutes} min unloading`}
                </p>
              ))}
              {o.source_order_number && <p>ERP source order: {o.source_order_number}</p>}
              {o.latest_quality_release && (
                <p>
                  Last quality release: {o.latest_quality_release.code} ·{' '}
                  {o.latest_quality_release.resulting_status} ·{' '}
                  <time dateTime={o.latest_quality_release.released_at}>
                    {new Date(o.latest_quality_release.released_at).toLocaleString('en-GB', {
                      dateStyle: 'medium',
                      timeStyle: 'long',
                      timeZone: 'UTC',
                    })}
                  </time>
                </p>
              )}
              <p>
                Observed queue entry:{' '}
                {o.queue_entered_at ? (
                  <time dateTime={o.queue_entered_at}>
                    {new Date(o.queue_entered_at).toLocaleString('en-GB', {
                      dateStyle: 'medium',
                      timeStyle: 'long',
                      timeZone: 'UTC',
                    })}
                  </time>
                ) : (
                  'Unavailable'
                )}
              </p>
              <StageQueueHistory orderId={o.id} />
            </details>
          ))}
          <p role="status">
            {orders.total === 0 ? (
              appliedOrderSearch ? (
                <>No work orders match “{appliedOrderSearch}”.</>
              ) : (
                'No work orders recorded.'
              )
            ) : (
              <>
                Showing {orders.items.length ? orders.offset + 1 : 0}–
                {orders.items.length ? orders.offset + orders.items.length : 0} of {orders.total}
                {appliedOrderSearch && <> matching “{appliedOrderSearch}”</>}
              </>
            )}
          </p>
          <button
            disabled={busy || orders.offset === 0}
            onClick={() => loadOrders(Math.max(0, orders.offset - orders.limit))}
          >
            Previous orders
          </button>{' '}
          <button
            disabled={busy || orders.offset + orders.items.length >= orders.total}
            onClick={() => loadOrders(orders.offset + orders.limit)}
          >
            Next orders
          </button>
        </div>
      )}
      {versions && (
        <div>
          <h3>
            {versions.status === 'archived' ? 'Archived schedules' : 'Saved schedules'} (
            {versions.total})
          </h3>
          <p>Open a saved schedule to inspect its operations and recorded solver details.</p>
          {referenceId && <p role="status">Comparison reference: {referenceId}</p>}
          {versions.items.map((v) => (
            <p key={v.id}>
              <button
                className="link-button"
                disabled={busy}
                onClick={() =>
                  void load<ScheduleDetail>(
                    `/api/schedules/${encodeURIComponent(v.id)}`,
                    (value) => {
                      setDetail(value)
                      setFreezeCutoff('')
                      if (value.provenance?.reference_schedule_version_id)
                        setReferenceId(value.provenance.reference_schedule_version_id)
                    },
                  )
                }
              >
                {v.provenance?.scenario_name ?? v.mode} · {v.created_at} · {v.id}
              </button>
            </p>
          ))}
          <button
            disabled={busy || versions.offset === 0}
            onClick={() =>
              loadVersions(Math.max(0, versions.offset - versions.limit), versions.status)
            }
          >
            Previous schedules
          </button>{' '}
          <button
            disabled={busy || versions.offset + versions.items.length >= versions.total}
            onClick={() => loadVersions(versions.offset + versions.limit, versions.status)}
          >
            Next schedules
          </button>
        </div>
      )}
      {detail && (
        <div>
          <h3 ref={linkedHeading} tabIndex={-1}>
            {detail.provenance?.scenario_name ?? `Schedule ${detail.id}`}
          </h3>
          {detail.archived_at && (
            <p>
              Archived <time dateTime={detail.archived_at}>{detail.archived_at}</time>
            </p>
          )}
          <div className="scenario-actions">
            <a href={`/api/schedules/${encodeURIComponent(detail.id)}/operations.csv`}>
              Download schedule operations CSV
            </a>
            {detail.provenance?.scenario_name && (
              <>
                <a href={`?schedule=${encodeURIComponent(detail.id)}#board`}>
                  Shareable scenario link
                </a>
                <button
                  className="secondary-button"
                  disabled={!canReplay}
                  onClick={() => onReplay(detail.id)}
                  type="button"
                >
                  {detail.provenance.replay_snapshot_version
                    ? 'Replay original inputs'
                    : 'Replay on current snapshot'}
                </button>
                {verifiableReplay(detail.provenance.replay_verification) && (
                  <button
                    className="secondary-button"
                    disabled={!canReplay}
                    onClick={() => onReplay(detail.id, true)}
                    type="button"
                  >
                    Verify exact replay
                  </button>
                )}
                {detail.provenance.replay_verification?.reproducible === false && (
                  <p>
                    Exact replay is not available: this run's search stopped on the time safety
                    limit, so it cannot be reproduced exactly.
                  </p>
                )}
              </>
            )}
            <button
              className="secondary-button"
              onClick={() => setReferenceId(referenceId === detail.id ? '' : detail.id)}
              type="button"
            >
              {referenceId === detail.id
                ? 'Clear comparison reference'
                : 'Use as comparison reference'}
            </button>
          </div>
          <p>{detail.provenance_note}</p>
          <p>{detail.time_origin}</p>
          <PlanningClock provenance={detail.provenance} />
          {detail.provenance?.scenario_inputs && (
            <SavedScenarioInputs inputs={detail.provenance.scenario_inputs} />
          )}
          {detail.provenance && (
            <dl>
              <dt>Solver</dt>
              <dd>{solverSummary(detail.provenance)}</dd>
              {detail.provenance.cp_sat_status && (
                <>
                  <dt>CP-SAT status</dt>
                  <dd>{detail.provenance.cp_sat_status.replaceAll('_', ' ').toLowerCase()}</dd>
                </>
              )}
              {detail.provenance.solver_config && (
                <>
                  <dt>CP-SAT settings</dt>
                  <dd>
                    {detail.provenance.solver_config.time_limit_seconds} s limit · Seed{' '}
                    {detail.provenance.solver_config.random_seed} ·{' '}
                    {detail.provenance.solver_config.search_workers} search workers
                  </dd>
                </>
              )}
              <dt>Metric definition</dt>
              <dd>{detail.provenance.metric_definition_version}</dd>
              <dt>Input fingerprint</dt>
              <dd>
                <code style={{ overflowWrap: 'anywhere' }}>{detail.input_snapshot_id}</code>
              </dd>
            </dl>
          )}
          {detail.mode === 'INDOFLOW_OPTIMIZED' && detail.input_snapshot_id && (
            <PublishedComparison key={detail.id} scheduleId={detail.id} />
          )}
          {referenceId && referenceId !== detail.id && (
            <SavedScheduleComparison
              key={`${referenceId}/${detail.id}`}
              referenceId={referenceId}
              scheduleId={detail.id}
            />
          )}
          {detail.provenance?.operation_pins && (
            <p>
              Pins preserved in this run{' '}
              {detail.provenance.operation_pins.source_operation_ids.length} ·{' '}
              {detail.provenance.operation_pins.freeze_before_hour != null && (
                <>Cutoff hour {fmt(detail.provenance.operation_pins.freeze_before_hour)} · </>
              )}
              <a
                href={`?schedule=${encodeURIComponent(detail.provenance.operation_pins.source_schedule_id)}`}
              >
                Open pin source
              </a>
            </p>
          )}
          {canPinSchedule && (
            <>
              <p>
                Pin up to {MAX_OPERATION_PINS} operations from one schedule. The next optimization
                will preserve each operation’s machine and hours. A furnace batch is pinned as a
                group and each member counts toward the limit.{' '}
                <span role="status">
                  {freezeWindow
                    ? `A freeze before hour ${fmt(freezeWindow.beforeHour)} is selected.`
                    : `${pins.length} selected.`}
                </span>{' '}
                <button type="button" className="link-button" onClick={onOpenOptimizer}>
                  Go to optimizer
                </button>
              </p>
              <form
                onSubmit={(event) => {
                  event.preventDefault()
                  if (canSetFreeze) onSetFreezeWindow({ scheduleId: detail.id, beforeHour })
                }}
              >
                <label>
                  {minuteCutoff ? 'Freeze before model minute' : 'Freeze before model hour'}{' '}
                  <input
                    type="number"
                    min={minuteCutoff ? cutoffStep : 0.25}
                    max={minuteCutoff ? 60000 : 1000}
                    step={minuteCutoff ? cutoffStep : 0.25}
                    value={freezeCutoff}
                    onChange={(event) => setFreezeCutoff(event.target.value)}
                    required
                  />
                </label>{' '}
                <button type="submit" className="link-button" disabled={!canSetFreeze}>
                  Set freeze window
                </button>
                <p role="status">
                  {pins.length > 0
                    ? 'Clear individual pins in the optimizer to set a freeze window.'
                    : validCutoff
                      ? `${freezeOperations.length} operations start before the cutoff.${
                          freezeOperations.length > MAX_FREEZE_OPERATIONS
                            ? ` Select an earlier cutoff to include at most ${fmt(MAX_FREEZE_OPERATIONS, 0)}.`
                            : ''
                        }${
                          freezeHasInvalidBatch
                            ? ' Choose an earlier cutoff to exclude incomplete furnace batch records.'
                            : ''
                        }`
                      : `Enter a cutoff in ${cutoffStep}-minute increments. Only operations starting before it are included.`}
                </p>
              </form>
            </>
          )}
          <div
            className="late-table"
            role="region"
            aria-label="Saved schedule operations"
            tabIndex={0}
          >
            <table>
              <thead>
                <tr>
                  <th>Work order ID</th>
                  <th>Resource ID</th>
                  <th>Stage</th>
                  <th>Start h</th>
                  <th>End h</th>
                  {detail.provenance?.resource_calendar_timezones && <th>Resource local time</th>}
                  <th>Modeled wait h</th>
                  {canPinSchedule && <th>Operation pin</th>}
                </tr>
              </thead>
              <tbody>
                {detail.operations.map((o) => {
                  const cycle = furnaceCycleKey(o)
                  const continuous = detail.provenance?.continuous_furnace_resource_ids?.includes(
                    o.resource_id,
                  )
                  const group =
                    cycle !== null
                      ? furnaceCycles.get(cycle)
                      : (o.stage !== 'Sintering' || continuous) && o.batch_id === null
                        ? [o]
                        : undefined
                  const missing = group?.filter((member) => !pinnedIds.has(member.id)).length
                  const pressed = missing === 0
                  return (
                    <tr key={o.id}>
                      <td>{o.work_order_id}</td>
                      <td>{o.resource_id}</td>
                      <td>{continuous ? `${o.stage} (continuous feed)` : o.stage}</td>
                      <td>{fmt(o.start_hour)}</td>
                      <td>{fmt(o.end_hour)}</td>
                      {detail.provenance?.resource_calendar_timezones && (
                        <td>
                          <LocalOperationTime provenance={detail.provenance} operation={o} />
                        </td>
                      )}
                      <td>{fmt(o.modeled_wait_hours)}</td>
                      {canPinSchedule && (
                        <td>
                          {group && missing !== undefined && (
                            <button
                              type="button"
                              className="link-button"
                              aria-label={
                                cycle
                                  ? `Pin batch for ${o.work_order_id} (${group.length} operations)`
                                  : `Pin ${o.stage} for ${o.work_order_id}`
                              }
                              aria-pressed={pressed}
                              disabled={
                                !canEditPins ||
                                freezeWindow !== null ||
                                (pins.length > 0 && pins[0].scheduleId !== detail.id) ||
                                pins.length + missing > MAX_OPERATION_PINS
                              }
                              onClick={() =>
                                onTogglePin(
                                  group.map((member) => ({ ...member, scheduleId: detail.id })),
                                )
                              }
                            >
                              {cycle ? 'Pin batch' : 'Pin'}
                            </button>
                          )}
                        </td>
                      )}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {definitions && (
        <div>
          <h3>Metric definitions · {definitions.metric_definition_version}</h3>
          <p>
            {definitions.time_origin} {definitions.population}
          </p>
          <dl>
            {Object.entries(definitions.definitions).map(([name, text]) => (
              <div key={name}>
                <dt>
                  <b>{name}</b>
                </dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
          <p>{definitions.comparison}</p>
        </div>
      )}
    </section>
  )
}
