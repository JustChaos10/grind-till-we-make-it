import { Fragment, useRef, useState, type ReactNode } from 'react'
import { api } from './api'
import './Admin.css'

type AdminResult = {
  batch_id?: string
  created?: number
  updated?: number
  unchanged?: number
  rejected?: number
  total?: number
  has_more?: boolean
  items?: unknown[]
}

type ScheduleExpirationResult = AdminResult & {
  applied: boolean
  preview_token: string | null
}

const pageSize = 50
const importTypes = {
  erp: { label: 'ERP CSV', path: '/api/import/erp-csv' },
  feed: { label: 'Configured ERP feed', path: '/api/import/erp-feed' },
  resources: { label: 'Resource master data', path: '/api/import/resources' },
  calendar: { label: 'Calendar exceptions', path: '/api/import/calendar' },
  recurring: { label: 'Recurring calendars', path: '/api/import/calendar/recurring' },
  shift: { label: 'Single recurring calendar preview', path: '/api/import/calendar' },
}
type ImportType = keyof typeof importTypes

function jsonRequest(method: 'POST' | 'PUT', data: object): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }
}

function useAction<T>() {
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<T | null>(null)

  async function run(callback: () => Promise<T>) {
    if (running.current) return
    running.current = true
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const value = await callback()
      setResult(value)
      return value
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Request failed')
    } finally {
      running.current = false
      setBusy(false)
    }
  }

  function clear() {
    setError('')
    setResult(null)
  }

  return { busy, error, result, run, clear }
}

function Feedback({
  busy,
  error,
  children,
}: {
  busy: boolean
  error: string
  children: ReactNode
}) {
  return (
    <>
      <div role="status" aria-live="polite">
        {busy ? 'Working…' : children}
      </div>
      {error && <p role="alert">{error}</p>}
    </>
  )
}

function ResultDetails({ value }: { value: unknown }) {
  return (
    <details>
      <summary>Result details</summary>
      <pre tabIndex={0}>{JSON.stringify(value, null, 2)}</pre>
    </details>
  )
}

