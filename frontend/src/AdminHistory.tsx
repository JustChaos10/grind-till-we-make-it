import { useState } from 'react'
import { api } from './api'
import {
  type AdminResult,
  type ScheduleExpirationResult,
  pageSize,
  jsonRequest,
  useAction,
  Feedback,
  ScheduleItems,
  type ScheduleSummary,
} from './AdminShared'
import { plural } from './format'

export function ScheduleRetention() {
  const action = useAction<AdminResult & { items?: ScheduleSummary[] }>()
  const [cutoff, setCutoff] = useState('')
  const [offset, setOffset] = useState(0)
  const [previewed, setPreviewed] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [mode, setMode] = useState<'preview' | 'archive' | 'list'>('preview')
  const path = '/api/admin/schedule-retention'

  async function request(next: typeof mode, page = 0) {
    if (!cutoff.trim() || (next === 'archive' && !confirmed)) return
    setMode(next)
    setOffset(page)
    setPreviewed(false)
    setConfirmed(false)
    const result = await action.run(() => {
      if (next === 'list') {
        const query = new URLSearchParams({
          archived_through: cutoff.trim(),
          offset: String(page),
          limit: String(pageSize),
        })
        return api<AdminResult & { items?: ScheduleSummary[] }>(`${path}?${query}`)
      }
      return api<AdminResult & { items?: ScheduleSummary[] }>(
        path,
        jsonRequest('POST', {
          created_through: cutoff.trim(),
          apply: next === 'archive',
          limit: pageSize,
        }),
      )
    })
    if (result && next === 'preview') setPreviewed(Boolean(result.items?.length))
  }

  return (
    <section aria-labelledby="retention-heading">
      <h3 id="retention-heading">Schedule retention</h3>
      <p>
        Archives older plans in batches. The newest plan of each kind always stays active, and an
        archived plan can still be opened and restored.
      </p>
      <fieldset disabled={action.busy}>
        <label>
          Cutoff with UTC offset
          <input
            value={cutoff}
            maxLength={64}
            placeholder="2026-01-15T14:30:00Z"
            onChange={(event) => {
              setCutoff(event.target.value)
              setPreviewed(false)
              setConfirmed(false)
              action.clear()
            }}
          />
        </label>
        <div className="admin-actions">
          <button disabled={!cutoff.trim()} onClick={() => void request('preview')}>
            Preview archive by creation date
          </button>
          <button disabled={!cutoff.trim()} onClick={() => void request('list')}>
            List schedules by archive date
          </button>
        </div>
        <label className="admin-confirm">
          <input
            type="checkbox"
            disabled={!previewed}
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          Archive an eligible batch of up to {pageSize} schedules
        </label>
        <button disabled={!confirmed} onClick={() => void request('archive')}>
          Archive eligible batch
        </button>
      </fieldset>
      <Feedback {...action}>
        {action.result && (
          <p>
            {plural(action.result.items?.length ?? 0, 'schedule')}{' '}
            {mode === 'archive' ? 'archived' : 'found'} in this batch.
          </p>
        )}
      </Feedback>
      {action.result && (
        <>
          {Boolean(action.result.items?.length) && <ScheduleItems items={action.result.items!} />}
          {mode === 'list' && (
            <div className="admin-actions">
              <button
                disabled={offset === 0}
                onClick={() => void request('list', offset - pageSize)}
              >
                Previous schedules
              </button>
              <button
                disabled={!action.result.has_more}
                onClick={() => void request('list', offset + pageSize)}
              >
                Next schedules
              </button>
            </div>
          )}
          {mode !== 'list' && action.result.has_more && <p>More schedules match this cutoff.</p>}
        </>
      )}
    </section>
  )
}

export function ScheduleExpiration() {
  const action = useAction<ScheduleExpirationResult>()
  const [cutoff, setCutoff] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const previewToken = action.result?.preview_token

  async function request(token?: string) {
    if (!cutoff.trim() || (token && !confirmed)) return
    setConfirmed(false)
    await action.run(() =>
      api<ScheduleExpirationResult>(
        '/api/admin/schedule-expiration',
        jsonRequest('POST', { archived_through: cutoff.trim(), preview_token: token }),
      ),
    )
  }

  return (
    <section aria-labelledby="expiration-heading">
      <h3 id="expiration-heading">Permanent schedule expiration</h3>
      <p>
        Deletes plans that were archived before the cutoff. This cannot be undone. Plans that were
        released, that have a recorded decision or that another plan refers to are kept.
      </p>
      <fieldset disabled={action.busy}>
        <label>
          Archive cutoff with UTC offset
          <input
            value={cutoff}
            maxLength={64}
            placeholder="2026-01-15T14:30:00Z"
            onChange={(event) => {
              setCutoff(event.target.value)
              setConfirmed(false)
              action.clear()
            }}
          />
        </label>
        <button disabled={!cutoff.trim()} onClick={() => void request()}>
          Preview permanent deletion
        </button>
        <label className="admin-confirm">
          <input
            type="checkbox"
            disabled={!previewToken}
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          I confirm permanent deletion of the schedules in this preview.
        </label>
        <button
          className="danger-button"
          disabled={!previewToken || !confirmed}
          onClick={() => {
            if (previewToken) void request(previewToken)
          }}
        >
          Permanently delete previewed schedules
        </button>
      </fieldset>
      <Feedback {...action}>
        {action.result && (
          <p>
            {plural(action.result.items?.length ?? 0, 'schedule')}{' '}
            {action.result.applied ? 'permanently deleted' : 'eligible for deletion'}.
          </p>
        )}
      </Feedback>
      {Boolean(action.result?.items?.length) && <ScheduleItems items={action.result!.items!} />}
    </section>
  )
}

export function ScheduleArchive() {
  const action = useAction<{ id: string; archived_at: string | null }>()
  const [schedule, setSchedule] = useState('')
  const [archived, setArchived] = useState(false)
  const [confirmed, setConfirmed] = useState(false)

  return (
    <section aria-labelledby="archive-heading">
      <h3 id="archive-heading">Archive or restore a schedule</h3>
      <p>The schedule ID is under Technical details when a plan is open in Factory data.</p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (!confirmed) return
          setConfirmed(false)
          void action.run(() =>
            api(
              `/api/schedules/${encodeURIComponent(schedule.trim())}/archive`,
              jsonRequest('PUT', { archived }),
            ),
          )
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Schedule ID
            <input
              value={schedule}
              maxLength={128}
              required
              onChange={(event) => {
                setSchedule(event.target.value)
                setConfirmed(false)
                action.clear()
              }}
            />
          </label>
          <label>
            Schedule action
            <select
              value={archived ? 'archive' : 'restore'}
              onChange={(event) => {
                setArchived(event.target.value === 'archive')
                setConfirmed(false)
                action.clear()
              }}
            >
              <option value="restore">Restore</option>
              <option value="archive">Archive</option>
            </select>
          </label>
          <label className="admin-confirm">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={!schedule.trim()}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            Confirm schedule change
          </label>
          <button type="submit" disabled={!confirmed}>
            {archived ? 'Archive schedule' : 'Restore schedule'}
          </button>
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && <p>Schedule {action.result.archived_at ? 'archived' : 'restored'}.</p>}
      </Feedback>
    </section>
  )
}
