import { useEffect, useState, type Ref } from 'react'
import { AlertTriangle, ArrowRight, Check, RefreshCw } from 'lucide-react'
import { api, fmt } from './api'
import type { ExceptionItem, ExceptionKind, ExceptionsResponse } from './types'
import './ExceptionInbox.css'

const READ_TIMEOUT_MS = 20_000

export const kindLabels: Record<ExceptionKind, string> = {
  resource_down: 'Resource down',
  quality_hold: 'Quality hold',
  late_risk: 'Late risk',
  stale_data: 'Stale data',
  transfer_awaiting_receipt: 'Transfer awaiting receipt',
}
const severityLabels = { high: 'High', medium: 'Medium', low: 'Low' } as const
const datasetLabels: Record<string, string> = {
  synthetic: 'Synthetic demo data',
  mixed: 'Synthetic and imported data',
}

function ageText(item: ExceptionItem) {
  if (item.age_hours == null) return 'Start time not recorded'
  const hours = `${fmt(item.age_hours)} h`
  switch (item.kind) {
    case 'quality_hold':
      return `On hold ${hours}`
    case 'transfer_awaiting_receipt':
      return `Awaiting receipt ${hours}`
    case 'stale_data':
      return `Ended ${hours} ago`
    default:
      return `Age ${hours}`
  }
}

function Action({ item, canOpenAdmin }: { item: ExceptionItem; canOpenAdmin: boolean }) {
  const { label, target } = item.action
  if (target === null) return <p className="inbox-admin-only">{label}</p>
  if (target.startsWith('/admin') && !canOpenAdmin) {
    return (
      <p className="inbox-admin-only">
        Needs a named administrator: {label.charAt(0).toLowerCase()}
        {label.slice(1)}
      </p>
    )
  }
  return (
    <a
      className="secondary-button inbox-action"
      href={target}
      aria-label={`${label}: ${item.title}`}
    >
      {label} <ArrowRight size={14} aria-hidden="true" />
    </a>
  )
}

