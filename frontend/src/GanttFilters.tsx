import { useId, useMemo } from 'react'
import type { Ref } from 'react'

export type FilterOption = [value: string, label: string]
export type TimelineFilters = {
  stage: string
  plant: string
  resource: string
  order: string
  status: string
}
export const filterOptionLimit = 50

export function FilterSelect({
  label,
  plural,
  options,
  value,
  onChange,
  selectRef,
}: {
  label: string
  plural: string
  options: FilterOption[]
  value: string
  onChange: (value: string) => void
  selectRef?: Ref<HTMLSelectElement>
}) {
  return (
    <label>
      {label}
      <select ref={selectRef} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">All {plural}</option>
        {options.map(([id, name]) => (
          <option key={id} value={id}>
            {name}
          </option>
        ))}
      </select>
    </label>
  )
}

/** A select that gains a search box when it holds more options than are worth listing. */
export function SearchableFilterSelect({
  label,
  plural,
  options,
  value,
  onChange,
  query,
  onQueryChange,
  selectRef,
}: {
  label: string
  plural: string
  options: FilterOption[]
  value: string
  onChange: (value: string) => void
  query: string
  onQueryChange: (query: string) => void
  selectRef?: Ref<HTMLSelectElement>
}) {
  const statusId = useId()
  const searchable = options.length > filterOptionLimit
  const matches = useMemo(() => {
    const term = searchable ? query.trim().toLowerCase() : ''
    if (!term) return options
    return options.filter(
      ([id, name]) => name.toLowerCase().includes(term) || id.toLowerCase().includes(term),
    )
  }, [options, query, searchable])
  const visible = matches.slice(0, filterOptionLimit)
  const outsideMatches =
    value !== '' && !visible.some(([id]) => id === value)
      ? (options.find(([id]) => id === value) ?? ([value, value] as FilterOption))
      : null

  return (
    <div className="gantt-searchable-filter">
      {searchable && (
        <label>
          Find {label.toLowerCase()}
          <input
            type="search"
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            aria-describedby={statusId}
          />
        </label>
      )}
      <FilterSelect
        label={label}
        plural={plural}
        options={outsideMatches ? [outsideMatches, ...visible] : visible}
        value={value}
        onChange={onChange}
        selectRef={selectRef}
      />
      {searchable && (
        <small id={statusId} role="status">
          {matches.length === 0
            ? `No matching ${plural}`
            : `${visible.length} of ${matches.length} ${plural} shown`}
          {outsideMatches && '. Current selection is also shown.'}
        </small>
      )}
    </div>
  )
}
