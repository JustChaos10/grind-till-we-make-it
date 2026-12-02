import { useState } from 'react'
import { api, fmt, solverSummary } from './api'
import { PublishedComparison } from './PublishedComparison'
import { SavedScheduleComparison } from './SavedScheduleComparison'
import type { InputProvenance, SolverProvenance } from './types'

type Order = {
  id: string
  wo_number: string
  sku_code: string
  plant: string
  status: string
  current_stage: string
  route_stages: string[]
  quantity: number
  due_date_hours: number
  wip_age_hours: number
}
type Version = {
  id: string
  created_at: string
  mode: string
  input_snapshot_id: string | null
  provenance: (InputProvenance & SolverProvenance) | null
  provenance_note: string
}
type Operation = {
  id: string
  work_order_id: string
  resource_id: string
  stage: string
  start_hour: number
  end_hour: number
  modeled_wait_hours: number
}
type Page<T> = { items: T[]; total: number; offset: number; limit: number }
type Batch = {
  id: string
  source: string
  received_at: string
  source_timestamp: string | null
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

export function DataDetails() {
  const [orders, setOrders] = useState<Page<Order> | null>(null)
  const [versions, setVersions] = useState<Page<Version> | null>(null)
  const [detail, setDetail] = useState<
    (Version & { operations: Operation[]; time_origin: string }) | null
  >(null)
  const [referenceId, setReferenceId] = useState('')
  const [definitions, setDefinitions] = useState<Definitions | null>(null)
  const [batches, setBatches] = useState<Batch[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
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
  const loadOrders = (offset: number) =>
    void load<Page<Order>>(`/api/work-orders?offset=${offset}&limit=50`, setOrders)
  const loadVersions = (offset: number) =>
    void load<Page<Version>>(`/api/schedules?offset=${offset}&limit=50`, setVersions)
  return (
    <section className="panel data-details" aria-label="Data details">
      <h2>Data details</h2>
      <p>Inspect recorded orders, stored schedule outputs, and metric definitions.</p>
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
        <button className="secondary-button" disabled={busy} onClick={() => loadVersions(0)}>
          Load saved schedules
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
                {batch.updated}, unchanged: {batch.unchanged}, rejected: {batch.rejected}
              </p>
            ))
          )}
        </div>
      )}
      {orders && (
        <div>
          <h3>Work orders ({orders.total})</h3>
          <p>All statuses. Due hours use the model origin; queue entry times are not stored.</p>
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
            </details>
          ))}
          <p>
            Showing {orders.items.length ? orders.offset + 1 : 0}–
            {orders.offset + orders.items.length} of {orders.total}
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
          <h3>Saved schedules ({versions.total})</h3>
          <p>Open a saved schedule to inspect its operations and recorded solver details.</p>
          {referenceId && <p role="status">Comparison reference: {referenceId}</p>}
          {versions.items.map((v) => (
            <p key={v.id}>
              <button
                className="link-button"
                disabled={busy}
                onClick={() =>
                  void load<Version & { operations: Operation[]; time_origin: string }>(
                    `/api/schedules/${encodeURIComponent(v.id)}`,
                    setDetail,
                  )
                }
              >
                {v.mode} · {v.created_at} · {v.id}
              </button>
            </p>
          ))}
          <button
            disabled={busy || versions.offset === 0}
            onClick={() => loadVersions(Math.max(0, versions.offset - versions.limit))}
          >
            Previous schedules
          </button>{' '}
          <button
            disabled={busy || versions.offset + versions.items.length >= versions.total}
            onClick={() => loadVersions(versions.offset + versions.limit)}
          >
            Next schedules
          </button>
        </div>
      )}
      {detail && (
        <div>
          <h3>Schedule {detail.id}</h3>
          <div className="scenario-actions">
            <a href={`/api/schedules/${encodeURIComponent(detail.id)}/operations.csv`}>
              Download schedule operations CSV
            </a>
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
                  <th>Modeled wait h</th>
                </tr>
              </thead>
              <tbody>
                {detail.operations.map((o) => (
                  <tr key={o.id}>
                    <td>{o.work_order_id}</td>
                    <td>{o.resource_id}</td>
                    <td>{o.stage}</td>
                    <td>{fmt(o.start_hour)}</td>
                    <td>{fmt(o.end_hour)}</td>
                    <td>{fmt(o.modeled_wait_hours)}</td>
                  </tr>
                ))}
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
