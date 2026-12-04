import { ArrowDownRight, ArrowUpRight, CircleCheck, Info, Minus, TriangleAlert } from 'lucide-react'
import { fmt, objectiveLabels } from './api'
import {
  checkedFamilies,
  isMixedLateness,
  lateVerdict,
  methodNote,
  tradeoffRows,
  type ChangeSummary,
  type ScenarioChange,
  type Direction,
  type TradeoffRow,
} from './decisionSummaryData'
import type {
  Metrics,
  ObjectiveComparison,
  ReleaseChange,
  SolverProvenance,
  TransportCheck,
} from './types'
import './DecisionSummary.css'

const directionText: Record<Direction, string> = {
  better: 'Better',
  worse: 'Worse',
  same: 'Same',
  unavailable: 'Unavailable',
}

function DirectionCell({ row }: { row: TradeoffRow }) {
  const icon =
    row.direction === 'same' || row.delta == null ? (
      <Minus size={13} aria-hidden="true" />
    ) : row.delta < 0 ? (
      <ArrowDownRight size={13} aria-hidden="true" />
    ) : (
      <ArrowUpRight size={13} aria-hidden="true" />
    )
  const unit = row.unit === '%' ? ' pp' : ` ${row.unit}`
  return (
    <span className={`decision-direction ${row.direction}`}>
      {icon}
      <span>{directionText[row.direction]}</span>
      {row.delta != null && row.direction !== 'same' && (
        <span className="decision-delta">
          {row.delta > 0 ? '+' : ''}
          {fmt(row.delta)}
          {unit}
        </span>
      )}
    </span>
  )
}

function hours(value: number) {
  return `${fmt(Math.abs(value))} h`
}

