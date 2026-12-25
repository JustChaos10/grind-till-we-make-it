import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ChevronRight, Download } from 'lucide-react'
import { fmt, furnaceCycleKey, objectiveLabels, solverSummary } from './api'
import { verifiableReplay } from './appHelpers'
import type { FreezeWindow, OperationPin } from './DataDetails'
import { LoadState } from './DataPage'
import { atHour, hourNumber, measureNames, plural, solverStatusLabel } from './format'
import { localTime } from './labels'
import { LocalOperationTime, PlanningClock } from './PlanningClock'
import { PublishedComparison } from './PublishedComparison'
import { SavedScheduleComparison } from './SavedScheduleComparison'
import { planName, type Operation, type ScheduleDetail } from './savedSchedules'
import type { Resource, ScenarioModifiers, WorkOrder } from './types'
import { Tile } from './ui'
import { useLoaded } from './useLoaded'

const MAX_OPERATION_PINS = 100
const MAX_FREEZE_OPERATIONS = 3000
/** Above this many operations the table's columns get fixed widths: measuring every cell takes too long. */
const LONG_PLAN = 1000

export type PlanActions = {
  canReplay: boolean
  onReplay: (id: string, verify?: boolean) => void
  pins: OperationPin[]
  freezeWindow: FreezeWindow | null
  canEditPins: boolean
  onTogglePin: (group: OperationPin[]) => void
  onSetFreezeWindow: (window: FreezeWindow) => void
  onOpenOptimizer: () => void
}
export type PlanReference = { id: string; name: string }
type Names = { order: (id: string) => string; machine: (id: string) => string }

const isDetail = (value: ScheduleDetail) => Array.isArray(value?.operations)

function SavedScenarioInputs({ inputs, names }: { inputs: ScenarioModifiers; names: Names }) {
  const outages = inputs.resource_outages ?? []
  const changes = inputs.order_overrides ?? []
  const unchanged =
    !inputs.down_resource_ids.length &&
    !outages.length &&
    !inputs.rush_order_ids.length &&
    !changes.length &&
    !inputs.demand_spike_pct
  return (
    <section className="data-subsection" aria-labelledby="scenario-inputs-heading">
      <h3 id="scenario-inputs-heading">What this scenario changed</h3>
      <ul className="plain-list">
        {inputs.down_resource_ids.map((id) => (
          <li key={id}>{names.machine(id)} is out for the whole plan</li>
        ))}
        {outages.map((outage) => (
          <li key={`${outage.resource_id}/${outage.start_hour}`}>
            {names.machine(outage.resource_id)} is out from {atHour(outage.start_hour)} to{' '}
            {atHour(outage.end_hour)}
          </li>
        ))}
        {inputs.rush_order_ids.map((id) => (
          <li key={id}>{names.order(id)} is a rush order</li>
        ))}
        {changes.map((change) => (
          <li key={change.work_order_id}>
            {names.order(change.work_order_id)} changes to{' '}
            {[
              change.quantity !== undefined && `quantity ${fmt(change.quantity, 0)}`,
              change.due_date_hours !== undefined && `due ${atHour(change.due_date_hours)}`,
              change.priority !== undefined && `priority ${change.priority}`,
            ]
              .filter(Boolean)
              .join(', ')}
          </li>
        ))}
        {inputs.demand_spike_pct > 0 && <li>Demand increase: {fmt(inputs.demand_spike_pct)}%</li>}
        {unchanged && <li>Nothing. It ran on the factory data as it was.</li>}
      </ul>
    </section>
  )
}

