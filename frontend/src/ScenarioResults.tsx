import { memo, useMemo } from 'react'
import { ChevronRight, Info } from 'lucide-react'
import { objectiveLabels, solverSummary } from './api'
import { comparableHorizons, throughputCaption } from './appHelpers'
import { crossPlantOrders } from './decisionSummaryData'
import { atHour, hourNumber, hours, measureNames, plural, solverStatusLabel } from './format'
import { Gantt } from './Gantt'
import { OrderImpactTable, type OrderImpact } from './OrderImpact'
import { PlanningClock } from './PlanningClock'
import { describeScenario, explainNoPlan } from './scenarioDrafts'
import { scheduleEndHour } from './scheduleRange'
import { Tile } from './ui'
import type { Metrics, PlanningStep, Resource, ScenarioResponse, WorkOrder } from './types'
import type { Workbench } from './workbench'

const EPSILON = 1e-6

/** The change in one measure. Null when either plan did not report it. */
function change(before: number | null | undefined, after: number | null | undefined) {
  return before == null || after == null ? null : after - before
}

function changeTile(
  value: number | null,
  more: string,
  fewer: string,
  unit: string,
  /** False when a lower value comes from the search and must not read as a gain. */
  gain: boolean,
  /** What the measure counts. */
  extra?: string,
) {
  const note = (text: string) => (
    <>
      {text}
      {extra && <span className="tile-extra">{extra}</span>}
    </>
  )
  if (value == null) return { note: note('Not available') }
  if (Math.abs(value) < EPSILON) return { note: note('No change') }
  return {
    note: note(`${hourNumber(Math.abs(value))}${unit} ${value > 0 ? more : fewer}`),
    tone: value > 0 ? ('worse' as const) : gain ? ('better' as const) : undefined,
  }
}

function verdict(lead: string, before: Metrics, after: Metrics) {
  const late = change(before.late_orders, after.late_orders)
  const finish = change(before.makespan_hours, after.makespan_hours)
  const lateText =
    late == null
      ? 'the number of late orders is not available'
      : late > 0
        ? `${late} more ${late === 1 ? 'order is' : 'orders are'} late`
        : late < 0
          ? `${-late} fewer ${late === -1 ? 'order is' : 'orders are'} late`
          : after.late_orders === 0
            ? 'no order is late'
            : `the number of late orders stays at ${after.late_orders}`
  const finishText =
    finish == null
      ? ''
      : Math.abs(finish) < EPSILON
        ? ' The last order finishes at the same hour.'
        : ` The last order finishes ${hours(Math.abs(finish))} ${finish > 0 ? 'later' : 'earlier'}.`
  return `${lead}, ${lateText}.${finishText}`
}

/** No plan exists with these changes: say so, and why. */
export function ScenarioRefusal({
  refusal,
  resources,
  orders,
  planningStep,
  warning,
}: {
  refusal: NonNullable<Workbench['scenarioRefusal']>
  resources: Resource[]
  orders: WorkOrder[]
  planningStep: PlanningStep
  warning: string
}) {
  const { inputs, message } = refusal
  const asked = inputs && describeScenario(inputs, resources, orders, planningStep)
  const { text, fromChange } = explainNoPlan(message, inputs, resources)
  return (
    <section className="lab-result" aria-labelledby="scenario-refusal">
      <div className="lab-asked">
        {asked && <span>{asked.line}</span>}
        <span className="lab-stale" role="status">
          {warning}
        </span>
      </div>
      <h2 className="lab-verdict" id="scenario-refusal">
        {asked && fromChange ? `${asked.lead}, the` : 'The'} open orders cannot all be finished.
      </h2>
      <p className="lab-cost">{text}</p>
      <div className="panel lab-reason">
        <p>
          Planning stops at the first order that has no machine, so other orders can be affected
          too.
          {inputs && !fromChange && ' The change you entered is not the cause: check the machines.'}
          {fromChange &&
            Boolean(inputs?.down_resource_ids.length) &&
            ' To see what a shorter stop would do, choose “Set hours” and run again.'}
        </p>
        <p>
          <b>Planning message:</b> {message}.
        </p>
      </div>
    </section>
  )
}

