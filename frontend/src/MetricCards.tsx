import { fmt } from './api'

export function ImpactCard({
  label,
  baseline,
  scenario,
  delta,
  unit,
}: {
  label: string
  baseline: number | null
  scenario: number | null
  delta: number | null
  unit: string
}) {
  const hasDelta = delta != null && Number.isFinite(delta)
  const status = !hasDelta ? 'Unavailable' : delta === 0 ? 'Unchanged' : 'Change'
  return (
    <article className="impact-kpi">
      <small>{label}</small>
      <div>
        <b>
          {fmt(scenario)}
          <i>{unit}</i>
        </b>
        <span className="impact-change">
          <span className="sr-only">{status}: </span>
          {delta != null && delta > 0 ? '+' : ''}
          {hasDelta ? `${fmt(delta)} ${unit}` : '—'}
        </span>
      </div>
      <span className="impact-baseline">
        Reference: {fmt(baseline)} {unit}
      </span>
    </article>
  )
}
