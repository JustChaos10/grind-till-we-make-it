import { useEffect, useState, type Ref } from 'react'
import { AlertTriangle, ArrowRight, RefreshCw } from 'lucide-react'
import { api } from './api'
import { decisionKinds, dueText, heldFact, readableTimes } from './decisions'
import { plural } from './format'
import type { ExceptionItem, ExceptionKind, ExceptionsResponse } from './types'
import { Chip } from './ui'
import './ExceptionInbox.css'

const READ_TIMEOUT_MS = 20_000

const severityLabels = { high: 'High', medium: 'Medium', low: 'Low' } as const
const severityTones = { high: 'bad', medium: 'caution', low: undefined } as const
const datasetLabels: Record<string, string> = {
  synthetic: 'Synthetic demo data',
  mixed: 'Synthetic and imported data',
}
const kinds = Object.keys(decisionKinds) as ExceptionKind[]

/** The page's one-sentence answer, counted from the response. */
function verdict({ total, counts_by_kind: counts }: ExceptionsResponse) {
  const parts = kinds
    .filter((kind) => (counts[kind] ?? 0) > 0)
    .map((kind) => plural(counts[kind] ?? 0, decisionKinds[kind][1], decisionKinds[kind][2]))
  const need = `${total === 1 ? 'needs' : 'need'} a decision`
  return parts.length === 1
    ? `${parts[0]} ${need}.`
    : `${plural(total, 'item')} ${need}${parts.length ? `: ${parts.join(', ')}` : ''}.`
}

function Action({ item, canOpenAdmin }: { item: ExceptionItem; canOpenAdmin: boolean }) {
  const { label, target } = item.action
  if (target === null) return <p className="inbox-guidance">{label}</p>
  if (target.startsWith('/admin') && !canOpenAdmin) {
    return (
      <p className="inbox-guidance">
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
  active = true,
  canOpenAdmin,
}: {
  headingRef?: Ref<HTMLHeadingElement>
  /** Changing this value reloads the list, so the shared Refresh button updates the inbox. */
  refreshToken?: unknown
  /** False while another page is shown: a Refresh is then read when this page is opened again. */
  active?: boolean
  canOpenAdmin: boolean
}) {
  const [data, setData] = useState<ExceptionsResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState<ExceptionKind | 'all'>('all')
  const [attempt, setAttempt] = useState(0)
  const [token, setToken] = useState(refreshToken)
  if (active && token !== refreshToken) setToken(refreshToken)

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
            ? 'The list took too long to load. Try again.'
            : failure instanceof Error
              ? failure.message
              : 'Could not load the list.',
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
  }, [token, attempt])

  const heading = (
    <div className="page-heading">
      <div>
        <h1 ref={headingRef} tabIndex={-1}>
          Needs decision
        </h1>
        <p className="heading-sub">
          Items that need a person to act. IndoFlow lists them and never changes them on its own.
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
            <h2>Could not load the list</h2>
            <p>{error}</p>
            <button
              type="button"
              className="secondary-button inbox-action"
              onClick={() => setAttempt((count) => count + 1)}
            >
              <RefreshCw size={14} aria-hidden="true" /> Try again
            </button>
          </section>
        ) : (
          <section className="panel inbox-state" role="status">
            <h2>Loading the list</h2>
            <p>Reading the latest factory data.</p>
          </section>
        )}
      </>
    )
  }

  const shownKinds = kinds.filter((kind) => (data.counts_by_kind[kind] ?? 0) > 0)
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
      {data.total === 0 ? (
        <section className="panel inbox-state">
          <h2>Nothing needs a decision right now</h2>
          <p>
            No hold, late order, stopped machine or missing receipt was found in the current
            records.
          </p>
          {loading ? (
            <p className="inbox-dataset" role="status">
              Refreshing…
            </p>
          ) : (
            datasetLabel && <p className="inbox-dataset">{datasetLabel}</p>
          )}
        </section>
      ) : (
        <section className="panel inbox-panel" aria-labelledby="inbox-list-heading">
          <div className="panel-heading">
            <div>
              <h2 id="inbox-list-heading">{verdict(data)}</h2>
              <p>
                Highest severity first, then longest waiting, then soonest due. Severity follows
                fixed rules, not a prediction.
              </p>
            </div>
            {loading ? (
              <span className="inbox-dataset" role="status">
                Refreshing…
              </span>
            ) : (
              datasetLabel && <span className="inbox-dataset">{datasetLabel}</span>
            )}
          </div>
          {shownKinds.length > 1 && (
            <div className="inbox-filters" role="group" aria-label="Filter by kind">
              <button
                type="button"
                className="inbox-filter"
                aria-pressed={filter === 'all'}
                onClick={() => setFilter('all')}
              >
                All ({data.total})
              </button>
              {shownKinds.map((kind) => (
                <button
                  key={kind}
                  type="button"
                  className="inbox-filter"
                  aria-pressed={filter === kind}
                  onClick={() => setFilter(kind)}
                >
                  {decisionKinds[kind][0]} ({data.counts_by_kind[kind]})
                </button>
              ))}
            </div>
          )}
          {capped && (
            <p className="inbox-cap">
              Showing the first {data.items.length} of {data.total} items. Counts cover all{' '}
              {data.total}.
            </p>
          )}
          <p className="sr-only" role="status">
            Showing {visible.length} of {data.total} items
          </p>
          {visible.length ? (
            <ol className="inbox-list" aria-label="Exceptions needing a decision">
              {visible.map((item) => {
                // Machines and calendars have no due hour, priority or quantity to be unknown.
                const isOrder = item.kind !== 'resource_down' && item.kind !== 'stale_data'
                const since = heldFact(item)
                const facts = [
                  {
                    label: 'Severity',
                    value: (
                      <Chip tone={severityTones[item.severity]}>
                        {severityLabels[item.severity]}
                      </Chip>
                    ),
                  },
                  ...(isOrder
                    ? [
                        { label: 'Due', value: dueText(item.due_date_hours) },
                        { label: 'Priority', value: item.priority ?? '—' },
                        { label: 'Quantity', value: item.quantity?.toLocaleString() ?? '—' },
                      ]
                    : []),
                ]
                return (
                  <li key={item.id} className="inbox-item">
                    <div>
                      <h3>{item.title}</h3>
                      <p>{readableTimes(item.detail)}</p>
                    </div>
                    <dl>
                      {facts.map(({ label, value }) => (
                        <div key={label}>
                          <dt>{label}</dt> <dd>{value}</dd>
                        </div>
                      ))}
                      {since && (
                        <div className="inbox-since">
                          <dt>{since.label}</dt> <dd>{since.value}</dd>
                        </div>
                      )}
                    </dl>
                    <Action item={item} canOpenAdmin={canOpenAdmin} />
                  </li>
                )
              })}
            </ol>
          ) : (
            <p className="inbox-cap">
              {filter === 'all'
                ? 'The list is empty.'
                : `None of the items shown are of this kind: ${decisionKinds[filter][0].toLowerCase()}.`}
            </p>
          )}
          <p className="inbox-cap">Hour 0 is the start of the plan. Priority 5 is highest.</p>
        </section>
      )}
    </>
  )
}
