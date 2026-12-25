import { useMemo } from 'react'
import { ChevronDown } from 'lucide-react'
import { hourNumber } from './format'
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
}

const rowSuffix = (index: number) => (index === 0 ? '' : ' ' + (index + 1))

export function OutageRow({
  row,
  rows,
  index,
  planningStep,
  fieldErrors,
  onChange,
  onRemove,
  resources,
}: RowControls<OutageDraft> & { resources: Resource[]; onRemove: () => void }) {
  const id = 'machine-down-' + row.key
  const suffix = rowSuffix(index)
  const { missing, conflict, invalidWindow } = outageProblems(row, rows, resources, planningStep)
  const unit = planningStep < 15 ? 'minute' : 'hour'
  const { max, step } = scenarioTimeField(planningStep)
  const selectionError = missing
    ? 'This machine is no longer available. Choose another option.'
    : conflict
      ? 'This machine is listed twice. Use set hours in both rows, or remove one.'
      : fieldErrors.down_resource_ids || (!row.window && fieldErrors.resource_outages)
  const windowError =
    row.window &&
    (fieldErrors.resource_outages ||
      (invalidWindow && (row.window.start || row.window.end)
        ? `Enter a valid start and end ${unit} within the limits.`
        : ''))
  return (
    <div className="lab-field">
      <label htmlFor={id}>Machine unavailable{suffix}</label>
      <div className={'select-wrap' + (selectionError ? ' has-error' : '')}>
        <select
          id={id}
          value={row.machine}
          aria-invalid={Boolean(selectionError)}
          aria-describedby={selectionError ? id + '-error' : undefined}
          onChange={(event) => {
            const machine = event.target.value
            onChange({ ...row, machine, window: machine ? row.window : null }, [
              'down_resource_ids',
              'resource_outages',
            ])
          }}
        >
          <option value="">None</option>
          {missing && <option value={row.machine}>Unavailable selection · {row.machine}</option>}
          {resources.map((resource) => (
            <option key={resource.id} value={resource.id}>
              {resource.name} · {resource.stage} · {resource.plant}
            </option>
          ))}
        </select>
        <ChevronDown size={15} aria-hidden="true" />
      </div>
      {selectionError && (
        <p className="field-error" id={id + '-error'}>
          {selectionError}
        </p>
      )}
      {row.machine && (
        <fieldset className="lab-choices">
          <legend className="sr-only">How long{suffix}</legend>
          {[
            { label: 'Whole plan', window: null },
            { label: 'Set hours', window: { start: '', end: '' } },
          ].map((option) => (
            <label key={option.label}>
              <input
                type="radio"
                name={id + '-length'}
                checked={Boolean(row.window) === Boolean(option.window)}
                onChange={() =>
                  onChange({ ...row, window: option.window }, [
                    'down_resource_ids',
                    'resource_outages',
                  ])
                }
              />
              {option.label}
            </label>
          ))}
        </fieldset>
      )}
      {row.window && (
        <>
          <div className="lab-pair">
            {(['start', 'end'] as const).map((endpoint) => (
              <div className="lab-field" key={endpoint}>
                <label htmlFor={`${id}-${endpoint}`}>
                  {`${endpoint === 'start' ? 'From' : 'To'} ${unit}`}
                  {suffix}
                </label>
                <input
                  id={`${id}-${endpoint}`}
                  className="lab-input"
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
              </div>
            ))}
          </div>
          <p className="field-help" id={id + '-hours'}>
            {planningStep < 15
              ? `Minutes after the plan starts, in ${planningStep}-minute steps, up to 60,000.`
              : 'Hours after the plan starts, in quarter hours, up to 1,000.'}
          </p>
        </>
      )}
      {windowError && (
        <p className="field-error" id={id + '-hours-error'}>
          {windowError}
        </p>
      )}
      {index > 0 && (
        <button className="text-button" type="button" onClick={onRemove}>
          Remove machine{suffix}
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
  orders,
}: RowControls<OrderDraft> & { orders: WorkOrder[] }) {
  const id = 'rush-order-' + row.key
  const suffix = rowSuffix(index)
  const { missing, conflict } = orderProblems(row, rows, orders, planningStep)
  // One option for every open order: rebuilt when the orders change, not on every keystroke.
  const options = useMemo(
    () =>
      orders.map((order) => (
        <option key={order.id} value={order.id}>
          {order.wo_number} · due hour {hourNumber(order.due_date_hours)} · {order.sku_code}
        </option>
      )),
    [orders],
  )
  const selectionError = missing
    ? 'This work order is no longer available. Choose another option.'
    : conflict
      ? 'Choose each work order once.'
      : fieldErrors.rush_order_ids || (!row.override && fieldErrors.order_overrides)
  return (
    <div className="lab-field">
      <label htmlFor={id}>Rush order{suffix}</label>
      <div className={'select-wrap' + (selectionError ? ' has-error' : '')}>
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
          <option value="">None</option>
          {missing && <option value={row.order}>Unavailable selection · {row.order}</option>}
          {options}
        </select>
        <ChevronDown size={15} aria-hidden="true" />
      </div>
      <p className="field-help" id={id + '-help'}>
        {row.override
          ? 'Planned with your own values, below.'
          : 'Moves one order to priority 5, due by hour 24.'}
      </p>
      {selectionError && (
        <p className="field-error" id={id + '-error'}>
          {selectionError}
        </p>
      )}
    </div>
  )
}

/** Replace the rush preset with exact values for one chosen order. */
export function OrderValues({
  row,
  rows,
  index,
  planningStep,
  fieldErrors,
  onChange,
  orders,
}: RowControls<OrderDraft> & { orders: WorkOrder[] }) {
  const id = 'rush-order-' + row.key
  const suffix = rowSuffix(index)
  const { missing, invalidOverride } = orderProblems(row, rows, orders, planningStep)
  const fields = scenarioOrderFields(planningStep)
  const overrideError =
    row.override &&
    (fieldErrors.order_overrides ||
      (invalidOverride
        ? fields.some(({ key }) => row.override?.[key])
          ? 'Check the quantity, due time, and priority limits.'
          : 'Enter at least one value.'
        : ''))
  if (!row.order || missing) return null
  const name = orders.find((order) => order.id === row.order)?.wo_number
  return (
    <div className="lab-field">
      <label className="lab-check">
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
        Set my own values for {name} instead of rushing it
      </label>
      {row.override && (
        <>
          <div className="lab-pair">
            {fields.map(({ key, label, min, max, step }) => (
              <div className="lab-field" key={key}>
                <label htmlFor={`${id}-${key}`}>
                  {label}
                  {suffix}
                </label>
                <input
                  id={`${id}-${key}`}
                  className="lab-input"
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
              </div>
            ))}
          </div>
          <p className="field-help" id={id + '-override-help'}>
            Empty values stay as they are. A new quantity replaces any demand increase.{' '}
            {planningStep < 15
              ? `Due time is in minutes after the plan starts, in ${planningStep}-minute steps.`
              : 'Due time is in hours after the plan starts, in quarter hours.'}{' '}
            A negative due time means already due. Priority is 1 to 5.
          </p>
        </>
      )}
      {overrideError && (
        <p className="field-error" id={id + '-override-error'}>
          {overrideError}
        </p>
      )}
    </div>
  )
}
