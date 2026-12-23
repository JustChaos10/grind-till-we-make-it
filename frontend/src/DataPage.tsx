import type { ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'
import type { Page } from './useLoaded'
import './DataPage.css'

/** What a section shows around its content: first load, failure with retry, then the content. */
export function LoadState({
  busy,
  error,
  loaded,
  what,
  onRetry,
}: {
  busy: boolean
  error: string
  loaded: boolean
  what: string
  onRetry: () => void
}) {
  if (error)
    return (
      <div className="error-banner" role="alert">
        <AlertTriangle size={17} aria-hidden="true" />
        <div>
          <b>
            {loaded ? `Could not update ${what}. The last answer is shown.` : `No ${what} loaded`}
          </b>
          <span>{error}</span>
        </div>
        <button className="retry-button" type="button" onClick={onRetry}>
          Try again
        </button>
      </div>
    )
  return busy && !loaded ? (
    <p className="data-loading" role="status">
      Loading {what}…
    </p>
  ) : null
}

/** "1 to 50 of 120", with buttons only when there is more than one page. */
export function Pager({
  page,
  noun,
  busy,
  onOffset,
  children,
}: {
  page: Page<unknown>
  noun: string
  busy: boolean
  onOffset: (offset: number) => void
  children?: ReactNode
}) {
  if (page.total === 0) return null
  const end = page.offset + page.items.length
  return (
    <div className="data-pager">
      <p role="status">
        {page.items.length ? `${page.offset + 1} to ${end}` : 0} of {page.total.toLocaleString()}{' '}
        {noun}
        {children}
      </p>
      {page.total > page.limit && (
        <>
          <button
            className="secondary-button"
            type="button"
            disabled={busy || page.offset === 0}
            onClick={() => onOffset(Math.max(0, page.offset - page.limit))}
          >
            Previous {noun}
          </button>
          <button
            className="secondary-button"
            type="button"
            disabled={busy || end >= page.total}
            onClick={() => onOffset(page.offset + page.limit)}
          >
            Next {noun}
          </button>
        </>
      )}
    </div>
  )
}
