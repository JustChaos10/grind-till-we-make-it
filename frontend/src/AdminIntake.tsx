import { useState } from 'react'
import { api } from './api'
import {
  type AdminResult,
  type RejectedRow,
  pageSize,
  useAction,
  Feedback,
  RejectedRows,
  ResultDetails,
} from './AdminShared'
import { plural } from './format'

const importTypes = {
  erp: { label: 'ERP CSV', path: '/api/import/erp-csv' },
  feed: { label: 'Configured ERP feed', path: '/api/import/erp-feed' },
  resources: { label: 'Resource master data', path: '/api/import/resources' },
  calendar: { label: 'Calendar exceptions', path: '/api/import/calendar' },
  recurring: { label: 'Recurring calendars', path: '/api/import/calendar/recurring' },
  shift: { label: 'Single recurring calendar preview', path: '/api/import/calendar' },
}
export type ImportType = keyof typeof importTypes

export function ImportForm({ onBatch }: { onBatch: (batch: string) => void }) {
  const action = useAction<AdminResult>()
  const [kind, setKind] = useState<ImportType>('erp')
  const [file, setFile] = useState<File | null>(null)
  const [timestamp, setTimestamp] = useState('')
  const [previewed, setPreviewed] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const source = importTypes[kind]
  const supportsPreview = kind === 'erp' || kind === 'feed' || kind === 'shift'
  const ready = kind === 'feed' || (file !== null && (kind === 'shift' || timestamp.trim() !== ''))

  function resetApproval() {
    setPreviewed(false)
    setConfirmed(false)
    action.clear()
  }

  async function submit(preview: boolean) {
    if (!ready || (!preview && !confirmed)) return
    setPreviewed(false)
    setConfirmed(false)
    const result = await action.run(async () => {
      if (file && file.size > 5 * 1024 * 1024) throw new Error('Choose a file of 5 MiB or less.')
      const headers = new Headers({
        'Content-Type': kind === 'erp' ? 'text/csv' : 'application/json',
      })
      if (kind !== 'feed' && kind !== 'shift') headers.set('X-Source-Timestamp', timestamp.trim())
      return api<AdminResult>(source.path + (preview ? '/preview' : ''), {
        method: 'POST',
        headers,
        body: file || '{}',
      })
    })
    if (result?.batch_id) onBatch(result.batch_id)
    if (result && preview) setPreviewed(true)
  }

  return (
    <section aria-labelledby="admin-import-heading">
      <h3 id="admin-import-heading">Factory imports</h3>
      <form onSubmit={(event) => event.preventDefault()}>
        <fieldset disabled={action.busy}>
          <label>
            Import source
            <select
              value={kind}
              onChange={(event) => {
                setKind(event.target.value as ImportType)
                setFile(null)
                resetApproval()
              }}
            >
              {Object.entries(importTypes).map(([key, item]) => (
                <option key={key} value={key}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          {kind !== 'feed' && (
            <label>
              Source file
              <input
                key={kind}
                type="file"
                accept={kind === 'erp' ? '.csv,text/csv' : '.json,application/json'}
                onChange={(event) => {
                  setFile(event.target.files?.[0] ?? null)
                  resetApproval()
                }}
              />
            </label>
          )}
          {kind === 'erp' && (
            <div className="admin-import-guidance">
              <p>
                Preview checks this CSV against the current factory data and saves nothing. Apply
                stays locked until you review a fresh preview and confirm.
              </p>
              <p>
                Required headers:{' '}
                <code>
                  wo_number, sku_code, plant, segment, alloy_family, quantity, due_date_hours,
                  current_stage
                </code>
                .
              </p>
              <a href="/erp-import-template.csv" download>
                Download header-only CSV template
              </a>
              <small>UTF-8 CSV · 5 MiB maximum · up to 10,000 rows</small>
            </div>
          )}
          {kind !== 'feed' && kind !== 'shift' && (
            <label>
              Source timestamp with UTC offset
              <input
                value={timestamp}
                maxLength={64}
                placeholder="2026-01-15T14:30:00Z"
                onChange={(event) => {
                  setTimestamp(event.target.value)
                  resetApproval()
                }}
              />
            </label>
          )}
          {supportsPreview && (
            <button type="button" disabled={!ready} onClick={() => void submit(true)}>
              Preview import
            </button>
          )}
          {kind === 'feed' && <p>Apply fetches the current file from the configured feed.</p>}
          {kind !== 'shift' && (
            <>
              <label className="admin-confirm">
                <input
                  type="checkbox"
                  checked={confirmed}
                  disabled={!ready || (supportsPreview && !previewed)}
                  onChange={(event) => setConfirmed(event.target.checked)}
                />
                Apply this import to the factory
              </label>
              <button
                className="primary-button"
                type="button"
                disabled={!confirmed}
                onClick={() => void submit(false)}
              >
                Apply import
              </button>
            </>
          )}
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && (
          <p>
            {previewed ? 'Preview ready.' : 'Import complete.'}{' '}
            {action.result.created !== undefined && `${action.result.created} created. `}
            {action.result.updated !== undefined && `${action.result.updated} updated. `}
            {action.result.unchanged !== undefined && `${action.result.unchanged} unchanged. `}
            {action.result.rejected !== undefined && `${action.result.rejected} rejected.`}
          </p>
        )}
      </Feedback>
      {kind === 'erp' && previewed && action.result && (
        <div className="admin-import-preview" aria-label="ERP CSV preview results">
          <b>
            {plural(action.result.accepted ?? 0, 'row')} passed ·{' '}
            {plural(action.result.rejected ?? 0, 'row')}{' '}
            {action.result.rejected === 1 ? 'needs' : 'need'} fixes
          </b>
          <p>
            {action.result.rejected
              ? 'Rejected rows will not be imported. Correct the listed CSV row numbers and preview the revised file.'
              : 'No rejected rows. The preview has not changed factory data.'}
          </p>
          {action.result.rejected_rows && action.result.rejected_rows.length > 0 && (
            <RejectedRows rows={action.result.rejected_rows.slice(0, 10)} noun="CSV row" />
          )}
          {(action.result.rejected_rows?.length ?? 0) > 10 && (
            <small>
              Showing 10 of {action.result.rejected_rows?.length} rejected rows; open Result details
              below for the complete report.
            </small>
          )}
        </div>
      )}
      {!previewed && Boolean(action.result?.rejected) && (
        <p>
          Rejected rows were not imported. Review them with the batch ID below, correct the source
          and import it again.
        </p>
      )}
      {action.result && <ResultDetails value={action.result} />}
    </section>
  )
}

export function ImportRejections({
  batchId,
  setBatchId,
}: {
  batchId: string
  setBatchId: (id: string) => void
}) {
  const action = useAction<AdminResult & { items?: RejectedRow[] }>()
  const [offset, setOffset] = useState(0)
  const [loadedBatch, setLoadedBatch] = useState('')

  async function load(page: number) {
    const id = batchId.trim()
    if (!id) return
    const result = await action.run(() =>
      api<AdminResult & { items?: RejectedRow[] }>(
        `/api/import/batches/${encodeURIComponent(id)}/rejections?offset=${page}&limit=${pageSize}`,
      ),
    )
    if (result) {
      setOffset(page)
      setLoadedBatch(id)
    }
  }

  return (
    <section aria-labelledby="rejection-heading">
      <h3 id="rejection-heading">Import rejections</h3>
      <p>An import fills in its batch ID here. Older ones are in Factory data, under Imports.</p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void load(0)
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Import batch ID
            <input
              value={batchId}
              maxLength={128}
              required
              onChange={(event) => {
                setBatchId(event.target.value)
                action.clear()
              }}
            />
          </label>
          <button type="submit">Review rejected rows</button>
        </fieldset>
      </form>
      <Feedback {...action}>
        {action.result && loadedBatch === batchId.trim() && (
          <p>
            {plural(action.result.total ?? 0, 'rejected row')} in batch {loadedBatch}.
          </p>
        )}
      </Feedback>
      {action.result && loadedBatch === batchId.trim() && Boolean(action.result.items?.length) && (
        <>
          <RejectedRows rows={action.result.items!} noun="Row" />
          {(action.result.total ?? 0) > pageSize && (
            <div className="admin-actions">
              <button disabled={offset === 0} onClick={() => void load(offset - pageSize)}>
                Previous rows
              </button>
              <button
                disabled={offset + pageSize >= (action.result.total ?? 0)}
                onClick={() => void load(offset + pageSize)}
              >
                Next rows
              </button>
            </div>
          )}
        </>
      )}
    </section>
  )
}
