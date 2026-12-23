import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { ChevronRight, ListFilter } from 'lucide-react'
import { furnaceCycleKey } from './api'
import { hourNumber, planningDay, planNames, plural } from './format'
import { GanttDetail } from './GanttDetail'
import type { PinAction } from './GanttDetail'
import { FilterSelect, filterOptionLimit, SearchableFilterSelect } from './GanttFilters'
import type { FilterOption, TimelineFilters } from './GanttFilters'
import {
  dayTicks,
  lateWords,
  rowHeight,
  shortOrderNumbers,
  timelineMarks,
  timelineRows,
  timeRange,
} from './scheduleRange'
import type { Machine, Mark, OrderResult, TimelineOperation as Operation } from './scheduleRange'
import type { InputProvenance } from './types'
import { inspectionStage, isSiteStage, stages, stageStyle } from './stages'
import './Gantt.css'

/** `orders` holds every order of a furnace load picked as a whole; null follows one order. */
type Selection = {
  item: Operation
  source: 'chart' | 'list'
  uniqueStage: boolean
  orders: string[] | null
}
type Plan = 'optimized' | 'baseline'
type Outage = { resource_id: string; start_hour?: number; end_hour?: number }

const chartPageSize = 600
const listPageSize = 50
const noFilters: TimelineFilters = { stage: '', plant: '', resource: '', order: '', status: '' }

function sortedUnique(values: string[]): FilterOption[] {
  return [...new Set(values)].sort((a, b) => a.localeCompare(b)).map((value) => [value, value])
}

function sameOperation(left: Operation, right: Operation) {
  return (
    (Object.keys(left) as (keyof Operation)[]).every((key) => left[key] === right[key]) &&
    (Object.keys(right) as (keyof Operation)[]).every((key) => left[key] === right[key])
  )
}

function sameOrderStage(left: Operation, right: Operation) {
  return left.work_order_id === right.work_order_id && left.stage === right.stage
}

function outageWords({ start_hour: start, end_hour: end }: Outage) {
  if (start == null && end == null) return 'unavailable for the whole plan'
  return `unavailable from hour ${hourNumber(start ?? 0)} to ${end == null ? 'the end of the plan' : `hour ${hourNumber(end)}`}`
}

/** A gentle curve from the end of one step to the start of the next, in percent and pixels. */
function routeCurve(fromX: number, fromY: number, toX: number, toY: number) {
  const bend = Math.max((toX - fromX) / 2, 0)
  return `M${fromX} ${fromY}C${fromX + bend} ${fromY} ${toX - bend} ${toY} ${toX} ${toY}`
}