function ImportForm({ onBatch }: { onBatch: (batch: string) => void }) {
  const action = useAction<AdminResult>()
  const [kind, setKind] = useState<ImportType>('erp')
  const [file, setFile] = useState<File | null>(null)
  const [timestamp, setTimestamp] = useState('')
  const [previewed, setPreviewed] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const source = importTypes[kind]
  const supportsPreview = kind === 'erp' || kind === 'feed' || kind === 'shift'
  const ready = kind === 'feed' || (file !== null && (kind === 'shift' || timestamp.trim() !== ''))

  function resetApproval() {
    setPreviewed(false)
    setConfirmed(false)
    action.clear()
  }

  async function submit(preview: boolean) {
    if (!ready || (!preview && !confirmed)) return
    setPreviewed(false)
    setConfirmed(false)
    const result = await action.run(async () => {
      if (file && file.size > 5 * 1024 * 1024) throw new Error('Choose a file of 5 MiB or less.')
      const headers = new Headers({
        'Content-Type': kind === 'erp' ? 'text/csv' : 'application/json',
      })
      if (kind !== 'feed' && kind !== 'shift') headers.set('X-Source-Timestamp', timestamp.trim())
      return api<AdminResult>(source.path + (preview ? '/preview' : ''), {
        method: 'POST',
        headers,
        body: file || '{}',
      })
    })
    if (result?.batch_id) onBatch(result.batch_id)
    if (result && preview) setPreviewed(true)
  }

  return (
    <section aria-labelledby="admin-import-heading">
      <h3 id="admin-import-heading">Factory imports</h3>
      <form onSubmit={(event) => event.preventDefault()}>
        <fieldset disabled={action.busy}>
          <label>
            Import source
            <select
              value={kind}
              onChange={(event) => {
                setKind(event.target.value as ImportType)
                setFile(null)
                resetApproval()
              }}
            >
              {Object.entries(importTypes).map(([key, item]) => (
                <option key={key} value={key}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          {kind !== 'feed' && (
            <label>
              Source file
              <input
                key={kind}
                type="file"
                accept={kind === 'erp' ? '.csv,text/csv' : '.json,application/json'}
                onChange={(event) => {
                  setFile(event.target.files?.[0] ?? null)
                  resetApproval()
                }}
              />
            </label>
          )}
          {kind !== 'feed' && kind !== 'shift' && (
            <label>
              Source timestamp with UTC offset
              <input
                value={timestamp}
                maxLength={64}
                placeholder="2026-01-15T14:30:00Z"
                onChange={(event) => {
                  setTimestamp(event.target.value)
                  resetApproval()
                }}
              />
            </label>
          )}
          {supportsPreview && (
            <button type="button" disabled={!ready} onClick={() => void submit(true)}>
              Preview import
            </button>
          )}
          {kind === 'feed' && <p>Apply fetches the current file from the configured feed.</p>}
          {kind !== 'shift' && (
            <>
              <label className="admin-confirm">
                <input
                  type="checkbox"
                  checked={confirmed}
                  disabled={!ready || (supportsPreview && !previewed)}
                  onChange={(event) => setConfirmed(event.target.checked)}
                />
                Apply this import to the factory
              </label>
              <button type="button" disabled={!confirmed} onClick={() => void submit(false)}>
                Apply import
              </button>
            </>
          )}
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && (
          <p>
            {previewed ? 'Preview ready.' : 'Import complete.'}{' '}
            {action.result.created !== undefined && `${action.result.created} created. `}
            {action.result.updated !== undefined && `${action.result.updated} updated. `}
            {action.result.unchanged !== undefined && `${action.result.unchanged} unchanged. `}
            {action.result.rejected !== undefined && `${action.result.rejected} rejected.`}
          </p>
        )}
      </Feedback>
      {action.result && <ResultDetails value={action.result} />}
    </section>
  )
}

function ImportRejections({
  batchId,
  setBatchId,
}: {
  batchId: string
  setBatchId: (id: string) => void
}) {
  const action = useAction<AdminResult>()
  const [offset, setOffset] = useState(0)
  const [loadedBatch, setLoadedBatch] = useState('')

  async function load(page: number) {
    const id = batchId.trim()
    if (!id) return
    const result = await action.run(() =>
      api<AdminResult>(
        `/api/import/batches/${encodeURIComponent(id)}/rejections?offset=${page}&limit=${pageSize}`,
      ),
    )
    if (result) {
      setOffset(page)
      setLoadedBatch(id)
    }
  }

  return (
    <section aria-labelledby="rejection-heading">
      <h3 id="rejection-heading">Import rejections</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void load(0)
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Import batch ID
            <input
              value={batchId}
              maxLength={128}
              required
              onChange={(event) => {
                setBatchId(event.target.value)
                action.clear()
              }}
            />
          </label>
          <button type="submit">Review rejected rows</button>
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && loadedBatch === batchId.trim() && (
          <p>
            {action.result.total ?? 0} rejected rows in batch {loadedBatch}.
          </p>
        )}
      </Feedback>
      {action.result && loadedBatch === batchId.trim() && Boolean(action.result.items?.length) && (
        <>
          <ResultDetails value={action.result.items} />
          <div className="admin-actions">
            <button disabled={offset === 0} onClick={() => void load(offset - pageSize)}>
              Previous rows
            </button>
            <button
              disabled={offset + pageSize >= (action.result.total ?? 0)}
              onClick={() => void load(offset + pageSize)}
            >
              Next rows
            </button>
          </div>
        </>
      )}
    </section>
  )
}

function ScheduleRetention() {
  const action = useAction<AdminResult>()
  const [cutoff, setCutoff] = useState('')
  const [offset, setOffset] = useState(0)
  const [previewed, setPreviewed] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [mode, setMode] = useState<'preview' | 'archive' | 'list'>('preview')
  const path = '/api/admin/schedule-retention'

  async function request(next: typeof mode, page = 0) {
    if (!cutoff.trim() || (next === 'archive' && !confirmed)) return
    setMode(next)
    setOffset(page)
    setPreviewed(false)
    setConfirmed(false)
    const result = await action.run(() => {
      if (next === 'list') {
        const query = new URLSearchParams({
          archived_through: cutoff.trim(),
          offset: String(page),
          limit: String(pageSize),
        })
        return api<AdminResult>(`${path}?${query}`)
      }
      return api<AdminResult>(
        path,
        jsonRequest('POST', {
          created_through: cutoff.trim(),
          apply: next === 'archive',
          limit: pageSize,
        }),
      )
    })
    if (result && next === 'preview') setPreviewed(Boolean(result.items?.length))
  }

  return (
    <section aria-labelledby="retention-heading">
      <h3 id="retention-heading">Schedule retention</h3>
      <fieldset disabled={action.busy}>
        <label>
          Cutoff with UTC offset
          <input
            value={cutoff}
            maxLength={64}
            placeholder="2026-01-15T14:30:00Z"
            onChange={(event) => {
              setCutoff(event.target.value)
              setPreviewed(false)
              setConfirmed(false)
              action.clear()
            }}
          />
        </label>
        <div className="admin-actions">
          <button disabled={!cutoff.trim()} onClick={() => void request('preview')}>
            Preview archive by creation date
          </button>
          <button disabled={!cutoff.trim()} onClick={() => void request('list')}>
            List schedules by archive date
          </button>
        </div>
        <label className="admin-confirm">
          <input
            type="checkbox"
            disabled={!previewed}
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          Archive an eligible batch of up to {pageSize} schedules
        </label>
        <button disabled={!confirmed} onClick={() => void request('archive')}>
          Archive eligible batch
        </button>
      </fieldset>
      <Feedback {...action}>
        {action.result && (
          <p>
            {action.result.items?.length ?? 0} schedules {mode === 'archive' ? 'archived' : 'found'}{' '}
            in this batch.
          </p>
        )}
      </Feedback>
      {action.result && (
        <>
          <ResultDetails value={action.result.items} />
          {mode === 'list' && (
            <div className="admin-actions">
              <button
                disabled={offset === 0}
                onClick={() => void request('list', offset - pageSize)}
              >
                Previous schedules
              </button>
              <button
                disabled={!action.result.has_more}
                onClick={() => void request('list', offset + pageSize)}
              >
                Next schedules
              </button>
            </div>
          )}
          {mode !== 'list' && action.result.has_more && <p>More schedules match this cutoff.</p>}
        </>
      )}
    </section>
  )
}

function ScheduleExpiration() {
  const action = useAction<ScheduleExpirationResult>()
  const [cutoff, setCutoff] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const previewToken = action.result?.preview_token

  async function request(token?: string) {
    if (!cutoff.trim() || (token && !confirmed)) return
    setConfirmed(false)
    await action.run(() =>
      api<ScheduleExpirationResult>(
        '/api/admin/schedule-expiration',
        jsonRequest('POST', { archived_through: cutoff.trim(), preview_token: token }),
      ),
    )
  }

  return (
    <section aria-labelledby="expiration-heading">
      <h3 id="expiration-heading">Permanent schedule expiration</h3>
      <fieldset disabled={action.busy}>
        <label>
          Archive cutoff with UTC offset
          <input
            value={cutoff}
            maxLength={64}
            placeholder="2026-01-15T14:30:00Z"
            onChange={(event) => {
              setCutoff(event.target.value)
              setConfirmed(false)
              action.clear()
            }}
          />
        </label>
        <button disabled={!cutoff.trim()} onClick={() => void request()}>
          Preview permanent deletion
        </button>
        <label className="admin-confirm">
          <input
            type="checkbox"
            disabled={!previewToken}
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          I confirm permanent deletion of the schedules in this preview.
        </label>
        <button
          disabled={!previewToken || !confirmed}
          onClick={() => {
            if (previewToken) void request(previewToken)
          }}
        >
          Permanently delete previewed schedules
        </button>
      </fieldset>
      <Feedback {...action}>
        {action.result && (
          <p>
            {action.result.items?.length ?? 0} schedules{' '}
            {action.result.applied ? 'permanently deleted' : 'eligible for deletion'}.
          </p>
        )}
      </Feedback>
      {action.result && <ResultDetails value={action.result.items} />}
    </section>
  )
}

function ScheduleArchive() {
  const action = useAction<{ id: string; archived_at: string | null }>()
  const [schedule, setSchedule] = useState('')
  const [archived, setArchived] = useState(false)
  const [confirmed, setConfirmed] = useState(false)

  return (
    <section aria-labelledby="archive-heading">
      <h3 id="archive-heading">Archive or restore a schedule</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (!confirmed) return
          setConfirmed(false)
          void action.run(() =>
            api(
              `/api/schedules/${encodeURIComponent(schedule.trim())}/archive`,
              jsonRequest('PUT', { archived }),
            ),
          )
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Schedule ID
            <input
              value={schedule}
              maxLength={128}
              required
              onChange={(event) => {
                setSchedule(event.target.value)
                setConfirmed(false)
                action.clear()
              }}
            />
          </label>
          <label>
            Schedule action
            <select
              value={archived ? 'archive' : 'restore'}
              onChange={(event) => {
                setArchived(event.target.value === 'archive')
                setConfirmed(false)
                action.clear()
              }}
            >
              <option value="restore">Restore</option>
              <option value="archive">Archive</option>
            </select>
          </label>
          <label className="admin-confirm">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={!schedule.trim()}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            Confirm schedule change
          </label>
          <button type="submit" disabled={!confirmed}>
            {archived ? 'Archive schedule' : 'Restore schedule'}
          </button>
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && <p>Schedule {action.result.archived_at ? 'archived' : 'restored'}.</p>}
      </Feedback>
    </section>
  )
}

