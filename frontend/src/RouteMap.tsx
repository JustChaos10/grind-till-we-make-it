import { ArrowRight } from 'lucide-react'
import type { RouteMap as RouteMapData } from './types'
import './RouteMap.css'

/** Five steps of one hue: magnitude only, so identity never rests on colour. */
const SHADES = 5

function shade(orders: number, max: number) {
  if (orders === 0) return 0
  return Math.max(1, Math.ceil((orders / max) * (SHADES - 1)))
}

export function RouteMap({ map }: { map: RouteMapData }) {
  const counts = new Map(map.cells.map((cell) => [`${cell.plant}\u0000${cell.stage}`, cell.orders]))
  const max = Math.max(1, ...map.cells.map((cell) => cell.orders))
  const stages = map.stages.filter((stage) => map.cells.some((cell) => cell.stage === stage))
  if (!map.plants.length || !stages.length) return null
  const total = (plant: string) =>
    map.cells.filter((cell) => cell.plant === plant).reduce((sum, cell) => sum + cell.orders, 0)
  return (
    <section className="panel route-map" aria-labelledby="route-map-heading">
      <div className="panel-heading">
        <div>
          <h2 id="route-map-heading">Route map</h2>
          <p>
            Open work orders by plant and current stage. Darker cells hold more orders; every cell
            shows its count.
          </p>
        </div>
      </div>
      <div className="route-map-scroll" role="region" aria-label="Route map table" tabIndex={0}>
        <table className="route-map-table">
          <caption className="sr-only">Open work orders by plant and current stage</caption>
          <thead>
            <tr>
              <th scope="col">Plant</th>
              {stages.map((stage) => (
                <th scope="col" key={stage}>
                  {stage}
                </th>
              ))}
              <th scope="col">Total</th>
            </tr>
          </thead>
          <tbody>
            {map.plants.map((plant) => (
              <tr key={plant}>
                <th scope="row">{plant}</th>
                {stages.map((stage) => {
                  const orders = counts.get(`${plant}\u0000${stage}`) ?? 0
                  return (
                    <td key={stage} className={`route-cell shade-${shade(orders, max)}`}>
                      {orders}
                    </td>
                  )
                })}
                <td className="route-total">{total(plant)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {map.unassigned_orders > 0 && (
        <p className="route-map-note">
          {map.unassigned_orders} open {map.unassigned_orders === 1 ? 'order has' : 'orders have'}{' '}
          no plant recorded and {map.unassigned_orders === 1 ? 'is' : 'are'} not shown.
        </p>
      )}
      <h3 className="route-map-subheading">Moves between plants still ahead</h3>
      {map.transfers.length ? (
        <ul className="route-transfers">
          {map.transfers.map((move) => (
            <li key={`${move.origin}-${move.destination}-${move.stage}`}>
              <span>{move.origin}</span> <ArrowRight size={14} aria-hidden="true" />
              <span className="sr-only">to</span> <span>{move.destination}</span>{' '}
              <span className="route-transfer-detail">
                before {move.stage} · {move.orders} {move.orders === 1 ? 'order' : 'orders'}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="route-map-note">No open order has a planned move between plants.</p>
      )}
    </section>
  )
}
