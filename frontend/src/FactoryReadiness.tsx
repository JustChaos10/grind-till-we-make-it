import { useState } from 'react'
import { api } from './api'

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

export function FactoryReadiness() {
  const [report, setReport] = useState<ReadinessReport | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function load() {
    setBusy(true)
    setError('')
    try {
      setReport(await api<ReadinessReport>('/api/factory/readiness'))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not check factory readiness')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="readiness-panel" aria-labelledby="readiness-heading">
      <div>
        <h3 id="readiness-heading">Factory data readiness</h3>
        <p>Read-only check of input coverage and scheduling consistency.</p>
      </div>
      <button className="secondary-button" onClick={() => void load()} disabled={busy}>
        {busy ? 'Checking…' : report ? 'Refresh readiness check' : 'Check factory readiness'}
      </button>
      {error && <p role="alert">{error}</p>}
      {report && (
        <div className="readiness-results">
          <p role="status">
            <b>{report.status.toUpperCase()}</b> · {report.counts.schedulable_work_orders}{' '}
            schedulable orders · {report.counts.active_resources} active machines ·{' '}
            {report.counts.parts} SKUs
          </p>
          <p>
            Calendars: {report.counts.resources_with_calendar_coverage}/
            {report.counts.active_resources} active machines · Physical molds:{' '}
            {report.counts.molding_parts_with_tool_id}/ SKUs with molding
          </p>
          {report.checks.length ? (
            <ul>
              {report.checks.map((check) => (
                <li key={check.key} data-level={check.level}>
                  <b>{check.title}</b>: {check.detail} <span>{check.next_step}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p>No current input gaps were detected by these checks.</p>
          )}
          <small>{report.interpretation}</small>
        </div>
      )}
    </section>
  )
}