type InspectionHistory = {
  wo_number: string
  stage: string
  status: string
  can_inspect: boolean
  release_codes: string[]
  releasable_inspection_id: string | null
  items: {
    inspection_id: string
    reference: string
    actor_id: string
    passed: boolean
    release_batch_id: string | null
    released_at?: string
    transfer?: {
      origin_plant: string
      destination_plant: string
      destination_stage: string
      receipt: { reference: string; arrived_at: string; actor_id: string } | null
    } | null
  }[]
}

type DispatchSummary = {
  id: number
  source: string
  released_by: string
  operation_count: number
}

type DispatchStatus = DispatchSummary & {
  events: { id: number; operation_id: string; status: string; occurred_at: string }[]
  next_after_id: number
  has_more: boolean
}

function ScheduleDispatch() {
  const action = useAction<DispatchSummary | DispatchStatus>()
  const [schedule, setSchedule] = useState('')
  const [origin, setOrigin] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const path = '/api/admin/schedule-dispatch'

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
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (!confirmed) return
          setConfirmed(false)
          void action.run(() =>
            api<DispatchSummary>(
              path,
              jsonRequest('POST', {
                schedule_version_id: schedule.trim(),
                planning_origin: origin.trim(),
              }),
            ),
          )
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
                clearConfirmation()
              }}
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
          <label className="admin-confirm">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={!schedule.trim() || !origin.trim()}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            Confirm release to the configured dispatch feed
          </label>
          <button type="submit" disabled={!confirmed}>
            Release schedule
          </button>
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && (
          <p>
            Release {action.result.id} contains {action.result.operation_count} operations for{' '}
            {action.result.source}.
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
                  {event.operation_id} · {event.status} ·{' '}
                  <time dateTime={event.occurred_at}>{event.occurred_at}</time>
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

function QualityInspections() {
  const action = useAction<InspectionHistory>()
  const [order, setOrder] = useState('')
  const [reference, setReference] = useState('')
  const [result, setResult] = useState('')
  const [code, setCode] = useState('')
  const [receiptReference, setReceiptReference] = useState('')
  const [arrival, setArrival] = useState('')
  const [history, setHistory] = useState<InspectionHistory | null>(null)
  const pending = history?.items.find((item) => item.transfer && !item.transfer.receipt)
  const path = '/api/admin/quality/inspections'

  async function load(write?: () => Promise<unknown>) {
    const updated = await action.run(async () => {
      if (write) await write()
      return api<InspectionHistory>(`${path}?wo_number=${encodeURIComponent(order.trim())}`)
    })
    if (updated || !write) setHistory(updated ?? null)
    if (updated) {
      setReference('')
      setResult('')
      setCode('')
      setReceiptReference('')
      setArrival('')
    }
  }

  function record() {
    return load(() =>
      api(
        path,
        jsonRequest('POST', {
          wo_number: order.trim(),
          reference: reference.trim(),
          passed: result === 'pass',
        }),
      ),
    )
  }

  function release() {
    return load(() =>
      api(
        '/api/admin/quality/releases',
        jsonRequest('POST', {
          inspection_id: history?.releasable_inspection_id,
          code,
        }),
      ),
    )
  }

  function receiveTransfer() {
    if (!pending?.transfer) return
    const transfer = pending.transfer
    return load(() =>
      api(
        '/api/admin/quality/transfer-receipts',
        jsonRequest('POST', {
          inspection_id: pending.inspection_id,
          destination_plant: transfer.destination_plant,
          reference: receiptReference.trim(),
          arrived_at: arrival.trim(),
        }),
      ),
    )
  }

  return (
    <section aria-labelledby="quality-heading">
      <h3 id="quality-heading">Quality inspections</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void load()
        }}
      >
        <label>
          Work order number
          <input
            disabled={action.busy}
            maxLength={40}
            required
            value={order}
            onChange={(event) => {
              setOrder(event.target.value)
              setHistory(null)
              action.clear()
            }}
          />
        </label>
        <button disabled={!order.trim() || action.busy}>Find work order</button>
      </form>
      <Feedback {...action}>
        {history && (
          <p>
            {history.wo_number} · {history.stage} · {history.status}
          </p>
        )}
      </Feedback>
      {history?.can_inspect && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void record()
          }}
        >
          <fieldset disabled={action.busy}>
            <legend>Record an inspection</legend>
            <label>
              Inspection reference
              <input
                maxLength={120}
                required
                value={reference}
                onChange={(event) => setReference(event.target.value)}
              />
            </label>
            <label>
              Result
              <select required value={result} onChange={(event) => setResult(event.target.value)}>
                <option value="">Choose a result</option>
                <option value="pass">Pass</option>
                <option value="fail">Fail</option>
              </select>
            </label>
            <button disabled={!reference.trim() || !result}>Record inspection</button>
          </fieldset>
        </form>
      )}
      {history?.items.length ? (
        <ul aria-label="Recent inspections">
          {history.items.map((item) => (
            <li key={item.inspection_id}>
              {item.reference} · {item.passed ? 'Pass' : 'Fail'} · {item.actor_id}
              {item.release_batch_id &&
                (item.transfer && !item.transfer.receipt
                  ? ' · Awaiting transfer arrival'
                  : ' · Released')}
              {item.transfer?.receipt && (
                <>
                  {' · Received at '}
                  {item.transfer.destination_plant}
                  {' on '}
                  <time dateTime={item.transfer.receipt.arrived_at}>
                    {item.transfer.receipt.arrived_at}
                  </time>
                  {' · '}
                  {item.transfer.receipt.reference}
                  {' · '}
                  {item.transfer.receipt.actor_id}
                </>
              )}
            </li>
          ))}
        </ul>
      ) : null}
      {history?.releasable_inspection_id && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void release()
          }}
        >
          <fieldset disabled={action.busy}>
            <legend>Approve the latest passing inspection</legend>
            <label>
              Release code
              <select required value={code} onChange={(event) => setCode(event.target.value)}>
                <option value="">Choose an approved code</option>
                {history.release_codes.map((code) => (
                  <option key={code}>{code}</option>
                ))}
              </select>
            </label>
            <button disabled={!code}>Approve quality release</button>
          </fieldset>
        </form>
      )}
      {pending?.transfer && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void receiveTransfer()
          }}
        >
          <fieldset disabled={action.busy}>
            <legend>Record quality transfer arrival</legend>
            <p>
              The order remains on hold until arrival at {pending.transfer.destination_plant} for{' '}
              {pending.transfer.destination_stage} is recorded.
            </p>
            {pending.released_at && (
              <p>
                Transfer approved at{' '}
                <time dateTime={pending.released_at}>{pending.released_at}</time>.
              </p>
            )}
            <label>
              Arrival reference
              <input
                maxLength={120}
                required
                value={receiptReference}
                onChange={(event) => setReceiptReference(event.target.value)}
              />
            </label>
            <label>
              Arrival time with UTC offset
              <input
                maxLength={64}
                placeholder="2026-12-03T09:00:00-06:00"
                required
                value={arrival}
                onChange={(event) => setArrival(event.target.value)}
              />
            </label>
            <button disabled={!receiptReference.trim() || !arrival.trim()}>
              Confirm transfer arrival
            </button>
          </fieldset>
        </form>
      )}
    </section>
  )
}

