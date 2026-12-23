import { ArrowRight, Play } from 'lucide-react'
import './Board.css'
import { StageFlow } from './StageFlow'
import { decisionKinds, dueText, heldFact } from './decisions'
import { plural } from './format'
import type { Board, NeedsDecision, Queue } from './types'
import { Tile } from './ui'
import type { Workbench } from './workbench'

/** Plants that hold at least one open order. */
const plantsWithOrders = (board: Board) =>
  board.route_map
    ? board.route_map.plants.filter((plant) =>
        board.route_map?.cells.some((cell) => cell.plant === plant && cell.orders > 0),
      )
    : []

function headline(board: Board, largest: Queue | null) {
  const plants = plantsWithOrders(board)
  const unassigned = board.route_map?.unassigned_orders ?? 0
  const where =
    plants.length > 1 ? ` across ${plants.length} plants` : plants.length ? ` at ${plants[0]}` : ''
  const count = (orders: number) =>
    orders === 0 ? 'none are' : orders === 1 ? '1 is' : `${orders.toLocaleString()} are`
  const facts = [
    largest && largest.queue_depth > 0 && `${count(largest.queue_depth)} at ${largest.stage}`,
    board.orders_on_hold != null && `${count(board.orders_on_hold)} on quality hold`,
  ].filter(Boolean)
  const second = facts.join(', ')
  return [
    plural(board.total_wip_orders, 'open order'),
    where,
    unassigned > 0 ? `, ${unassigned.toLocaleString()} with no plant recorded` : '',
    '.',
    second && ` ${second.charAt(0).toUpperCase()}${second.slice(1)}.`,
  ].join('')
}

export function BoardPage({ w, board }: { w: Workbench; board: Board }) {
  const { readOnly, orders, busy, solving, navigateTo, optimize } = w
  const total = board.total_wip_orders
  return (
    <>
      <div className="page-heading board-heading">
        <h1 tabIndex={-1}>Production flow overview</h1>
        <div className="board-actions">
          <button
            className="secondary-button"
            onClick={() => {
              w.setLabTab('disruption')
              navigateTo('scenario')
            }}
          >
            Plan for a disruption
          </button>
          <button
            className="primary-button"
            onClick={optimize}
            disabled={readOnly || solving !== null || orders.length === 0}
            aria-describedby="run-comparison-help"
          >
            {busy === 'optimize' ? 'Working…' : 'Run comparison'}
            <ArrowRight size={15} aria-hidden="true" />
          </button>
          <span id="run-comparison-help">Compare first-in, first-out with a proposed plan</span>
        </div>
        {total > 0 && (
          <p className="board-headline">{headline(board, w.bottleneckQueue ?? null)}</p>
        )}
      </div>
      {total === 0 ? <EmptyBoard w={w} /> : <PopulatedBoard w={w} board={board} />}
    </>
  )
}

