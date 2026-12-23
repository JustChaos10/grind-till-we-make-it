import { useMemo } from 'react'
import type { ReactNode } from 'react'
import { ChevronRight, Download } from 'lucide-react'
import { objectiveLabels, solverSummary } from './api'
import { CheckedRules, DecisionSummary, MeasuresTable } from './DecisionSummary'
import { crossPlantOrders, methodNote, scoreNote } from './decisionSummaryData'
import { executiveReportHtml } from './executiveReport'
import { atHour, hours, planNames, plural } from './format'
import { Gantt } from './Gantt'
import { ObjectiveCompare } from './ObjectiveCompare'
import { PlanDecisions } from './PlanDecisions'
import { PlanningClock } from './PlanningClock'
import { scheduleEndHour } from './scheduleRange'
import type { LateOrder, OptimizeResponse } from './types'
import type { Workbench } from './workbench'

type Plan = 'optimized' | 'baseline'

function LateOrdersTable({
  label,
  orders,
  onFocusOrder,
}: {
  label: string
  orders: LateOrder[]
  onFocusOrder: (workOrderNumber: string) => void
}) {
  const ranked = [...orders].sort((a, b) => b.priority * b.delay_hours - a.priority * a.delay_hours)
  return (
    <>
      <p className="late-orders-count">
        {plural(orders.length, 'late order')}
        {orders.length > 1 && ', largest priority times late hours first'}.
      </p>
      <div className="data-table-wrap late-orders" role="region" aria-label={label} tabIndex={0}>
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">Order</th>
              <th scope="col">Priority</th>
              <th scope="col">Due</th>
              <th scope="col">Finishes</th>
              <th scope="col">Late by</th>
              <th scope="col">Where the time went</th>
            </tr>
          </thead>
          <tbody>
            {ranked.map((order) => (
              <tr key={order.work_order_id}>
                <th scope="row">
                  <button className="table-link" onClick={() => onFocusOrder(order.wo_number)}>
                    {order.wo_number}
                  </button>
                </th>
                <td>{order.priority ?? '—'}</td>
                <td>{atHour(order.due_date_hours)}</td>
                <td>{atHour(order.completion_hours)}</td>
                <td>{hours(order.delay_hours)}</td>
                <td>{order.explanation || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function Disclosure({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="disclosure">
      <summary>
        <ChevronRight size={16} aria-hidden="true" />
        {title}
      </summary>
      <div className="disclosure-body">{children}</div>
    </details>
  )
}

/** Everything about one optimization result, in the order a planner reads it. */
export function OptimizerResults({
  w,
  optimization,
}: {
  w: Workbench
  optimization: OptimizeResponse
}) {
  const { baseline, optimized } = optimization.comparison
  const provenance = optimized.provenance
  const profile = provenance?.objective_profile
  const pins = provenance?.operation_pins
  const lateProposed = optimization.why_late.optimized
  const lateReference = optimization.why_late.baseline
  const dueHours = useMemo(
    () => new Map(w.orders.map((order) => [order.id, order.due_date_hours])),
    [w.orders],
  )
  // Both plans are drawn on the same scale, so switching between them compares like with like.
  const maxHour = useMemo(
    () =>
      // Ending on a half day leaves room beside the last bars for their late hours.
      Math.ceil(
        Math.max(
          scheduleEndHour(optimization.gantt.baseline),
          scheduleEndHour(optimization.gantt.optimized),
        ) / 12,
      ) * 12,
    [optimization],
  )

  function showPlan(plan: Plan) {
    w.setScheduleTab(plan)
    w.setTimelinePinStatus('')
  }

  function focusOrder(order: string, plan: Plan) {
    showPlan(plan)
    w.setFocusWorkOrderRequest((previous) => ({ order, sequence: (previous?.sequence ?? 0) + 1 }))
  }

  function downloadReport() {
    const file = new Blob([executiveReportHtml(optimization, w.datasetLabel)], {
      type: 'text/html;charset=utf-8',
    })
    const url = URL.createObjectURL(file)
    const link = document.createElement('a')
    link.href = url
    link.download = 'indoflow-planning-review.html'
    link.click()
    URL.revokeObjectURL(url)
  }

  const referenceLateTable = (
    <LateOrdersTable
      label="Late orders in the FIFO reference"
      orders={lateReference}
      onFocusOrder={(order) => focusOrder(order, 'baseline')}
    />
  )

  return (
    <>
      {w.optimizationFailed && (
        <p className="plan-notice" role="status">
          The latest optimization failed. Showing the last successful result.
        </p>
      )}
      {w.optimizationSnapshotStale && (
        <p className="plan-notice" role="status">
          Factory data was refreshed after this plan was made. Run optimization again to use the
          current data.
        </p>
      )}
      {profile && profile !== w.optimizationProfile && (
        <p className="plan-notice" role="status">
          This result used the goal {objectiveLabels[profile]}. Run optimization again to apply{' '}
          {objectiveLabels[w.optimizationProfile]}.
        </p>
      )}

      <DecisionSummary
        kind="optimization"
        before={baseline}
        after={optimized}
        beforeLabel={planNames.baseline}
        afterLabel={planNames.optimized}
        provenance={provenance}
        changes={w.optimizationChanges}
        whyLate={optimization.why_late}
        // After a refresh the catalog can hold other due hours than this plan used.
        dueHours={w.optimizationSnapshotStale ? undefined : dueHours}
        onFocusOrder={(order) => focusOrder(order, 'optimized')}
        sameAsProfiles={w.sameObjectivePlans}
        crossPlant={crossPlantOrders(optimization.gantt.optimized)}
        objective={optimization.comparison.objective}
        releaseChange={optimization.comparison.release_change}
        transport={optimization.comparison.transport}
      />
      {pins && (
        <p className="plan-notice">
          {plural(pins.source_operation_ids.length, 'step was', 'steps were')} kept from a saved
          plan
          {pins.freeze_before_hour != null &&
            `, including every step that starts before ${atHour(pins.freeze_before_hour)}`}
          .
        </p>
      )}

      <section className="panel" aria-labelledby="timeline-heading">
        <div className="panel-heading timeline-heading">
          <div>
            <h2 id="timeline-heading">Production timeline</h2>
            <p>
              {planNames[w.scheduleTab]}: every planned step on every machine, in hours from the
              start of the plan.
            </p>
          </div>
        </div>
        <Gantt
          operations={w.shownOperations}
          maxHour={maxHour}
          provenance={provenance}
          focusWorkOrderRequest={w.focusWorkOrderRequest}
          plan={w.scheduleTab}
          onPlanChange={showPlan}
          dueHours={w.optimizationSnapshotStale ? undefined : dueHours}
          machines={w.resources}
          pinAction={w.timelinePinAction}
        />
      </section>

      <section className="panel" aria-labelledby="late-orders-heading">
        <div className="panel-heading">
          <div>
            <h2 id="late-orders-heading">Late orders and why</h2>
            <p>
              The longest wait on each late order’s route. It shows where the time went, not a
              proven root cause. Lateness is planned, not a confirmed miss.
            </p>
          </div>
        </div>
        {lateProposed.length > 0 ? (
          <>
            <LateOrdersTable
              label="Late orders in the proposed plan"
              orders={lateProposed}
              onFocusOrder={(order) => focusOrder(order, 'optimized')}
            />
            {lateReference.length > 0 && (
              <Disclosure
                title={`Why ${plural(lateReference.length, 'order is', 'orders are')} late in the FIFO reference`}
              >
                {referenceLateTable}
              </Disclosure>
            )}
          </>
        ) : (
          <>
            <p className="late-orders-none">
              {optimized.late_orders === 0
                ? 'No order is late in the proposed plan.'
                : 'No late-order details were returned for the proposed plan.'}
            </p>
            {lateReference.length > 0 && (
              <>
                <h3>
                  Why {plural(lateReference.length, 'order is', 'orders are')} late in the FIFO
                  reference
                </h3>
                {referenceLateTable}
              </>
            )}
          </>
        )}
      </section>

      {!w.readOnly && (
        <ObjectiveCompare
          disabled={w.solving !== null || w.orders.length === 0}
          onSolving={(solving) => w.setPageSolve(solving ? 'objectives' : null)}
          shownProfile={profile}
          horizonHours={optimized.throughput_horizon_hours}
          dataVersion={w.lastUpdated}
          keepsSavedSteps={w.operationPins.length > 0 || w.freezeWindow !== null}
        />
      )}

      {optimized.schedule_version_id && (
        <PlanDecisions scheduleId={optimized.schedule_version_id} canDecide={!w.readOnly} />
      )}

      <section className="panel plan-details" aria-labelledby="plan-details-heading">
        <h2 id="plan-details-heading">Details behind this plan</h2>
        <Disclosure title="Method and solver figures">
          <p>
            {methodNote(provenance)?.detail ?? 'The method was not recorded for this plan.'}{' '}
            {scoreNote(provenance)}
          </p>
          {baseline.provenance && (
            <p>
              {planNames.baseline}: {solverSummary(baseline.provenance)}
            </p>
          )}
          {provenance && (
            <p>
              {planNames.optimized}: {solverSummary(provenance)}
            </p>
          )}
          <PlanningClock provenance={provenance} />
        </Disclosure>
        <Disclosure title="All measures">
          <MeasuresTable
            before={baseline}
            after={optimized}
            beforeLabel={planNames.baseline}
            afterLabel={planNames.optimized}
          />
        </Disclosure>
        <Disclosure title="Independent rule checks">
          <CheckedRules validation={provenance?.validation} />
        </Disclosure>
        <Disclosure title="Saved version and report">
          <p>
            {planNames.optimized}: {optimized.schedule_version_id || 'not saved'}
            <br />
            {planNames.baseline}: {baseline.schedule_version_id || 'not saved'}
          </p>
          <button
            className="secondary-button"
            onClick={downloadReport}
            disabled={w.optimizationSnapshotStale}
            aria-describedby={w.optimizationSnapshotStale ? 'report-help' : undefined}
          >
            <Download size={16} aria-hidden="true" /> Download planning review
          </button>
          {w.optimizationSnapshotStale && (
            <p id="report-help">Run optimization on the current data first.</p>
          )}
        </Disclosure>
      </section>
    </>
  )
}
