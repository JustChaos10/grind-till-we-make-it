import type { ReactNode } from 'react'
import { ArrowDownRight, ArrowRight, ArrowUpRight } from 'lucide-react'
import { fmt } from './api'

export function StatCard({
  label,
  value,
  icon,
  foot,
  tone,
  compact = false,
}: {
  label: string
  value: string
  icon: ReactNode
  foot: string
  tone: string
  compact?: boolean
}) {
  return (
    <article className="stat-card">
      <div className="stat-label">
        {label}
        <span className={`stat-icon ${tone}`}>{icon}</span>
      </div>
      <div className={compact ? 'stat-value compact' : 'stat-value'}>{value}</div>
      <div className="stat-foot">
        <span className="tiny-status" />
        {foot}
      </div>
    </article>
  )
}

export function CompareCard({
  title,
  before,
  after,
  delta,
  unit,
  valueUnit = unit,
  goodDown,
  comparable = true,
}: {
  title: string
  before: number | null | undefined
  after: number | null | undefined
  delta: number | null | undefined
  unit: string
  valueUnit?: string
  goodDown: boolean
  comparable?: boolean
}) {
  const improved = delta != null && (goodDown ? delta < 0 : delta > 0)
  const hasDelta = delta != null && Number.isFinite(delta)
  const worsened = hasDelta && delta !== 0 && !improved
  const status = !hasDelta
    ? 'Unavailable'
    : delta === 0
      ? 'Unchanged'
      : improved
        ? 'Improved'
        : 'Worsened'
  return (
    <article className="compare-card">
      <div className="compare-title">
        {title}
        <span className={improved ? 'delta-chip good' : worsened ? 'delta-chip bad' : 'delta-chip'}>
          {hasDelta &&
            delta !== 0 &&
            (delta < 0 ? <ArrowDownRight size={13} /> : <ArrowUpRight size={13} />)}
          <span>{status}</span>
          {hasDelta && <> · </>}
          {hasDelta && delta > 0 ? '+' : ''}
          {hasDelta ? `${fmt(delta)} ${unit}` : ''}
        </span>
      </div>
      <div className="compare-numbers">
        <div>
          <small>REFERENCE</small>
          <b>
            {fmt(before)}
            <i>{before == null ? '' : valueUnit}</i>
          </b>
        </div>
        <ArrowRight size={15} />
        <div>
          <small>PROPOSED</small>
          <b className={improved ? 'better-number' : ''}>
            {fmt(after)}
            <i>{after == null ? '' : valueUnit}</i>
          </b>
        </div>
      </div>
      {comparable && (
        <div className="compare-bar">
          <span
            style={{
              width: `${before == null || after == null || before <= 0 ? 0 : Math.min(100, (after / before) * 100)}%`,
            }}
          />
        </div>
      )}
    </article>
  )
}

export function ImpactCard({
  label,
  baseline,
  scenario,
  delta,
  unit,
}: {
  label: string
  baseline: number | null
  scenario: number | null
  delta: number | null
  unit: string
}) {
  const hasDelta = delta != null && Number.isFinite(delta)
  const status = !hasDelta ? 'Unavailable' : delta === 0 ? 'Unchanged' : 'Change'
  return (
    <article className="impact-kpi">
      <small>{label}</small>
      <div>
        <b>
          {fmt(scenario)}
          <i>{unit}</i>
        </b>
        <span className="impact-change">
          <span className="sr-only">{status}: </span>
          {delta != null && delta > 0 ? '+' : ''}
          {hasDelta ? `${fmt(delta)} ${unit}` : '—'}
        </span>
      </div>
      <span className="impact-baseline">
        Reference: {fmt(baseline)} {unit}
      </span>
    </article>
  )
}
