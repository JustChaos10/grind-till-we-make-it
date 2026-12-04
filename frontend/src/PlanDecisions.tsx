import { useEffect, useState } from 'react'
import { api } from './api'
import type { PlanDecision } from './types'
import './PlanningTools.css'

const decisionLabels: Record<PlanDecision['decision'], string> = {
  accepted: 'Accept for release review',
  needs_changes: 'Needs changes',
  rejected: 'Reject',
}

/** A planner records a decision about this plan and why. Who decided comes from the sign-in. */
export function PlanDecisions({
  scheduleId,
  canDecide,
}: {
  scheduleId: string
  canDecide: boolean
}) {
  const [decisions, setDecisions] = useState<PlanDecision[]>([])
  const [decision, setDecision] = useState<PlanDecision['decision']>('accepted')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const path = `/api/schedules/${encodeURIComponent(scheduleId)}/decisions`

  useEffect(() => {
    const controller = new AbortController()
    api<{ decisions: PlanDecision[] }>(path, { signal: controller.signal })
      .then((response) => {
        // Per-schedule paths have no registered response validator, so check the shape here.
        if (Array.isArray(response?.decisions)) setDecisions(response.decisions)
        else setError('The API returned an unexpected decision list')
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted)
          setError(failure instanceof Error ? failure.message : 'Could not load decisions')
      })
    return () => controller.abort()
  }, [path])

  async function submit() {
    setBusy(true)
    setError('')
    try {
      const saved = await api<PlanDecision>(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision, reason: reason.trim() }),
      })
      setDecisions((current) => [...current, saved])
      setReason('')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not record the decision')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel planning-tool" aria-labelledby="plan-decisions-heading">
      <div className="panel-heading">
        <div>
          <h2 id="plan-decisions-heading">Planner decision</h2>
          <p>
            Record what you decided about this proposed plan and why. Decisions are kept with the
            plan; releasing it to the floor remains an administrator step.
          </p>
        </div>
      </div>
      {decisions.length > 0 ? (
        <ol className="decision-log" aria-label="Recorded decisions">
          {decisions.map((item) => (
            <li key={item.id}>
              <b>{decisionLabels[item.decision]}</b> ·{' '}
              {item.actor === 'api-client' ? 'API client without a gateway sign-in' : item.actor} ·{' '}
              {new Date(item.decided_at).toLocaleString()}
              <p>{item.reason}</p>
            </li>
          ))}
        </ol>
      ) : (
        <p className="planning-note">No decision recorded for this plan yet.</p>
      )}
      {canDecide && (
        <form
          className="planning-form"
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <fieldset>
            <legend>Decision</legend>
            {(Object.keys(decisionLabels) as PlanDecision['decision'][]).map((value) => (
              <label key={value} className="choice">
                <input
                  type="radio"
                  name="plan-decision"
                  value={value}
                  checked={decision === value}
                  onChange={() => setDecision(value)}
                />
                {decisionLabels[value]}
              </label>
            ))}
          </fieldset>
          <label className="wide">
            Reason
            <textarea
              value={reason}
              maxLength={500}
              rows={3}
              onChange={(event) => setReason(event.target.value)}
              required
            />
          </label>
          <button className="primary-button" disabled={busy || reason.trim().length < 3}>
            {busy ? 'Recording…' : 'Record decision'}
          </button>
        </form>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
