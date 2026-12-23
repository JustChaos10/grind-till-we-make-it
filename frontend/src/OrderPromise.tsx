import { useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight, Info } from 'lucide-react'
import { api, ApiError } from './api'
import { hourNumber, hours, atHour, measureNames, plural, solverStatusLabel } from './format'
import { OrderImpactTable } from './OrderImpact'
import { SolveProgress, Tile } from './ui'
import type { OrderPromiseResponse, ScheduledOperation, WorkOrder } from './types'
import './OrderPromise.css'

/** The API also returns these two; older servers leave them out. */
type DateCheck = OrderPromiseResponse & {
  limitations?: string[]
  operations?: ScheduledOperation[]
}
type FieldName = 'sku_code' | 'quantity' | 'priority' | 'requested_due_hours' | 'plant'
type FieldErrors = Partial<Record<FieldName, string>>

const fieldNames: FieldName[] = ['sku_code', 'quantity', 'priority', 'requested_due_hours', 'plant']
const isFieldName = (value: unknown): value is FieldName => fieldNames.includes(value as FieldName)

/** Put a rejected input next to its field; anything else is an answer about the whole order. */
function readFailure(failure: unknown, sku: string): { fields: FieldErrors; message: string } {
  const message = failure instanceof Error ? failure.message : 'The date could not be checked.'
  if (failure instanceof ApiError && Array.isArray(failure.detail)) {
    const fields: FieldErrors = {}
    const others: string[] = []
    for (const entry of failure.detail) {
      const name: FieldName | undefined = Array.isArray(entry?.loc)
        ? entry.loc.find(isFieldName)
        : undefined
      const text = typeof entry?.msg === 'string' ? entry.msg : 'Check this value.'
      if (name) fields[name] = text
      else others.push(text)
    }
    return { fields, message: others.join(' ') }
  }
  if (message.startsWith('Unknown sku_code'))
    return {
      fields: { sku_code: `The factory data has no part number ${sku}. Choose one from the list.` },
      message: '',
    }
  const choices =
    /^(?:Choose the plant for .+?|.+ cannot run its whole route at .+?Plants that can): (.+)$/
      .exec(message)?.[1]
      .replaceAll(', ', ' or ')
  if (choices)
    return { fields: { plant: `This part can run at ${choices}. Choose it here.` }, message: '' }
  return { fields: {}, message }
}

function Field({
  id,
  label,
  help,
  error,
  children,
}: {
  id: string
  label: string
  help?: string
  error?: string
  children: ReactNode
}) {
  return (
    <div className="lab-field">
      <label htmlFor={id}>{label}</label>
      {children}
      {error ? (
        <p className="field-error" id={`${id}-note`}>
          {error}
        </p>
      ) : (
        help && (
          <p className="field-help" id={`${id}-note`}>
            {help}
          </p>
        )
      )}
    </div>
  )
}

