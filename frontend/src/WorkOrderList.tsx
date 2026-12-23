import { Fragment, useState } from 'react'
import { ChevronRight, Search } from 'lucide-react'
import { fmt } from './api'
import { LoadState, Pager } from './DataPage'
import { atHour, hourNumber, hours } from './format'
import { inWords } from './labels'
import { ObservedTimestamp } from './PlanningClock'
import { StageQueueHistory } from './StageQueueHistory'
import { Chip } from './ui'
import { isPage, useLoaded, type Page } from './useLoaded'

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

function OrderFacts({ order }: { order: Order }) {
  const transfers = Object.entries(order.stage_transfers ?? {})
  return (
    <>
      <dl className="data-facts">
        <div>
          <dt>Route</dt>
          <dd>{order.route_stages.join(' → ')}</dd>
        </div>
        {transfers.length > 0 && (
          <div>
            <dt>Moves between plants</dt>
            {transfers.map(([stage, transfer]) => (
              <dd key={stage}>
                To {transfer.plant} before {stage}, {hours(transfer.hours)}
                {transfer.loading_minutes && `, ${transfer.loading_minutes} min loading`}
                {transfer.unloading_minutes && `, ${transfer.unloading_minutes} min unloading`}
              </dd>
            ))}
          </div>
        )}
        <div>
          <dt>Entered the current queue</dt>
          <dd>
            {order.queue_entered_at ? (
              <ObservedTimestamp value={order.queue_entered_at} />
            ) : (
              'Not recorded'
            )}
          </dd>
        </div>
        {order.latest_quality_release && (
          <div>
            <dt>Last quality release</dt>
            <dd>
              {order.latest_quality_release.code},{' '}
              <ObservedTimestamp value={order.latest_quality_release.released_at} />. Order then{' '}
              {inWords(order.latest_quality_release.resulting_status).toLowerCase()}.
            </dd>
          </div>
        )}
        {order.source_order_number && (
          <div>
            <dt>Split from ERP order</dt>
            <dd>{order.source_order_number}</dd>
          </div>
        )}
      </dl>
      <StageQueueHistory orderId={order.id} />
    </>
  )
}

export function WorkOrderList({ active, refreshKey }: { active: boolean; refreshKey?: number }) {
  const [search, setSearch] = useState('')
  const [request, setRequest] = useState({ offset: 0, query: '' })
  const [openId, setOpenId] = useState('')
  const params = new URLSearchParams({ offset: String(request.offset), limit: '50' })
  if (request.query) params.set('query', request.query)
  const { data, busy, error, reload } = useLoaded<Page<Order>>(
    active ? `/api/work-orders?${params}` : null,
    isPage,
    refreshKey,
  )

  return (
    <section className="panel" aria-labelledby="orders-heading">
      <div className="panel-heading data-heading">
        <div>
          <h2 id="orders-heading">Work orders</h2>
          <p>Every order on record, in any status. Hours count from the plan start (hour 0).</p>
        </div>
        <form
          className="data-search"
          role="search"
          onSubmit={(event) => {
            event.preventDefault()
            setRequest({ offset: 0, query: search.trim() })
          }}
        >
          <label htmlFor="order-search">Order number or SKU</label>
          <div>
            <input
              id="order-search"
              type="search"
              maxLength={128}
              value={search}
              onChange={(event) => {
                setSearch(event.target.value)
                // Emptying the field brings the whole list back.
                if (!event.target.value) setRequest({ offset: 0, query: '' })
              }}
            />
            <button className="secondary-button" type="submit" disabled={busy}>
              <Search size={15} aria-hidden="true" />
              Search
            </button>
          </div>
        </form>
      </div>
      <LoadState
        busy={busy}
        error={error}
        loaded={data !== null}
        what="work orders"
        onRetry={reload}
      />
      {data?.total === 0 && (
        <p className="data-empty" role="status">
          {request.query
            ? `No work order matches “${request.query}”.`
            : 'No work orders are loaded. An administrator can import them from the ERP.'}
        </p>
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="data-table-wrap page-table">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Order</th>
                  <th scope="col">Part (SKU)</th>
                  <th scope="col">Now at</th>
                  <th scope="col">Status</th>
                  <th scope="col">Plant</th>
                  <th scope="col" className="numeric">
                    Quantity
                  </th>
                  <th scope="col" className="numeric">
                    Due
                  </th>
                  <th scope="col" className="numeric">
                    Age (h)
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((order) => {
                  const open = openId === order.id
                  return (
                    <Fragment key={order.id}>
                      <tr className={open ? 'row-open' : undefined}>
                        <th scope="row">
                          <button
                            className="row-toggle"
                            type="button"
                            aria-expanded={open}
                            onClick={() => setOpenId(open ? '' : order.id)}
                          >
                            <ChevronRight size={16} aria-hidden="true" />
                            {order.wo_number}
                          </button>
                        </th>
                        <td>{order.sku_code}</td>
                        <td>{order.current_stage}</td>
                        <td>
                          {order.status === 'QUALITY_HOLD' ? (
                            <Chip tone="caution">Quality hold</Chip>
                          ) : (
                            inWords(order.status)
                          )}
                        </td>
                        <td>{order.plant}</td>
                        <td className="numeric">{fmt(order.quantity, 0)}</td>
                        <td className="numeric">{atHour(order.due_date_hours)}</td>
                        <td className="numeric">{hourNumber(order.wip_age_hours)}</td>
                      </tr>
                      {open && (
                        <tr className="row-details">
                          <td colSpan={8}>
                            <OrderFacts order={order} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
          <Pager
            page={data}
            noun="work orders"
            busy={busy}
            onOffset={(offset) => setRequest({ ...request, offset })}
          >
            {request.query && ` matching “${request.query}”`}
          </Pager>
        </>
      )}
    </section>
  )
}
