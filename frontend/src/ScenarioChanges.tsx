import { ChevronDown, Truck, Wrench } from 'lucide-react'
import { fmt } from './api'
import {
  orderProblems,
  outageProblems,
  scenarioOrderFields,
  scenarioTimeField,
  type OrderDraft,
  type OutageDraft,
} from './scenarioDrafts'
import type { PlanningStep, Resource, WorkOrder } from './types'

type RowControls<T> = {
  row: T
  rows: T[]
  index: number
  planningStep: PlanningStep
  fieldErrors: Record<string, string>
  onChange: (row: T, fields: string[]) => void
  onRemove: () => void
}

export function OutageRow({
  row,
  rows,
  index,
  planningStep,
  fieldErrors,
  onChange,
  onRemove,
  resources,
}: RowControls<OutageDraft> & { resources: Resource[] }) {
  const id = 'machine-down-' + row.key
  const suffix = index === 0 ? '' : ' ' + (index + 1)
  const { missing, conflict, invalidWindow } = outageProblems(row, rows, resources, planningStep)
  const unit = planningStep < 15 ? 'minute' : 'hour'
  const { max, step } = scenarioTimeField(planningStep)
  const selectionError = missing
    ? 'This machine is no longer available. Choose another option.'
    : conflict
      ? 'Use a full outage or timed outages for this machine.'
      : fieldErrors.down_resource_ids || (!row.window && fieldErrors.resource_outages)
  const windowError =
    row.window &&
    (fieldErrors.resource_outages ||
      (invalidWindow && (row.window.start || row.window.end)
        ? `Enter a valid start and end ${unit} using the limits above.`
        : ''))
  return (
    <div className="scenario-change-row">
      <label className="field-label" htmlFor={id}>
        Machine unavailable{suffix}
      </label>
      <div className={'select-wrap' + (selectionError ? ' has-error' : '')}>
        <Wrench size={16} aria-hidden="true" />
        <select
          id={id}
          value={row.machine}
          aria-invalid={Boolean(selectionError)}
          aria-describedby={id + '-help' + (selectionError ? ' ' + id + '-error' : '')}
          onChange={(event) => {
            const machine = event.target.value
            onChange({ ...row, machine, window: machine ? row.window : null }, [
              'down_resource_ids',
              'resource_outages',
            ])
          }}
        >
          <option value="">No machine outage</option>
          {missing && <option value={row.machine}>Unavailable selection · {row.machine}</option>}
          {resources.map((resource) => (
            <option key={resource.id} value={resource.id}>
              {resource.name} · {resource.stage === 'CNC Machining' ? 'CNC' : resource.stage} ·{' '}
              {resource.plant} · {resource.status}
            </option>
          ))}
        </select>
        <ChevronDown size={15} aria-hidden="true" />
      </div>
      <p className="field-help" id={id + '-help'}>
        Select an active machine to simulate a full or timed outage.
      </p>
      {selectionError && (
        <p className="field-error" id={id + '-error'}>
          Error: {selectionError}
        </p>
      )}
      {row.machine && (
        <label className="field-label scenario-outage-toggle">
          <input
            type="checkbox"
            checked={Boolean(row.window)}
            onChange={(event) =>
              onChange({ ...row, window: event.target.checked ? { start: '', end: '' } : null }, [
                'down_resource_ids',
                'resource_outages',
              ])
            }
          />
          Limit outage to a time window{suffix}
        </label>
      )}
      {row.window && (
        <>
          <div className="scenario-outage-hours">
            {(['start', 'end'] as const).map((endpoint) => (
              <label className="field-label" key={endpoint}>
                {`Outage ${endpoint} ${unit}`}
                {suffix}
                <input
                  value={row.window?.[endpoint] ?? ''}
                  type="number"
                  min={0}
                  max={max}
                  step={step}
                  aria-invalid={Boolean(windowError)}
                  aria-describedby={id + '-hours' + (windowError ? ' ' + id + '-hours-error' : '')}
                  onChange={(event) => {
                    if (row.window)
                      onChange(
                        { ...row, window: { ...row.window, [endpoint]: event.target.value } },
                        ['resource_outages'],
                      )
                  }}
                />
              </label>
            ))}
          </div>
          <p className="field-help" id={id + '-hours'}>
            {planningStep < 15
              ? `Enter minutes from the start of the model. Use ${planningStep}-minute steps from 0 to 60,000.`
              : 'Enter hours from the start of the model. Use 15-minute steps from 0 to 1,000.'}{' '}
            The end must be after the start.
          </p>
        </>
      )}
      {windowError && (
        <p className="field-error" id={id + '-hours-error'}>
          {windowError}
        </p>
      )}
      {index > 0 && (
        <button className="secondary-button" type="button" onClick={onRemove}>
          Remove outage{suffix}
        </button>
      )}
    </div>
  )
}