type WipState = {
  status: string
  current_stage: string
  locked_resource_id: string | null
  locked_until_hour: number
}

type ExecutionWipPlan = {
  dispatch_id: number
  model_offset_hours: number
  changes: {
    wo_number: string
    receipt_status: string
    event_id: string
    occurred_at: string
    before: WipState
    after: WipState
  }[]
  unchanged: string[]
  skipped: { wo_number: string; reason: string }[]
  preview_token: string
  applied: boolean
  actor_id?: string
}

function wipText(state: WipState) {
  const lock = state.locked_resource_id
    ? `, locked on ${state.locked_resource_id} until hour ${state.locked_until_hour}`
    : ''
  return `${state.status.toLowerCase().replace('_', ' ')} at ${state.current_stage}${lock}`
}

function ExecutionWip() {
  const action = useAction<ExecutionWipPlan>()
  const [dispatchId, setDispatchId] = useState('')
  const [plan, setPlan] = useState<ExecutionWipPlan | null>(null)

  async function submit(previewToken?: string) {
    if (!previewToken) setPlan(null)
    const response = await action.run(() =>
      api<ExecutionWipPlan>(
        '/api/admin/execution-wip',
        jsonRequest('POST', { dispatch_id: Number(dispatchId), preview_token: previewToken }),
      ),
    )
    if (response) setPlan(response)
  }

  const validId = /^[1-9][0-9]{0,9}$/.test(dispatchId.trim())
  return (
    <section aria-labelledby="execution-wip-heading">
      <h3 id="execution-wip-heading">Update work in progress from execution receipts</h3>
      <p>
        Receipts from the MES do not change work orders on their own. Preview what they imply, then
        confirm. Orders that cannot be updated safely are listed with the reason and left unchanged.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <label htmlFor="execution-wip-dispatch">Release ID</label>
        <input
          id="execution-wip-dispatch"
          inputMode="numeric"
          value={dispatchId}
          onChange={(event) => {
            setDispatchId(event.target.value)
            setPlan(null)
            action.clear()
          }}
          disabled={action.busy}
          required
        />
        <button disabled={action.busy || !validId}>Preview work-in-progress update</button>
      </form>
      <Feedback busy={action.busy} error={action.error}>
        {plan?.applied && plan.actor_id && <p>Applied by {plan.actor_id}.</p>}
      </Feedback>
      {plan && (
        <>
          <h4>Changes ({plan.changes.length})</h4>
          {plan.changes.length ? (
            <ul>
              {plan.changes.map((change) => (
                <li key={change.wo_number}>
                  {change.wo_number}: {wipText(change.before)} → {wipText(change.after)} (receipt{' '}
                  {change.event_id}, {change.receipt_status.toLowerCase().replace('_', ' ')})
                </li>
              ))}
            </ul>
          ) : (
            <p>The receipts imply no work order changes.</p>
          )}
          {plan.skipped.length > 0 && (
            <>
              <h4>Left unchanged ({plan.skipped.length})</h4>
              <ul>
                {plan.skipped.map((item) => (
                  <li key={item.wo_number}>
                    {item.wo_number}: {item.reason}
                  </li>
                ))}
              </ul>
            </>
          )}
          {plan.unchanged.length > 0 && <p>Already current: {plan.unchanged.join(', ')}.</p>}
          {!plan.applied && plan.changes.length > 0 && (
            <button disabled={action.busy} onClick={() => void submit(plan.preview_token)}>
              Apply work-in-progress update
            </button>
          )}
        </>
      )}
    </section>
  )
}

