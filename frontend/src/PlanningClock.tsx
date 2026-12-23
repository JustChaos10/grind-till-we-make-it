import type { InputProvenance } from './types'

const dateTimeOptions = {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
} as const

const utcDateTime = new Intl.DateTimeFormat('en-GB', {
  ...dateTimeOptions,
  timeZone: 'UTC',
  timeZoneName: 'short',
})

const localFormatters = new Map<string, Intl.DateTimeFormat>()

const observedDateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'long',
  timeZone: 'UTC',
})

export function ObservedTimestamp({ value }: { value: string }) {
  return <time dateTime={value}>{observedDateTime.format(new Date(value))}</time>
}

export function LocalOperationTime({
  provenance,
  operation,
  className,
}: {
  provenance?: InputProvenance | null
  operation: { resource_id: string; start_hour: number; end_hour: number }
  className?: string
}) {
  const timezones = provenance?.resource_calendar_timezones
  const zone =
    timezones && Object.hasOwn(timezones, operation.resource_id)
      ? timezones[operation.resource_id]
      : undefined
  const origin = Date.parse(provenance?.model_hour_zero ?? '')
  if (!zone || !Number.isFinite(origin)) return null

  const start = new Date(origin + operation.start_hour * 3_600_000)
  const end = new Date(origin + operation.end_hour * 3_600_000)
  if (!Number.isFinite(start.valueOf()) || !Number.isFinite(end.valueOf())) return null

  let formatter = localFormatters.get(zone)
  if (!formatter) {
    try {
      formatter = new Intl.DateTimeFormat('en-GB', {
        ...dateTimeOptions,
        timeZone: zone,
        timeZoneName: 'shortOffset',
      })
      localFormatters.set(zone, formatter)
    } catch {
      return null
    }
  }

  return (
    <span className={className}>
      <time dateTime={start.toISOString()}>{formatter.format(start)}</time>
      {' to '}
      <time dateTime={end.toISOString()}>{formatter.format(end)}</time>
      {` (${zone})`}
    </span>
  )
}

export function PlanningClock({ provenance }: { provenance?: InputProvenance | null }) {
  const origin = provenance?.model_hour_zero
  const coverageEnd = provenance?.calendar_coverage_end
  const step = provenance?.planning_step_minutes
  if (!origin && !coverageEnd && !step) return null

  return (
    <dl className="fact-list">
      {step && (
        <>
          <dt>Planning resolution</dt>
          <dd>
            {step} {step === 1 ? 'minute' : 'minutes'}
          </dd>
        </>
      )}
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
