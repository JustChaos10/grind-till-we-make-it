import { ChevronDown } from 'lucide-react'
import { objectiveLabels } from './api'
import type { ObjectiveProfile } from './types'

export function ObjectiveSelect({
  value,
  onChange,
  disabled,
}: {
  value: ObjectiveProfile
  onChange: (profile: ObjectiveProfile) => void
  disabled: boolean
}) {
  return (
    <label className="solver-objective field-label">
      Solver objective
      <span className="select-wrap">
        <select
          value={value}
          onChange={(event) => onChange(event.target.value as ObjectiveProfile)}
          disabled={disabled}
        >
          {Object.entries(objectiveLabels).map(([profile, label]) => (
            <option key={profile} value={profile}>
              {label}
            </option>
          ))}
        </select>
        <ChevronDown size={15} aria-hidden="true" />
      </span>
    </label>
  )
}
