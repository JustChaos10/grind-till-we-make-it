import { Activity, AlertTriangle, Check, GitBranch } from 'lucide-react'
import { fmt, solverSummary } from './api'
import { comparableHorizons, throughputCaption } from './appHelpers'
import { DecisionSummary } from './DecisionSummary'
import { capacityOnlyImprovement, crossPlantOrders, scenarioChanges } from './decisionSummaryData'
import { Gantt } from './Gantt'
import { ImpactCard } from './MetricCards'
import { PlanningClock } from './PlanningClock'
import { scenarioOrderSummary, scenarioOutageTime } from './scenarioDrafts'
import { scheduleEndHour } from './scheduleRange'
import type { PlanningStep, Resource, ScenarioRequest, ScenarioResponse } from './types'

/** Scenario Lab result view: status notices, returned inputs, summary, impact and timeline. */
export function ScenarioResults({
  simulation,
  submittedScenarioInputs,
  resources,
  resultPlanningStep,
  describeResources,
  describeOrders,
  scenarioFailed,
  scenarioSnapshotStale,
  scenarioIsStale,
}: {
  simulation: ScenarioResponse
  submittedScenarioInputs: ScenarioRequest | undefined
  resources: Resource[]
  resultPlanningStep: PlanningStep
  describeResources: (ids: string[]) => string
  describeOrders: (ids: string[]) => string
  scenarioFailed: boolean
  scenarioSnapshotStale: boolean
  scenarioIsStale: boolean
}) {
  return (
    <>
      {scenarioFailed && (
        <p className="optimizer-progress" role="status">
          The latest simulation failed. Showing the last successful result.
        </p>
      )}
      {scenarioSnapshotStale && (
        <p className="optimizer-progress" role="status">
          Data was refreshed since this model run. Run the scenario again after refreshing.
        </p>
      )}
      {scenarioIsStale && (
        <div className="result-banner" role="status">
          <span className="result-icon">
            <AlertTriangle size={18} />
          </span>
          <div>
            <b>Inputs changed since this run</b>
            <small>
              The result still reflects the submitted inputs below. Run again to update it.
            </small>
          </div>
          <span className="result-time">STALE INPUTS</span>
        </div>
      )}
      <div className="scenario-result-top">
        <div>
          <h2>Simulation results</h2>
          {simulation.replayed_scenario && (
            <p>
              Replayed{' '}
              <a href={`?schedule=${encodeURIComponent(simulation.replayed_scenario.id)}#board`}>
                {simulation.replayed_scenario.name}
              </a>
              {simulation.replayed_scenario.verified_result
                ? ' and verified that both plans match the saved run.'
                : simulation.replayed_scenario.source === 'saved'
                  ? ' on its original factory inputs.'
                  : simulation.replayed_scenario.same_snapshot
                    ? ' on matching current factory inputs.'
                    : ' on changed current factory inputs.'}
            </p>
          )}
          {simulation.saved_scenario && (
            <a href={`?schedule=${encodeURIComponent(simulation.saved_scenario.id)}#board`}>
              Open saved scenario {simulation.saved_scenario.name}
            </a>
          )}
        </div>
      </div>
      <div className="scenario-insight">
        <span>
          <Activity size={16} />
        </span>
        <div>
          <b>Scenario inputs returned by the API</b>
          <small>
            Resource outages:{' '}
            {[
              ...(simulation.scenario_inputs.down_resource_ids.length
                ? [describeResources(simulation.scenario_inputs.down_resource_ids)]
                : []),
              ...(simulation.scenario_inputs.resource_outages ?? []).map(
                (window) =>
                  `${describeResources([window.resource_id])}, ${scenarioOutageTime(window, resultPlanningStep)}`,
              ),
            ].join(', ') || describeResources([])}{' '}
            · Priority orders: {describeOrders(simulation.scenario_inputs.rush_order_ids)} · Demand
            increase: {simulation.scenario_inputs.demand_spike_pct}%
          </small>
          {submittedScenarioInputs && (
            <small>
              Submitted inputs: Resource outage:{' '}
              {[
                ...submittedScenarioInputs.down_resource_ids.map((id) => describeResources([id])),
                ...(submittedScenarioInputs.resource_outages ?? []).map(
                  (outage) =>
                    `${describeResources([outage.resource_id])}, ${scenarioOutageTime(outage, resultPlanningStep)}`,
                ),
              ].join(', ') || 'none'}{' '}
              · Priority order: {describeOrders(submittedScenarioInputs.rush_order_ids)} · Demand
              increase: {submittedScenarioInputs.demand_spike_pct}%
              {submittedScenarioInputs.order_overrides?.map((change) => (
                <span key={change.work_order_id}>
                  {' '}
                  · {describeOrders([change.work_order_id])} ·{' '}
                  {scenarioOrderSummary(change, resultPlanningStep)}
                </span>
              ))}
            </small>
          )}
          {simulation.scenario_inputs.order_overrides?.map((change) => (
            <small key={change.work_order_id}>
              {describeOrders([change.work_order_id])} ·{' '}
              {scenarioOrderSummary(change, resultPlanningStep)}
            </small>
          ))}
        </div>
      </div>
      <DecisionSummary
        kind="scenario"
        stacked
        before={simulation.reference_metrics}
        after={simulation.scenario_metrics}
        beforeLabel="Reference"
        afterLabel="Scenario"
        provenance={simulation.provenance?.scenario}
        scenario={scenarioChanges(simulation.due_date_impact)}
        crossPlant={crossPlantOrders(simulation.gantt)}
        capacityNoise={capacityOnlyImprovement(
          simulation.scenario_inputs,
          simulation.provenance?.reference,
          simulation.provenance?.scenario,
        )}
      />
      {simulation.provenance && (
        <details className="optimizer-metadata">
          <summary>Scenario solver details</summary>
          <p>Reference solver · {solverSummary(simulation.provenance.reference)}</p>
          <p>Scenario solver · {solverSummary(simulation.provenance.scenario)}</p>
          <PlanningClock provenance={simulation.provenance} />
        </details>
      )}
      <div className="scenario-kpis">
        <ImpactCard
          label="Late orders"
          baseline={simulation.reference_metrics.late_orders}
          scenario={simulation.scenario_metrics.late_orders}
          delta={simulation.delta.late_orders}
          unit="orders"
        />
        <ImpactCard
          label="Average WIP age"
          baseline={simulation.reference_metrics.avg_wip_age_hours}
          scenario={simulation.scenario_metrics.avg_wip_age_hours}
          delta={simulation.delta.avg_wip_age_hours}
          unit="h"
        />
        <ImpactCard
          label="Throughput"
          baseline={simulation.reference_metrics.throughput}
          scenario={simulation.scenario_metrics.throughput}
          delta={
            comparableHorizons(
              simulation.reference_metrics.throughput_horizon_hours,
              simulation.scenario_metrics.throughput_horizon_hours,
            )
              ? simulation.delta.throughput
              : null
          }
          unit="orders"
        />
      </div>
      <p className="metric-caption">
        {throughputCaption(
          simulation.reference_metrics.throughput_horizon_hours,
          simulation.scenario_metrics.throughput_horizon_hours,
          'scenario',
        )}{' '}
        WIP age here is model-derived through completion, not the current age shown on the Flow
        Board. When quantities change, the two schedules contain different amounts of work; compare
        these measures in that context.
      </p>
      <section className="scenario-insight">
        <div>
          <b>Resource with most modeled busy hours</b>
          <small>
            Reference:{' '}
            {resources.find((r) => r.id === simulation.delta.bottleneck_before)?.name ??
              simulation.delta.bottleneck_before ??
              'None reported'}{' '}
            · Scenario:{' '}
            {resources.find((r) => r.id === simulation.delta.bottleneck_after)?.name ??
              simulation.delta.bottleneck_after ??
              'None reported'}
            . This is a busy-hours signal, not proof of a bottleneck or utilization.
          </small>
        </div>
      </section>
      <section className="panel impact-panel">
        <div className="panel-heading">
          <div>
            <h2>What changes</h2>
            <p>Projected effect under the modeled scenario quantities</p>
          </div>
        </div>
        {simulation.due_date_impact.length ? (
          <div
            className="impact-list"
            role="region"
            aria-label="Due-date impact by work order"
            tabIndex={0}
          >
            <table>
              <caption>
                Modeled due-date impact by work order (hours relative to planning origin)
              </caption>
              <thead>
                <tr>
                  <th scope="col">Work order</th>
                  <th scope="col">Due before</th>
                  <th scope="col">Due scenario</th>
                  <th scope="col">Completion before</th>
                  <th scope="col">Completion scenario</th>
                  <th scope="col">Status before</th>
                  <th scope="col">Status scenario</th>
                  <th scope="col">Completion change</th>
                  <th scope="col">Delay change</th>
                </tr>
              </thead>
              <tbody>
                {simulation.due_date_impact.map((row) => (
                  <tr key={row.work_order_id}>
                    <th scope="row">{row.wo_number}</th>
                    <td>{fmt(row.due_date_before_hours)}h</td>
                    <td>{fmt(row.due_date_scenario_hours)}h</td>
                    <td>{fmt(row.completion_before_hours)}h</td>
                    <td>{fmt(row.completion_scenario_hours)}h</td>
                    <td>{row.late_before ? 'Late' : 'On track'}</td>
                    <td>{row.late_scenario ? 'Late' : 'On track'}</td>
                    <td>
                      {row.completion_delta_hours > 0 ? '+' : ''}
                      {fmt(row.completion_delta_hours)}h
                    </td>
                    <td>
                      {row.delay_delta_hours > 0 ? '+' : ''}
                      {fmt(row.delay_delta_hours)}h
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-alert">
            <span>
              <Check size={18} />
            </span>
            <div>
              <b>No due-date changes met the API reporting threshold</b>
              <small>
                The API reports work orders when modeled completion or delay changes by at least
                0.25 hours. Smaller changes may not appear here.
              </small>
            </div>
          </div>
        )}
      </section>
      <section className="panel late-panel">
        <div className="panel-heading">
          <div>
            <h2>Scenario late-order explanations</h2>
            <p>Model-generated reasons for projected late orders</p>
          </div>
        </div>
        {simulation.why_late.length ? (
          <div
            className="scenario-late-list"
            role="region"
            aria-label="Scenario late-order explanations"
            tabIndex={0}
          >
            <ul>
              {simulation.why_late.map((order) => (
                <li key={order.work_order_id}>
                  <b>{order.wo_number}</b> · {fmt(order.delay_hours)}h late · {order.explanation}
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p>No late-order explanations were returned for this scenario.</p>
        )}
      </section>
      <section className="scenario-insight">
        <span>
          <GitBranch size={16} />
        </span>
        <div>
          <b>How to read this</b>
          <small>
            {simulation.scenario_inputs.down_resource_ids.length ||
            simulation.scenario_inputs.resource_outages?.length
              ? 'The API reports resource outages for this scenario. '
              : 'The API reports no resource outage for this scenario. '}
            The simulation does not update source work orders.
          </small>
        </div>
      </section>
      <section className="panel scenario-gantt-panel">
        <div className="panel-heading">
          <div>
            <h2>Scenario schedule</h2>
            <p>Operations returned for the submitted scenario</p>
          </div>
        </div>
        <Gantt
          operations={simulation.gantt}
          maxHour={scheduleEndHour(simulation.gantt)}
          provenance={simulation.provenance}
        />
      </section>
    </>
  )
}