export function DecisionSummary({
  kind,
  before,
  after,
  beforeLabel,
  afterLabel,
  provenance,
  changes,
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
  provenance?: SolverProvenance
  changes?: ChangeSummary | null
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
  const rows = tradeoffRows(before, after)
  const method = methodNote(provenance)
  const families = checkedFamilies(provenance?.validation)
  const mixed = isMixedLateness(before, after)
  const titleId = `decision-summary-${kind}`
  return (
    <section
      className={stacked ? 'panel decision-summary stacked' : 'panel decision-summary'}
      aria-labelledby={titleId}
    >
      <div className="panel-heading">
        <div>
          <h2 id={titleId}>Decision summary</h2>
          <p>
            {kind === 'optimization'
              ? 'Proposed plan compared with the illustrative FIFO reference. A planner decides whether to use it.'
              : 'Scenario compared with a reference run on unchanged inputs. Source work orders are unchanged.'}
          </p>
        </div>
      </div>

      <p className="decision-verdict">{lateVerdict(before, after)}</p>
      {mixed && (
        <p className="decision-explainer">
          The solver weighs every late hour by order priority. It can accept more late orders to
          shorten lateness on high-priority orders. Change the solver objective to weigh this
          differently.
        </p>
      )}

      {method && (
        <div className={method.caution ? 'decision-note caution' : 'decision-note'}>
          {method.caution ? (
            <TriangleAlert size={16} aria-hidden="true" />
          ) : (
            <CircleCheck size={16} aria-hidden="true" />
          )}
          <div>
            <b>{method.title}</b>
            <span>{method.detail}</span>
          </div>
        </div>
      )}
      {objective?.proposed_worse && (
        <div className="decision-note caution" role="note">
          <TriangleAlert size={16} aria-hidden="true" />
          <div>
            <b>The {beforeLabel} scores better on the objective this run minimized</b>
            <span>
              On the {objectiveLabels[objective.profile]} objective, the {afterLabel.toLowerCase()}{' '}
              plan scores {objective.proposed_value.toLocaleString('en-US')} and the {beforeLabel}{' '}
              scores {objective.reference_value.toLocaleString('en-US')} (lower is better). Pinned
              operations or the solver time limit can cause this. Find out why before using this
              plan.
            </span>
          </div>
        </div>
      )}
      {releaseChange && (
        <div className="decision-note" role="note">
          <Info size={16} aria-hidden="true" />
          <div>
            <b>
              Compared with the plan released on{' '}
              {new Date(releaseChange.released_at).toLocaleString()}
            </b>
            <span>
              {releaseChange.unchanged} of {releaseChange.compared} shared operations keep their
              machine and time; {releaseChange.retimed} move in time and {releaseChange.reassigned}{' '}
              move to another machine. {releaseChange.added} operations are new and{' '}
              {releaseChange.no_longer_planned} from the release are no longer planned (finished,
              cancelled or replanned).
            </span>
          </div>
        </div>
      )}
      {capacityNoise && (
        <div className="decision-note caution" role="note">
          <TriangleAlert size={16} aria-hidden="true" />
          <div>
            <b>This scenario only removes capacity, yet its model score improved</b>
            <span>
              Taking a resource away cannot improve the best possible plan. The difference comes
              from solver search between two runs that were not proven optimal. Treat changes of
              this size as noise, not as a finding.
            </span>
          </div>
        </div>
      )}
      {crossPlant > 0 && (
        <div
          className={transport?.status === 'feasible' ? 'decision-note' : 'decision-note caution'}
          role="note"
        >
          {transport?.status === 'feasible' ? (
            <CircleCheck size={16} aria-hidden="true" />
          ) : (
            <TriangleAlert size={16} aria-hidden="true" />
          )}
          <div>
            <b>
              {crossPlant} order{crossPlant === 1 ? ' moves' : 's move'} between plants in this plan
            </b>
            <span>
              {transport?.status === 'feasible'
                ? `Fleet and dock capacity checked: ${transport.trips} trip${transport.trips === 1 ? ' fits' : 's fit'}.${after.transport_constrained ? ' The solver planned the trips together with manufacturing.' : ''} An administrator still confirms capacity when releasing the plan.`
                : transport?.status === 'over_capacity'
                  ? `Fleet and dock capacity do not fit this plan. ${transport.detail ?? ''} Releasing it is blocked until capacity changes or the plan is optimized again.`
                  : transport?.status === 'not_checked'
                    ? `Fleet and dock capacity could not be checked for this plan${transport.detail ? `: ${transport.detail}` : ''}. An administrator checks capacity when releasing the plan.`
                    : 'Transfer and handling times are modeled here. Fleet and dock capacity are checked when an administrator releases the plan, not in this comparison.'}
            </span>
          </div>
        </div>
      )}
      {changes?.identical && (
        <div className="decision-note" role="note">
          <Info size={16} aria-hidden="true" />
          <div>
            <b>The two plans are identical</b>
            <span>No operation moved to another resource or time.</span>
          </div>
        </div>
      )}
      {sameAsProfiles.length > 0 && (
        <div className="decision-note" role="note">
          <Info size={16} aria-hidden="true" />
          <div>
            <b>Same plan as the {sameAsProfiles.join(' and ')} objective</b>
            <span>On this data, changing the solver objective did not change the schedule.</span>
          </div>
        </div>
      )}

      <div className="decision-grid">
        <div className="decision-block">
          <h3>What changed</h3>
          {changes ? (
            <>
              <p>
                Of {changes.orders_compared} scheduled orders, {changes.earlier} finish earlier,{' '}
                {changes.later} finish later and {changes.unchanged} are unchanged.{' '}
                {changes.reassigned_orders} order{changes.reassigned_orders === 1 ? '' : 's'} use a
                different machine for at least one step.
              </p>
              {changes.top_moves.length > 0 && (
                <ul className="decision-moves" aria-label="Largest completion changes">
                  {changes.top_moves.map((move) => (
                    <li key={move.work_order_id}>
                      <b>{move.wo_number}</b> finishes {hours(move.completion_delta)}{' '}
                      {move.completion_delta < 0 ? 'earlier' : 'later'} (hour{' '}
                      {fmt(move.before_completion)} → {fmt(move.after_completion)})
                      {move.reassigned.length > 0 && (
                        <span className="decision-fact">
                          {move.reassigned
                            .map((change) => `${change.stage}: ${change.from} → ${change.to}`)
                            .join('; ')}
                        </span>
                      )}
                      {move.late_explanation && (
                        <span className="decision-fact">Still late: {move.late_explanation}</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : scenario ? (
            <>
              <p>
                {scenario.changed} order{scenario.changed === 1 ? '' : 's'} change completion or due
                date. {scenario.newlyLate} become late and {scenario.recovered} are no longer late.
              </p>
              {scenario.top.length > 0 && (
                <ul className="decision-moves" aria-label="Largest completion changes">
                  {scenario.top.map((item) => (
                    <li key={item.work_order_id}>
                      <b>{item.wo_number}</b>{' '}
                      {item.completion_delta_hours === 0
                        ? 'completion unchanged'
                        : `finishes ${hours(item.completion_delta_hours)} ${item.completion_delta_hours < 0 ? 'earlier' : 'later'}`}{' '}
                      (hour {fmt(item.completion_before_hours)} →{' '}
                      {fmt(item.completion_scenario_hours)})
                      {item.late_scenario && !item.late_before && (
                        <span className="decision-fact">Becomes late</span>
                      )}
                      {item.late_before && !item.late_scenario && (
                        <span className="decision-fact">No longer late</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : (
            <p>Order-level changes are not available for this result.</p>
          )}
        </div>

        <div className="decision-block">
          <h3>Trade-off</h3>
          <div
            className="decision-table-wrap"
            role="region"
            aria-label="Trade-off table"
            tabIndex={0}
          >
            <table className="decision-table">
              <caption className="sr-only">
                {beforeLabel} and {afterLabel} values for each modeled measure
              </caption>
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  <th scope="col">{beforeLabel}</th>
                  <th scope="col">{afterLabel}</th>
                  <th scope="col">Change</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <th scope="row">
                      {row.label}
                      {row.note && <small>{row.note}</small>}
                    </th>
                    <td>
                      {fmt(row.before)} {row.unit === '%' ? '%' : row.unit}
                    </td>
                    <td>
                      {fmt(row.after)} {row.unit === '%' ? '%' : row.unit}
                    </td>
                    <td>
                      <DirectionCell row={row} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <details className="decision-checks">
        <summary>
          {families ? (
            <>
              <CircleCheck size={15} aria-hidden="true" />
              Independent checks passed · {provenance?.validation?.operations_checked} operations ·{' '}
              {families.applied.length} rule families
            </>
          ) : (
            <>
              <Info size={15} aria-hidden="true" />
              Validation receipt not recorded for this run
            </>
          )}
        </summary>
        {families ? (
          <>
            <ul>
              {families.applied.map((family) => (
                <li key={family.id}>
                  <b>{family.label}</b> <span>({fmt(family.checked, 0)} checked)</span>
                  <small>{family.description}</small>
                </li>
              ))}
            </ul>
            {families.notApplicable.length > 0 && (
              <p className="decision-fact">
                Nothing to check in this schedule:{' '}
                {families.notApplicable.map((family) => family.label).join(', ')}.
              </p>
            )}
          </>
        ) : (
          <p>
            Every saved plan passes the independent validator before it is stored. Runs saved before
            the receipt was introduced do not list the rule families.
          </p>
        )}
        <p className="decision-fact">
          These are feasibility checks against the modeled constraints, not a measure of plan
          quality.{' '}
          {kind === 'optimization' &&
            'Releasing a plan to the shop floor requires a named administrator.'}
        </p>
      </details>
    </section>
  )
}
