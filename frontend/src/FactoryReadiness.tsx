import { RefreshCw } from 'lucide-react'
import { LoadState } from './DataPage'
import { plural } from './format'
import { Chip, Tile } from './ui'
import { useLoaded } from './useLoaded'

type ReadinessReport = {
  status: 'blocked' | 'review' | 'ready'
  dataset_type: string
  counts: {
    resources: number
    active_resources: number
    parts: number
    work_orders: number
    schedulable_work_orders: number
    excluded_work_orders: number
    orders_by_current_stage: Record<string, number>
    resources_with_calendar_coverage: number
    molding_parts_with_tool_id: number
  }
  checks: {
    level: 'blocker' | 'warning' | 'info'
    key: string
    title: string
    detail: string
    next_step: string
    affected_count: number
  }[]
  interpretation: string
}

const verdicts = {
  blocked: 'Planning is blocked until the data below is fixed',
  review: 'Planning can run, with gaps to review first',
  ready: 'No gaps found in the planning data',
}
const levels = {
  blocker: { label: 'Must fix', tone: 'bad' },
  warning: { label: 'Review', tone: 'caution' },
  info: { label: 'Note', tone: undefined },
} as const

const isReport = (value: ReadinessReport) =>
  Array.isArray(value?.checks) && Boolean(value.counts) && value.status in verdicts

export function FactoryReadiness({
  active = true,
  refreshKey,
}: {
  active?: boolean
  refreshKey?: number
}) {
  const {
    data: report,
    busy,
    error,
    reload,
  } = useLoaded<ReadinessReport>(active ? '/api/factory/readiness' : null, isReport, refreshKey)
  // The report counts molded parts without a mold only when it lists that gap.
  const namedMolds = report?.counts.molding_parts_with_tool_id ?? 0
  const moldedParts =
    namedMolds +
    (report?.checks.find((check) => check.key === 'mold_identity')?.affected_count ?? 0)

  return (
    <section className="panel" aria-labelledby="readiness-heading">
      <div className="panel-heading data-heading">
        <div>
          <h2 id="readiness-heading">Is the data ready for planning?</h2>
          <p>Checks what was loaded for gaps and contradictions. It changes nothing.</p>
        </div>
        <button className="secondary-button" type="button" onClick={reload} disabled={busy}>
          <RefreshCw size={15} aria-hidden="true" />
          {busy ? 'Checking…' : 'Check again'}
        </button>
      </div>
      <LoadState
        busy={busy}
        error={error}
        loaded={report !== null}
        what="readiness check"
        onRetry={reload}
      />
      {report && (
        <>
          <p className="readiness-verdict" role="status">
            {verdicts[report.status]}
          </p>
          <div className="tile-row">
            <Tile
              label="Orders that can be planned"
              value={report.counts.schedulable_work_orders}
              note={
                report.counts.excluded_work_orders
                  ? `${report.counts.excluded_work_orders} of ${plural(report.counts.work_orders, 'order')} left out, such as orders on hold`
                  : `of ${plural(report.counts.work_orders, 'order')}`
              }
            />
            <Tile
              label="Active machines"
              value={report.counts.active_resources}
              note={`of ${report.counts.resources} registered`}
            />
            <Tile
              label="Machines with a shift calendar"
              value={report.counts.resources_with_calendar_coverage}
              note={`of ${report.counts.active_resources} active`}
            />
            <Tile
              label="Parts linked to a physical mold"
              value={namedMolds}
              note={
                moldedParts ? `of ${plural(moldedParts, 'molded part')}` : 'No molded parts listed'
              }
            />
          </div>
          {report.checks.length ? (
            <ul className="readiness-checks" aria-label="Gaps found">
              {report.checks.map((check) => (
                <li key={check.key}>
                  <Chip tone={levels[check.level]?.tone}>
                    {levels[check.level]?.label ?? 'Note'}
                  </Chip>
                  <div>
                    <h3>{check.title}</h3>
                    <p>{check.detail}</p>
                    <p>
                      <b>Next step:</b> {check.next_step}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p>These checks found no gaps in the current data.</p>
          )}
          <p className="data-note">{report.interpretation}</p>
        </>
      )}
    </section>
  )
}