export function Gantt({
  operations,
  maxHour,
  provenance,
  focusWorkOrderRequest,
  plan,
  onPlanChange,
  dueHours,
  outages,
  machines,
  pinAction,
}: {
  operations: Operation[]
  maxHour: number
  provenance?: InputProvenance | null
  focusWorkOrderRequest?: { order: string; sequence: number }
  /** Which plan is drawn, when the reader can switch between two. */
  plan?: Plan
  onPlanChange?: (plan: Plan) => void
  /** Due hour by work order id, for the marker shown when an order is selected. */
  dueHours?: ReadonlyMap<string, number>
  /** Machines marked unavailable in a scenario. A missing end hour means the whole plan. */
  outages?: Outage[]
  /** Every machine in the plant, so one without work keeps its row instead of disappearing. */
  machines?: Machine[]
  /** Lets the optimizer pin the selected placement for the next run. */
  pinAction?: PinAction
}) {
  const requestSequence = focusWorkOrderRequest?.sequence ?? 0
  const [filterState, setFilterState] = useState({ filters: noFilters, sequence: 0 })
  const filters = useMemo(
    () =>
      filterState.sequence === requestSequence
        ? filterState.filters
        : { ...noFilters, order: focusWorkOrderRequest?.order ?? '' },
    [filterState, requestSequence, focusWorkOrderRequest?.order],
  )
  // A request to show one order opens the filters, so it is clear why the rest is hidden.
  const [panelState, setPanelState] = useState({ open: false, sequence: 0 })
  const filtersOpen = panelState.sequence === requestSequence ? panelState.open : true
  const [optionSearch, setOptionSearch] = useState({ resource: '', order: '' })
  const [zoom, setZoom] = useState(1)
  const [listOpen, setListOpen] = useState(false)
  const [listPage, setListPage] = useState(0)
  const [chartState, setChartState] = useState({
    page: 0,
    length: operations.length,
    sequence: requestSequence,
  })
  const [selected, setSelected] = useState<Selection | null>(null)
  const [selectionUnavailable, setSelectionUnavailable] = useState(false)
  const [hovered, setHovered] = useState<{ item: Operation; rect: DOMRect } | null>(null)
  const id = useId()
  const detailId = `${id}-detail`
  const factsId = `${id}-facts`
  const filtersId = `${id}-filters`

  const filterButton = useRef<HTMLButtonElement | null>(null)
  const stageFilter = useRef<HTMLSelectElement | null>(null)
  const orderFilter = useRef<HTMLSelectElement | null>(null)
  const chartPrevious = useRef<HTMLButtonElement | null>(null)
  const chartNext = useRef<HTMLButtonElement | null>(null)
  const chartFocus = useRef<'previous' | 'next' | null>(null)
  const listSummary = useRef<HTMLElement | null>(null)
  const previousPageButton = useRef<HTMLButtonElement | null>(null)
  const nextPageButton = useRef<HTMLButtonElement | null>(null)
  const paginationFocus = useRef<'previous' | 'next' | null>(null)
  const selectedBar = useRef<HTMLButtonElement | null>(null)
  const hoveredBar = useRef<HTMLButtonElement | null>(null)
  const detailRef = useRef<HTMLDivElement | null>(null)
  const hoverRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<HTMLDivElement | null>(null)
  const axisRef = useRef<HTMLDivElement | null>(null)
  const timelineEnd = useRef<HTMLDivElement | null>(null)
  const focusedSelection = useRef<Selection | null>(null)
  const detailHasFocus = useRef(false)

  useEffect(() => {
    if (!focusWorkOrderRequest) return
    orderFilter.current?.focus()
    orderFilter.current?.scrollIntoView?.({ block: 'nearest' })
  }, [focusWorkOrderRequest])

  const filtered = useMemo(
    () =>
      operations.filter(
        (item) =>
          (!filters.stage || item.stage === filters.stage) &&
          (!filters.plant || item.plant === filters.plant) &&
          (!filters.resource || item.resource_id === filters.resource) &&
          (!filters.order || item.wo_number === filters.order) &&
          (!filters.status || item.is_late === (filters.status === 'late')),
      ),
    [operations, filters],
  )
  const options = useMemo(
    () => ({
      stage: sortedUnique(operations.map((item) => item.stage)),
      plant: sortedUnique(operations.map((item) => item.plant)),
      resource: [...new Map(operations.map((item) => [item.resource_id, item.resource_name]))].sort(
        (a, b) => a[1].localeCompare(b[1]),
      ),
      order: sortedUnique(operations.map((item) => item.wo_number)),
    }),
    [operations],
  )
  const shortNumbers = useMemo(
    () => shortOrderNumbers(operations.map((item) => item.wo_number)),
    [operations],
  )
  const lastSteps = useMemo(() => {
    const last = new Map<string, Operation>()
    for (const item of operations) {
      const current = last.get(item.work_order_id)
      if (!current || item.end_hour >= current.end_hour) last.set(item.work_order_id, item)
    }
    return last
  }, [operations])
  const finishOf = (item: Operation) => lastSteps.get(item.work_order_id)?.end_hour ?? item.end_hour
  // Due hours come from the current orders. One that contradicts the plan's own late status has
  // changed since the plan was made, so it is left out instead of shown beside that status.
  const dueOf = (item: Operation) => {
    const due = dueHours?.get(item.work_order_id)
    if (due == null) return undefined
    return item.is_late === null || item.is_late === finishOf(item) > due ? due : undefined
  }
  const resultOf = (item: Operation): OrderResult => {
    const due = dueOf(item)
    return {
      late: item.is_late,
      hoursLate: item.is_late && due != null ? finishOf(item) - due : null,
    }
  }

  const activeFilters = Object.values(filters).filter(Boolean).length
  const hasOptionSearch =
    (options.resource.length > filterOptionLimit && optionSearch.resource !== '') ||
    (options.order.length > filterOptionLimit && optionSearch.order !== '')

  const marks = useMemo(() => timelineMarks(filtered), [filtered])
  const loadSizes = useMemo(() => {
    const sizes = new Map<string, number>()
    for (const key of operations.map(furnaceCycleKey)) {
      if (key) sizes.set(key, (sizes.get(key) ?? 0) + 1)
    }
    return sizes
  }, [operations])
  /** "4 lots", or "2 of 4 lots" when a filter hides part of the load. */
  const lotWords = (items: Operation[]) => {
    const size = loadSizes.get(furnaceCycleKey(items[0]) ?? '') ?? items.length
    return size > items.length
      ? `${items.length} of ${plural(size, 'lot')}`
      : plural(items.length, 'lot')
  }
  const currentChartPage =
    chartState.sequence !== requestSequence
      ? 0
      : Math.min(chartState.page, Math.max(0, Math.ceil(marks.length / chartPageSize) - 1))
  if (chartState.length !== filtered.length || chartState.sequence !== requestSequence) {
    setChartState({ page: currentChartPage, length: filtered.length, sequence: requestSequence })
  }
  const setChartPage = (page: number) =>
    setChartState({ page, length: filtered.length, sequence: requestSequence })
  const chartStart = currentChartPage * chartPageSize
  const pageMarks = useMemo(
    () => marks.slice(chartStart, chartStart + chartPageSize),
    [marks, chartStart],
  )
  const countOperations = (items: Mark<Operation>[]) =>
    items.reduce((total, mark) => total + mark.items.length, 0)
  const operationsBefore = countOperations(marks.slice(0, chartStart))

  const scale = Math.max(maxHour, 1)
  const idleMachines = useMemo(() => {
    // An order or status filter asks where that work runs, so idle machines would only distract.
    if (filters.order || filters.status || operations.length === 0) return []
    const known = machines ?? []
    const working = new Map(operations.map((item) => [item.resource_id, item]))
    const unlisted = (outages ?? [])
      .map((outage) => outage.resource_id)
      .filter((key) => !working.has(key) && !known.some((machine) => machine.id === key))
      .map((key) => ({ id: key, name: key, plant: '', stage: 'Unavailable machines' }))
    return [...known, ...unlisted].filter(
      (machine) =>
        !filtered.some((item) => item.resource_id === machine.id) &&
        (!filters.stage || machine.stage === filters.stage) &&
        (!filters.plant || machine.plant === filters.plant) &&
        (!filters.resource || machine.id === filters.resource),
    )
  }, [machines, outages, operations, filtered, filters])
  const { groups, height } = useMemo(
    () => timelineRows(pageMarks, scale, idleMachines),
    [pageMarks, scale, idleMachines],
  )
  const ticks = dayTicks(scale, zoom)
  const nameLength = Math.max(
    ...groups.flatMap((group) => group.rows.map((row) => `${row.name}  ${row.plant}`.length)),
    12,
  )

  const selectedOperation = useMemo(() => {
    if (!selected) return null
    if (selected.item.operation_key) {
      const matching = operations.filter(
        (item) => item.operation_key === selected.item.operation_key,
      )
      return matching.length === 1 && filtered.includes(matching[0]) ? matching[0] : null
    }
    if (filtered.includes(selected.item)) return selected.item
    const sameStage = operations.filter((item) => sameOrderStage(item, selected.item))
    const identical = sameStage.filter((item) => sameOperation(item, selected.item))
    const match =
      identical.length === 1
        ? identical[0]
        : selected.uniqueStage && sameStage.length === 1
          ? sameStage[0]
          : null
    return match && filtered.includes(match) ? match : null
  }, [filtered, operations, selected])
  if (selected && !selectedOperation) {
    setSelected(null)
    setSelectionUnavailable(true)
  }
  const sharedOrders = selected?.orders ?? null
  const followed = selectedOperation
    ? new Set(sharedOrders ?? [selectedOperation.work_order_id])
    : null

  const selectOperation = (
    item: Operation,
    source: Selection['source'],
    button?: HTMLButtonElement,
    orders: string[] | null = null,
  ) => {
    if (button) selectedBar.current = button
    const page = Math.floor(marks.findIndex((mark) => mark.items.includes(item)) / chartPageSize)
    if (page >= 0 && page !== currentChartPage) setChartPage(page)
    setHovered(null)
    setSelectionUnavailable(false)
    setSelected({
      item,
      source,
      orders,
      uniqueStage: operations.filter((other) => sameOrderStage(other, item)).length === 1,
    })
  }
  const orderIds = (items: Operation[]) => [...new Set(items.map((item) => item.work_order_id))]
  const rememberSelectedBar = (button: HTMLButtonElement | null) => {
    if (button) selectedBar.current = button
  }
  const focusFilters = () => {
    const select = stageFilter.current
    ;(select?.closest('[hidden]') ? filterButton.current : select)?.focus()
  }
  const clearSelection = useCallback(() => {
    setSelected(null)
    requestAnimationFrame(() => {
      const button = selectedBar.current
      const target =
        button?.isConnected && !button.closest('details:not([open])') ? button : listSummary.current
      ;(target ?? filterButton.current)?.focus()
    })
  }, [])

  const applyFilters = (next: TimelineFilters) => {
    setListPage(0)
    setChartPage(0)
    setSelected(null)
    setHovered(null)
    setPanelState({ open: true, sequence: requestSequence })
    setFilterState({ filters: next, sequence: requestSequence })
  }
  const setFilter = (name: keyof TimelineFilters, value: string) =>
    applyFilters({ ...filters, [name]: value })

  useEffect(() => {
    const target = chartFocus.current
    if (!target) return
    chartFocus.current = null
    ;(target === 'previous' ? chartPrevious : chartNext).current?.focus()
  }, [currentChartPage])
  const changeChartPage = (page: number) => {
    detailHasFocus.current = false
    chartFocus.current =
      page === 0 ? 'next' : (page + 1) * chartPageSize >= marks.length ? 'previous' : null
    setSelected(null)
    setHovered(null)
    setSelectionUnavailable(false)
    setChartPage(page)
  }
  const previousChartPage = useRef(currentChartPage)
  useEffect(() => {
    if (previousChartPage.current === currentChartPage) return
    previousChartPage.current = currentChartPage
    setHovered(null)
  }, [currentChartPage])

  const currentListPage = Math.min(
    listPage,
    Math.max(0, Math.ceil(filtered.length / listPageSize) - 1),
  )
  const listStart = currentListPage * listPageSize
  useEffect(() => {
    const target = paginationFocus.current
    if (!target) return
    paginationFocus.current = null
    ;(target === 'previous' ? previousPageButton : nextPageButton).current?.focus()
  }, [currentListPage])

  useEffect(() => {
    if (selectedOperation && selected !== focusedSelection.current) {
      detailRef.current?.focus()
      // Following a route or the list can lead to a bar outside the visible part of the chart.
      chartRef.current
        ?.querySelector('.gantt-bar[aria-expanded="true"]')
        ?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
    }
    focusedSelection.current = selected
  }, [selected, selectedOperation])
  useEffect(() => {
    if (!selectionUnavailable) return
    if (detailHasFocus.current) focusFilters()
    detailHasFocus.current = false
  }, [selectionUnavailable])
  useEffect(() => {
    if (!selectedOperation) return
    const onKeyDown = (event: KeyboardEvent) => {
      // Pages stay mounted when another one is open, and Escape belongs to the visible one.
      if (event.key !== 'Escape' || detailRef.current?.closest('[hidden]')) return
      event.preventDefault()
      clearSelection()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [selectedOperation, clearSelection])

  const hoveredOperation =
    hovered && !selectedOperation
      ? (filtered.find((item) => item === hovered.item) ??
        filtered.find((item) => sameOperation(item, hovered.item)) ??
        null)
      : null
  useEffect(() => {
    if (!hoveredOperation) return
    const dismiss = (event: Event) => {
      if (event instanceof KeyboardEvent && event.key !== 'Escape') return
      if (event.target instanceof Node && hoverRef.current?.contains(event.target)) return
      setHovered(null)
    }
    window.addEventListener('keydown', dismiss)
    window.addEventListener('scroll', dismiss, true)
    window.addEventListener('resize', dismiss)
    return () => {
      window.removeEventListener('keydown', dismiss)
      window.removeEventListener('scroll', dismiss, true)
      window.removeEventListener('resize', dismiss)
    }
  }, [hoveredOperation])

  // When the plan switches, bars slide from their place in the other plan to their new one.
  const drawn = useRef<{ plan?: Plan; at: Map<string, { left: number; y: number }> }>({
    at: new Map(),
  })
  useLayoutEffect(() => {
    const before = drawn.current
    const placed = groups.flatMap((group) =>
      group.rows.flatMap((row) =>
        row.bars.map((bar) => ({ ...bar, y: row.y + bar.slot * rowHeight })),
      ),
    )
    const at = new Map(
      placed.flatMap(({ mark, left, y }) =>
        mark.items.map((item) => [`${item.work_order_id}|${item.stage}`, { left, y }] as const),
      ),
    )
    drawn.current = { plan, at }
    if (before.plan === plan || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      return
    }
    const bars = chartRef.current?.querySelectorAll<HTMLElement>('.gantt-bar') ?? []
    const laneWidth = bars[0]?.parentElement?.clientWidth ?? 0
    bars.forEach((bar, index) => {
      const { mark, left, y } = placed[index]
      const { work_order_id, stage } = mark.items[0]
      const from = before.at.get(`${work_order_id}|${stage}`)
      if (!from || (from.left === left && from.y === y)) return
      bar.animate?.(
        [
          {
            transform: `translate(${((from.left - left) / 100) * laneWidth}px, ${from.y - y}px)`,
          },
          { transform: 'none' },
        ],
        { duration: 240, easing: 'cubic-bezier(0.2, 0, 0, 1)' },
      )
    })
  }, [groups, plan])

  // Lateness is marked once per order, where it finishes, not on every step along the way.
  const lateSteps = (items: Operation[]) =>
    items.filter((item) => item.is_late && lastSteps.get(item.work_order_id) === item)

  const describe = (item: Operation) => {
    const words = lateWords(resultOf(item)).toLowerCase()
    const isLast = lastSteps.get(item.work_order_id) === item
    return `${item.stage} · ${item.wo_number}, ${item.sku_code}, ${item.resource_name}, ${hourNumber(item.start_hour)} to ${hourNumber(item.end_hour)} hours, ${item.is_late && !isLast ? `order finishes ${words}` : words}${item.batch_id ? `, load code ${item.batch_id}` : ''}${item.delay_reason ? `, ${item.delay_reason}` : ''}`
  }

  // Curves between consecutive steps of each followed order that is on this chart page.
  const routes: { order: string; steps: { left: number; right: number; y: number }[] }[] = []
  for (const order of followed ?? []) {
    const steps = groups
      .flatMap((group) => group.rows)
      .flatMap((row) =>
        row.bars
          .filter((bar) => bar.mark.items.some((item) => item.work_order_id === order))
          .map((bar) => ({
            left: bar.left,
            right: bar.left + bar.width,
            y: row.y + (bar.slot + 0.5) * rowHeight,
          })),
      )
      .sort((a, b) => a.left - b.left || a.right - b.right)
    routes.push({ order, steps })
  }
  const due = selectedOperation && !sharedOrders ? dueOf(selectedOperation) : undefined
  const dueVisible = due != null && due >= 0 && due <= scale
  const dueLeft = dueVisible ? (due / scale) * 100 : 0

  const lateUntil =
    selectedOperation?.is_late && dueVisible
      ? Math.min(100, (finishOf(selectedOperation) / scale) * 100)
      : 0
  // Near the left edge the due label sits where the late hours would, so it carries both.
  const dueLabelRight = dueLeft <= 14

  const machineCount = new Set(filtered.map((item) => item.resource_id)).size
  const scheduleEnd = filtered.reduce((end, item) => Math.max(end, item.end_hour), 0)
  const lots = filtered.filter((item) => item.stage === 'Sintering')
  const loadKeys = lots.map(furnaceCycleKey)
  const lateOrders = operations.some((item) => item.is_late === null)
    ? null
    : new Set(operations.filter((item) => item.is_late).map((item) => item.work_order_id)).size
  const showLegendFor = (name: string) => operations.some((item) => item.stage === name)
  const hoverBelow = hovered ? window.innerHeight - hovered.rect.bottom >= 150 : true

  return (
    <div className="gantt-panel" style={{ '--gantt-name-length': nameLength } as CSSProperties}>
      <div className="sr-only" role="status">
        {selectionUnavailable && 'The selected operation is no longer available in this schedule.'}
      </div>
      <div className="gantt-toolbar">
        {onPlanChange && (
          <div className="gantt-plans" role="group" aria-label="Plan shown">
            {(['optimized', 'baseline'] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={plan === value}
                onClick={() => onPlanChange(value)}
              >
                {planNames[value]}
              </button>
            ))}
          </div>
        )}
        <p className="gantt-summary" aria-live="polite">
          {activeFilters > 0 && `Filtered from ${operations.length.toLocaleString()}: `}
          {plural(filtered.length, 'operation')} on {plural(machineCount, 'machine')}
          {filtered.length > 0 && ` until hour ${hourNumber(scheduleEnd)}`}.
          {lots.length > 0 &&
            loadKeys.every(Boolean) &&
            ` ${plural(lots.length, 'lot')} in ${plural(new Set(loadKeys).size, 'furnace load')}.`}
          {activeFilters === 0 && lastSteps.size > 0 && lateOrders !== null && (
            <b>
              {' '}
              {lateOrders === 0
                ? 'No order finishes late.'
                : `${plural(lateOrders, 'order')} ${lateOrders === 1 ? 'finishes' : 'finish'} late.`}
            </b>
          )}
        </p>
        <button
          type="button"
          ref={filterButton}
          className="secondary-button gantt-filter-button"
          aria-expanded={filtersOpen}
          aria-controls={filtersId}
          onClick={() => setPanelState({ open: !filtersOpen, sequence: requestSequence })}
        >
          <ListFilter size={16} aria-hidden="true" />
          {activeFilters ? `Filter (${activeFilters})` : 'Filter'}
        </button>
      </div>
      <div
        id={filtersId}
        className="gantt-controls"
        role="group"
        aria-label="Timeline filters"
        hidden={!filtersOpen}
      >
        <FilterSelect
          label="Stage"
          plural="stages"
          options={options.stage}
          value={filters.stage}
          onChange={(value) => setFilter('stage', value)}
          selectRef={stageFilter}
        />
        <FilterSelect
          label="Plant"
          plural="plants"
          options={options.plant}
          value={filters.plant}
          onChange={(value) => setFilter('plant', value)}
        />
        <SearchableFilterSelect
          label="Machine"
          plural="machines"
          options={options.resource}
          value={filters.resource}
          onChange={(value) => setFilter('resource', value)}
          query={optionSearch.resource}
          onQueryChange={(resource) => setOptionSearch((previous) => ({ ...previous, resource }))}
        />
        <SearchableFilterSelect
          label="Work order"
          plural="work orders"
          options={options.order}
          value={filters.order}
          onChange={(value) => setFilter('order', value)}
          query={optionSearch.order}
          onQueryChange={(order) => setOptionSearch((previous) => ({ ...previous, order }))}
          selectRef={orderFilter}
        />
        <label>
          Status
          <select value={filters.status} onChange={(e) => setFilter('status', e.target.value)}>
            <option value="">All statuses</option>
            <option value="late">Late</option>
            <option value="on-time">On time</option>
          </select>
        </label>
        <label>
          Zoom
          <select value={zoom} onChange={(e) => setZoom(Number(e.target.value))}>
            <option value={1}>100%</option>
            <option value={2}>200%</option>
            <option value={4}>400%</option>
          </select>
        </label>
        <button
          type="button"
          className="secondary-button"
          onClick={() => {
            setOptionSearch({ resource: '', order: '' })
            applyFilters(noFilters)
            stageFilter.current?.focus()
          }}
          disabled={!activeFilters && !hasOptionSearch}
        >
          {activeFilters || !hasOptionSearch ? `Clear filters (${activeFilters})` : 'Clear filters'}
        </button>
      </div>

      {filtered.length === 0 ? (
        <div className="gantt-empty">
          {operations.length
            ? 'No operations match these filters. Clear filters to see the full schedule.'
            : 'No operations are available for this schedule.'}
        </div>
      ) : (
        <>
          <div className="gantt-head">
            {selectedOperation && (
              <div
                ref={detailRef}
                className="gantt-detail"
                id={detailId}
                role="region"
                aria-label="Selected operation details"
                aria-describedby={factsId}
                tabIndex={-1}
                onFocusCapture={() => {
                  detailHasFocus.current = true
                }}
                onBlurCapture={(event) => {
                  if (
                    !(event.relatedTarget instanceof Node) ||
                    !event.currentTarget.contains(event.relatedTarget)
                  )
                    detailHasFocus.current = false
                }}
              >
                <GanttDetail
                  factsId={factsId}
                  operation={selectedOperation}
                  sharedOrders={sharedOrders}
                  operations={operations}
                  selectable={(item) => filtered.includes(item)}
                  shortNumbers={shortNumbers}
                  resultOf={resultOf}
                  due={dueOf(selectedOperation)}
                  provenance={provenance}
                  pinAction={pinAction}
                  onSelect={(item) => selectOperation(item, 'chart')}
                  onSelectLoad={(members) =>
                    selectOperation(selectedOperation, 'chart', undefined, orderIds(members))
                  }
                  onClear={clearSelection}
                />
              </div>
            )}
            <div className={`gantt-guide${selectedOperation ? ' is-replaced' : ''}`}>
              <p>Select a bar to follow that order through the plant.</p>
              <ul className="gantt-legend" aria-label="Chart key">
                {stages
                  .filter((stage) => showLegendFor(stage.name))
                  .map((stage) => (
                    <li key={stage.name}>
                      <i className={stageStyle(stage.name)} />
                      {stage.name === inspectionStage ? stage.short : stage.name}
                    </li>
                  ))}
                {operations.some((item) => isSiteStage(item.stage)) && (
                  <li>
                    <i className="stage-site" />
                    Site operations
                  </li>
                )}
                {operations.some((item) => item.is_late) && (
                  <li>
                    <i className="legend-late" />
                    Order finishes late
                  </li>
                )}
                {outages?.length ? (
                  <li>
                    <i className="legend-outage" />
                    Machine unavailable
                  </li>
                ) : null}
              </ul>
            </div>
            <div className="gantt-axis" ref={axisRef}>
              <div className="gantt-axis-canvas" style={{ width: `${zoom * 100}%` }}>
                <span className="gantt-corner">Machine</span>
                <div>
                  {ticks.hours.map((hour, index) => (
                    <span
                      key={hour}
                      className="gantt-day"
                      style={{
                        left: `${(hour / scale) * 100}%`,
                        width: `${(((ticks.hours[index + 1] ?? scale) - hour) / scale) * 100}%`,
                      }}
                    >
                      <b>{planningDay(hour)}</b>
                    </span>
                  ))}
                </div>
              </div>
            </div>
          </div>
          <button className="gantt-skip" type="button" onClick={() => timelineEnd.current?.focus()}>
            Skip timeline operations
          </button>
          <div
            ref={chartRef}
            className={`gantt${followed ? ' has-selection' : ''}`}
            role="region"
            tabIndex={0}
            aria-label="Schedule timeline. Use the scroll area to review all resources and hours."
            onScroll={(event) => {
              if (axisRef.current) axisRef.current.scrollLeft = event.currentTarget.scrollLeft
            }}
            onMouseLeave={(event) => {
              if (
                !(event.relatedTarget instanceof Node) ||
                !hoverRef.current?.contains(event.relatedTarget)
              )
                setHovered(null)
            }}
            onClick={(event) => {
              if (selectedOperation && !(event.target as Element).closest('button')) {
                setSelected(null)
              }
            }}
          >
            <div className="gantt-canvas" style={{ width: `${zoom * 100}%` }}>
              <div className="gantt-body" style={{ height: `${height}px` }}>
                <div className="gantt-plot" aria-hidden="true">
                  {ticks.hours.map((hour) => (
                    <i key={hour} style={{ left: `${(hour / scale) * 100}%` }} />
                  ))}
                  {ticks.everyDays === 1 &&
                    ticks.hours
                      .filter((hour) => hour + 12 < scale)
                      .map((hour) => (
                        <i
                          key={hour}
                          className="is-half"
                          style={{ left: `${((hour + 12) / scale) * 100}%` }}
                        />
                      ))}
                </div>
                {groups.map((group) => (
                  <section key={group.stage} aria-label={group.stage}>
                    <h3 style={{ top: `${group.y}px` }}>
                      <span>{group.stage}</span>
                    </h3>
                    {group.rows.map((row) => {
                      const rowOutages = (outages ?? []).filter(
                        (outage) =>
                          outage.resource_id === row.id && (outage.start_hour ?? 0) < scale,
                      )
                      const onRoute = row.bars.some((bar) =>
                        bar.mark.items.some((item) => followed?.has(item.work_order_id)),
                      )
                      return (
                        <div
                          key={row.id}
                          className={`gantt-row${onRoute ? ' is-on-route' : ''}`}
                          role="group"
                          aria-label={row.plant ? `${row.name}, ${row.plant}` : row.name}
                          style={{ top: `${row.y}px`, height: `${row.height}px` }}
                        >
                          <div className="gantt-resource">
                            <span>{row.name}</span>
                            <small>{row.plant}</small>
                          </div>
                          <div className="gantt-lane">
                            {rowOutages.map((outage, index) => {
                              const start = Math.max(0, outage.start_hour ?? 0)
                              const end = Math.min(scale, outage.end_hour ?? scale)
                              return (
                                <div
                                  key={index}
                                  className="gantt-outage"
                                  role="img"
                                  aria-label={`${row.name} is ${outageWords(outage)}`}
                                  style={{
                                    left: `${(start / scale) * 100}%`,
                                    width: `${(Math.max(0, end - start) / scale) * 100}%`,
                                  }}
                                >
                                  <span>Unavailable</span>
                                </div>
                              )
                            })}
                            {row.bars.length === 0 && rowOutages.length === 0 && (
                              <span className="gantt-idle">No work planned</span>
                            )}
                            {row.bars.map(({ mark, slot, left, width }) => {
                              const { items } = mark
                              const item =
                                items.find((other) => other === selectedOperation) ?? items[0]
                              const isLoad = items.length > 1
                              const isSelected =
                                selectedOperation != null && items.includes(selectedOperation)
                              const isOn = items.some((other) => followed?.has(other.work_order_id))
                              return (
                                <button
                                  type="button"
                                  className={`gantt-bar ${stageStyle(item.stage)}${lateSteps(items).length ? ' is-late' : ''}${followed ? (isOn ? ' is-on' : ' is-dim') : ''}`}
                                  key={mark.key}
                                  style={{
                                    left: `${left}%`,
                                    width: `${width}%`,
                                    top: `${slot * rowHeight + 3}px`,
                                  }}
                                  aria-label={
                                    isLoad
                                      ? `${lotWords(items)} in one furnace load, ${item.stage}, ${item.resource_name}, ${hourNumber(item.start_hour)} to ${hourNumber(item.end_hour)} hours. Orders: ${items.map((other) => `${other.wo_number}${other.is_late ? ' (late)' : ''}`).join(', ')}`
                                      : describe(item)
                                  }
                                  aria-expanded={isSelected}
                                  aria-controls={isSelected ? detailId : undefined}
                                  onMouseEnter={(event) => {
                                    if (selectedOperation) return
                                    hoveredBar.current = event.currentTarget
                                    setHovered({
                                      item,
                                      rect: event.currentTarget.getBoundingClientRect(),
                                    })
                                  }}
                                  onMouseLeave={(event) => {
                                    if (
                                      !(event.relatedTarget instanceof Node) ||
                                      !hoverRef.current?.contains(event.relatedTarget)
                                    )
                                      setHovered(null)
                                  }}
                                  ref={
                                    isSelected && selected?.source === 'chart'
                                      ? rememberSelectedBar
                                      : undefined
                                  }
                                  onClick={(event) =>
                                    selectOperation(
                                      items[0],
                                      'chart',
                                      event.currentTarget,
                                      isLoad ? orderIds(items) : null,
                                    )
                                  }
                                >
                                  <span aria-hidden="true">
                                    {isLoad
                                      ? lotWords(items)
                                      : (shortNumbers.get(item.wo_number) ?? item.wo_number)}
                                  </span>
                                </button>
                              )
                            })}
                            {row.bars.map(({ mark, slot, left, width, before, after }, index) => {
                              const late = lateSteps(mark.items)
                              if (
                                !late.length ||
                                (followed &&
                                  !mark.items.some((item) => followed.has(item.work_order_id)))
                              )
                                return null
                              // To the right, or to the left when that is roomier and no late bar
                              // before this one can be using the same gap.
                              const onLeft =
                                after < 8 &&
                                before > after &&
                                !row.bars
                                  .slice(0, index)
                                  .some((bar) => lateSteps(bar.mark.items).length > 0)
                              return (
                                <span
                                  key={mark.key}
                                  className={`gantt-late-label${onLeft ? ' is-left' : ''}`}
                                  aria-hidden="true"
                                  style={{
                                    left: `${onLeft ? left - before : left + width}%`,
                                    width: `${onLeft ? before : after}%`,
                                    top: `${slot * rowHeight + 3}px`,
                                  }}
                                >
                                  <b>
                                    {late.length > 1
                                      ? `${late.length} late`
                                      : lateWords(resultOf(late[0]))}
                                  </b>
                                </span>
                              )
                            })}
                          </div>
                        </div>
                      )
                    })}
                  </section>
                ))}
                {(routes.length > 0 || dueVisible) && (
                  <div className="gantt-plot gantt-route" aria-hidden="true">
                    <svg
                      key={`${plan}-${routes.map((route) => route.order).join()}`}
                      className={routes.length > 1 ? 'is-many' : undefined}
                      viewBox={`0 0 100 ${height}`}
                      preserveAspectRatio="none"
                    >
                      {routes.flatMap(({ order, steps }) =>
                        steps
                          .slice(1)
                          .map((step, index) => (
                            <path
                              key={`${order}-${index}`}
                              vectorEffect="non-scaling-stroke"
                              d={routeCurve(steps[index].right, steps[index].y, step.left, step.y)}
                            />
                          )),
                      )}
                    </svg>
                    {dueVisible && lateUntil > dueLeft && (
                      <span
                        className="gantt-late-span"
                        style={{ left: `${dueLeft}%`, width: `${lateUntil - dueLeft}%` }}
                      >
                        {!dueLabelRight && <b>{lateWords(resultOf(selectedOperation!))}</b>}
                      </span>
                    )}
                    {dueVisible && <i className="gantt-due" style={{ left: `${dueLeft}%` }} />}
                    {dueVisible && (
                      <span
                        className={`gantt-due-label${dueLabelRight ? '' : ' is-left'}`}
                        style={{ left: `${dueLeft}%` }}
                      >
                        Due hour {hourNumber(due)}
                        {dueLabelRight &&
                          lateUntil > 0 &&
                          `, ${lateWords(resultOf(selectedOperation!))}`}
                      </span>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
          <div className="gantt-end" ref={timelineEnd} tabIndex={-1}>
            End of timeline
          </div>
          {marks.length > chartPageSize && (
            <nav className="gantt-chart-pages" aria-label="Timeline operation pages">
              <p aria-live="polite">
                Timeline showing {operationsBefore + 1} to{' '}
                {operationsBefore + countOperations(pageMarks)} of {filtered.length} operations.
                Other pages can hold more work on the same machines.
              </p>
              <button
                type="button"
                className="secondary-button"
                ref={chartPrevious}
                disabled={currentChartPage === 0}
                onClick={() => changeChartPage(currentChartPage - 1)}
              >
                Previous timeline operations
              </button>
              <button
                type="button"
                className="secondary-button"
                ref={chartNext}
                disabled={chartStart + chartPageSize >= marks.length}
                onClick={() => changeChartPage(currentChartPage + 1)}
              >
                Next timeline operations
              </button>
            </nav>
          )}
          <details
            className="disclosure gantt-list"
            onToggle={(event) => setListOpen(event.currentTarget.open)}
          >
            <summary ref={listSummary}>
              <ChevronRight size={16} aria-hidden="true" />
              Browse operations as a list
            </summary>
            {listOpen && (
              <div>
                <p aria-live="polite">
                  Showing {listStart + 1}–{Math.min(listStart + listPageSize, filtered.length)} of{' '}
                  {filtered.length} operations
                </p>
                <ul>
                  {filtered.slice(listStart, listStart + listPageSize).map((item, index) => (
                    <li
                      key={
                        item.operation_key ??
                        `${item.work_order_id}-${item.stage}-${listStart + index}`
                      }
                    >
                      <button
                        type="button"
                        className="gantt-list-item"
                        aria-expanded={selectedOperation === item}
                        aria-controls={selectedOperation === item ? detailId : undefined}
                        ref={
                          selectedOperation === item && selected?.source === 'list'
                            ? rememberSelectedBar
                            : undefined
                        }
                        onClick={(event) => selectOperation(item, 'list', event.currentTarget)}
                      >
                        {item.wo_number} · {item.stage} · {item.resource_name} ·{' '}
                        {timeRange(item).toLowerCase()} · {lateWords(resultOf(item))}
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="gantt-list-pages">
                  <button
                    type="button"
                    className="secondary-button"
                    ref={previousPageButton}
                    disabled={currentListPage === 0}
                    onClick={() => {
                      paginationFocus.current = currentListPage === 1 ? 'next' : null
                      setListPage(currentListPage - 1)
                    }}
                  >
                    Previous operations
                  </button>
                  <button
                    type="button"
                    className="secondary-button"
                    ref={nextPageButton}
                    disabled={listStart + listPageSize >= filtered.length}
                    onClick={() => {
                      paginationFocus.current =
                        listStart + 2 * listPageSize >= filtered.length ? 'previous' : null
                      setListPage(currentListPage + 1)
                    }}
                  >
                    Next operations
                  </button>
                </div>
              </div>
            )}
          </details>
        </>
      )}

      {hovered && hoveredOperation && (
        <div
          ref={hoverRef}
          className="gantt-hover"
          aria-hidden="true"
          onMouseLeave={(event) => {
            if (
              !(event.relatedTarget instanceof Node) ||
              !hoveredBar.current?.contains(event.relatedTarget)
            )
              setHovered(null)
          }}
          style={{
            left: Math.max(8, Math.min(hovered.rect.left, window.innerWidth - 288)),
            ...(hoverBelow
              ? { top: hovered.rect.bottom }
              : { bottom: window.innerHeight - hovered.rect.top }),
          }}
        >
          <HoverCard
            items={
              marks.find((mark) => mark.items.includes(hoveredOperation))?.items ?? [
                hoveredOperation,
              ]
            }
            resultOf={resultOf}
            lotWords={lotWords}
          />
        </div>
      )}
    </div>
  )
}

function HoverCard({
  items,
  resultOf,
  lotWords,
}: {
  items: Operation[]
  resultOf: (item: Operation) => OrderResult
  lotWords: (items: Operation[]) => string
}) {
  const [item] = items
  const late = items.filter((other) => other.is_late).length
  const result = items.some((other) => other.is_late === null)
    ? 'Status unavailable'
    : items.length === 1
      ? `Order finishes ${lateWords(resultOf(item)).toLowerCase()}`
      : late
        ? `${late} of ${items.length} orders finish late`
        : 'All of these orders finish on time'
  return (
    <>
      <strong>
        {items.length > 1 ? `${lotWords(items)} in one furnace load` : item.wo_number}
      </strong>
      <span>
        {item.stage} on {item.resource_name}
      </span>
      <span>{timeRange(item)}</span>
      <span>{result}</span>
    </>
  )
}