/** Can a new order be finished in time, and what would that cost the orders already planned? */
export function OrderPromise({
  orders,
  plants,
  disabled = false,
  dataRevision = null,
  onSolving,
}: {
  orders: WorkOrder[]
  plants: string[]
  /** Another plan search is running. */
  disabled?: boolean
  /** Changes whenever the factory data is refreshed. */
  dataRevision?: unknown
  onSolving?: (running: boolean) => void
}) {
  const [sku, setSku] = useState('')
  const [quantity, setQuantity] = useState('')
  const [priority, setPriority] = useState('3')
  const [due, setDue] = useState('')
  const [plant, setPlant] = useState('')
  const [attempted, setAttempted] = useState(false)
  const [running, setRunning] = useState('')
  /** Fields the server refused, and the inputs it refused them for. */
  const [rejected, setRejected] = useState<{ fields: FieldErrors; body: string } | null>(null)
  const [failure, setFailure] = useState('')
  const [announcement, setAnnouncement] = useState('')
  const [check, setCheck] = useState<{
    result: DateCheck
    body: string
    revision: unknown
  } | null>(null)

  const skus = [...new Set(orders.map((order) => order.sku_code))].sort()
  const count = Number(quantity)
  const dueHour = Number(due)
  const problems: FieldErrors = {
    ...(!sku.trim() && { sku_code: 'Enter a part number.' }),
    ...(!(Number.isInteger(count) && count >= 1 && count <= 1_000_000) && {
      quantity: 'Enter a whole number from 1 to 1,000,000.',
    }),
    ...(!(dueHour > 0 && dueHour <= 1000) && {
      requested_due_hours: 'Enter an hour above 0, up to 1,000.',
    }),
  }
  const body = JSON.stringify({
    sku_code: sku.trim(),
    quantity: count,
    priority: Number(priority),
    requested_due_hours: dueHour,
    ...(plant ? { plant } : {}),
  })
  const errors: FieldErrors = {
    ...(attempted ? problems : {}),
    ...(rejected?.body === body ? rejected.fields : {}),
  }
  const days = hourNumber(dueHour / 24)
  const noteId = (id: string, field: FieldName, hasHelp = false) => ({
    'aria-invalid': Boolean(errors[field]),
    'aria-describedby': errors[field] || hasHelp ? `${id}-note` : undefined,
  })

  async function submit(form: HTMLFormElement) {
    setAttempted(true)
    const invalid = fieldNames.find((name) => problems[name])
    if (invalid) {
      form.querySelector<HTMLElement>(`[name="${invalid}"]`)?.focus()
      return
    }
    setRunning(`${count.toLocaleString()} of ${sku.trim()} by hour ${hourNumber(dueHour)}`)
    setAnnouncement('Checking the date.')
    setFailure('')
    setRejected(null)
    onSolving?.(true)
    try {
      const result = await api<DateCheck>('/api/schedule/promise', { method: 'POST', body })
      setCheck({ result, body, revision: dataRevision })
      setAnnouncement('Date check complete. The result is below.')
    } catch (error) {
      const { fields, message } = readFailure(error, sku.trim())
      setRejected({ fields, body })
      setFailure(message)
      setAnnouncement(message ? '' : 'The check did not run. Correct the marked field.')
    } finally {
      setRunning('')
      onSolving?.(false)
    }
  }

  return (
    <>
      <section className="panel" aria-labelledby="order-promise-heading">
        <div className="panel-heading">
          <div>
            <h2 id="order-promise-heading">Can we promise this date?</h2>
            <p>
              A planning check against the orders already open. It is not a price quote or a promise
              to a customer.
            </p>
          </div>
        </div>
        <form
          className="date-form"
          noValidate
          onSubmit={(event) => {
            event.preventDefault()
            if (!disabled && !running) void submit(event.currentTarget)
          }}
        >
          <Field id="order-promise-sku" label="Part number" error={errors.sku_code}>
            <input
              id="order-promise-sku"
              name="sku_code"
              className="lab-input"
              list="order-promise-skus"
              autoComplete="off"
              placeholder={skus[0] && `For example ${skus[0]}`}
              value={sku}
              onChange={(event) => setSku(event.target.value)}
              required
              {...noteId('order-promise-sku', 'sku_code')}
            />
            <datalist id="order-promise-skus">
              {skus.map((code) => (
                <option key={code} value={code} />
              ))}
            </datalist>
          </Field>
          <Field id="order-promise-quantity" label="Quantity" error={errors.quantity}>
            <input
              id="order-promise-quantity"
              name="quantity"
              className="lab-input"
              inputMode="numeric"
              autoComplete="off"
              value={quantity}
              onChange={(event) => setQuantity(event.target.value)}
              required
              {...noteId('order-promise-quantity', 'quantity')}
            />
          </Field>
          <Field id="order-promise-priority" label="Priority" error={errors.priority}>
            <div className="select-wrap">
              <select
                id="order-promise-priority"
                name="priority"
                value={priority}
                onChange={(event) => setPriority(event.target.value)}
                {...noteId('order-promise-priority', 'priority')}
              >
                {[1, 2, 3, 4, 5].map((value) => (
                  <option key={value} value={value}>
                    {value}
                    {value === 5 ? ' (highest)' : value === 1 ? ' (lowest)' : ''}
                  </option>
                ))}
              </select>
              <ChevronDown size={15} aria-hidden="true" />
            </div>
          </Field>
          <Field
            id="order-promise-due"
            label="Needed by hour"
            help={
              due && !problems.requested_due_hours
                ? `${days} ${days === '1' ? 'day' : 'days'} after the plan starts`
                : 'Hours after the plan starts'
            }
            error={errors.requested_due_hours}
          >
            <input
              id="order-promise-due"
              name="requested_due_hours"
              className="lab-input"
              inputMode="decimal"
              autoComplete="off"
              value={due}
              onChange={(event) => setDue(event.target.value)}
              required
              {...noteId('order-promise-due', 'requested_due_hours', true)}
            />
          </Field>
          <Field id="order-promise-plant" label="Starting plant" error={errors.plant}>
            <div className="select-wrap">
              <select
                id="order-promise-plant"
                name="plant"
                value={plant}
                onChange={(event) => setPlant(event.target.value)}
                {...noteId('order-promise-plant', 'plant')}
              >
                <option value="">Automatic</option>
                {plants.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
              <ChevronDown size={15} aria-hidden="true" />
            </div>
          </Field>
          <button className="primary-button" disabled={disabled || Boolean(running)}>
            {running ? 'Checking…' : 'Check date'}
          </button>
        </form>
      </section>
      <p className="sr-only" role="status" aria-label="Date check status">
        {announcement}
      </p>
      {running && (
        <SolveProgress title={`Checking ${running}`}>
          IndoFlow plans the open orders twice, without and with this one, and compares the two.
        </SolveProgress>
      )}
      {failure && !running && (
        <section className="panel lab-failure" role="alert">
          <h2>
            {/cannot plan this order|No single plant/.test(failure)
              ? 'This order cannot be planned'
              : 'The check did not finish'}
          </h2>
          <p>{failure}</p>
          {check && <p>The result below is from the previous check.</p>}
        </section>
      )}
      {check ? (
        <DateResult
          result={check.result}
          orders={orders}
          dimmed={Boolean(running)}
          warning={
            running
              ? ''
              : check.revision !== dataRevision
                ? 'Factory data was refreshed since this check. Check the date again.'
                : check.body !== body
                  ? 'Inputs changed since this check'
                  : ''
          }
        />
      ) : (
        !running &&
        !failure && (
          <p className="lab-empty">
            You will see when the order would finish, and which open orders it would push later.
          </p>
        )
      )}
    </>
  )
}

function DateResult({
  result,
  orders,
  dimmed,
  warning,
}: {
  result: DateCheck
  orders: WorkOrder[]
  dimmed: boolean
  warning: string
}) {
  const existing = result.existing_orders
  const margin = Math.abs(result.requested_due_hours - result.planned_completion_hours)
  // Not in the response, but it follows from the three counts that are.
  const recovered = existing.late_before + existing.newly_late - existing.late_after
  const weightedChange = existing.weighted_lateness_after - existing.weighted_lateness_before
  const largest = existing.delayed.reduce<(typeof existing.delayed)[number] | null>(
    (top, row) => (!top || row.delay_hours > top.delay_hours ? row : top),
    null,
  )
  const plantOf = new Map(orders.map((order) => [order.id, order.plant]))
  const listed = existing.delayed.length
  const stillLate = existing.delayed.filter(
    (row) => !row.becomes_late && row.after_completion_hours > row.due_date_hours,
  ).length
  // The checked order runs at one plant, so moves at another plant need an explanation.
  const elsewhere = existing.delayed.flatMap((row) => {
    const plant = plantOf.get(row.work_order_id)
    return plant && plant !== result.plant ? [plant] : []
  })
  const noise =
    (elsewhere.length > 0 || result.search_noise_possible) &&
    (elsewhere.length > 0
      ? `${elsewhere.length} of these ${elsewhere.length === 1 ? 'is' : 'are'} at ${[...new Set(elsewhere)].sort().join(' and ')}, where this order would not run. `
      : '') +
      (result.search_noise_possible
        ? 'The two plans come from separate searches that stopped before proving a best plan, so some moves can come from the search, not from this order.'
        : 'Each plan is searched separately, so some moves can come from the search.')
  const operations = Array.isArray(result.operations) ? result.operations : []
  const limitations = Array.isArray(result.limitations) ? result.limitations : []
  return (
    <section
      className={dimmed ? 'lab-result dimmed' : 'lab-result'}
      aria-labelledby="date-check-verdict"
    >
      <div className="lab-asked">
        <span>
          {dimmed && 'Previous check: '}
          {result.quantity.toLocaleString()} of {result.sku_code} · Priority {result.priority} ·
          Needed by {atHour(result.requested_due_hours)} · {result.plant}
        </span>
        <span className="lab-stale" role="status">
          {warning}
        </span>
      </div>
      <h2 className="lab-verdict" id="date-check-verdict">
        {result.on_time ? 'Yes.' : 'No.'} {result.quantity.toLocaleString()} of {result.sku_code}{' '}
        would finish at {atHour(result.planned_completion_hours)},{' '}
        {margin < 1e-6
          ? 'exactly when it is needed'
          : `${hours(margin)} ${result.on_time ? 'before' : 'after'} it is needed`}
        .
      </h2>
      <p className="lab-cost">
        {existing.newly_late > 0
          ? `The cost: ${plural(existing.newly_late, 'open order')} would become late.`
          : existing.delayed_count > 0
            ? `No open order would become late, but ${existing.delayed_count} would finish later.`
            : 'No open order would finish later.'}
      </p>
      {result.lots.length > 1 && (
        <p className="lab-note">
          The order is larger than one furnace or vessel load, so it is planned as{' '}
          {lotSummary(result.lots)}. It finishes when the last lot does.
        </p>
      )}
      <div className="tile-row">
        <Tile
          label="Open orders that are late"
          from={existing.late_before}
          value={existing.late_after}
          note={`${existing.newly_late} newly late, ${recovered} no longer late`}
          tone={toneOf(existing.late_after - existing.late_before)}
        />
        <Tile
          label={measureNames.weighted_tardiness_hours}
          from={hourNumber(existing.weighted_lateness_before)}
          value={hourNumber(existing.weighted_lateness_after)}
          unit="h"
          note={
            <>
              {Math.abs(weightedChange) < 1e-6
                ? 'No change'
                : `${hours(Math.abs(weightedChange))} ${weightedChange > 0 ? 'more' : 'less'}`}
              <span className="tile-extra">Late hours times order priority</span>
            </>
          }
          tone={toneOf(weightedChange)}
        />
        <Tile
          label="Open orders that finish later"
          value={existing.delayed_count}
          note={
            largest &&
            listed === existing.delayed_count && (
              <>
                Largest delay {hours(largest.delay_hours)},{' '}
                <span className="nowrap">{largest.wo_number}</span>
              </>
            )
          }
        />
      </div>
      {listed > 0 && (
        <section className="panel" aria-labelledby="date-check-orders">
          <div className="panel-heading">
            <div>
              <h3 id="date-check-orders">Open orders that would finish later</h3>
              <p>
                {existing.newly_late} newly late, {stillLate} still late,{' '}
                {listed - existing.delayed.filter((row) => row.becomes_late).length - stillLate}{' '}
                still on time.
                {listed < existing.delayed_count &&
                  ` The list shows ${listed} of ${existing.delayed_count}.`}
              </p>
            </div>
          </div>
          {noise && (
            <p className="lab-note">
              <Info size={16} aria-hidden="true" />
              <span>{noise}</span>
            </p>
          )}
          <OrderImpactTable
            label="Orders delayed by this order"
            caption="Open orders that finish later if this order is added"
            laterOnly
            rows={existing.delayed.map((row) => ({
              id: row.work_order_id,
              order: row.wo_number,
              plant: plantOf.get(row.work_order_id),
              priority: row.priority,
              due: row.due_date_hours,
              before: row.before_completion_hours,
              after: row.after_completion_hours,
              lateBefore: !row.becomes_late && row.after_completion_hours > row.due_date_hours,
              lateAfter: row.after_completion_hours > row.due_date_hours,
            }))}
          />
        </section>
      )}
      {((noise && listed === 0) || result.reproducible != null) && (
        <p className="lab-note">
          <Info size={16} aria-hidden="true" />
          <span>
            {listed === 0 && noise && `${noise} `}
            {result.reproducible === true &&
              'The same inputs and factory data give the same answer again.'}
            {result.reproducible === false &&
              'Checking the same inputs again can give a slightly different answer.'}
          </span>
        </p>
      )}
      <div className="lab-disclosures">
        {operations.length > 0 && (
          <details className="disclosure">
            <summary>
              <ChevronRight size={16} aria-hidden="true" /> How this order would run
            </summary>
            <div className="data-table-wrap">
              <table className="data-table lab-details-table">
                <caption className="sr-only">Planned steps of the checked order</caption>
                <thead>
                  <tr>
                    {result.lots.length > 1 && <th scope="col">Lot</th>}
                    <th scope="col">Step</th>
                    <th scope="col">Machine</th>
                    <th scope="col" className="numeric">
                      Start hour
                    </th>
                    <th scope="col" className="numeric">
                      End hour
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {operations.map((step) => (
                    <tr key={`${step.work_order_id}-${step.stage}`}>
                      {result.lots.length > 1 && <td>{step.wo_number.replace(/^QUOTE-/, '')}</td>}
                      <th scope="row">{step.stage}</th>
                      <td>{step.resource_name}</td>
                      <td className="numeric">{hourNumber(step.start_hour)}</td>
                      <td className="numeric">{hourNumber(step.end_hour)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
        <details className="disclosure">
          <summary>
            <ChevronRight size={16} aria-hidden="true" /> What this check covers
          </summary>
          <ul className="lab-facts">
            <li>Plan with this order: {solverStatusLabel(result.method).toLowerCase()}.</li>
            <li>
              {result.validation_passed
                ? 'A separate check confirmed that the plan follows the modeled machine, sequence and calendar rules.'
                : 'No separate check of the plan was recorded.'}
            </li>
            <li>
              The measures above count the orders that were already open, not the checked order.
              Orders on hold are not planned or counted.
            </li>
            <li>Hours are counted from the start of the plan. Nothing is saved.</li>
            {result.dataset_type === 'synthetic' && <li>Based on synthetic demo data.</li>}
            {limitations.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </details>
      </div>
    </section>
  )
}

/** "2 lots of 200 parts", or "3 lots: 2 of 200 and 1 of 50 parts". */
function lotSummary(lots: number[]) {
  const sizes = [...new Set(lots)]
  const size = (value: number) => value.toLocaleString()
  return sizes.length === 1
    ? `${lots.length} lots of ${size(sizes[0])} parts`
    : `${lots.length} lots: ${sizes
        .map((value) => `${lots.filter((lot) => lot === value).length} of ${size(value)}`)
        .join(' and ')} parts`
}

/** One more order cannot help the others, so a lower figure comes from the search and stays plain. */
const toneOf = (change: number) => (change > 1e-6 ? 'worse' : undefined)