/** Pick operations, or everything before a cutoff, that the next optimization must keep. */
function KeepInNextPlan({
  detail,
  actions,
}: {
  detail: ScheduleDetail
  actions: Pick<
    PlanActions,
    'pins' | 'freezeWindow' | 'canEditPins' | 'onSetFreezeWindow' | 'onOpenOptimizer'
  >
}) {
  const { pins, freezeWindow, canEditPins, onSetFreezeWindow, onOpenOptimizer } = actions
  const [freezeCutoff, setFreezeCutoff] = useState('')
  const cutoffStep = detail.provenance?.planning_step_minutes ?? 15
  const minuteCutoff = cutoffStep < 15
  const cutoffMinutes = Number(freezeCutoff) * (minuteCutoff ? 1 : 60)
  const beforeHour = Math.round((cutoffMinutes / 60) * 1e9) / 1e9
  const validCutoff =
    cutoffMinutes > 0 && cutoffMinutes <= 60000 && Number.isInteger(cutoffMinutes / cutoffStep)
  const freezeOperations = validCutoff
    ? detail.operations.filter((operation) => operation.start_hour < beforeHour)
    : []
  const freezeHasInvalidBatch = freezeOperations.some(
    (operation) =>
      (operation.batch_id !== null) !==
      (operation.stage === 'Sintering' &&
        !detail.provenance?.continuous_furnace_resource_ids?.includes(operation.resource_id)),
  )
  const canSetFreeze =
    canEditPins &&
    pins.length === 0 &&
    freezeOperations.length > 0 &&
    freezeOperations.length <= MAX_FREEZE_OPERATIONS &&
    !freezeHasInvalidBatch

  let cutoffHelp: string
  if (pins.length > 0) {
    cutoffHelp = 'Clear the single pins in the optimizer before setting a freeze window.'
  } else if (!validCutoff) {
    cutoffHelp = `Use steps of ${cutoffStep} minutes. Only operations that start before the cutoff are kept.`
  } else {
    const verb = freezeOperations.length === 1 ? 'starts' : 'start'
    cutoffHelp = `${plural(freezeOperations.length, 'operation')} ${verb} before the cutoff.`
    if (freezeOperations.length > MAX_FREEZE_OPERATIONS)
      cutoffHelp += ` Choose an earlier cutoff that keeps at most ${fmt(MAX_FREEZE_OPERATIONS, 0)}.`
    if (freezeHasInvalidBatch)
      cutoffHelp += ' Choose an earlier cutoff that leaves out incomplete furnace load records.'
  }

  return (
    <section className="data-subsection" aria-labelledby="keep-heading">
      <h3 id="keep-heading">Keep part of this plan in the next one</h3>
      <p>
        Pin single operations in the table below, or freeze everything that starts before a cutoff.
        The next optimization keeps their machine and hours. A furnace load is pinned whole, and at
        most {MAX_OPERATION_PINS} operations from one plan can be pinned.
      </p>
      <form
        className="freeze-form"
        onSubmit={(event) => {
          event.preventDefault()
          if (canSetFreeze) onSetFreezeWindow({ scheduleId: detail.id, beforeHour })
        }}
      >
        <div className="data-field">
          <label htmlFor="freeze-cutoff">
            {minuteCutoff ? 'Freeze before plan minute' : 'Freeze before plan hour'}
          </label>
          <input
            id="freeze-cutoff"
            type="number"
            aria-describedby="freeze-help"
            min={minuteCutoff ? cutoffStep : 0.25}
            max={minuteCutoff ? 60000 : 1000}
            step={minuteCutoff ? cutoffStep : 0.25}
            value={freezeCutoff}
            onChange={(event) => setFreezeCutoff(event.target.value)}
            required
          />
        </div>
        <button type="submit" className="secondary-button" disabled={!canSetFreeze}>
          Set freeze window
        </button>
        <p id="freeze-help" role="status">
          {cutoffHelp}
        </p>
      </form>
      {(freezeWindow || pins.length > 0) && (
        <p className="reference-note" role="status">
          {freezeWindow
            ? `Everything before ${atHour(freezeWindow.beforeHour)} will be kept.`
            : `${plural(pins.length, 'operation')} pinned for the next plan.`}{' '}
          <button type="button" className="link-button" onClick={onOpenOptimizer}>
            Go to optimizer
          </button>
        </p>
      )}
    </section>
  )
}

type OperationRow = {
  operation: Operation
  order: string
  machine: string
  stage: string
  /** The furnace load, or the single operation, that one pin keeps. */
  group?: Operation[]
  isLoad: boolean
}

