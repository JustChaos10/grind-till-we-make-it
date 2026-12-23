import { Chip } from './ui'
import { hourNumber, hours } from './format'

export type OrderImpact = {
  id: string
  order: string
  plant?: string | null
  priority?: number | null
  due: number
  /** Only when the change itself moved the due hour. */
  dueBefore?: number
  before: number
  after: number
  lateBefore: boolean
  lateAfter: boolean
}

const unchanged = (row: OrderImpact) => Math.abs(row.after - row.before) < 1e-6

/** What happened to one order, most serious first. */
function outcome({ lateBefore, lateAfter }: OrderImpact) {
  if (lateAfter && !lateBefore) return { rank: 0, tone: 'bad', label: 'Newly late' } as const
  if (lateAfter) return { rank: 1, tone: 'caution', label: 'Still late' } as const
  if (lateBefore) return { rank: 2, tone: 'good', label: 'No longer late' } as const
  return { rank: 3, tone: undefined, label: 'On time' } as const
}

const byConsequence = (a: OrderImpact, b: OrderImpact) =>
  outcome(a).rank - outcome(b).rank ||
  b.after - b.before - (a.after - a.before) ||
  a.order.localeCompare(b.order)

/** Orders that another plan moves, most serious consequence first. */
export function OrderImpactTable({
  rows,
  label,
  caption,
  laterOnly = false,
}: {
  rows: OrderImpact[]
  label: string
  caption: string
  /** Every listed order finishes later, so the column needs no direction. */
  laterOnly?: boolean
}) {
  return (
    <div className="data-table-wrap order-impact" role="region" aria-label={label} tabIndex={0}>
      <table className="data-table">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Order</th>
            <th scope="col" className="order-impact-wide">
              Plant
            </th>
            <th scope="col" className="order-impact-wide numeric">
              Priority
            </th>
            <th scope="col" className="order-impact-wide numeric">
              Due hour
            </th>
            <th scope="col" className="numeric">
              Finish hour, before → after
            </th>
            <th scope="col" className="numeric">
              {laterOnly ? 'Later by' : 'Change'}
            </th>
            <th scope="col">Result</th>
          </tr>
        </thead>
        <tbody>
          {[...rows].sort(byConsequence).map((row) => {
            const { tone, label: result } = outcome(row)
            const due =
              row.dueBefore != null && row.dueBefore !== row.due
                ? `${hourNumber(row.dueBefore)} → ${hourNumber(row.due)}`
                : hourNumber(row.due)
            const length = (
              <span className="order-impact-length">{hours(Math.abs(row.after - row.before))}</span>
            )
            return (
              <tr key={row.id}>
                <th scope="row">
                  {row.order}
                  <small className="order-impact-narrow">
                    {row.plant ?? '—'} · priority {row.priority ?? '—'} · due {due}
                  </small>
                </th>
                <td className="order-impact-wide">{row.plant ?? '—'}</td>
                <td className="order-impact-wide numeric">{row.priority ?? '—'}</td>
                <td className="order-impact-wide numeric">{due}</td>
                <td className="numeric">
                  {hourNumber(row.before)}{' '}
                  <span className="order-impact-after">
                    → <b>{hourNumber(row.after)}</b>
                  </span>
                </td>
                <td className="numeric">
                  {unchanged(row) ? (
                    'No change'
                  ) : (
                    <>
                      {length}
                      {!laterOnly && (row.after > row.before ? ' later' : ' earlier')}
                    </>
                  )}
                </td>
                <td>
                  <Chip tone={tone}>{result}</Chip>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
