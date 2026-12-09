import type { ComponentProps } from 'react'
import { GitBranch } from 'lucide-react'
import { fmt, solverSummary } from './api'
import { comparableHorizons, throughputCaption } from './appHelpers'
import { DecisionSummary } from './DecisionSummary'
import { crossPlantOrders, type ChangeSummary } from './decisionSummaryData'
import { Gantt } from './Gantt'
import { CompareCard } from './MetricCards'
import { PlanDecisions } from './PlanDecisions'
import { PlanningClock } from './PlanningClock'
import { executiveReportMarkdown } from './executiveReport'
import type {
  ObjectiveProfile,
  OptimizeResponse,
  ScheduledOperation,
  SolverProvenance,
} from './types'

type ScheduleTab = 'optimized' | 'baseline'

/** Optimizer result view: notices, Decision Summary, comparison cards, timeline and late orders. */
export function OptimizerResults({
  optimization,
  datasetLabel,
  optimizationFailed,
  optimizationSnapshotStale,
  optimizationProfile,
  optimizedProvenance,
  optimizationChanges,
  sameObjectivePlans,
  scheduleTab,
  onScheduleTab,
  shownOperations,
  maxHour,
  focusWorkOrderRequest,
  onFocusWorkOrder,
  pinAction,
  canDecide = false,
}: {
  optimization: OptimizeResponse
  datasetLabel: string
  optimizationFailed: boolean
  optimizationSnapshotStale: boolean
  optimizationProfile: ObjectiveProfile
  optimizedProvenance: (SolverProvenance & Record<string, unknown>) | undefined
  optimizationChanges: ChangeSummary | null
  sameObjectivePlans: string[]
  scheduleTab: ScheduleTab
  onScheduleTab: (tab: ScheduleTab) => void
  shownOperations: ScheduledOperation[]
  maxHour: number
  focusWorkOrderRequest?: { order: string; sequence: number }
  onFocusWorkOrder: (workOrderNumber: string) => void
  pinAction: ComponentProps<typeof Gantt>['pinAction']
  /** Planners can record decisions; reviewers and administrators only read them. */
  canDecide?: boolean
}) {
  function downloadReport() {
    const file = new Blob([executiveReportMarkdown(optimization, datasetLabel)], {
      type: 'text/markdown;charset=utf-8',
    })
    const url = URL.createObjectURL(file)
    const link = document.createElement('a')
    link.href = url
    link.download = 'indoflow-planning-review.md'
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <>
      {optimizationFailed && (
        <p className="optimizer-progress" role="status">
          The latest optimization failed. Showing the last successful result.
        </p>
      )}
      {optimizationSnapshotStale && (
        <p className="optimizer-progress" role="status">
          Data was refreshed since this model run. Run optimization again after refreshing.
        </p>
      )}
      {optimization.comparison.optimized.provenance?.objective_profile &&
        optimization.comparison.optimized.provenance.objective_profile !== optimizationProfile && (
          <p className="optimizer-progress" role="status">
            Run optimization again to apply the selected solver objective.
          </p>
        )}
      <div className="result-banner">
        <span className="result-icon">
          <GitBranch size={18} />
        </span>
        <div>
          <b>Proposed model schedule ready</b>
          <small>Based on the work orders and resource constraints returned by this API.</small>
        </div>
        <span className="result-time">API RESULT</span>
      </div>
      <button
        className="secondary-button executive-report-download"
        onClick={downloadReport}
        disabled={optimizationSnapshotStale}
        title={
          optimizationSnapshotStale
            ? 'Refresh and optimize the current factory snapshot first.'
            : undefined
        }
      >
        Download CEO planning review
      </button>
      <DecisionSummary
        kind="optimization"
        before={optimization.comparison.baseline}
        after={optimization.comparison.optimized}
        beforeLabel="FIFO reference"
        afterLabel="Proposed"
        provenance={optimizedProvenance}
        changes={optimizationChanges}
        sameAsProfiles={sameObjectivePlans}
        crossPlant={crossPlantOrders(optimization.gantt.optimized)}
        objective={optimization.comparison.objective}
        releaseChange={optimization.comparison.release_change}
        transport={optimization.comparison.transport}
      />
      {optimization.comparison.optimized.schedule_version_id && (
        <PlanDecisions
          scheduleId={optimization.comparison.optimized.schedule_version_id}
          canDecide={canDecide}
        />
      )}
      <details className="optimizer-metadata">
        <summary>Saved model versions</summary>
        <p>
          Illustrative FIFO reference:{' '}
          {optimization.comparison.baseline.schedule_version_id || 'Not provided'}
        </p>
        <p>
          Proposed schedule:{' '}
          {optimization.comparison.optimized.schedule_version_id || 'Not provided'}
        </p>
        {optimization.comparison.baseline.provenance && (
          <p>Reference solver · {solverSummary(optimization.comparison.baseline.provenance)}</p>
        )}
        {optimization.comparison.optimized.provenance && (
          <p>Proposed solver · {solverSummary(optimization.comparison.optimized.provenance)}</p>
        )}
        <p>These IDs identify saved model results for planner review.</p>
        <PlanningClock provenance={optimization.comparison.optimized.provenance} />
      </details>
      {optimization.comparison.optimized.provenance?.operation_pins && (
        <p>
          Pins preserved in this run{' '}
          {optimization.comparison.optimized.provenance.operation_pins.source_operation_ids.length}
        </p>
      )}
      <div className="comparison-grid">
        <CompareCard
          title="Late work orders"
          before={optimization.comparison.baseline.late_orders}
          after={optimization.comparison.optimized.late_orders}
          delta={optimization.comparison.delta.late_orders}
          unit="orders"
          goodDown
        />
        <CompareCard
          title="Priority-weighted late hours"
          before={optimization.comparison.baseline.weighted_tardiness_hours}
          after={optimization.comparison.optimized.weighted_tardiness_hours}
          delta={
            optimization.comparison.optimized.weighted_tardiness_hours -
            optimization.comparison.baseline.weighted_tardiness_hours
          }
          unit="h"
          goodDown
        />
        <CompareCard
          title="Average WIP age"
          before={optimization.comparison.baseline.avg_wip_age_hours}
          after={optimization.comparison.optimized.avg_wip_age_hours}
          delta={optimization.comparison.delta.avg_wip_age_hours}
          unit="hours"
          goodDown
        />
        <CompareCard
          title="Throughput"
          comparable={comparableHorizons(
            optimization.comparison.baseline.throughput_horizon_hours,
            optimization.comparison.optimized.throughput_horizon_hours,
          )}
          before={optimization.comparison.baseline.throughput}
          after={optimization.comparison.optimized.throughput}
          delta={
            comparableHorizons(
              optimization.comparison.baseline.throughput_horizon_hours,
              optimization.comparison.optimized.throughput_horizon_hours,
            )
              ? optimization.comparison.delta.throughput
              : null
          }
          unit="orders"
          goodDown={false}
        />
        <CompareCard
          title="Furnace batch fill"
          before={optimization.comparison.baseline.furnace_batch_efficiency_pct}
          after={optimization.comparison.optimized.furnace_batch_efficiency_pct}
          delta={optimization.comparison.delta.furnace_batch_efficiency_pct}
          unit="pp"
          valueUnit="%"
          goodDown={false}
        />
      </div>
      <p className="metric-caption">
        Late orders are projected, not confirmed customer misses. Priority-weighted late hours
        multiply each order's hours late by its priority; the solver minimizes this lateness term.
        Average WIP age includes modeled time through completion, unlike current WIP age on the flow
        board.{' '}
        {throughputCaption(
          optimization.comparison.baseline.throughput_horizon_hours,
          optimization.comparison.optimized.throughput_horizon_hours,
          'proposed',
        )}{' '}
        Furnace batch fill is a modeled load ratio; it is not utilization or OEE. Deltas show
        proposed minus reference, in percentage points for batch fill.
      </p>
      <section className="panel schedule-panel">
        <div className="panel-heading schedule-heading">
          <div>
            <h2>Production timeline</h2>
            <p>All returned operations · hours from the model planning origin</p>
          </div>
          <div className="segmented" role="group" aria-label="Schedule view">
            <button
              className={scheduleTab === 'optimized' ? 'active' : ''}
              aria-pressed={scheduleTab === 'optimized'}
              onClick={() => onScheduleTab('optimized')}
            >
              Optimized
            </button>
            <button
              className={scheduleTab === 'baseline' ? 'active' : ''}
              aria-pressed={scheduleTab === 'baseline'}
              onClick={() => onScheduleTab('baseline')}
            >
              Baseline
            </button>
          </div>
        </div>
        <Gantt
          operations={shownOperations}
          maxHour={maxHour}
          provenance={optimization.comparison.optimized.provenance}
          focusWorkOrderRequest={focusWorkOrderRequest}
          pinAction={pinAction}
        />
      </section>
      <section className="panel late-panel">
        <div className="panel-heading">
          <div>
            <h2>Late order explanations</h2>
            <p>
              Projected misses in the proposed schedule, not confirmed customer misses. Hours are
              relative to the model start.
            </p>
          </div>
          <span className="neutral-pill">
            {optimization.why_late.optimized.length} EXPLANATIONS
          </span>
        </div>
        {optimization.why_late.optimized.length ? (
          <div
            className="late-table"
            role="region"
            aria-label="Late order explanations"
            tabIndex={0}
          >
            <table className="optimizer-late-table">
              <thead>
                <tr>
                  <th scope="col">Work order</th>
                  <th scope="col">Due</th>
                  <th scope="col">Completion</th>
                  <th scope="col">Delay</th>
                  <th scope="col">Priority</th>
                  <th scope="col">Explanation</th>
                </tr>
              </thead>
              <tbody>
                {optimization.why_late.optimized.map((order) => (
                  <tr key={order.work_order_id}>
                    <th scope="row">
                      <button
                        className="link-button"
                        onClick={() => {
                          onFocusWorkOrder(order.wo_number)
                        }}
                      >
                        {order.wo_number}
                      </button>
                    </th>
                    <td>
                      {order.due_date_hours == null
                        ? 'Not provided'
                        : `${fmt(order.due_date_hours)}h`}
                    </td>
                    <td>
                      {order.completion_hours == null
                        ? 'Not provided'
                        : `${fmt(order.completion_hours)}h`}
                    </td>
                    <td>
                      <span className="delay-tag">+{fmt(order.delay_hours)}h</span>
                    </td>
                    <td>{order.priority ?? 'Not provided'}</td>
                    <td>{order.explanation || 'Not provided'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p>No late-order explanations were returned for this schedule.</p>
        )}
      </section>
    </>
  )
}
