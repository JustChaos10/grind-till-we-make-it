import { useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { ArrowRight, Info } from 'lucide-react'
import { hours, plural } from './format'
import { inspectionStage, isSiteStage, stages } from './stages'
import type { Queue, RouteMap } from './types'
import './StageFlow.css'

/** Five steps of one hue. Every cell also prints its count, so colour never stands alone. */
const SHADES = 5

function shade(orders: number, max: number) {
  if (orders === 0) return 0
  return Math.max(1, Math.ceil((orders / max) * (SHADES - 1)))
}

/** Where a cell sits. Phones swap the two, so stages run down the screen. */
const at = (stage: number, row: number) => ({ '--stage': stage, '--row': row }) as CSSProperties

/** Open orders at each stage, for every plant, in route order. */
export function StageFlow({
  queues,
  routeMap,
  averageAge,
  children,
}: {
  queues: Queue[]
  routeMap?: RouteMap | null
  averageAge?: number | null
  children?: ReactNode
}) {
  const [focused, setFocused] = useState<string | null>(null)
  const [hovered, setHovered] = useState<string | null>(null)
  const [dismissed, setDismissed] = useState<string | null>(null)
  const wasFocusedOnPointerDown = useRef(false)
  const active =
    (focused !== dismissed ? focused : null) ?? (hovered !== dismissed ? hovered : null)

  const cells = routeMap?.cells ?? []
  const reported = new Set([...queues, ...cells].map((item) => item.stage))
  const siteStages = [...reported].filter(isSiteStage).map((stage) => ({
    name: stage,
    label: stage.slice('Site: '.length),
    help: 'This work center is assigned by the part route.',
    optional: false,
  }))
  const columns = [
    ...stages
      .filter((stage) => stage.name !== inspectionStage || reported.has(inspectionStage))
      .map((stage) => ({ ...stage, label: stage.name })),
    ...siteStages,
  ]
  const fixedOrder = siteStages.length === 0
  const detail = columns.find((stage) => stage.name === active)

  const plants = cells.length ? (routeMap?.plants ?? []) : []
  const orders = (plant: string, stage: string) =>
    cells.find((cell) => cell.plant === plant && cell.stage === stage)?.orders ?? 0
  const largestCell = Math.max(1, ...cells.map((cell) => cell.orders))
  const unassigned = routeMap?.unassigned_orders ?? 0
  const last = columns.length + 1
  const ageRow = plants.length + 2

  return (
    <section className="panel flow-panel" aria-labelledby="flow-heading">
      <div className="panel-heading">
        <div>
          <h2 id="flow-heading">Where open orders are now</h2>
          <p>
            {plants.length > 0 && 'Darker cells hold more orders. '}
            {fixedOrder
              ? 'Some parts skip a stage with a hollow marker.'
              : 'Operation order varies by part route.'}
          </p>
        </div>
        <div
          id="stage-help-detail"
          className="stage-help-detail"
          aria-live="polite"
          hidden={!detail}
        >
          {detail && (
            <>
              {!fixedOrder && <strong>{detail.label}: </strong>}
              {detail.help}
            </>
          )}
        </div>
      </div>
      <div className="flow-scroll" role="region" aria-label="Stage and plant table" tabIndex={0}>
        <table className={fixedOrder ? 'flow-table fixed-order' : 'flow-table'}>
          <caption className="sr-only">Open work orders by plant and current stage</caption>
          <thead>
            <tr>
              <th scope="col" className="flow-corner" style={at(0, 0)}>
                <span className="sr-only">Plant</span>
              </th>
              {columns.map((stage, index) => (
                <th
                  scope="col"
                  key={stage.name}
                  className={`stage-column${stage.optional ? ' optional' : ''}${isSiteStage(stage.name) ? ' site' : ''}`}
                  aria-label={stage.label}
                  style={at(index + 1, 0)}
                >
                  <span className="stage-heading">
                    <span className="stage-name">{stage.label}</span>
                    <button
                      type="button"
                      className="stage-help"
                      aria-label={`Help for ${stage.name}`}
                      aria-expanded={active === stage.name}
                      aria-controls="stage-help-detail"
                      onMouseEnter={() => {
                        setHovered(stage.name)
                        if (!focused) setDismissed(null)
                      }}
                      onMouseLeave={() => setHovered(null)}
                      onFocus={() => {
                        setFocused(stage.name)
                        setDismissed(null)
                      }}
                      onBlur={() => setFocused(null)}
                      onPointerDown={(event) => {
                        wasFocusedOnPointerDown.current =
                          document.activeElement === event.currentTarget
                      }}
                      onClick={(event) => {
                        const firstPointerActivation =
                          event.detail > 0 && !wasFocusedOnPointerDown.current
                        setDismissed(
                          !firstPointerActivation && active === stage.name ? stage.name : null,
                        )
                      }}
                      onKeyDown={(event) => {
                        if (event.key === 'Escape') setDismissed(stage.name)
                      }}
                    >
                      <Info size={15} aria-hidden="true" />
                    </button>
                  </span>
                </th>
              ))}
              {plants.length > 0 && (
                <th scope="col" className="flow-total" style={at(last, 0)}>
                  All stages
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            <tr className="flow-all">
              <th scope="row" style={at(0, 1)}>
                All orders
              </th>
              {columns.map((stage, index) => {
                const queue = queues.find((item) => item.stage === stage.name)
                return (
                  <td key={stage.name} className="stage-count" style={at(index + 1, 1)}>
                    {queue ? queue.queue_depth.toLocaleString() : '—'}
                  </td>
                )
              })}
              {plants.length > 0 && (
                <td className="flow-total" style={at(last, 1)}>
                  {queues.reduce((sum, queue) => sum + queue.queue_depth, 0).toLocaleString()}
                </td>
              )}
            </tr>
            {plants.map((plant, plantIndex) => (
              <tr key={plant}>
                <th scope="row" style={at(0, plantIndex + 2)}>
                  {plant}
                </th>
                {columns.map((stage, index) => {
                  const count = orders(plant, stage.name)
                  return (
                    <td
                      key={stage.name}
                      className={`flow-cell shade-${shade(count, largestCell)}`}
                      style={at(index + 1, plantIndex + 2)}
                    >
                      {count.toLocaleString()}
                    </td>
                  )
                })}
                <td className="flow-total" style={at(last, plantIndex + 2)}>
                  {cells
                    .filter((cell) => cell.plant === plant)
                    .reduce((sum, cell) => sum + cell.orders, 0)
                    .toLocaleString()}
                </td>
              </tr>
            ))}
            <tr className="flow-age">
              <th scope="row" style={at(0, ageRow)}>
                Average age
              </th>
              {columns.map((stage, index) => {
                const queue = queues.find((item) => item.stage === stage.name)
                return (
                  <td key={stage.name} style={at(index + 1, ageRow)}>
                    {/* An empty stage has no orders to average, so it has no age. */}
                    {hours(queue?.queue_depth ? queue.avg_wip_age_hours : null)}
                  </td>
                )
              })}
              {plants.length > 0 && <td style={at(last, ageRow)}>{hours(averageAge)}</td>}
            </tr>
          </tbody>
        </table>
      </div>
      <div className="flow-foot">
        {routeMap && (
          <div>
            <h3>Moves between plants still ahead</h3>
            {routeMap.transfers.length ? (
              <ul>
                {routeMap.transfers.map((move) => (
                  <li key={`${move.origin}-${move.destination}-${move.stage}`}>
                    {move.origin} <ArrowRight size={14} aria-hidden="true" />
                    <span className="sr-only">to</span> {move.destination} before {move.stage}:{' '}
                    {plural(move.orders, 'order')}
                  </li>
                ))}
              </ul>
            ) : (
              <p>No open order has a planned move between plants.</p>
            )}
          </div>
        )}
        {unassigned > 0 && (
          <div>
            <h3>Plant not recorded</h3>
            <p>
              {plural(unassigned, 'open order counts', 'open orders count')} only under All orders.
            </p>
          </div>
        )}
        {children}
      </div>
    </section>
  )
}
