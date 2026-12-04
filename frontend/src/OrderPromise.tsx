import { useState } from 'react'
import { CircleCheck, Info, TriangleAlert } from 'lucide-react'
import { api, fmt } from './api'
import type { OrderPromiseResponse } from './types'
import './PlanningTools.css'

/** Quote a prospective order: when IndoFlow would plan it to finish, and whom it would delay. */
export function OrderPromise({ skus, plants }: { skus: string[]; plants: string[] }) {
  const [sku, setSku] = useState('')
  const [quantity, setQuantity] = useState('')
  const [priority, setPriority] = useState('3')
  const [due, setDue] = useState('')
  const [plant, setPlant] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [quote, setQuote] = useState<OrderPromiseResponse | null>(null)

  const valid =
    sku.trim() !== '' &&
    Number.isInteger(Number(quantity)) &&
    Number(quantity) >= 1 &&
    Number(due) > 0

  async function submit() {
    setBusy(true)
    setError('')
    setQuote(null)
    try {
      setQuote(
        await api<OrderPromiseResponse>('/api/schedule/promise', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            sku_code: sku.trim(),
            quantity: Number(quantity),
            priority: Number(priority),
            requested_due_hours: Number(due),
            ...(plant ? { plant } : {}),
          }),
        }),
      )
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not quote the order')
    } finally {
      setBusy(false)
    }
  }

  const existing = quote?.existing_orders
  return (
    <section className="panel planning-tool" aria-labelledby="order-promise-heading">
      <div className="panel-heading">
        <div>
          <h2 id="order-promise-heading">Quote a new order</h2>
          <p>
            Plans a prospective order with today&apos;s work to show when it would finish and which
            orders it would push later. Nothing is saved.
          </p>
        </div>
      </div>
      <form
        className="planning-form"
        onSubmit={(event) => {
          event.preventDefault()
          if (valid) void submit()
        }}
      >
        <div className="planning-field">
          <label htmlFor="order-promise-sku">SKU</label>
          <input
            id="order-promise-sku"
            list="order-promise-skus"
            value={sku}
            onChange={(event) => setSku(event.target.value)}
            required
          />
          <datalist id="order-promise-skus">
            {skus.map((code) => (
              <option key={code} value={code} />
            ))}
          </datalist>
        </div>
        <div className="planning-field">
          <label htmlFor="order-promise-quantity">Quantity</label>
          <input
            id="order-promise-quantity"
            inputMode="numeric"
            value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
            required
          />
        </div>
        <div className="planning-field">
          <label htmlFor="order-promise-priority">Priority</label>
          <select
            id="order-promise-priority"
            value={priority}
            onChange={(event) => setPriority(event.target.value)}
          >
            {[1, 2, 3, 4, 5].map((value) => (
              <option key={value} value={value}>
                {value}
                {value === 5 ? ' (highest)' : value === 1 ? ' (lowest)' : ''}
              </option>
            ))}
          </select>
        </div>
        <div className="planning-field">
          <label htmlFor="order-promise-due">Requested due (model hours)</label>
          <input
            id="order-promise-due"
            inputMode="decimal"
            value={due}
            onChange={(event) => setDue(event.target.value)}
            required
          />
        </div>
        <div className="planning-field">
          <label htmlFor="order-promise-plant">Starting plant</label>
          <select
            id="order-promise-plant"
            value={plant}
            onChange={(event) => setPlant(event.target.value)}
          >
            <option value="">Automatic</option>
            {plants.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>
        <button className="primary-button" disabled={busy || !valid}>
          {busy ? 'Planning the order…' : 'Quote order'}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {quote && existing && (
        <div className="planning-result" role="status">
          <p className={quote.on_time ? 'quote-verdict on-time' : 'quote-verdict late'}>
            {quote.on_time ? (
              <CircleCheck size={18} aria-hidden="true" />
            ) : (
              <TriangleAlert size={18} aria-hidden="true" />
            )}
            {quote.on_time
              ? `Planned to finish at hour ${fmt(quote.planned_completion_hours)}, on time for hour ${fmt(quote.requested_due_hours)}.`
              : `Planned to finish at hour ${fmt(quote.planned_completion_hours)}, ${fmt(quote.late_by_hours)} h after the requested hour ${fmt(quote.requested_due_hours)}.`}
          </p>
          {quote.lots.length > 1 && (
            <p className="planning-note">
              <Info size={15} aria-hidden="true" /> The order exceeds the largest qualified furnace
              or vessel load, so it is planned as {quote.lots.length} lots of{' '}
              {quote.lots.join(', ')} parts. It finishes when the last lot does.
            </p>
          )}
          <dl className="planning-facts">
            <div>
              <dt>Existing late orders</dt>
              <dd>
                {existing.late_before} → {existing.late_after}
                {existing.newly_late > 0 && ` (${existing.newly_late} newly late)`}
              </dd>
            </div>
            <div>
              <dt>Priority-weighted late hours (existing orders)</dt>
              <dd>
                {fmt(existing.weighted_lateness_before)} → {fmt(existing.weighted_lateness_after)}
              </dd>
            </div>
            <div>
              <dt>Existing orders finishing later</dt>
              <dd>{existing.delayed_count}</dd>
            </div>
          </dl>
          {existing.delayed.length > 0 && (
            <div
              className="planning-table"
              role="region"
              aria-label="Orders delayed by the quote"
              tabIndex={0}
            >
              <table>
                <caption className="sr-only">
                  Existing orders that finish later with the quoted order
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Order</th>
                    <th scope="col">Priority</th>
                    <th scope="col">Due</th>
                    <th scope="col">Finish before → after</th>
                    <th scope="col">Later by</th>
                  </tr>
                </thead>
                <tbody>
                  {existing.delayed.map((row) => (
                    <tr key={row.work_order_id}>
                      <th scope="row">{row.wo_number}</th>
                      <td>{row.priority}</td>
                      <td>{fmt(row.due_date_hours)}h</td>
                      <td>
                        {fmt(row.before_completion_hours)}h → {fmt(row.after_completion_hours)}h
                      </td>
                      <td>
                        {fmt(row.delay_hours)} h{row.becomes_late ? ' · becomes late' : ''}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {quote.search_noise_possible && (
            <p className="planning-note">
              <Info size={15} aria-hidden="true" /> Both plans come from time-limited searches that
              were not proven optimal. Small changes to other orders can come from the search, not
              from the new order.
            </p>
          )}
          <p className="planning-note">
            Model hours from the planning start · {quote.method} ·{' '}
            {quote.validation_passed ? 'independent checks passed' : 'checks not recorded'}
            {quote.dataset_type === 'synthetic' ? ' · synthetic demo data' : ''}. A planner confirms
            any promise to a customer.
          </p>
        </div>
      )}
    </section>
  )
}