type LotSplitPlan = {
  kind?: 'in_process'
  source_order_number: string
  quantity: number
  current_stage?: string
  retained_lock?: { resource_id: string; locked_until_hour: number }
  requires_in_process_quantity?: boolean
  in_process_quantity_max?: number
  in_process_lot?: string
  previous_lots?: { wo_number: string; quantity: number }[]
  replacement_lots?: {
    wo_number: string
    quantity: number
    status?: string
    keeps_lock?: boolean
  }[]
  preview_token?: string
  actor_id?: string
}

function WorkOrderLotSplit() {
  const action = useAction<LotSplitPlan>()
  const [number, setNumber] = useState('')
  const [inProcess, setInProcess] = useState('')
  const [plan, setPlan] = useState<LotSplitPlan | null>(null)
  const inProgress = plan?.kind === 'in_process'

  async function submit(previewToken?: string) {
    if (!previewToken) {
      setPlan((current) =>
        inProgress && current
          ? { ...current, replacement_lots: undefined, preview_token: undefined }
          : null,
      )
    }
    const quantity = inProgress ? Number(inProcess) : undefined
    const response = await action.run(() =>
      api<LotSplitPlan>(
        '/api/admin/work-order-lot-split',
        jsonRequest('POST', {
          wo_number: number.trim(),
          preview_token: previewToken,
          ...(quantity === undefined ? {} : { in_process_quantity: quantity }),
        }),
      ),
    )
    if (response) setPlan(response)
  }

  const max = plan?.in_process_quantity_max ?? 0
  const quantity = Number(inProcess)
  const quantityValid = Number.isInteger(quantity) && quantity >= 1 && quantity <= max
  const lots = plan?.replacement_lots
  return (
    <section aria-labelledby="lot-split-heading">
      <h3 id="lot-split-heading">Split work orders into lots</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <label htmlFor="lot-split-number">Source work order number</label>
        <input
          id="lot-split-number"
          value={number}
          onChange={(event) => {
            setNumber(event.target.value)
            setInProcess('')
            setPlan(null)
            action.clear()
          }}
          maxLength={40}
          disabled={action.busy}
          required
        />
        {inProgress && (
          <>
            <p>
              {plan.source_order_number} is in progress at {plan.current_stage} on{' '}
              {plan.retained_lock?.resource_id} until hour {plan.retained_lock?.locked_until_hour}.
              The in-process lot keeps that lock. The remaining units become queued lots at the same
              stage.
            </p>
            <label htmlFor="lot-split-in-process">In-process quantity</label>
            <input
              id="lot-split-in-process"
              type="number"
              inputMode="numeric"
              min={1}
              max={max}
              step={1}
              value={inProcess}
              onChange={(event) => {
                setInProcess(event.target.value)
                setPlan((current) =>
                  current
                    ? { ...current, replacement_lots: undefined, preview_token: undefined }
                    : current,
                )
                action.clear()
              }}
              disabled={action.busy}
              required
            />
          </>
        )}
        <button disabled={action.busy || !number.trim() || (inProgress && !quantityValid)}>
          Preview lot split
        </button>
      </form>
      <Feedback busy={action.busy} error={action.error}>
        {plan?.actor_id && <p>Applied by {plan.actor_id}.</p>}
      </Feedback>
      {plan && lots && (
        <>
          <p>
            {plan.source_order_number} has {plan.quantity} units in{' '}
            {plan.previous_lots?.length ?? 0} current{' '}
            {plan.previous_lots?.length === 1 ? 'lot' : 'lots'}.
          </p>
          <h3>Replacement lots</h3>
          <ul>
            {lots.map((lot) => (
              <li key={lot.wo_number}>
                {lot.wo_number} ({lot.quantity} units)
                {inProgress &&
                  (lot.keeps_lock
                    ? ` - in process, keeps the lock on ${plan.retained_lock?.resource_id}`
                    : ' - queued')}
              </li>
            ))}
          </ul>
          {!plan.actor_id && plan.preview_token && (
            <button disabled={action.busy} onClick={() => void submit(plan.preview_token)}>
              Apply lot split
            </button>
          )}
        </>
      )}
    </section>
  )
}