/** One operation. Memoized: a pin changes its own row or load, not thousands of others. */
const OperationTableRow = memo(function OperationTableRow({
  row: { operation, order, machine, stage, group, isLoad },
  provenance,
  canPin,
  pinned,
  pinDisabled,
  onPin,
}: {
  row: OperationRow
  provenance: ScheduleDetail['provenance']
  canPin: boolean
  pinned: boolean
  pinDisabled: boolean
  onPin: (group: Operation[]) => void
}) {
  return (
    <tr>
      <th scope="row">{order}</th>
      <td>{stage}</td>
      <td>{machine}</td>
      <td className="numeric">{hourNumber(operation.start_hour)}</td>
      <td className="numeric">{hourNumber(operation.end_hour)}</td>
      {provenance?.resource_calendar_timezones && (
        <td>
          <LocalOperationTime provenance={provenance} operation={operation} />
        </td>
      )}
      <td className="numeric">{hourNumber(operation.modeled_wait_hours)}</td>
      {canPin && (
        <td>
          {group && (
            <button
              type="button"
              className="pin-button"
              aria-label={
                isLoad
                  ? `Pin furnace load for ${order} (${plural(group.length, 'operation')})`
                  : `Pin ${operation.stage} for ${order}`
              }
              aria-pressed={pinned}
              disabled={pinDisabled}
              onClick={() => onPin(group)}
            >
              {pinned ? 'Pinned' : isLoad ? 'Pin load' : 'Pin'}
            </button>
          )}
        </td>
      )}
    </tr>
  )
})

