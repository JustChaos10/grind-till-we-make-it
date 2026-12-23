import { LoadState } from './DataPage'
import { measureNames } from './format'
import { inWords } from './labels'
import { useLoaded } from './useLoaded'

type Definitions = {
  metric_definition_version: string
  time_origin: string
  population: string
  definitions: Record<string, string>
  comparison: string
}

const names: Record<string, string> = { ...measureNames, resource_busy_hours: 'Machine busy hours' }
const isDefinitions = (value: Definitions) =>
  Boolean(value?.definitions) && typeof value.definitions === 'object'

export function MetricDefinitions({
  active,
  refreshKey,
}: {
  active: boolean
  refreshKey?: number
}) {
  const { data, busy, error, reload } = useLoaded<Definitions>(
    active ? '/api/provenance/metrics' : null,
    isDefinitions,
    refreshKey,
  )
  return (
    <section className="panel" aria-labelledby="definitions-heading">
      <div className="panel-heading">
        <div>
          <h2 id="definitions-heading">How each number is calculated</h2>
          <p>The same definitions apply on every page and in the report.</p>
        </div>
      </div>
      <LoadState
        busy={busy}
        error={error}
        loaded={data !== null}
        what="definitions"
        onRetry={reload}
      />
      {data && (
        <>
          <dl className="definition-list">
            {Object.entries(data.definitions).map(([key, text]) => (
              <div key={key}>
                <dt>{names[key] ?? inWords(key)}</dt>
                <dd>{text}</dd>
              </div>
            ))}
            <div>
              <dt>Which orders count</dt>
              <dd>{data.population}</dd>
            </div>
            <div>
              <dt>Hour 0</dt>
              <dd>{data.time_origin}</dd>
            </div>
            <div>
              <dt>What is compared</dt>
              <dd>{data.comparison}</dd>
            </div>
          </dl>
          <p className="data-note">Definition set {data.metric_definition_version}</p>
        </>
      )}
    </section>
  )
}