export function OrderRow({
  row,
  rows,
  index,
  planningStep,
  fieldErrors,
  onChange,
  onRemove,
  orders,
}: RowControls<OrderDraft> & { orders: WorkOrder[] }) {
  const id = 'rush-order-' + row.key
  const suffix = index === 0 ? '' : ' ' + (index + 1)
  const { missing, conflict, invalidOverride } = orderProblems(row, rows, orders, planningStep)
  const fields = scenarioOrderFields(planningStep)
  const selectionError = missing
    ? 'This work order is no longer available. Choose another option.'
    : conflict
      ? 'Choose each work order once per scenario.'
      : fieldErrors.rush_order_ids || (!row.override && fieldErrors.order_overrides)
  const overrideError =
    row.override &&
    (fieldErrors.order_overrides ||
      (invalidOverride
        ? fields.some(({ key }) => row.override?.[key])
          ? 'Check the quantity, due time, and priority limits.'
          : 'Enter at least one work order value to run this scenario.'
        : ''))
  return (
    <div className="scenario-change-row">
      <label className="field-label" htmlFor={id}>
        Priority rush order{suffix}
      </label>
      <div className={'select-wrap' + (selectionError ? ' has-error' : '')}>
        <Truck size={16} aria-hidden="true" />
        <select
          id={id}
          value={row.order}
          aria-invalid={Boolean(selectionError)}
          aria-describedby={id + '-help' + (selectionError ? ' ' + id + '-error' : '')}
          onChange={(event) =>
            onChange({ ...row, order: event.target.value, override: null }, [
              'rush_order_ids',
              'order_overrides',
            ])
          }
        >
          <option value="">No rush order</option>
          {missing && <option value={row.order}>Unavailable selection · {row.order}</option>}
          {orders.map((order) => (
            <option key={order.id} value={order.id}>
              {order.wo_number} · {order.sku_code} · due {fmt(order.due_date_hours)}h
            </option>
          ))}
        </select>
        <ChevronDown size={15} aria-hidden="true" />
      </div>
      <p className="field-help" id={id + '-help'}>
        The rush preset uses priority 5 and a due time capped at 24 hours.
      </p>
      {selectionError && (
        <p className="field-error" id={id + '-error'}>
          Error: {selectionError}
        </p>
      )}
      {row.order && !missing && (
        <label className="field-label scenario-outage-toggle">
          <input
            type="checkbox"
            checked={row.override !== null}
            onChange={(event) =>
              onChange(
                {
                  ...row,
                  override: event.target.checked
                    ? { quantity: '', due_date_hours: '', priority: '' }
                    : null,
                },
                ['rush_order_ids', 'order_overrides'],
              )
            }
          />
          Set work order values manually{suffix}
        </label>
      )}
      {row.override && !missing && (
        <>
          <div className="scenario-outage-hours">
            {fields.map(({ key, label, min, max, step }) => (
              <label key={key} className="field-label">
                {label}
                {suffix}
                <input
                  type="number"
                  min={min}
                  max={max}
                  step={step}
                  value={row.override?.[key] ?? ''}
                  aria-describedby={
                    id + '-override-help' + (overrideError ? ' ' + id + '-override-error' : '')
                  }
                  aria-invalid={Boolean(overrideError)}
                  aria-errormessage={overrideError ? id + '-override-error' : undefined}
                  onChange={(event) => {
                    if (row.override)
                      onChange(
                        { ...row, override: { ...row.override, [key]: event.target.value } },
                        ['order_overrides'],
                      )
                  }}
                />
              </label>
            ))}
          </div>
          <p className="field-help" id={id + '-override-help'}>
            Enter at least one value. Quantity replaces the increased quantity for this order.{' '}
            {planningStep < 15
              ? `Due time uses planning minutes in ${planningStep}-minute steps.`
              : 'Due time uses planning hours in 15-minute steps.'}{' '}
            A negative due time means already due. Priority is 1 to 5.
          </p>
        </>
      )}
      {overrideError && (
        <p className="field-error" id={id + '-override-error'}>
          Error: {overrideError}
        </p>
      )}
      {index > 0 && (
        <button className="secondary-button" type="button" onClick={onRemove}>
          Remove work order{suffix}
        </button>
      )}
    </div>
  )
}
