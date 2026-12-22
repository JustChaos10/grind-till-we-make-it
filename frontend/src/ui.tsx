import { useEffect, useState, type ReactNode } from 'react'
import { ArrowRight } from 'lucide-react'
import './ui.css'

/** One headline figure. Pass `from` to show it as a change between two plans. */
export function Tile({
  label,
  value,
  unit,
  from,
  note,
  tone,
}: {
  label: string
  value: ReactNode
  unit?: string
  from?: ReactNode
  note?: ReactNode
  tone?: 'better' | 'worse'
}) {
  return (
    <div className="tile">
      <div className="tile-label">{label}</div>
      <div className="tile-value">
        {from != null && (
          <span className="tile-from">
            {from}
            <ArrowRight size={18} aria-hidden="true" />
            <span className="sr-only"> to </span>
          </span>
        )}
        {value}
        {unit && <small>{unit}</small>}
      </div>
      {note != null && <div className={`tile-note${tone ? ` ${tone}` : ''}`}>{note}</div>}
    </div>
  )
}

/** A short state in words. Colour only repeats what the text already says. */
export function Chip({
  tone,
  children,
}: {
  tone?: 'good' | 'bad' | 'caution'
  children: ReactNode
}) {
  return <span className={`chip${tone ? ` ${tone}` : ''}`}>{children}</span>
}

/** Shown while a plan is being searched. It reports elapsed time, never a made-up percentage. */
export function SolveProgress({ title, children }: { title: string; children?: ReactNode }) {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const started = Date.now()
    const timer = window.setInterval(
      () => setSeconds(Math.floor((Date.now() - started) / 1000)),
      1000,
    )
    return () => window.clearInterval(timer)
  }, [])
  return (
    <div className="solve-progress">
      <b>{title}</b>
      <div className="solve-progress-track" aria-hidden="true">
        <span />
      </div>
      <p>
        {children} <span aria-hidden="true">{seconds} s elapsed.</span>
      </p>
    </div>
  )
}