function PopulatedBoard({ w, board }: { w: Workbench; board: Board }) {
  const { bottleneckQueue: largest, boardAlerts } = w
  const total = board.total_wip_orders
  const plants = plantsWithOrders(board)
  const unassigned = board.route_map?.unassigned_orders ?? 0
  const held = board.orders_on_hold
  return (
    <>
      <div className="tile-row board-tiles">
        <Tile
          label="Open orders"
          value={total.toLocaleString()}
          note={
            plants.length > 0 &&
            plants
              .map((plant) => {
                const count = board.route_map?.cells
                  .filter((cell) => cell.plant === plant)
                  .reduce((sum, cell) => sum + cell.orders, 0)
                return `${plant} ${count?.toLocaleString()}`
              })
              .concat(unassigned > 0 ? `no plant ${unassigned.toLocaleString()}` : [])
              .join(', ')
          }
        />
        <Tile
          label={largest?.queue_depth ? `At ${largest.stage}` : 'Largest stage'}
          value={largest?.queue_depth ? largest.queue_depth.toLocaleString() : '—'}
          note={
            largest?.queue_depth
              ? `${Math.round((largest.queue_depth / total) * 100)}% of open orders`
              : 'Stage counts are not available'
          }
        />
        <Tile
          label="On quality hold"
          value={held?.toLocaleString() ?? '—'}
          note={
            held == null ? (
              'Not reported'
            ) : held > 0 ? (
              <a href="#inbox">See what is needed</a>
            ) : (
              'No open order is on hold'
            )
          }
        />
        <Tile
          label="Due within 72 h"
          value={board.due_within_72h?.toLocaleString() ?? '—'}
          note={
            board.due_within_72h == null
              ? 'Not reported'
              : (board.due_next?.[0]?.due_date_hours ?? 0) < 0
                ? 'Includes past-due orders, not orders on hold'
                : 'Orders on hold are not counted'
          }
        />
      </div>
      <StageFlow
        queues={board.queues}
        routeMap={board.route_map}
        averageAge={board.avg_wip_age_hours}
      />
      <div className="board-next">
        {board.needs_decision && <DecisionList decisions={board.needs_decision} />}
        {board.due_next && <DueNext orders={board.due_next} />}
      </div>
      {/* Last, because its length varies: the figures above keep their place. */}
      {boardAlerts.length > 0 && (
        <section className="board-signals" aria-labelledby="board-signals-heading">
          <h2 id="board-signals-heading">Signals to check with a planner</h2>
          <ul>
            {boardAlerts.map((alert) => (
              <li key={`${alert.title}:${alert.message}`}>
                <span>{alert.title}</span>: <span>{alert.message}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

function DecisionList({ decisions }: { decisions: NeedsDecision }) {
  return (
    <section className="panel" aria-labelledby="board-decisions-heading">
      <div className="panel-heading">
        <h2 id="board-decisions-heading">Needs a decision</h2>
        {decisions.total > 0 && (
          <a className="board-link" href="#inbox">
            {decisions.total > 1 ? `See all ${decisions.total.toLocaleString()}` : 'See details'}
            <ArrowRight size={14} aria-hidden="true" />
          </a>
        )}
      </div>
      {decisions.total === 0 ? (
        <p className="board-none">Nothing needs a decision right now.</p>
      ) : (
        <ul className="board-decisions">
          {decisions.items.map((item) => {
            const since = heldFact(item)
            const facts = [
              item.due_date_hours != null &&
                (item.due_date_hours < 0 ? '' : 'Due ') + dueText(item.due_date_hours),
              item.priority != null && `priority ${item.priority}`,
              item.quantity != null && plural(item.quantity, 'part'),
            ].filter(Boolean)
            return (
              <li key={item.id}>
                <b>{item.title}</b>
                <span>{facts.join(', ') || decisionKinds[item.kind][0]}</span>
                {since && (
                  <span className="board-held">
                    {since.label} {since.value}
                  </span>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function DueNext({ orders }: { orders: NonNullable<Board['due_next']> }) {
  return (
    <section className="panel" aria-labelledby="board-due-heading">
      <div className="panel-heading">
        <h2 id="board-due-heading">Due next</h2>
        <p>Orders not on hold. Hour 0 is the start of the plan. Priority 5 is highest.</p>
      </div>
      {orders.length === 0 ? (
        <p className="board-none">Every open order is on hold, so none can be scheduled.</p>
      ) : (
        <div className="data-table-wrap">
          <table className="data-table board-due">
            <thead>
              <tr>
                <th scope="col">Order</th>
                <th scope="col">Now at</th>
                <th scope="col">Due</th>
                <th scope="col" className="numeric">
                  Priority
                </th>
              </tr>
            </thead>
            <tbody>
              {orders.map((order) => (
                <tr key={order.wo_number}>
                  <th scope="row">{order.wo_number}</th>
                  <td>
                    {order.stage}, {order.plant ?? 'plant not recorded'}
                  </td>
                  <td>{dueText(order.due_date_hours)}</td>
                  <td className="numeric">{order.priority}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function EmptyBoard({ w }: { w: Workbench }) {
  const { demoSeedEnabled, orders, busy, solving, loading, lastUpdated, seedDemo } = w
  return (
    <section className="panel empty-board">
      <h2>No open work orders</h2>
      {orders.length > 0 ? (
        <p>
          The order list has work orders, but none are open on the board. Select Refresh data to
          check for updates.
        </p>
      ) : demoSeedEnabled ? (
        <>
          <p>
            Load a synthetic example to look around. It replaces the factory data in the connected
            database, so use only a dedicated local demo database.
          </p>
          <button
            className="primary-button"
            onClick={seedDemo}
            disabled={solving !== null || loading || !lastUpdated}
          >
            <Play size={16} aria-hidden="true" />
            {busy === 'seed' ? 'Loading demo data…' : 'Load synthetic demo data'}
          </button>
        </>
      ) : (
        <p>Ask your factory data administrator to add work orders. Then select Refresh data.</p>
      )}
    </section>
  )
}