export function ExceptionInbox({
  headingRef,
  refreshToken,
  canOpenAdmin,
}: {
  headingRef?: Ref<HTMLHeadingElement>
  /** Changing this value reloads the list, so the shared Refresh button updates the inbox. */
  refreshToken?: unknown
  canOpenAdmin: boolean
}) {
  const [data, setData] = useState<ExceptionsResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState<ExceptionKind | 'all'>('all')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let timedOut = false
    const timeout = window.setTimeout(() => {
      timedOut = true
      controller.abort()
    }, READ_TIMEOUT_MS)
    queueMicrotask(() => {
      if (!controller.signal.aborted) setLoading(true)
    })
    api<ExceptionsResponse>('/api/exceptions', { signal: controller.signal, cache: 'no-store' })
      .then((response) => {
        if (controller.signal.aborted) return
        setData(response)
        setError('')
        setFilter((current) =>
          current === 'all' || (response.counts_by_kind[current] ?? 0) > 0 ? current : 'all',
        )
      })
      .catch((failure: unknown) => {
        if (controller.signal.aborted && !timedOut) return
        setError(
          timedOut
            ? 'The exceptions request timed out. Try again.'
            : failure instanceof Error
              ? failure.message
              : 'Could not load the exceptions.',
        )
      })
      .finally(() => {
        window.clearTimeout(timeout)
        if (!controller.signal.aborted || timedOut) setLoading(false)
      })
    return () => {
      window.clearTimeout(timeout)
      controller.abort()
    }
  }, [refreshToken, attempt])

  const heading = (
    <div className="page-heading">
      <div>
        <h1 ref={headingRef} tabIndex={-1}>
          Needs decision
        </h1>
        <p className="heading-sub">
          Exceptions in the latest API data that need a planner&apos;s decision, most urgent first.
          IndoFlow only lists them; nothing here changes automatically.
        </p>
      </div>
    </div>
  )

  if (!data) {
    return (
      <>
        {heading}
        {error ? (
          <section className="panel inbox-state" role="alert">
            <AlertTriangle size={18} aria-hidden="true" />
            <h2>Could not load exceptions</h2>
            <p>{error}</p>
            <button
              type="button"
              className="secondary-button inbox-action"
              onClick={() => setAttempt((count) => count + 1)}
            >
              <RefreshCw size={14} aria-hidden="true" /> Retry loading exceptions
            </button>
          </section>
        ) : (
          <section className="panel inbox-state" role="status">
            <h2>Loading exceptions</h2>
            <p>Reading the latest API data.</p>
          </section>
        )}
      </>
    )
  }

  const kinds = (Object.keys(kindLabels) as ExceptionKind[]).filter(
    (kind) => (data.counts_by_kind[kind] ?? 0) > 0,
  )
  const visible = data.items.filter((item) => filter === 'all' || item.kind === filter)
  const capped = data.total > data.items.length
  const datasetLabel = datasetLabels[data.dataset_type]

  return (
    <>
      {heading}
      {error && (
        <div className="error-banner" role="status">
          <AlertTriangle size={17} aria-hidden="true" />
          <div>
            <b>Refresh failed</b>
            <span>Showing the last loaded list. {error}</span>
          </div>
        </div>
      )}
      {datasetLabel && <p className="inbox-dataset">{datasetLabel}</p>}
      {data.total === 0 ? (
        <section className="panel inbox-state">
          <span className="inbox-ok" aria-hidden="true">
            <Check size={20} />
          </span>
          <h2>Nothing needs a decision right now</h2>
          <p>No exceptions were found in this API snapshot.</p>
        </section>
      ) : (
        <section className="panel inbox-panel" aria-labelledby="inbox-list-heading">
          <div className="panel-heading">
            <div>
              <h2 id="inbox-list-heading">
                {data.total} {data.total === 1 ? 'exception' : 'exceptions'}
              </h2>
              <p>
                Sorted by severity, then by how long the condition has lasted. Severity comes from
                simple rules on the stored records and is not a prediction.
              </p>
            </div>
            {loading && (
              <span className="inbox-loading" role="status">
                Refreshing…
              </span>
            )}
          </div>
          <div className="inbox-filters" role="group" aria-label="Filter by kind">
            <button
              type="button"
              className="inbox-filter"
              aria-pressed={filter === 'all'}
              onClick={() => setFilter('all')}
            >
              All ({data.total})
            </button>
            {kinds.map((kind) => (
              <button
                key={kind}
                type="button"
                className="inbox-filter"
                aria-pressed={filter === kind}
                onClick={() => setFilter(kind)}
              >
                {kindLabels[kind]} ({data.counts_by_kind[kind]})
              </button>
            ))}
          </div>
          {capped && (
            <p className="inbox-cap">
              Showing the {data.items.length} most urgent of {data.total} exceptions. Counts on the
              filters cover all {data.total}.
            </p>
          )}
          <p className="sr-only" role="status">
            Showing {visible.length} of {data.total} exceptions
          </p>
          {visible.length ? (
            <ol className="inbox-list" aria-label="Exceptions needing a decision">
              {visible.map((item) => (
                <li key={item.id} className={`inbox-item severity-${item.severity}`}>
                  <div className="inbox-tags">
                    <span className={`inbox-severity ${item.severity}`}>
                      {severityLabels[item.severity]} severity
                    </span>
                    <span className="inbox-kind">{kindLabels[item.kind]}</span>
                    <span className="inbox-age">{ageText(item)}</span>
                  </div>
                  <h3>{item.title}</h3>
                  <p>{item.detail}</p>
                  <Action item={item} canOpenAdmin={canOpenAdmin} />
                </li>
              ))}
            </ol>
          ) : (
            <p className="inbox-filter-empty">
              No {filter === 'all' ? '' : `${kindLabels[filter].toLowerCase()} `}exceptions in the
              list shown.
            </p>
          )}
        </section>
      )}
    </>
  )
}