function OperationsTable({
  detail,
  names,
  canPin,
  actions: { pins, freezeWindow, canEditPins, onTogglePin },
}: {
  detail: ScheduleDetail
  names: Names
  canPin: boolean
  actions: Pick<PlanActions, 'pins' | 'freezeWindow' | 'canEditPins' | 'onTogglePin'>
}) {
  const { provenance, operations } = detail
  const rows = useMemo(() => {
    const loads = new Map<string, Operation[]>()
    for (const operation of operations) {
      const key = furnaceCycleKey(operation)
      if (key === null) continue
      const members = loads.get(key)
      if (members) members.push(operation)
      else loads.set(key, [operation])
    }
    return operations.map((operation): OperationRow => {
      const load = furnaceCycleKey(operation)
      const continuous = provenance?.continuous_furnace_resource_ids?.includes(
        operation.resource_id,
      )
      return {
        operation,
        order: names.order(operation.work_order_id),
        machine: names.machine(operation.resource_id),
        stage: continuous ? `${operation.stage} (continuous feed)` : operation.stage,
        group:
          load !== null
            ? loads.get(load)
            : (operation.stage !== 'Sintering' || continuous) && operation.batch_id === null
              ? [operation]
              : undefined,
        isLoad: load !== null,
      }
    })
  }, [operations, provenance, names])
  const pinnedIds = new Set(pins.map((pin) => pin.id))
  const pinsClosed =
    !canEditPins || freezeWindow !== null || (pins.length > 0 && pins[0].scheduleId !== detail.id)

  // The rows keep one handler for good; it calls the newest one it was given.
  const togglePin = useRef(onTogglePin)
  useEffect(() => {
    togglePin.current = onTogglePin
  }, [onTogglePin])
  const onPin = useCallback(
    (group: Operation[]) =>
      togglePin.current(group.map((member) => ({ ...member, scheduleId: detail.id }))),
    [detail.id],
  )

  return (
    <section className="data-subsection" aria-labelledby="operations-heading">
      <h3 id="operations-heading">
        {plural(operations.length, 'planned operation')}
        <span className="sr-only"> in this plan</span>
      </h3>
      <p>
        Hours count from the plan start. The wait is the planned gap since the order&apos;s previous
        step.
      </p>
      <div
        className="data-table-wrap bounded-table"
        role="region"
        aria-label="Saved schedule operations"
        tabIndex={0}
      >
        <table className={operations.length > LONG_PLAN ? 'data-table long-plan' : 'data-table'}>
          <thead>
            <tr>
              <th scope="col">Work order</th>
              <th scope="col">Stage</th>
              <th scope="col">Machine</th>
              <th scope="col" className="numeric">
                Start (hour)
              </th>
              <th scope="col" className="numeric">
                End (hour)
              </th>
              {provenance?.resource_calendar_timezones && <th scope="col">Local time</th>}
              <th scope="col" className="numeric">
                Wait before (h)
              </th>
              {canPin && <th scope="col">Keep in next plan</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const missing = row.group?.filter((member) => !pinnedIds.has(member.id)).length ?? 0
              return (
                <OperationTableRow
                  key={row.operation.id}
                  row={row}
                  provenance={provenance}
                  canPin={canPin}
                  pinned={row.group !== undefined && missing === 0}
                  pinDisabled={pinsClosed || pins.length + missing > MAX_OPERATION_PINS}
                  onPin={onPin}
                />
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function TechnicalDetails({ detail }: { detail: ScheduleDetail }) {
  const { provenance } = detail
  const rows: [string, ReactNode][] = [['Schedule ID', <code key="id">{detail.id}</code>]]
  if (provenance) {
    rows.push(['Solver', solverSummary(provenance)])
    if (provenance.cp_sat_status)
      rows.push(['Solver status', provenance.cp_sat_status.replaceAll('_', ' ').toLowerCase()])
    if (provenance.solver_config) {
      const { time_limit_seconds, random_seed, search_workers } = provenance.solver_config
      rows.push([
        'Solver settings',
        `${time_limit_seconds} s limit, seed ${random_seed}, ${plural(search_workers, 'search worker')}`,
      ])
    }
    rows.push(['Definition set', provenance.metric_definition_version])
    rows.push(['Input fingerprint', <code key="input">{detail.input_snapshot_id}</code>])
  }
  return (
    <details className="disclosure data-subsection">
      <summary>
        <ChevronRight size={16} aria-hidden="true" />
        Technical details
      </summary>
      <div className="technical-details">
        <p>
          {detail.provenance_note} {detail.time_origin}
        </p>
        <PlanningClock provenance={provenance} />
        <dl>
          {rows.map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </div>
    </details>
  )
}

/** One saved plan: its figures, comparisons, what to keep next time, and every operation. */
export function SavedSchedule({
  id,
  resources,
  orders,
  reference,
  onReference,
  onBack,
  onOpen,
  actions,
}: {
  id: string
  resources: Resource[]
  orders: WorkOrder[]
  reference: PlanReference | null
  onReference: (reference: PlanReference | null) => void
  onBack: () => void
  onOpen: (id: string) => void
  actions: PlanActions
}) {
  const heading = useRef<HTMLHeadingElement>(null)
  const {
    data: detail,
    busy,
    error,
    reload,
  } = useLoaded<ScheduleDetail>(`/api/schedules/${encodeURIComponent(id)}`, isDetail)
  const loadedId = detail?.id
  useEffect(() => {
    if (loadedId) heading.current?.focus()
  }, [loadedId])
  // Saved operations hold ids only. A record that has since been removed keeps its id.
  const names = useMemo<Names>(() => {
    const orderNames = new Map(orders.map((order) => [order.id, order.wo_number]))
    // The plan names its own orders, including those that have closed since.
    for (const { work_order_id, wo_number } of detail?.operations ?? [])
      if (wo_number) orderNames.set(work_order_id, wo_number)
    const machineNames = new Map(resources.map((resource) => [resource.id, resource.name]))
    return {
      order: (key) => orderNames.get(key) ?? key,
      machine: (key) => machineNames.get(key) ?? key,
    }
  }, [orders, resources, detail])

  const back = (
    <button className="text-button back-button" type="button" onClick={onBack}>
      <ArrowLeft size={16} aria-hidden="true" />
      All saved schedules
    </button>
  )
  if (!detail)
    return (
      <section className="panel" aria-label="Saved schedule">
        {back}
        <LoadState
          busy={busy}
          error={error}
          loaded={false}
          what="saved schedule"
          onRetry={reload}
        />
      </section>
    )

  const { provenance, metrics } = detail
  const name = planName(detail)
  const label = `${name}, saved ${localTime(detail.created_at)}`
  const canPin = Boolean(
    detail.input_snapshot_id && ['NAIVE_ERP', 'INDOFLOW_OPTIMIZED'].includes(detail.mode),
  )
  // A scenario is always compared with the plan it was measured against.
  const ownReference = provenance?.reference_schedule_version_id
  const compareWith = ownReference
    ? { id: ownReference, name: 'the reference plan of this scenario' }
    : reference
  const isReference = reference?.id === detail.id

  return (
    <section className="panel" aria-label="Saved schedule">
      {back}
      <div className="panel-heading data-heading">
        <div>
          <h2 ref={heading} tabIndex={-1} className="schedule-title">
            {name}
          </h2>
          <p>
            Saved <time dateTime={detail.created_at}>{localTime(detail.created_at)}</time>
            {provenance?.objective_profile &&
              `. Goal: ${objectiveLabels[provenance.objective_profile].toLowerCase()}`}
            . {solverStatusLabel(provenance?.solver_status)}.
            {detail.archived_at && (
              <>
                {' '}
                Archived <time dateTime={detail.archived_at}>{localTime(detail.archived_at)}</time>.
              </>
            )}
          </p>
        </div>
        <div className="schedule-actions">
          {provenance?.scenario_name && (
            <>
              <button
                className="secondary-button"
                disabled={!actions.canReplay}
                onClick={() => actions.onReplay(detail.id)}
                type="button"
              >
                {provenance.replay_snapshot_version
                  ? 'Replay original inputs'
                  : 'Replay on current data'}
              </button>
              {verifiableReplay(provenance.replay_verification) && (
                <button
                  className="secondary-button"
                  disabled={!actions.canReplay}
                  onClick={() => actions.onReplay(detail.id, true)}
                  type="button"
                >
                  Verify exact replay
                </button>
              )}
            </>
          )}
          <button
            className="secondary-button"
            aria-pressed={isReference}
            onClick={() => onReference(isReference ? null : { id: detail.id, name: label })}
            type="button"
          >
            {isReference ? 'Stop comparing with this plan' : 'Compare with another plan'}
          </button>
          <a
            className="secondary-button"
            href={`/api/schedules/${encodeURIComponent(detail.id)}/operations.csv`}
          >
            <Download size={15} aria-hidden="true" />
            Download operations (CSV)
          </a>
        </div>
      </div>
      {isReference && (
        <p className="reference-note" role="status">
          Now open another plan to compare it with this one.{' '}
          <button className="link-button" type="button" onClick={onBack}>
            Choose a plan
          </button>
        </p>
      )}
      {provenance?.scenario_name && (
        <p className="data-note">
          <a href={`?schedule=${encodeURIComponent(detail.id)}#data`}>Shareable scenario link</a>
          {provenance.replay_verification?.reproducible === false &&
            '. An exact replay is not available: this search stopped on the time safety limit, so it cannot be reproduced exactly.'}
        </p>
      )}
      <div className="tile-row">
        <Tile label={measureNames.late_orders} value={fmt(metrics?.late_orders, 0)} />
        <Tile
          label={measureNames.weighted_tardiness_hours}
          value={hourNumber(metrics?.weighted_tardiness_hours)}
          unit={metrics?.weighted_tardiness_hours == null ? undefined : 'h'}
          note="Late hours times order priority"
        />
        <Tile
          label={measureNames.makespan_hours}
          value={hourNumber(metrics?.makespan_hours)}
          unit={metrics?.makespan_hours == null ? undefined : 'h'}
          note="Hours from the start of the plan"
        />
        <Tile label={measureNames.furnace_runs} value={fmt(metrics?.furnace_runs, 0)} />
        <Tile
          label={measureNames.furnace_batch_efficiency_pct}
          value={fmt(metrics?.furnace_batch_efficiency_pct)}
          unit={metrics?.furnace_batch_efficiency_pct == null ? undefined : '%'}
        />
      </div>
      {provenance?.scenario_inputs && (
        <SavedScenarioInputs inputs={provenance.scenario_inputs} names={names} />
      )}
      {provenance?.operation_pins && (
        <p>
          This run kept {plural(provenance.operation_pins.source_operation_ids.length, 'operation')}{' '}
          from an earlier plan
          {provenance.operation_pins.freeze_before_hour != null &&
            `, everything before ${atHour(provenance.operation_pins.freeze_before_hour)}`}
          .{' '}
          <button
            className="link-button"
            type="button"
            onClick={() => onOpen(provenance.operation_pins!.source_schedule_id)}
          >
            Open the earlier plan
          </button>
        </p>
      )}
      {compareWith && compareWith.id !== detail.id && (
        <SavedScheduleComparison
          key={`${compareWith.id}/${detail.id}`}
          reference={compareWith}
          scheduleId={detail.id}
          orderName={names.order}
        />
      )}
      {detail.mode === 'INDOFLOW_OPTIMIZED' && detail.input_snapshot_id && (
        <PublishedComparison key={detail.id} scheduleId={detail.id} />
      )}
      {canPin && <KeepInNextPlan detail={detail} actions={actions} />}
      <OperationsTable detail={detail} names={names} canPin={canPin} actions={actions} />
      <TechnicalDetails detail={detail} />
    </section>
  )
}
