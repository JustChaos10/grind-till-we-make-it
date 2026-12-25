import { Fragment, useState } from 'react'
import { api } from './api'
import { jsonRequest, useAction, Feedback, ResultDetails } from './AdminShared'
import { plural } from './format'
import { inWords } from './labels'
import { ObservedTimestamp } from './PlanningClock'

export type InspectionHistory = {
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

export function QualityInspections() {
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
            {history.wo_number} · {history.stage} · {inWords(history.status)}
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
                  <ObservedTimestamp value={item.transfer.receipt.arrived_at} />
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
            <button className="primary-button" disabled={!code}>
              Approve quality release
            </button>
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
                Transfer approved on <ObservedTimestamp value={pending.released_at} />.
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
            <button
              className="primary-button"
              disabled={!receiptReference.trim() || !arrival.trim()}
            >
              Confirm transfer arrival
            </button>
          </fieldset>
        </form>
      )}
    </section>
  )
}

export type WipState = {
  status: string
  current_stage: string
  locked_resource_id: string | null
  locked_until_hour: number
  plant: string | null
  stage_transfers: Record<string, Transfer> | null
}

export type ExecutionWipPlan = {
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
  const plant = state.plant ? ` in ${state.plant}` : ''
  const move = state.stage_transfers?.[state.current_stage]
  const pending = move ? `, move to ${move.plant} pending` : ''
  const lock = state.locked_resource_id
    ? `, locked on ${state.locked_resource_id} until hour ${state.locked_until_hour}`
    : ''
  return `${state.status.toLowerCase().replace('_', ' ')} at ${state.current_stage}${plant}${pending}${lock}`
}

export function ExecutionWip() {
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
            <button
              className="primary-button"
              disabled={action.busy}
              onClick={() => void submit(plan.preview_token)}
            >
              Apply work-in-progress update
            </button>
          )}
        </>
      )}
    </section>
  )
}

export type LotSplitPlan = {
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

export function WorkOrderLotSplit() {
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
            {plan.source_order_number} {plan.actor_id ? 'had' : 'has'}{' '}
            {plural(plan.quantity, 'unit')} in {plural(plan.previous_lots?.length ?? 0, 'lot')}
            {plan.actor_id ? ' before the split' : ' now'}.
          </p>
          <h4>Replacement lots</h4>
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
            <button
              className="primary-button"
              disabled={action.busy}
              onClick={() => void submit(plan.preview_token)}
            >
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
export type HandlingField = (typeof handlingFields)[number][0]
export type Transfer = { plant: string; hours: number } & Partial<Record<HandlingField, number>>
export type TransferDraft = { plant: string; hours: string } & Partial<
  Record<HandlingField, string>
>
export type TransferPlan = {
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

export function WorkOrderTransfers() {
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
          <h4>Proposed transfers</h4>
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
            className="primary-button"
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

export type MasterDataResult = {
  applied: boolean
  preview_token?: string
  actor_id?: string
  change_id?: number
  before: object
  after: object
}

const fieldNames: Record<string, string> = {
  id: 'Machine ID',
  cycle_times_mins: 'Cycle times (minutes)',
  sintering_recipe_id: 'Sintering recipe',
  debinding_recipe_id: 'Debinding recipe',
}
const fieldValue = (value: unknown): string =>
  value == null || value === '' || (Array.isArray(value) && !value.length)
    ? '—'
    : Array.isArray(value)
      ? value.join(' → ')
      : typeof value === 'object'
        ? Object.entries(value)
            .map(([key, item]) => `${key} ${String(item)}`)
            .join(', ')
        : typeof value === 'boolean'
          ? value
            ? 'Yes'
            : 'No'
          : /^[A-Z]+(_[A-Z]+)*$/.test(String(value))
            ? inWords(String(value))
            : String(value)

/** Only the fields that differ; the full records stay under Result details. */
function ChangedFields({ before, after }: Pick<MasterDataResult, 'before' | 'after'>) {
  const old = before as Record<string, unknown>
  const next = after as Record<string, unknown>
  const changed = Object.keys({ ...old, ...next }).filter(
    (key) => fieldValue(old[key]) !== fieldValue(next[key]),
  )
  if (!changed.length) return <p>No field changes.</p>
  return (
    <div className="admin-table" role="region" aria-label="Changed fields" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th scope="col">Field</th>
            <th scope="col">Before</th>
            <th scope="col">After</th>
          </tr>
        </thead>
        <tbody>
          {changed.map((key) => (
            <tr key={key}>
              <th scope="row">{fieldNames[key] ?? inWords(key)}</th>
              <td>{fieldValue(old[key])}</td>
              <td>{fieldValue(next[key])}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function MasterDataChange() {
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
        <>
          <ChangedFields before={action.result.before} after={action.result.after} />
          <ResultDetails value={{ before: action.result.before, after: action.result.after }} />
        </>
      )}
      {preview && (
        <>
          <label className="admin-confirm">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            Confirm this master data change
          </label>
          <button
            className="primary-button"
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