/** What one scenario does to the plan: verdict, measures, affected orders and timeline. */
// Memoized: typing in the scenario form must not redraw the last result and its timeline.
export const ScenarioResults = memo(function ScenarioResults({
  simulation,
  submittedInputs,
  resources,
  orders,
  planningStep,
  dimmed,
  failed,
  snapshotStale,
  inputsStale,
}: {
  simulation: ScenarioResponse
  submittedInputs: Workbench['submittedScenarioInputs']
  resources: Resource[]
  orders: WorkOrder[]
  planningStep: PlanningStep
  dimmed: boolean
  failed: boolean
  snapshotStale: boolean
  inputsStale: boolean
}) {
  const {
    scenario_inputs: inputs,
    reference_metrics: before,
    scenario_metrics: after,
    due_date_impact: impact,
    provenance,
    replayed_scenario: replayed,
    saved_scenario: saved,
  } = simulation
  const asked = describeScenario(inputs, resources, orders, planningStep)
  const goal = provenance?.scenario.objective_profile
  const newlyLate = impact.filter((row) => row.late_scenario && !row.late_before).length
  const recovered = impact.filter((row) => row.late_before && !row.late_scenario).length
  const others = impact.filter((row) => row.late_before === row.late_scenario)
  const moved = others.filter((row) => Math.abs(row.completion_delta_hours) > EPSILON).length
  const anyMove = impact.some((row) => Math.abs(row.completion_delta_hours) > EPSILON)
  const lateChange = change(before.late_orders, after.late_orders)
  const outageOnly =
    inputs.down_resource_ids.length + (inputs.resource_outages?.length ?? 0) > 0 &&
    inputs.rush_order_ids.length + (inputs.order_overrides?.length ?? 0) === 0 &&
    inputs.demand_spike_pct === 0
  const proven =
    provenance?.reference.solver_status === 'OPTIMAL' &&
    provenance.scenario.solver_status === 'OPTIMAL'
  // Two separate searches: without a proof, a lower figure can come from the search alone.
  const gain = proven
  const looksBetter = [
    lateChange,
    change(before.weighted_tardiness_hours, after.weighted_tardiness_hours),
    change(before.makespan_hours, after.makespan_hours),
    // Rush orders and demand change the score itself, so only an outage keeps it comparable.
    outageOnly
      ? change(provenance?.reference.objective_value, provenance?.scenario.objective_value)
      : null,
  ].some((value) => value != null && value < -EPSILON)

  // Orders at a plant where nothing was changed still move, because each plan is its own search.
  const changedOrders = new Set([
    ...inputs.rush_order_ids,
    ...(inputs.order_overrides ?? []).map((row) => row.work_order_id),
  ])
  const changedPlants = new Set([
    ...[...inputs.down_resource_ids, ...(inputs.resource_outages ?? []).map((o) => o.resource_id)]
      .map((id) => resources.find((item) => item.id === id)?.plant)
      .filter(Boolean),
    ...orders.filter((order) => changedOrders.has(order.id)).map((order) => order.plant),
  ])
  const elsewhere =
    inputs.demand_spike_pct > 0 || changedPlants.size === 0
      ? []
      : impact.filter(
          (row) =>
            row.plant &&
            !changedPlants.has(row.plant) &&
            Math.abs(row.completion_delta_hours) > EPSILON,
        )
  const elsewherePlants = [...new Set(elsewhere.map((row) => row.plant))].sort().join(' and ')

  const crossPlant = crossPlantOrders(simulation.gantt)
  const reproducible = [provenance?.reference.reproducible, provenance?.scenario.reproducible]
  const receipt = provenance?.scenario.validation
  const machine = (id: string | null) =>
    id == null ? '—' : (resources.find((item) => item.id === id)?.name ?? id)
  const rows = impact.map((row): OrderImpact => ({
    id: row.work_order_id,
    order: row.wo_number,
    plant: row.plant,
    priority: row.priority,
    due: row.due_date_scenario_hours,
    dueBefore: row.due_date_before_hours,
    before: row.completion_before_hours,
    after: row.completion_scenario_hours,
    lateBefore: row.late_before,
    lateAfter: row.late_scenario,
  }))
  const outages = [
    ...inputs.down_resource_ids.map((resource_id) => ({ resource_id })),
    ...(inputs.resource_outages ?? []),
  ]
  const dueHours = useMemo(
    () =>
      new Map([
        ...orders.map((order) => [order.id, order.due_date_hours] as const),
        ...impact.map((row) => [row.work_order_id, row.due_date_scenario_hours] as const),
      ]),
    [orders, impact],
  )
  const measures: { key: keyof typeof measureNames; unit: string }[] = [
    { key: 'late_orders', unit: '' },
    { key: 'weighted_tardiness_hours', unit: ' h' },
    { key: 'furnace_runs', unit: '' },
    { key: 'furnace_batch_efficiency_pct', unit: '%' },
    { key: 'makespan_hours', unit: ' h' },
    { key: 'throughput', unit: '' },
    { key: 'avg_wip_age_hours', unit: ' h' },
  ]
  const horizonsMatch = comparableHorizons(
    before.throughput_horizon_hours,
    after.throughput_horizon_hours,
  )
  const warnings = dimmed
    ? []
    : [
        failed && 'The latest run failed. Showing the last successful result.',
        snapshotStale && 'Factory data was refreshed since this run. Run the scenario again.',
        inputsStale && 'Inputs changed since this run',
      ].filter((text): text is string => Boolean(text))

  return (
    <section
      className={dimmed ? 'lab-result dimmed' : 'lab-result'}
      aria-labelledby="scenario-verdict"
    >
      <div className="lab-asked">
        <span>
          {dimmed && 'Previous run: '}
          {asked.line}
          {goal && goal !== 'balanced' && ` · Planning goal: ${objectiveLabels[goal]}`}
          {replayed && (
            <>
              {' · '}Replay of{' '}
              <a href={`?schedule=${encodeURIComponent(replayed.id)}#data`}>{replayed.name}</a>
              {replayed.verified_result
                ? ', verified: both plans match the saved run'
                : replayed.source === 'saved'
                  ? ', on its original factory data'
                  : replayed.same_snapshot
                    ? ', on matching current factory data'
                    : ', on changed current factory data'}
            </>
          )}
          {saved && (
            <>
              {' · '}Saved as{' '}
              <a href={`?schedule=${encodeURIComponent(saved.id)}#data`}>{saved.name}</a>
            </>
          )}
        </span>
        {warnings.map((text) => (
          <span key={text} className="lab-stale" role="status">
            {text}
          </span>
        ))}
      </div>
      <h2 className="lab-verdict" id="scenario-verdict">
        {verdict(asked.lead, before, after)}
      </h2>
      {impact
        .filter((row) => changedOrders.has(row.work_order_id))
        .slice(0, 3)
        .map((row) => {
          const margin = row.due_date_scenario_hours - row.completion_scenario_hours
          return (
            <p className="lab-cost" key={row.work_order_id}>
              {row.wo_number} would finish at {atHour(row.completion_scenario_hours)},{' '}
              {Math.abs(margin) < EPSILON
                ? 'exactly at'
                : `${hours(Math.abs(margin))} ${margin > 0 ? 'before' : 'after'}`}{' '}
              its{row.due_date_before_hours === row.due_date_scenario_hours ? '' : ' new'} due hour,{' '}
              {hourNumber(row.due_date_scenario_hours)}.
            </p>
          )
        })}
      {!gain && looksBetter && (
        <p className="lab-note">
          <Info size={16} aria-hidden="true" />
          <span>
            {outageOnly
              ? 'Losing a machine cannot improve the best possible plan. Treat any measure that looks better here as a side effect of the search, not a benefit.'
              : 'A measure that looks better here can come from the search, not from the change, because the two plans are not both proven best.'}
          </span>
        </p>
      )}
      <div className="tile-row">
        <Tile
          label={measureNames.late_orders}
          from={before.late_orders ?? '—'}
          value={after.late_orders ?? '—'}
          {...changeTile(lateChange, 'more', 'fewer', '', gain)}
        />
        <Tile
          label={measureNames.weighted_tardiness_hours}
          from={hourNumber(before.weighted_tardiness_hours)}
          value={hourNumber(after.weighted_tardiness_hours)}
          unit={after.weighted_tardiness_hours == null ? undefined : 'h'}
          {...changeTile(
            change(before.weighted_tardiness_hours, after.weighted_tardiness_hours),
            'more',
            'less',
            ' h',
            gain,
            'Late hours times order priority',
          )}
        />
        <Tile
          label={measureNames.makespan_hours}
          from={hourNumber(before.makespan_hours)}
          value={hourNumber(after.makespan_hours)}
          unit={after.makespan_hours == null ? undefined : 'h'}
          {...changeTile(
            change(before.makespan_hours, after.makespan_hours),
            'later',
            'earlier',
            ' h',
            gain,
            'Hours from the start of the plan',
          )}
        />
      </div>
      <section className="panel" aria-labelledby="scenario-orders">
        <div className="panel-heading">
          <div>
            <h3 id="scenario-orders">Affected orders</h3>
            <p>
              {impact.length === 0
                ? 'No order moves by 15 minutes or more.'
                : `${newlyLate} newly late, ${recovered} no longer late, ${moved} more moved` +
                  (others.length > moved
                    ? `, ${others.length - moved} changed without moving.`
                    : '.')}
              {planningStep < 15 && ' Moves shorter than 15 minutes are not counted or listed.'}
            </p>
          </div>
        </div>
        {(elsewhere.length > 0 || (!proven && anyMove)) && (
          <p className="lab-note">
            <Info size={16} aria-hidden="true" />
            <span>
              {elsewhere.length > 0 &&
                `${elsewhere.length} of these ${elsewhere.length === 1 ? 'is' : 'are'} at ${elsewherePlants}, where nothing was changed. `}
              Each plan is searched separately, so some moves can come from the search.
            </span>
          </p>
        )}
        {rows.length > 0 && (
          <OrderImpactTable
            rows={rows}
            label="Due-date impact by work order"
            caption="Orders affected by this scenario, most serious first"
          />
        )}
      </section>
      <section className="panel" aria-labelledby="scenario-schedule">
        <div className="panel-heading timeline-heading">
          <div>
            <h3 id="scenario-schedule">Scenario schedule</h3>
            <p>Every step of the plan with this change, by machine.</p>
          </div>
        </div>
        <Gantt
          operations={simulation.gantt}
          maxHour={Math.ceil(scheduleEndHour(simulation.gantt) / 12) * 12}
          provenance={provenance}
          dueHours={dueHours}
          outages={outages}
          machines={resources}
        />
      </section>
      <div className="lab-disclosures">
        <details className="disclosure">
          <summary>
            <ChevronRight size={16} aria-hidden="true" /> All measures
          </summary>
          <div className="data-table-wrap">
            <table className="data-table lab-details-table">
              <caption className="sr-only">Every measure without and with this change</caption>
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  <th scope="col" className="numeric">
                    Without the change
                  </th>
                  <th scope="col" className="numeric">
                    With the change
                  </th>
                  <th scope="col" className="numeric">
                    Difference
                  </th>
                </tr>
              </thead>
              <tbody>
                {measures.map(({ key, unit }) => {
                  const difference =
                    key === 'throughput' && !horizonsMatch ? null : change(before[key], after[key])
                  const show = (value: number | null | undefined) =>
                    value == null ? '—' : `${hourNumber(value)}${unit}`
                  return (
                    <tr key={key}>
                      <th scope="row">{measureNames[key]}</th>
                      <td className="numeric">{show(before[key])}</td>
                      <td className="numeric">{show(after[key])}</td>
                      <td className="numeric">
                        {difference == null
                          ? '—'
                          : Math.abs(difference) < EPSILON
                            ? 'No change'
                            : `${difference > 0 ? '+' : '−'}${hourNumber(Math.abs(difference))}${key === 'furnace_batch_efficiency_pct' ? ' points' : unit}`}
                      </td>
                    </tr>
                  )
                })}
                <tr>
                  <th scope="row">Machine with the most busy hours</th>
                  <td className="numeric">{machine(simulation.delta.bottleneck_before)}</td>
                  <td className="numeric">{machine(simulation.delta.bottleneck_after)}</td>
                  <td className="numeric">
                    {simulation.delta.bottleneck_before === simulation.delta.bottleneck_after
                      ? 'Same'
                      : 'Different'}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="lab-note">
            {throughputCaption(
              before.throughput_horizon_hours,
              after.throughput_horizon_hours,
              'scenario',
            )}{' '}
            Order age is counted through completion, so it differs from the current age on the Flow
            board. Most busy hours is not proof of a bottleneck.
            {(inputs.demand_spike_pct > 0 ||
              inputs.order_overrides?.some((row) => row.quantity != null)) &&
              ' Quantities differ between the two plans, so they contain different amounts of work.'}
          </p>
        </details>
        <details className="disclosure">
          <summary>
            <ChevronRight size={16} aria-hidden="true" /> Late orders and what they wait for (
            {simulation.why_late.length})
          </summary>
          {simulation.why_late.length ? (
            <div
              className="scenario-late-list"
              role="region"
              aria-label="Scenario late-order explanations"
              tabIndex={0}
            >
              <ul className="lab-facts">
                {simulation.why_late.map((order) => (
                  <li key={order.work_order_id}>
                    <b>{order.wo_number}</b> · {hours(order.delay_hours)} late · {order.explanation}
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="lab-note">No late orders were reported for this scenario.</p>
          )}
        </details>
        <details className="disclosure">
          <summary>
            <ChevronRight size={16} aria-hidden="true" /> How these plans were made and checked
          </summary>
          <ul className="lab-facts">
            <li>
              IndoFlow planned the same open orders twice, without and with this change. Source work
              orders were not changed. Orders on hold are not planned or counted.
            </li>
            {provenance && (
              <>
                <li>
                  Without the change:{' '}
                  {solverStatusLabel(provenance.reference.solver_status).toLowerCase()}. With it:{' '}
                  {solverStatusLabel(provenance.scenario.solver_status).toLowerCase()}.
                </li>
                <li>
                  {receipt
                    ? `A separate check of the scenario plan passed: ${receipt.operations_checked.toLocaleString()} steps across ${plural(receipt.orders_checked, 'order')}.`
                    : 'No separate check of the scenario plan was recorded.'}
                </li>
              </>
            )}
            {reproducible.every((value) => value === true) && (
              <li>The same inputs and factory data give the same two plans again.</li>
            )}
            {reproducible.includes(false) && (
              <li>Running the same scenario again can give slightly different plans.</li>
            )}
            {crossPlant > 0 && (
              <li>
                {plural(crossPlant, 'order')} {crossPlant === 1 ? 'moves' : 'move'} between plants
                in this plan. Transfer time is planned. Truck and dock capacity are checked only
                when an administrator releases a plan.
              </li>
            )}
            <li>
              Inputs used: {asked.line}.
              {submittedInputs &&
                ` Inputs entered: ${describeScenario(submittedInputs, resources, orders, planningStep).line}.`}
            </li>
          </ul>
          {provenance && (
            <div className="lab-technical">
              <p>Search without the change: {solverSummary(provenance.reference)}</p>
              <p>Search with the change: {solverSummary(provenance.scenario)}</p>
              <PlanningClock provenance={provenance} />
            </div>
          )}
        </details>
      </div>
    </section>
  )
})
