import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Boxes,
  Check,
  Clock3,
  Gauge,
  GitCompareArrows,
  ShieldCheck,
  GitBranch,
} from 'lucide-react'
import { fmt } from './api'
import { StageFlow } from './StageFlow'
import { RouteMap } from './RouteMap'
import { StatCard } from './MetricCards'
import type { Board } from './types'
import type { Workbench } from './workbench'

export function BoardPage({ w, board }: { w: Workbench; board: Board }) {
  const {
    readOnly,
    demoSeedEnabled,
    destinationHeading,
    resources,
    orders,
    busy,
    loading,
    lastUpdated,
    navigateTo,
    activeResources,
    bottleneckQueue,
    boardAlerts,
    seedDemo,
    optimize,
  } = w
  return (
    <>
      <div className="page-heading">
        <div>
          <h1 ref={destinationHeading} tabIndex={-1}>
            Production flow overview
          </h1>
          <p className="heading-sub">
            Work orders and resource queues from the latest API snapshot.
          </p>
        </div>
      </div>
      <div className="stat-grid">
        <StatCard
          label="Open work orders"
          value={fmt(board.total_wip_orders, 0)}
          icon={<Boxes size={18} />}
          foot="Includes quality holds"
          tone="blue"
        />
        <StatCard
          label="Average WIP age"
          value={
            board.total_wip_orders && board.avg_wip_age_hours != null
              ? `${fmt(board.avg_wip_age_hours)}h`
              : '—'
          }
          icon={<Clock3 size={18} />}
          foot="Average age of open orders in this snapshot"
          tone="amber"
        />
        <StatCard
          label="Largest stage queue"
          value={board.total_wip_orders ? (bottleneckQueue?.stage ?? '—') : '—'}
          icon={<Gauge size={18} />}
          foot={
            board.total_wip_orders
              ? bottleneckQueue
                ? `${bottleneckQueue.queue_depth} open work orders in this API snapshot`
                : 'Stage queue data unavailable'
              : 'No queued work orders'
          }
          tone="violet"
          compact
        />
        <StatCard
          label="Configured resources"
          value={`${activeResources.length} / ${resources.length}`}
          icon={<Activity size={18} />}
          foot="Marked active in the resource catalog"
          tone="green"
        />
      </div>
      {board.total_wip_orders === 0 ? (
        <section className="panel empty-board">
          <span className="placeholder-orbit">
            <Boxes size={22} />
          </span>
          <h2>No open work orders</h2>
          {orders.length > 0 ? (
            <p>The catalog contains work orders. Select Refresh data to check for updates.</p>
          ) : demoSeedEnabled ? (
            <>
              <p>
                Loading the synthetic example resets factory data. Use only a dedicated local demo
                database.
              </p>
              <button
                className="primary-button"
                onClick={seedDemo}
                disabled={busy !== null || loading || !lastUpdated}
              >
                <GitBranch size={16} />{' '}
                {busy === 'seed' ? 'Loading example…' : 'Load synthetic example'}
              </button>
            </>
          ) : (
            <p>
              Ask your factory data administrator to add work orders to the connected API. Then
              select Refresh data.
            </p>
          )}
        </section>
      ) : (
        <div className="content-grid board-grid">
          <StageFlow queues={board.queues} onSchedule={() => navigateTo('optimizer')} />
          <section className="panel alerts-panel">
            <div className="panel-heading">
              <div>
                <h2>Needs attention</h2>
                <p>Model signals from this data snapshot; validate constraints with a planner</p>
              </div>
              <span className="alert-count">{boardAlerts.length}</span>
            </div>
            {boardAlerts.length ? (
              <div className="alert-list">
                {boardAlerts.map((alert) => (
                  <div className="alert-row" key={`${alert.title}:${alert.message}`}>
                    <span className="alert-symbol">
                      <AlertTriangle size={15} />
                    </span>
                    <div>
                      <b>{alert.title}</b>
                      <span>{alert.message}</span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty-alert">
                <span>
                  <Check size={18} />
                </span>
                <div>
                  <b>Clear for now</b>
                  <small>No planning alerts in this API snapshot.</small>
                </div>
              </div>
            )}
            <button className="scenario-shortcut" onClick={() => navigateTo('scenario')}>
              <span className="shortcut-icon">
                <GitBranch size={16} />
              </span>
              <span>
                <b>Plan for a disruption</b>
                <small>Try a machine outage or rush order</small>
              </span>
              <ArrowRight size={15} />
            </button>
          </section>
        </div>
      )}
      {board.route_map && <RouteMap map={board.route_map} />}
      <div className="bottom-grid">
        <section className="panel capability-panel">
          <div className="capability-icon">
            <GitCompareArrows size={19} />
          </div>
          <div>
            <h2>Compare production schedules</h2>
            <p>
              Compare an illustrative FIFO baseline with a proposed schedule based on the resource
              constraints supplied by the API.
            </p>
          </div>
          <button
            className="secondary-button"
            onClick={optimize}
            disabled={readOnly || busy !== null || orders.length === 0}
          >
            {busy === 'optimize' ? 'Working…' : 'Run comparison'} <ArrowRight size={14} />
          </button>
        </section>
        <div className="trust-note">
          <ShieldCheck size={16} />
          <span>
            <b>Planners decide</b>
            <br />
            Scheduling never changes source work orders. Only a named administrator can release a
            plan.
          </span>
        </div>
      </div>
    </>
  )
}
