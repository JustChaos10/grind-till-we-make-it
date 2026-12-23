import { useId } from 'react'
import type { ReactNode } from 'react'
import { ArrowRight, X } from 'lucide-react'
import { furnaceCycleKey } from './api'
import { hourNumber, hours, planningDay, plural } from './format'
import { LocalOperationTime } from './PlanningClock'
import { stages, stageStyle } from './stages'
import { lateWords, timeRange } from './scheduleRange'
import type { OrderResult, TimelineOperation } from './scheduleRange'
import type { InputProvenance } from './types'
import { Chip } from './ui'

export type PinAction = {
  isPinned: (operation: TimelineOperation) => boolean
  onToggle: (operation: TimelineOperation) => void
  disabledReason?: string | null
  status?: string
}

/** "Sintering F-3", or only the machine when its name already says the stage, as in "CNC-2". */
function stepName({ stage, resource_name: machine }: TimelineOperation) {
  const short = stages.find((item) => item.name === stage)?.short ?? stage
  return machine.toLowerCase().startsWith(short.toLowerCase()) ? machine : `${short} ${machine}`
}

function daysAndLength(start: number, end: number) {
  const first = planningDay(start)
  // A step that ends exactly at midnight still belongs to the day before.
  const last = planningDay(Math.max(start, end - 0.01))
  return `${first === last ? first : `${first} to ${last.toLowerCase()}`}, ${hours(end - start)}`
}

function Fact({ label, note, children }: { label: string; note?: ReactNode; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>
        {children} {note && <small>{note}</small>}
      </dd>
    </div>
  )
}

function ResultFact({
  result: { late, hoursLate },
  note,
}: {
  result: OrderResult
  note?: ReactNode
}) {
  return (
    <Fact label="Order finishes" note={note}>
      <Chip tone={late === null ? undefined : late ? 'bad' : 'good'}>
        {lateWords({ late, hoursLate })}
      </Chip>
    </Fact>
  )
}

