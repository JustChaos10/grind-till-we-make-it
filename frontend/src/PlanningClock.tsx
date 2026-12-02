import type { InputProvenance } from './types'

const utcDateTime = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  timeZone: 'UTC',
  timeZoneName: 'short',
})

export function PlanningClock({ provenance }: { provenance?: InputProvenance | null }) {
  const origin = provenance?.model_hour_zero
  const coverageEnd = provenance?.calendar_coverage_end
  if (!origin && !coverageEnd) return null

  return (
    <dl>
      {origin && (
        <>
          <dt>Planning hour zero</dt>
          <dd>
            <time dateTime={origin}>{utcDateTime.format(new Date(origin))}</time>
          </dd>
        </>
      )}
      {coverageEnd && (
        <>
          <dt>Calendar coverage ends</dt>
          <dd>
            <time dateTime={coverageEnd}>{utcDateTime.format(new Date(coverageEnd))}</time>
          </dd>
        </>
      )}
    </dl>
  )
}