const handlingFields = [
  ['loading_minutes', 'Loading'],
  ['unloading_minutes', 'Unloading'],
] as const
type HandlingField = (typeof handlingFields)[number][0]
type Transfer = { plant: string; hours: number } & Partial<Record<HandlingField, number>>
type TransferDraft = { plant: string; hours: string } & Partial<Record<HandlingField, string>>
type TransferPlan = {
  wo_number: string
  plant: string
  remaining_route: string[]
  plants: string[]
  current_transfers: Record<string, Transfer>
  proposed_transfers?: Record<string, Transfer>
  preview_token?: string
  actor_id?: string
  recommendation_available?: boolean
  recommended?: boolean
}

function WorkOrderTransfers() {
  const path = '/api/admin/work-order-transfers'
  const action = useAction<TransferPlan>()
  const [number, setNumber] = useState('')
  const [plan, setPlan] = useState<TransferPlan | null>(null)
  const [transfers, setTransfers] = useState<Record<string, TransferDraft>>({})

  function fillTransfers(values: Record<string, Transfer>) {
    setTransfers(
      Object.fromEntries(
        Object.entries(values).map(([stage, transfer]) => [
          stage,
          {
            plant: transfer.plant,
            hours: String(transfer.hours),
            loading_minutes: String(transfer.loading_minutes ?? ''),
            unloading_minutes: String(transfer.unloading_minutes ?? ''),
          },
        ]),
      ),
    )
  }

  async function load() {
    setPlan(null)
    const response = await action.run(() =>
      api<TransferPlan>(`${path}?${new URLSearchParams({ wo_number: number.trim() })}`),
    )
    if (!response) return
    setPlan(response)
    fillTransfers(response.current_transfers)
  }

  function edit(stage: string, changes: Partial<TransferDraft>) {
    setTransfers((previous) => ({
      ...previous,
      [stage]: { ...(previous[stage] ?? { plant: '', hours: '' }), ...changes },
    }))
    action.clear()
  }

  async function submit(previewToken?: string, recommend = false) {
    const proposed = Object.fromEntries(
      Object.entries(transfers)
        .filter(([, value]) => value.plant)
        .map(([stage, value]) => {
          const transfer: Transfer = { plant: value.plant, hours: Number(value.hours) }
          for (const [field] of handlingFields) {
            if (value[field]) transfer[field] = Number(value[field])
          }
          return [stage, transfer]
        }),
    )
    const response = await action.run(() =>
      api<TransferPlan>(
        path,
        jsonRequest('POST', {
          wo_number: number.trim(),
          ...(recommend ? { recommend: true } : { transfers: proposed }),
          preview_token: previewToken,
        }),
      ),
    )
    if (response?.actor_id) {
      const current = response.proposed_transfers ?? {}
      setPlan({
        ...response,
        current_transfers: current,
        recommendation_available: plan?.recommendation_available,
      })
      fillTransfers(current)
    }
  }

  const result = action.result
  return (
    <section aria-labelledby="work-order-transfer-heading">
      <h3 id="work-order-transfer-heading">Cross-plant routes</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void load()
        }}
      >
        <label htmlFor="transfer-order-number">Transfer work order number</label>
        <input
          id="transfer-order-number"
          value={number}
          maxLength={40}
          required
          disabled={action.busy}
          onChange={(event) => {
            setNumber(event.target.value)
            setPlan(null)
            action.clear()
          }}
        />
        <button disabled={action.busy || !number.trim()}>Load route</button>
      </form>
      {plan && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <p>
            {plan.wo_number} is at {plan.plant}. Current stage is {plan.remaining_route[0]}.
          </p>
          {plan.remaining_route.slice(1).map((stage, index) => (
            <fieldset key={stage} disabled={action.busy}>
              <legend>{stage}</legend>
              <label htmlFor={`transfer-plant-${index}`}>Destination for {stage}</label>
              <select
                id={`transfer-plant-${index}`}
                value={transfers[stage]?.plant ?? ''}
                onChange={(event) => edit(stage, { plant: event.target.value })}
              >
                <option value="">Keep prior plant</option>
                {plan.plants.map((plant) => (
                  <option key={plant}>{plant}</option>
                ))}
              </select>
              {transfers[stage]?.plant && (
                <>
                  <label htmlFor={`transfer-hours-${index}`}>Transfer hours before {stage}</label>
                  <input
                    id={`transfer-hours-${index}`}
                    type="number"
                    min="0"
                    max="168"
                    step="any"
                    required
                    value={transfers[stage].hours}
                    onChange={(event) => edit(stage, { hours: event.target.value })}
                  />
                  {handlingFields.map(([field, label]) => (
                    <Fragment key={field}>
                      <label htmlFor={`transfer-${field}-${index}`}>
                        {label} minutes before {stage} (optional)
                      </label>
                      <input
                        id={`transfer-${field}-${index}`}
                        type="number"
                        min="1"
                        max="720"
                        step="1"
                        value={transfers[stage][field] ?? ''}
                        onChange={(event) => edit(stage, { [field]: event.target.value })}
                      />
                    </Fragment>
                  ))}
                </>
              )}
            </fieldset>
          ))}
          <button disabled={action.busy || plan.remaining_route.length < 2}>Preview route</button>
          {plan.recommendation_available && (
            <button
              type="button"
              disabled={action.busy || plan.remaining_route.length < 2}
              onClick={() => void submit(undefined, true)}
            >
              Recommend route
            </button>
          )}
        </form>
      )}
      <Feedback busy={action.busy} error={action.error}>
        {result?.actor_id && <p>Route applied by {result.actor_id}.</p>}
        {result?.proposed_transfers && !result.preview_token && <p>The route is unchanged.</p>}
      </Feedback>
      {result?.preview_token && !result.actor_id && (
        <>
          <h3>Proposed transfers</h3>
          {Object.keys(result.proposed_transfers ?? {}).length ? (
            <ul>
              {Object.entries(result.proposed_transfers ?? {}).map(([stage, transfer]) => (
                <li key={stage}>
                  {stage} at {transfer.plant} after {transfer.hours} transfer hours
                  {transfer.loading_minutes && ` · ${transfer.loading_minutes} min loading`}
                  {transfer.unloading_minutes && ` · ${transfer.unloading_minutes} min unloading`}
                </li>
              ))}
            </ul>
          ) : (
            <p>Clear all future transfers.</p>
          )}
          <button
            disabled={action.busy}
            onClick={() => void submit(result.preview_token, result.recommended)}
          >
            Apply route
          </button>
        </>
      )}
    </section>
  )
}