/** The strip above the chart: one order's step and route, or the orders sharing a furnace load. */
export function GanttDetail({
  factsId,
  operation,
  sharedOrders,
  operations,
  selectable,
  shortNumbers,
  resultOf,
  due,
  provenance,
  pinAction,
  onSelect,
  onSelectLoad,
  onClear,
}: {
  factsId: string
  operation: TimelineOperation
  /** Order ids picked together from one furnace load, or null when one order is selected. */
  sharedOrders: string[] | null
  operations: TimelineOperation[]
  /** False for operations hidden by a filter, which are named but cannot be opened. */
  selectable: (operation: TimelineOperation) => boolean
  shortNumbers: ReadonlyMap<string, string>
  resultOf: (operation: TimelineOperation) => OrderResult
  due?: number
  provenance?: InputProvenance | null
  pinAction?: PinAction
  onSelect: (operation: TimelineOperation) => void
  onSelectLoad: (members: TimelineOperation[]) => void
  onClear: () => void
}) {
  const id = useId()
  const loadKey = furnaceCycleKey(operation)
  const loadMembers = loadKey
    ? operations.filter((item) => furnaceCycleKey(item) === loadKey)
    : [operation]
  const clear = (
    <button type="button" aria-label="Clear selection" onClick={onClear}>
      <X size={16} aria-hidden="true" />
      <span className="gantt-clear">Clear</span>
    </button>
  )

  if (sharedOrders) {
    // One sintering step per order in this plan, which may now sit in different furnace loads.
    const lots = operations.filter(
      (item) => item.stage === operation.stage && sharedOrders.includes(item.work_order_id),
    )
    const loads = new Set(lots.map((item) => furnaceCycleKey(item) ?? item))
    const together = loads.size === 1
    const others = together ? loadMembers.length - lots.length : 0
    const start = Math.min(...lots.map((item) => item.start_hour))
    const end = Math.max(...lots.map((item) => item.end_hour))
    const results = [...new Map(lots.map((item) => [item.work_order_id, resultOf(item)])).values()]
    const late = results.filter((result) => result.late).length
    const unknown = results.some((result) => result.late === null)
    return (
      <>
        <div className="gantt-top">
          <dl className="gantt-facts" id={factsId}>
            <Fact label="Selected" note="From one furnace load">
              <strong>{plural(sharedOrders.length, 'lot')}</strong>
            </Fact>
            <Fact
              label="In this plan"
              note={
                together
                  ? `${operation.plant}${others > 0 ? `, with ${plural(others, 'other lot')}` : ''}`
                  : 'Not all in the same load'
              }
            >
              {together
                ? `One furnace load on ${operation.resource_name}`
                : plural(loads.size, 'different furnace load')}
            </Fact>
            <Fact
              label="Time"
              note={together ? daysAndLength(start, end) : 'First start to last finish'}
            >
              {timeRange({ start_hour: start, end_hour: end })}
            </Fact>
            <Fact label="Orders finish">
              <Chip tone={unknown ? undefined : late ? 'bad' : 'good'}>
                {unknown
                  ? 'Status unavailable'
                  : late
                    ? `${late} of ${results.length} late`
                    : `All ${results.length} on time`}
              </Chip>
            </Fact>
          </dl>
          <div className="gantt-actions">{clear}</div>
        </div>
        <div className="gantt-follow">
          <span id={`${id}-orders`}>Follow one order:</span>
          <ul aria-labelledby={`${id}-orders`}>
            {lots.map((item, index) => (
              <li key={`${item.work_order_id}-${index}`}>
                <button
                  type="button"
                  disabled={!selectable(item)}
                  aria-label={`${item.wo_number}, ${lateWords(resultOf(item)).toLowerCase()}`}
                  onClick={() => onSelect(item)}
                >
                  {shortNumbers.get(item.wo_number) ?? item.wo_number}
                  {resultOf(item).late && <small>late</small>}
                </button>
              </li>
            ))}
          </ul>
        </div>
      </>
    )
  }

  const route = operations
    .filter((item) => item.work_order_id === operation.work_order_id)
    .sort((a, b) => a.start_hour - b.start_hour || a.end_hour - b.end_hour)
  const finish = Math.max(...route.map((item) => item.end_hour))
  const pinBlocked = pinAction?.disabledReason
  return (
    <>
      <div className="gantt-top">
        <dl className="gantt-facts" id={factsId}>
          <Fact label="Order" note={operation.sku_code}>
            <strong>{operation.wo_number}</strong>
          </Fact>
          <Fact
            label="Step"
            note={
              <>
                {operation.plant}
                {loadMembers.length > 1 && (
                  <>
                    {', '}
                    <button
                      type="button"
                      className="gantt-inline"
                      onClick={() => onSelectLoad(loadMembers)}
                    >
                      1 of {loadMembers.length} lots in this load
                    </button>
                  </>
                )}
              </>
            }
          >
            {operation.stage} on {operation.resource_name}
          </Fact>
          <Fact label="Time" note={daysAndLength(operation.start_hour, operation.end_hour)}>
            {timeRange(operation)}
          </Fact>
          {due != null && (
            <Fact label="Order due" note={due >= 0 ? planningDay(due) : 'Before this plan starts'}>
              {due >= 0 ? `Hour ${hourNumber(due)}` : `${hours(-due)} before hour 0`}
            </Fact>
          )}
          <ResultFact
            result={resultOf(operation)}
            note={`Hour ${hourNumber(finish)}, ${planningDay(Math.max(0, finish - 0.01)).toLowerCase()}`}
          />
          {operation.delay_reason && (
            <div className="gantt-wait">
              <dt>Before this step</dt>
              <dd>{operation.delay_reason}</dd>
            </div>
          )}
        </dl>
        <div className="gantt-actions">
          <details className="gantt-more">
            <summary>More detail</summary>
            <div>
              <LocalOperationTime
                className="gantt-local-time"
                provenance={provenance}
                operation={operation}
              />
              {(operation.batch_id || operation.stage === 'Sintering') && (
                <p>Furnace load code: {operation.batch_id ?? 'not recorded'}.</p>
              )}
              <p>A step in this model, not a committed production order.</p>
            </div>
          </details>
          {clear}
        </div>
      </div>
      <div className="gantt-follow">
        <ol aria-label={`Route of ${operation.wo_number}`}>
          {route.map((item, index) => (
            <li key={item.operation_key ?? `${item.stage}-${index}`}>
              {index > 0 && <ArrowRight size={14} aria-hidden="true" />}
              <button
                type="button"
                className={stageStyle(item.stage)}
                disabled={!selectable(item)}
                aria-current={item === operation ? 'step' : undefined}
                onClick={() => onSelect(item)}
              >
                <i aria-hidden="true" />
                {stepName(item)}
              </button>
            </li>
          ))}
        </ol>
        {pinAction && (
          <button
            type="button"
            className="gantt-pin"
            disabled={Boolean(pinBlocked)}
            aria-describedby={pinBlocked ? `${id}-pin-reason` : undefined}
            onClick={() => pinAction.onToggle(operation)}
          >
            {pinAction.isPinned(operation)
              ? 'Remove pin'
              : 'Pin this machine and time for the next run'}
          </button>
        )}
      </div>
      {pinAction && (
        <p className="gantt-pin-note">
          {pinBlocked && <span id={`${id}-pin-reason`}>{pinBlocked}</span>}
          <span role="status">{pinAction.status}</span>
        </p>
      )}
    </>
  )
}
