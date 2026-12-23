import { useState } from 'react'
import type { ReactNode } from 'react'
import {
  ArrowDownRight,
  ArrowUpRight,
  CircleCheck,
  Info,
  Minus,
  Repeat2,
  TriangleAlert,
} from 'lucide-react'
import { fmt, objectiveLabels } from './api'
import {
  checkedFamilies,
  isMixedLateness,
  latenessChanges,
  lateHoursByPriority,
  lateVerdict,
  methodNote,
  planCosts,
  planVerdict,
  tradeoffRows,
  type ChangeSummary,
  type LatenessChange,
  type ScenarioChange,
  type Direction,
  type TradeoffRow,
} from './decisionSummaryData'
import { atHour, hourNumber, hours, measureNames, planNames, plural } from './format'
import type {
  InputProvenance,
  Metrics,
  ObjectiveComparison,
  OptimizeResponse,
  ReleaseChange,
  SolverProvenance,
  TransportCheck,
  ValidationReceipt,
} from './types'
import { Tile } from './ui'
import './DecisionSummary.css'

const directionText: Record<Direction, string> = {
  better: 'Better',
  worse: 'Worse',
  same: 'Same',
  unavailable: 'Unavailable',
}

function DirectionCell({ row }: { row: TradeoffRow }) {
  const Icon =
    row.direction === 'same' || row.delta == null
      ? Minus
      : row.delta < 0
        ? ArrowDownRight
        : ArrowUpRight
  return (
    <span className={`decision-direction ${row.direction}`}>
      <Icon size={14} aria-hidden="true" />
      {directionText[row.direction]}
      {row.delta != null && row.direction !== 'same' && (
        <span className="decision-delta">
          {row.delta > 0 ? '+' : '−'}
          {hourNumber(Math.abs(row.delta))} {row.unit === '%' ? 'points' : row.unit}
        </span>
      )}
    </span>
  )
}

