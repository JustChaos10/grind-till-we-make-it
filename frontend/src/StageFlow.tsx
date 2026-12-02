import { useRef, useState } from 'react'
import { ArrowRight, Info } from 'lucide-react'
import { fmt } from './api'
import type { Queue } from './types'
import { inspectionStage, isSiteStage, stages } from './stages'
import './StageFlow.css'

export function StageFlow({ queues, onSchedule }: { queues: Queue[]; onSchedule: () => void }) {
  const [focused, setFocused] = useState<string | null>(null)
  const [hovered, setHovered] = useState<string | null>(null)
  const [dismissed, setDismissed] = useState<string | null>(null)
  const wasFocusedOnPointerDown = useRef(false)
  const active =
    (focused !== dismissed ? focused : null) ?? (hovered !== dismissed ? hovered : null)
  const max = Math.max(1, ...queues.map((queue) => queue.queue_depth))
  const hasInspection = queues.some((queue) => queue.stage === inspectionStage)
  const siteStages = queues
    .filter((queue) => isSiteStage(queue.stage))
    .map(({ stage }) => ({
      name: stage,
      short: stage.slice('Site: '.length),
      help: 'This work center is assigned by the part route.',
      optional: false,
    }))
  const hasSiteStages = siteStages.length > 0
  const visibleStages = [
    ...stages.filter((stage) => hasInspection || stage.name !== inspectionStage),
    ...siteStages,
  ]
  const detail = visibleStages.find((stage) => stage.name === active)
  return (
    <section className="panel flow-panel">
      <div className="panel-heading">
        <div>
          <h2>Production flow</h2>
          <p>Open work orders by current stage</p>
        </div>
        <span className="neutral-pill">
          <span className="pulse" /> API SNAPSHOT
        </span>
      </div>
      <div
        className={`flow-track${hasInspection ? ' has-inspection' : ''}${hasSiteStages ? ' has-site-stages' : ''}`}
      >
        {visibleStages.map((stage, index) => {
          const queue = queues.find((item) => item.stage === stage.name)
          return (
            <div className="stage-column" key={stage.name}>
              {!hasSiteStages && (
                <div className="stage-top">
                  <span className="stage-index">{String(index + 1).padStart(2, '0')}</span>
                  {index < visibleStages.length - 1 && (
                    <span className="stage-connector" aria-hidden="true">
                      <ArrowRight size={13} />
                    </span>
                  )}
                </div>
              )}
              <div className="stage-count">{queue ? queue.queue_depth.toLocaleString() : '—'}</div>
              <div className="stage-name">
                {stage.short}
                {stage.optional && ' (optional)'}
              </div>
              <div className="stage-bar" aria-hidden="true">
                <span
                  style={{
                    width: `${queue ? Math.max(queue.queue_depth ? 5 : 0, (queue.queue_depth / max) * 100) : 0}%`,
                  }}
                />
              </div>
              <div className="stage-meta">
                {!queue
                  ? 'No stage data'
                  : queue.avg_wip_age_hours == null
                    ? 'Age unavailable'
                    : `${fmt(queue.avg_wip_age_hours)}h avg age`}
              </div>
              <button
                type="button"
                className="stage-help"
                aria-label={`Help for ${stage.name}`}
                aria-expanded={active === stage.name}
                aria-controls="stage-help-detail"
                onMouseEnter={() => {
                  setHovered(stage.name)
                  if (!focused) setDismissed(null)
                }}
                onMouseLeave={() => setHovered(null)}
                onFocus={() => {
                  setFocused(stage.name)
                  setDismissed(null)
                }}
                onBlur={() => setFocused(null)}
                onPointerDown={(event) => {
                  wasFocusedOnPointerDown.current = document.activeElement === event.currentTarget
                }}
                onClick={(event) => {
                  const firstPointerActivation =
                    event.detail > 0 && !wasFocusedOnPointerDown.current
                  setDismissed(!firstPointerActivation && active === stage.name ? stage.name : null)
                }}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') setDismissed(stage.name)
                }}
              >
                <Info size={14} /> Help
              </button>
            </div>
          )
        })}
      </div>
      <p className="stage-route-note">
        {hasSiteStages ? 'Operation order varies by part route.' : 'Some parts skip CNC machining.'}
      </p>
      <div id="stage-help-detail" className="stage-help-detail" aria-live="polite" hidden={!detail}>
        {detail && (
          <>
            <strong>{detail.name}:</strong> {detail.help} Counts show open orders at this current
            stage, not live transfers.
          </>
        )}
      </div>
      <div className="flow-foot">
        <span>
          <i className="legend-dot" /> Open orders at each operation’s current stage
        </span>
        <button className="link-button" onClick={onSchedule}>
          View schedule <ArrowRight size={14} />
        </button>
      </div>
    </section>
  )
}