type TransportResult = {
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

type AdherenceReport = {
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
  return `${Math.abs(minutes)} min ${minutes > 0 ? 'late' : 'early'}`
}

function ExecutionAdherence() {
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
            {report.counts.operations} operations: {report.counts.completed} completed (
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
                  <th scope="col">Resource</th>
                  <th scope="col">State</th>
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
                    <td>{row.state.replace('_', ' ')}</td>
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

function TransportPreview() {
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
                ? `${result.transfer_count} transfers fit the available fleet and docks.`
                : 'No transfers between plants are scheduled.')}
          </p>
        )}
      </Feedback>
      {result && result.trips.length > 0 && (
        <>
          <p>
            Times are in hours from{' '}
            {result.model_hour_zero ? (
              <time dateTime={result.model_hour_zero}>{result.model_hour_zero}</time>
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

type MasterDataResult = {
  applied: boolean
  preview_token?: string
  actor_id?: string
  change_id?: number
  before: object
  after: object
}

function MasterDataChange() {
  const action = useAction<MasterDataResult>()
  const [kind, setKind] = useState('sku_process')
  const [preview, setPreview] = useState<{ payload: object; token: string } | null>(null)
  const [confirmed, setConfirmed] = useState(false)

  function clearPreview() {
    setPreview(null)
    setConfirmed(false)
    action.clear()
  }

  async function previewChange(form: HTMLFormElement) {
    const fields = new FormData(form)
    clearPreview()
    await action.run(async () => {
      const payload: Record<string, unknown> = Object.fromEntries(fields)
      payload.kind = kind
      if (kind === 'sku_process') {
        payload.process_route = String(fields.get('process_route'))
          .split(',')
          .map((stage) => stage.trim())
        try {
          payload.cycle_times_mins = JSON.parse(String(fields.get('cycle_times_mins')))
        } catch {
          throw new Error('Enter cycle times as a JSON object with a number for each stage.')
        }
      }
      const result = await api<MasterDataResult>(
        '/api/admin/master-data-change',
        jsonRequest('POST', payload),
      )
      if (result.preview_token) setPreview({ payload, token: result.preview_token })
      return result
    })
  }

  async function applyChange() {
    if (!preview || !confirmed) return
    const { payload, token } = preview
    setPreview(null)
    setConfirmed(false)
    await action.run(() =>
      api<MasterDataResult>(
        '/api/admin/master-data-change',
        jsonRequest('POST', {
          ...payload,
          preview_token: token,
        }),
      ),
    )
  }

  return (
    <section className="admin-card" aria-labelledby="master-change-heading">
      <h3 id="master-change-heading">Change registered master data</h3>
      <form
        onChange={clearPreview}
        onSubmit={(event) => {
          event.preventDefault()
          void previewChange(event.currentTarget)
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Master data change
            <select value={kind} onChange={(event) => setKind(event.target.value)}>
              <option value="sku_process">Revise SKU process</option>
              <option value="resource_move">Move resource to a different plant or stage</option>
            </select>
          </label>
          {kind === 'sku_process' ? (
            <>
              <p>Close active and released work for the SKU before revising its process.</p>
              <label>
                Registered SKU
                <input name="sku_code" required maxLength={40} />
              </label>
              <label>
                Route stages in order, separated by commas
                <input name="process_route" required />
              </label>
              <label>
                Cycle times in minutes (JSON object)
                <textarea name="cycle_times_mins" required placeholder={'{"Finishing": 2}'} />
              </label>
              <label>
                Sintering recipe ID
                <input name="sintering_recipe_id" maxLength={64} />
              </label>
              <label>
                Continuous debinding recipe ID
                <input name="debinding_recipe_id" maxLength={64} />
              </label>
            </>
          ) : (
            <>
              <p>
                The new resource starts inactive. Import its qualifications and calendar before
                enabling it.
              </p>
              <label>
                Registered resource ID
                <input name="resource_id" required maxLength={80} />
              </label>
              <label>
                New resource ID
                <input name="successor_id" required maxLength={80} />
              </label>
              <label>
                New resource name
                <input name="successor_name" required maxLength={120} />
              </label>
              <label>
                Destination plant
                <input name="plant" required maxLength={32} />
              </label>
              <label>
                Destination stage
                <input name="stage" required maxLength={32} />
              </label>
            </>
          )}
          <label>
            Master data change reason
            <textarea name="reason" required maxLength={500} />
          </label>
          <button type="submit">Preview master data change</button>
        </fieldset>
      </form>
      <Feedback busy={action.busy} error={action.error}>
        {action.result?.applied
          ? `Master data updated by ${action.result.actor_id}. Change #${action.result.change_id}.`
          : preview && 'Master data preview ready.'}
      </Feedback>
      {action.result && (
        <ResultDetails value={{ before: action.result.before, after: action.result.after }} />
      )}
      {preview && (
        <>
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            Confirm this master data change
          </label>
          <button
            type="button"
            disabled={!confirmed || action.busy}
            onClick={() => void applyChange()}
          >
            Apply master data change
          </button>
        </>
      )}
    </section>
  )
}

const ADMIN_GROUPS = [
  {
    id: 'admin-intake',
    title: 'Data intake',
    summary: 'Bring approved factory records in and review rejected rows.',
  },
  {
    id: 'admin-release',
    title: 'Release and verification',
    summary:
      'Check transport capacity, release a plan to ERP or MES, compare plan with actual, export replays.',
  },
  {
    id: 'admin-floor',
    title: 'Shop floor and quality',
    summary:
      'Quality holds, work in progress from receipts, lot splits, cross-plant routes and registered master data.',
  },
  {
    id: 'admin-history',
    title: 'Schedule history',
    summary: 'Retention, archive and permanent expiration of saved schedules.',
  },
] as const

function AdminGroup({
  id,
  children,
}: {
  id: (typeof ADMIN_GROUPS)[number]['id']
  children: ReactNode
}) {
  const group = ADMIN_GROUPS.find((item) => item.id === id)!
  return (
    <section className="admin-group" aria-labelledby={id}>
      <div className="admin-group-heading">
        <h2 id={id}>{group.title}</h2>
        <p>{group.summary}</p>
      </div>
      <div className="admin-grid">{children}</div>
    </section>
  )
}

export default function Admin() {
  const [batchId, setBatchId] = useState('')
  return (
    <main className="admin-page">
      <header>
        <a href="/">Back to planning</a>
        <h1>Factory administration</h1>
        <p className="admin-intro">
          Changes here affect factory records. Each write shows a preview first, needs your
          confirmation and records your administrator account.
        </p>
        <nav className="admin-nav" aria-label="Administration sections">
          <ul>
            {ADMIN_GROUPS.map((group) => (
              <li key={group.id}>
                <a href={`#${group.id}`}>{group.title}</a>
              </li>
            ))}
          </ul>
        </nav>
      </header>
      <AdminGroup id="admin-intake">
        <ImportForm onBatch={setBatchId} />
        <ImportRejections batchId={batchId} setBatchId={setBatchId} />
      </AdminGroup>
      <AdminGroup id="admin-release">
        <TransportPreview />
        <ScheduleDispatch />
        <ExecutionAdherence />
        <section className="admin-card" aria-labelledby="replay-export-heading">
          <h3 id="replay-export-heading">Export scenario replay</h3>
          <p>
            Download the saved factory inputs and result fingerprints for verification with the
            original solver.
          </p>
          <form action="/api/admin/schedule-replay-bundle" method="get">
            <label>
              Saved scenario ID
              <input name="schedule_id" required maxLength={128} pattern="[A-Za-z0-9_\\-]+" />
            </label>
            <button type="submit">Download replay bundle</button>
          </form>
        </section>
      </AdminGroup>
      <AdminGroup id="admin-floor">
        <QualityInspections />
        <ExecutionWip />
        <WorkOrderLotSplit />
        <WorkOrderTransfers />
        <MasterDataChange />
      </AdminGroup>
      <AdminGroup id="admin-history">
        <ScheduleRetention />
        <ScheduleArchive />
        <ScheduleExpiration />
      </AdminGroup>
    </main>
  )
}