/** Every measure of both plans, with the change in words. */
export function MeasuresTable({
  before,
  after,
  beforeLabel,
  afterLabel,
}: {
  before: Metrics
  after: Metrics
  beforeLabel: string
  afterLabel: string
}) {
  const value = (amount: number | null, unit: string) =>
    amount == null ? '—' : `${hourNumber(amount)}${unit === '%' ? '%' : unit === 'h' ? ' h' : ''}`
  return (
    <div className="data-table-wrap" role="region" aria-label="All measures" tabIndex={0}>
      <table className="data-table decision-table">
        <caption className="sr-only">
          {beforeLabel} and {afterLabel} values for each planned measure
        </caption>
        <thead>
          <tr>
            <th scope="col">Measure</th>
            <th scope="col" className="numeric">
              {beforeLabel}
            </th>
            <th scope="col" className="numeric">
              {afterLabel}
            </th>
            <th scope="col">Change</th>
          </tr>
        </thead>
        <tbody>
          {tradeoffRows(before, after).map((row) => (
            <tr key={row.id}>
              <th scope="row">
                {row.label}
                {row.note && <small>{row.note}</small>}
              </th>
              <td className="numeric">{value(row.before, row.unit)}</td>
              <td className="numeric">{value(row.after, row.unit)}</td>
              <td>
                <DirectionCell row={row} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** The rules the independent validator checked on this exact plan. */
export function CheckedRules({ validation }: { validation?: ValidationReceipt }) {
  const families = checkedFamilies(validation)
  if (!families)
    return (
      <p>
        Every saved plan passes the independent rule checks before it is stored. This plan has no
        record of which rules were checked.
      </p>
    )
  return (
    <>
      <ul className="decision-rules">
        {families.applied.map((family) => (
          <li key={family.id}>
            <b>{family.label}</b> <span>({fmt(family.checked, 0)} checked)</span>
            <small>{family.description}</small>
          </li>
        ))}
      </ul>
      {families.notApplicable.length > 0 && (
        <p>
          Nothing to check in this plan:{' '}
          {families.notApplicable.map((family) => family.label).join(', ')}.
        </p>
      )}
      <p>
        These checks show that the plan can be run in this model. They do not rate how good it is.
      </p>
    </>
  )
}

function Note({
  caution,
  title,
  children,
}: {
  caution?: boolean
  title: ReactNode
  children?: ReactNode
}) {
  const Icon = caution ? TriangleAlert : Info
  return (
    <div className={caution ? 'decision-note caution' : 'decision-note'} role="note">
      <Icon size={17} aria-hidden="true" />
      <div>
        <b>{title}</b>
        {children && <span>{children}</span>}
      </div>
    </div>
  )
}

function transportText(transport: TransportCheck | undefined, constrained: boolean | undefined) {
  switch (transport?.status) {
    case 'feasible':
      return `Truck and dock capacity checked: ${plural(transport.trips, 'trip fits', 'trips fit')}.${constrained ? ' The solver planned the trips together with production.' : ''} An administrator still confirms capacity when releasing the plan.`
    case 'over_capacity':
      return `Truck and dock capacity do not fit this plan. ${transport.detail ?? ''} Releasing it is blocked until capacity changes or the plan is optimized again.`
    case 'not_checked':
      return `Truck and dock capacity could not be checked for this plan${transport.detail ? `: ${transport.detail}` : ''}. An administrator checks capacity when releasing the plan.`
    case 'not_configured':
      return 'Transfer time is planned. Truck and dock capacity are not set up, so they were not checked, and the plan cannot be released until they are.'
    default:
      return 'Transfer time is planned. Truck and dock capacity are checked when an administrator releases the plan, not in this comparison.'
  }
}

function PlanTiles({
  before,
  after,
  continuousFurnaces,
}: {
  before: Metrics
  after: Metrics
  continuousFurnaces: boolean
}) {
  const rows = Object.fromEntries(tradeoffRows(before, after).map((row) => [row.id, row]))
  const tile = (id: keyof typeof measureNames, change: (amount: string) => string, extra = '') => {
    const row = rows[id]
    const tone = row.direction === 'better' || row.direction === 'worse' ? row.direction : undefined
    const words =
      row.direction === 'unavailable'
        ? 'Not reported for both plans'
        : row.direction === 'same'
          ? 'Same in both plans'
          : `${directionText[row.direction]}: ${change(hourNumber(Math.abs(row.delta ?? 0)))}`
    return (
      <Tile
        label={measureNames[id]}
        from={hourNumber(row.before)}
        value={hourNumber(row.after)}
        unit={row.unit === 'h' ? 'h' : undefined}
        tone={tone}
        note={
          <>
            {words}
            {extra && <span className="tile-extra">{extra}</span>}
          </>
        }
      />
    )
  }
  const less = (id: string, down: string, up: string) => ((rows[id].delta ?? 0) < 0 ? down : up)
  const fill = rows.furnace_batch_efficiency_pct
  // A plan without batch furnace loads reports a fill of zero, which would read as empty furnaces.
  const fillKnown =
    fill.before != null &&
    fill.after != null &&
    rows.furnace_runs.before !== 0 &&
    rows.furnace_runs.after !== 0
  return (
    <div className="tile-row plan-tiles" role="group" aria-label="FIFO reference to proposed plan">
      {tile('late_orders', (n) => `${n} ${less('late_orders', 'fewer', 'more')}`)}
      {tile(
        'weighted_tardiness_hours',
        (n) => `${n} h ${less('weighted_tardiness_hours', 'less', 'more')}`,
        'Late hours times order priority',
      )}
      {tile(
        'furnace_runs',
        (n) => `${n} ${less('furnace_runs', 'fewer', 'more')}`,
        `${fillKnown ? `Average fill ${hourNumber(fill.before)}% to ${hourNumber(fill.after)}%` : 'Average fill not reported'}${continuousFurnaces ? '. Continuous furnaces are not counted' : ''}`,
      )}
      {tile(
        'makespan_hours',
        (n) => `${n} h ${less('makespan_hours', 'earlier', 'later')}`,
        'Hours from the start of the plan',
      )}
    </div>
  )
}

function StatusLine({ provenance }: { provenance?: SolverProvenance }) {
  const validation = provenance?.validation
  const families = checkedFamilies(validation)
  const method = methodNote(provenance)
  return (
    <ul className="plan-status" aria-label="Plan status">
      <li>
        {families && validation ? (
          <>
            <CircleCheck size={17} aria-hidden="true" />{' '}
            {plural(families.applied.length, 'independent rule check')} passed on{' '}
            {plural(validation.operations_checked, 'operation')} and{' '}
            {plural(validation.orders_checked, 'order')}
          </>
        ) : (
          'No record of the independent checks for this plan'
        )}
      </li>
      {/* A cautionary status already has its own warning above. */}
      {!method?.caution && <li>{method?.title ?? 'Solver status not recorded'}</li>}
      <li>
        {provenance?.reproducible === true ? (
          <>
            <Repeat2 size={17} aria-hidden="true" /> Repeatable: same data, same plan
          </>
        ) : provenance?.reproducible === false ? (
          'Another run on the same data may give a different plan'
        ) : (
          'Repeatability not recorded'
        )}
      </li>
    </ul>
  )
}

const lateness = (delay: number | null) => (delay == null ? 'On time' : `${hours(delay)} late`)
const changeWords: Record<LatenessChange['change'], string> = {
  becomes: 'Becomes late',
  still: 'Still late',
  recovers: 'No longer late',
}
const LISTED_ORDERS = 8

function LateOrderChanges({
  changes,
  onFocusOrder,
}: {
  changes: LatenessChange[]
  onFocusOrder?: (workOrderNumber: string) => void
}) {
  const [showAll, setShowAll] = useState(false)
  const count = (change: LatenessChange['change']) =>
    changes.filter((item) => item.change === change).length
  const becomes = count('becomes')
  const still = count('still')
  const recovers = count('recovers')
  const shown = showAll ? changes : changes.slice(0, LISTED_ORDERS)
  if (changes.length === 0) return <p>No order is late in either plan.</p>
  return (
    <>
      <p>
        {recovers === 0
          ? 'No order stops being late'
          : `${plural(recovers, 'order is', 'orders are')} no longer late`}
        .{' '}
        {becomes === 0
          ? 'None becomes late'
          : `${plural(becomes, 'order becomes', 'orders become')} late`}
        .{' '}
        {still === 0
          ? 'None is late in both plans'
          : `${plural(still, 'order is', 'orders are')} late in both plans`}
        .
      </p>
      <div
        className="data-table-wrap late-changes"
        role="region"
        aria-label="Changes in late orders"
        tabIndex={0}
      >
        <table className="data-table">
          <caption className="sr-only">Orders that are late in either plan</caption>
          <thead>
            <tr>
              <th scope="col">Order</th>
              <th scope="col">Priority</th>
              <th scope="col">{planNames.baseline}</th>
              <th scope="col">{planNames.optimized}</th>
              <th scope="col">Change</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((item) => (
              <tr key={item.work_order_id}>
                <th scope="row">
                  {onFocusOrder ? (
                    <button className="table-link" onClick={() => onFocusOrder(item.wo_number)}>
                      {item.wo_number}
                    </button>
                  ) : (
                    item.wo_number
                  )}
                </th>
                <td>{item.priority}</td>
                <td>{lateness(item.before)}</td>
                <td>{lateness(item.after)}</td>
                <td className={`lateness-change ${item.change}`}>{changeWords[item.change]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {changes.length > LISTED_ORDERS && (
        <button
          className="text-button"
          onClick={() => setShowAll(!showAll)}
          aria-expanded={showAll}
        >
          {showAll ? `Show the first ${LISTED_ORDERS}` : `Show all ${changes.length} orders`}
        </button>
      )}
    </>
  )
}

function PriorityTable({ changes }: { changes: LatenessChange[] }) {
  const rows = lateHoursByPriority(changes)
  if (rows.length === 0) return <p>No late hours in either plan.</p>
  const cell = (total: { orders: number; hours: number }) => (
    <>
      {hours(total.hours)}
      <small>{total.orders === 0 ? 'none late' : `${plural(total.orders, 'order')} late`}</small>
    </>
  )
  return (
    <div className="data-table-wrap">
      <table className="data-table priority-table">
        <caption className="sr-only">Late hours by order priority in each plan</caption>
        <thead>
          <tr>
            <th scope="col">Priority</th>
            <th scope="col" className="numeric">
              {planNames.baseline}
            </th>
            <th scope="col" className="numeric">
              {planNames.optimized}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.priority}>
              <th scope="row">{row.priority}</th>
              <td className="numeric">{cell(row.before)}</td>
              <td className="numeric">{cell(row.after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Moves({
  changes,
  dueHours,
}: {
  changes: ChangeSummary
  dueHours?: ReadonlyMap<string, number>
}) {
  if (changes.identical)
    return <p>The two plans are identical. No operation moved to another machine or time.</p>
  return (
    <>
      <p>
        Of {plural(changes.orders_compared, 'planned order')}, {changes.earlier} finish earlier,{' '}
        {changes.later} finish later and {changes.unchanged} finish at the same hour.{' '}
        {plural(changes.reassigned_orders, 'order uses', 'orders use')} a different machine for at
        least one step.
      </p>
      {changes.top_moves.length > 0 && (
        <ul className="decision-moves" aria-label="Largest changes in finish time">
          {changes.top_moves.map((move) => {
            const due = dueHours?.get(move.work_order_id)
            return (
              <li key={move.work_order_id}>
                <b>{move.wo_number}</b> finishes {hours(Math.abs(move.completion_delta))}{' '}
                {move.completion_delta < 0 ? 'earlier' : 'later'}
                <span className="decision-fact">
                  Hour {hourNumber(move.before_completion)} to {hourNumber(move.after_completion)}
                  {due != null && `, due ${atHour(due)}`}
                </span>
                {move.reassigned.length > 0 && (
                  <span className="decision-fact">
                    {move.reassigned
                      .map((change) => `${change.stage}: ${change.from} to ${change.to}`)
                      .join('; ')}
                  </span>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </>
  )
}

function ScenarioMoves({ scenario }: { scenario: ScenarioChange }) {
  return (
    <>
      <p>
        {plural(scenario.changed, 'order changes', 'orders change')} completion or due date.{' '}
        {scenario.newlyLate} become late and {scenario.recovered} are no longer late.
      </p>
      {scenario.top.length > 0 && (
        <ul className="decision-moves" aria-label="Largest completion changes">
          {scenario.top.map((item) => (
            <li key={item.work_order_id}>
              <b>{item.wo_number}</b>{' '}
              {item.completion_delta_hours === 0
                ? 'completion unchanged'
                : `finishes ${hours(Math.abs(item.completion_delta_hours))} ${item.completion_delta_hours < 0 ? 'earlier' : 'later'}`}
              <span className="decision-fact">
                Hour {hourNumber(item.completion_before_hours)} to{' '}
                {hourNumber(item.completion_scenario_hours)}
                {item.late_scenario && !item.late_before && '. Becomes late'}
                {item.late_before && !item.late_scenario && '. No longer late'}
              </span>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

export function DecisionSummary({
  kind,
  before,
  after,
  beforeLabel,
  afterLabel,
  provenance,
  changes,
  whyLate,
  dueHours,
  onFocusOrder,
  scenario,
  sameAsProfiles = [],
  capacityNoise = false,
  stacked = false,
  crossPlant = 0,
  objective,
  transport,
  releaseChange,
}: {
  kind: 'optimization' | 'scenario'
  before: Metrics
  after: Metrics
  beforeLabel: string
  afterLabel: string
  provenance?: SolverProvenance & Partial<InputProvenance>
  changes?: ChangeSummary | null
  /** Late orders of both plans, to say which orders become late and which recover. */
  whyLate?: OptimizeResponse['why_late']
  /** Due hour by work order id. */
  dueHours?: ReadonlyMap<string, number>
  onFocusOrder?: (workOrderNumber: string) => void
  scenario?: ScenarioChange | null
  sameAsProfiles?: string[]
  capacityNoise?: boolean
  stacked?: boolean
  /** Orders moved between plants in the shown plan. */
  crossPlant?: number
  /** Both plans scored on the solver objective, when the API provides it. */
  objective?: ObjectiveComparison
  /** Fleet and dock check of the proposed plan, when the API ran one. */
  transport?: TransportCheck
  /** Difference from the plan last released to the floor, when there is one. */
  releaseChange?: ReleaseChange
}) {
  const method = methodNote(provenance)
  const transportProblem =
    transport?.status === 'over_capacity' || transport?.status === 'not_checked'
  const crossPlantNote = crossPlant > 0 && (
    <Note
      caution={transportProblem}
      title={`${plural(crossPlant, 'order moves', 'orders move')} between plants in this plan`}
    >
      {transportText(transport, after.transport_constrained)}
    </Note>
  )
  const warnings = (
    <>
      {method?.caution && (
        <Note caution title={method.title}>
          {method.detail}
        </Note>
      )}
      {objective?.proposed_worse && (
        <Note caution title={`The ${beforeLabel} scores better on the goal of this run`}>
          On the goal {objectiveLabels[objective.profile]}, the {afterLabel.toLowerCase()} scores{' '}
          {objective.proposed_value.toLocaleString('en-US')} and the {beforeLabel} scores{' '}
          {objective.reference_value.toLocaleString('en-US')} (lower is better). Steps kept from a
          saved plan or the search limit can cause this. Find out why before using this plan.
        </Note>
      )}
      {capacityNoise && (
        <Note caution title="This scenario only removes capacity, yet its plan scored better">
          Taking a machine away cannot improve the best possible plan. The difference comes from two
          searches that were not proven best. Treat changes of this size as noise, not as a finding.
        </Note>
      )}
      {transportProblem && crossPlantNote}
    </>
  )
  const facts = (
    <>
      {!transportProblem && crossPlantNote}
      {sameAsProfiles.length > 0 && (
        <Note title={`Same plan as the goal ${sameAsProfiles.join(' and ')}`}>
          On this data, changing the planning goal did not change the plan.
        </Note>
      )}
      {releaseChange && (
        <Note
          title={`Compared with the plan released on ${new Date(releaseChange.released_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}`}
        >
          {releaseChange.unchanged} of {releaseChange.compared} shared operations keep their machine
          and time. {releaseChange.retimed} move in time and {releaseChange.reassigned} move to
          another machine. {releaseChange.added} are new, and {releaseChange.no_longer_planned} from
          the release are no longer planned because they were finished, cancelled or replanned.
        </Note>
      )}
    </>
  )

  if (kind === 'scenario')
    return (
      <section
        className={stacked ? 'panel decision-summary stacked' : 'panel decision-summary'}
        aria-labelledby="decision-summary-scenario"
      >
        <div className="panel-heading">
          <div>
            <h2 id="decision-summary-scenario">Decision summary</h2>
            <p>
              Scenario compared with a reference run on unchanged inputs. Source work orders are
              unchanged.
            </p>
          </div>
        </div>
        <p className="decision-verdict">{lateVerdict(before, after)}</p>
        {method && !method.caution && <Note title={method.title}>{method.detail}</Note>}
        {warnings}
        {facts}
        <div className="decision-grid">
          <div className="decision-block">
            <h3>What changed</h3>
            {scenario ? (
              <ScenarioMoves scenario={scenario} />
            ) : (
              <p>Order-level changes are not available for this result.</p>
            )}
          </div>
          <div className="decision-block">
            <h3>All measures</h3>
            <MeasuresTable
              before={before}
              after={after}
              beforeLabel={beforeLabel}
              afterLabel={afterLabel}
            />
          </div>
        </div>
        <details className="disclosure decision-checks">
          <summary>
            {provenance?.validation
              ? `Independent checks passed: ${plural(provenance.validation.operations_checked, 'operation')}`
              : 'No record of the independent checks for this plan'}
          </summary>
          <CheckedRules validation={provenance?.validation} />
        </details>
      </section>
    )

  const latenessList = whyLate ? latenessChanges(whyLate.baseline, whyLate.optimized) : null
  const costs = planCosts(before, after)
  return (
    <>
      <section className="plan-result" aria-label="Decision summary">
        <h2 className="plan-verdict">{planVerdict(before, after)}</h2>
        {costs && <p className="plan-cost">{costs}</p>}
        {isMixedLateness(before, after) && (
          <p className="plan-cost">
            Priority-weighted late hours count each late hour once per priority point, so this total
            can move against the number of late orders.
          </p>
        )}
        <PlanTiles
          before={before}
          after={after}
          continuousFurnaces={(provenance?.continuous_furnace_resource_ids?.length ?? 0) > 0}
        />
        {warnings}
        <StatusLine provenance={provenance} />
        <p className="plan-reference">
          The FIFO reference is deliberately simple: first come, first served at every stage,
          sharing a furnace load only when lots are already waiting. It does not describe how any
          plant runs today.
        </p>
      </section>
      <section className="panel plan-changes" aria-labelledby="plan-changes-heading">
        <h2 id="plan-changes-heading">What changed</h2>
        {latenessList && (
          <div className="decision-grid">
            <div className="decision-block">
              <h3>Late orders</h3>
              <LateOrderChanges changes={latenessList} onFocusOrder={onFocusOrder} />
            </div>
            <div className="decision-block">
              <h3>Late hours by priority</h3>
              <p>Priority 5 is the most urgent.</p>
              <PriorityTable changes={latenessList} />
            </div>
          </div>
        )}
        <div className="decision-block">
          <h3>Finish times and machines</h3>
          {changes ? (
            <Moves changes={changes} dueHours={dueHours} />
          ) : (
            <p>Order-level changes are not available for this result.</p>
          )}
        </div>
        {facts}
      </section>
    </>
  )
}
