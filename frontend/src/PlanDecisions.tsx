import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { PlanDecision } from './types'
import './PlanningTools.css'

const choices: Record<PlanDecision['decision'], string> = {
  accepted: 'Accept for release review',
  needs_changes: 'Needs changes',
  rejected: 'Reject',
}
const recorded: Record<PlanDecision['decision'], string> = {
  accepted: 'Accepted for release review',
  needs_changes: 'Changes requested',
  rejected: 'Rejected',
}

/** A planner records a decision about this plan and why. Who decided comes from the sign-in. */
export function PlanDecisions({
  scheduleId,
  canDecide,
}: {
  scheduleId: string
  canDecide: boolean
}) {
  // Everything below belongs to one plan: another plan starts with an empty form and its own log.
  return <DecisionLog key={scheduleId} scheduleId={scheduleId} canDecide={canDecide} />
}

function DecisionLog({ scheduleId, canDecide }: { scheduleId: string; canDecide: boolean }) {
  // Null until the log is known, so a loading or failed request never reads as "no decision".
  const [decisions, setDecisions] = useState<PlanDecision[] | null>(null)
  const [decision, setDecision] = useState<PlanDecision['decision'] | null>(null)
  const [reason, setReason] = useState('')
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [error, setError] = useState('')
  const log = useRef<HTMLOListElement>(null)
  const path = `/api/schedules/${encodeURIComponent(scheduleId)}/decisions`

  useEffect(() => {
    const controller = new AbortController()
    api<{ decisions: PlanDecision[] }>(path, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return
        // Per-schedule paths have no registered response validator, so check the shape here.
        if (Array.isArray(response?.decisions)) setDecisions(response.decisions)
        else setLoadError('The list of recorded decisions could not be read.')
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted)
          setLoadError(failure instanceof Error ? failure.message : 'Could not load decisions.')
      })
    return () => controller.abort()
  }, [path])

  async function submit() {
    if (!decision) return
    setBusy(true)
    setError('')
    try {
      const saved = await api<PlanDecision>(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision, reason: reason.trim() }),
      })
      // A repeated save answers with the entry that may already be listed.
      setDecisions((current) => [...(current ?? []).filter((item) => item.id !== saved.id), saved])
      setDecision(null)
      setReason('')
      setAdding(false)
      requestAnimationFrame(() => log.current?.focus())
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not record the decision.')
    } finally {
      setBusy(false)
    }
  }

  const hasDecisions = decisions !== null && decisions.length > 0
  const formShown =
    canDecide && (adding || (hasDecisions ? false : decisions !== null || !!loadError))

  return (
    <section className="panel plan-decision" aria-labelledby="plan-decisions-heading">
      <div className="panel-heading">
        <div>
          <h2 id="plan-decisions-heading">Planner decision</h2>
          <p>
            Record what you decided about the proposed plan above, and why. This does not release
            the plan. A named administrator does that.
          </p>
        </div>
      </div>
      {loadError && (
        <p className="field-error" role="alert">
          Earlier decisions are not shown. {loadError}
        </p>
      )}
      {decisions === null && !loadError && (
        <p className="planning-note" role="status">
          Checking for recorded decisions…
        </p>
      )}
      {decisions?.length === 0 && (
        <p className="planning-note">No decision recorded for this plan yet.</p>
      )}
      {hasDecisions && (
        <ol className="decision-log" aria-label="Recorded decisions" ref={log} tabIndex={-1}>
          {decisions.map((item) => (
            <li key={item.id}>
              <b>{recorded[item.decision]}</b>
              <p>{item.reason}</p>
              <small>
                {item.actor === 'api-client' ? 'Not signed in (local demo)' : item.actor},{' '}
                <time dateTime={item.decided_at}>
                  {new Date(item.decided_at).toLocaleString(undefined, {
                    dateStyle: 'medium',
                    timeStyle: 'short',
                  })}
                </time>
              </small>
            </li>
          ))}
        </ol>
      )}
      {canDecide && hasDecisions && !adding && (
        <button className="secondary-button" onClick={() => setAdding(true)}>
          Record another decision
        </button>
      )}
      {formShown && (
        <form
          className="decision-form"
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <fieldset>
            <legend>Decision</legend>
            {(Object.keys(choices) as PlanDecision['decision'][]).map((value) => (
              <label key={value}>
                <input
                  type="radio"
                  name="plan-decision"
                  value={value}
                  checked={decision === value}
                  onChange={() => setDecision(value)}
                  required
                />
                {choices[value]}
              </label>
            ))}
          </fieldset>
          <label className="decision-reason">
            Reason
            <textarea
              value={reason}
              maxLength={500}
              rows={2}
              onChange={(event) => setReason(event.target.value)}
              aria-describedby="decision-reason-help"
              required
            />
          </label>
          <p className="planning-note" id="decision-reason-help">
            Choose a decision and give a reason of at least 3 characters.
          </p>
          <button
            className="primary-button"
            disabled={busy || decision === null || reason.trim().length < 3}
          >
            {busy ? 'Recording…' : 'Record decision'}
          </button>
        </form>
      )}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
