import { LoadState } from './DataPage'
import { inWords, localTime, timeZoneName } from './labels'
import { ResourceUtilization } from './ResourceUtilization'
import type { Resource } from './types'
import { useLoaded } from './useLoaded'

type Batch = {
  id: string
  source: string
  received_at: string
  source_timestamp: string | null
  actor_id?: string | null
  created: number
  updated: number
  unchanged: number
  rejected: number
}
type Freshness = { batches: Batch[]; limit?: number }

const sources: Record<string, string> = {
  erp: 'ERP work orders',
  calendar: 'Machine calendars',
  resources: 'Machines',
  quality: 'Quality releases',
}
const isFreshness = (value: Freshness) => Array.isArray(value?.batches)

export function ImportHistory({
  active,
  refreshKey,
  resources,
}: {
  active: boolean
  refreshKey?: number
  resources: Resource[]
}) {
  const { data, busy, error, reload } = useLoaded<Freshness>(
    active ? '/api/import/freshness' : null,
    isFreshness,
    refreshKey,
  )
  return (
    <section className="panel" aria-labelledby="imports-heading">
      <div className="panel-heading">
        <div>
          <h2 id="imports-heading">Imports</h2>
          <p>
            What arrived, and when, in your time zone ({timeZoneName()}). The received time does not
            show how old the source data was.
          </p>
        </div>
      </div>
      <LoadState
        busy={busy}
        error={error}
        loaded={data !== null}
        what="import history"
        onRetry={reload}
      />
      {data?.batches.length === 0 && (
        <p className="data-empty" role="status">
          No imports recorded.
        </p>
      )}
      {data && data.batches.length > 0 && (
        <>
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">What</th>
                  <th scope="col">Received</th>
                  <th scope="col">Source time</th>
                  <th scope="col" className="numeric">
                    Created
                  </th>
                  <th scope="col" className="numeric">
                    Updated
                  </th>
                  <th scope="col" className="numeric">
                    Unchanged
                  </th>
                  <th scope="col" className="numeric">
                    Rejected
                  </th>
                  <th scope="col">Imported by</th>
                </tr>
              </thead>
              <tbody>
                {data.batches.map((batch) => (
                  <tr key={batch.id}>
                    <th scope="row">{sources[batch.source] ?? inWords(batch.source)}</th>
                    <td>{localTime(batch.received_at)}</td>
                    <td>
                      {batch.source_timestamp ? localTime(batch.source_timestamp) : 'Not given'}
                    </td>
                    <td className="numeric">{batch.created}</td>
                    <td className="numeric">{batch.updated}</td>
                    <td className="numeric">{batch.unchanged}</td>
                    <td className="numeric">{batch.rejected}</td>
                    <td>
                      {batch.actor_id ?? 'Not recorded'}
                      <details>
                        <summary>Batch ID</summary>
                        <code>{batch.id}</code>
                      </details>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.batches.some((batch) => batch.rejected > 0) && (
            <p className="data-note">
              An administrator can list the rejected rows, with the reason for each, in Factory
              administration under Import rejections. It needs the batch ID.
            </p>
          )}
          {data.batches.length === data.limit && (
            <p className="data-note">The {data.limit} most recent imports are listed.</p>
          )}
        </>
      )}
      <ResourceUtilization resources={resources} refreshKey={refreshKey} />
    </section>
  )
}
