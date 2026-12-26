import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  ApiError,
  furnaceCycleKey,
  objectiveLabels,
  readCatalog,
  type BrowserRole,
} from './api'
import { type FreezeWindow, type OperationPin } from './DataDetails'
import { compareSchedules, scheduleFingerprint } from './decisionSummaryData'
import {
  firstOrder,
  firstOutage,
  isNoPlan,
  orderProblems,
  outageProblems,
  scenarioHour,
  scenarioOverrides,
  type OrderDraft,
  type OutageDraft,
} from './scenarioDrafts'
import { scheduleEndHour } from './scheduleRange'
import {
  formatPlanningAlert,
  planningAlertTitle,
  samePlacement,
  togglePinGroup,
} from './appHelpers'
import { randomId } from './randomId'
import type {
  Board,
  ObjectiveProfile,
  OptimizeResponse,
  PlanningStep,
  Queue,
  Resource,
  ScenarioRequest,
  ScenarioResponse,
  ScheduledOperation,
  WorkOrder,
} from './types'

export type Operation = ScheduledOperation
type Optimization = OptimizeResponse
type Simulation = ScenarioResponse
type ScenarioRun = { inputs?: ScenarioRequest; result: Simulation }
export type FactoryMetadata = {
  dataset_type: 'empty' | 'synthetic' | 'mixed' | 'import_activity' | 'unknown'
  dataset_profile?: 'standard' | 'compact' | null
  seed_safe: boolean
}
export const datasetLabels: Partial<Record<FactoryMetadata['dataset_type'], string>> = {
  empty: 'No factory data loaded',
  synthetic: 'Synthetic demo data',
  mixed: 'Synthetic and imported data',
  import_activity: 'Factory data with recorded imports',
}
const pages = ['board', 'inbox', 'optimizer', 'scenario', 'trace', 'data'] as const
export type Page = (typeof pages)[number]
// The founder demo uses the compact synthetic profile, sized for the exact CP-SAT model.
const DEMO_SEED_PATH = '/api/seed?only_safe=true&profile=compact'
const MAX_OPERATION_PINS = 100

const FACTORY_READ_TIMEOUT_MS = 20_000

const pageFromHash = (): Page =>
  pages.find((page) => window.location.hash === `#${page}`) ?? 'board'

/** Links to one saved schedule (`?schedule=…`) open the page that shows it. */
const firstPage = (): Page => {
  const page = pageFromHash()
  return page === 'board' && new URLSearchParams(window.location.search).has('schedule')
    ? 'data'
    : page
}

export function useWorkbench() {
  const [factoryMetadata, setFactoryMetadata] = useState<FactoryMetadata | null>(null)
  // The label keeps the last confirmed dataset; the reset action needs a current answer.
  const [metadataCurrent, setMetadataCurrent] = useState(false)
  const [access, setAccess] = useState<BrowserRole | null>(null)
  const [hasWorkspaceLinks, setHasWorkspaceLinks] = useState(false)
  const readOnly = access === 'reviewer' || access === 'admin'
  const demoSeedEnabled =
    access === null &&
    import.meta.env.VITE_ENABLE_DEMO_SEED === 'true' &&
    metadataCurrent &&
    factoryMetadata?.seed_safe === true
  const datasetLabel =
    factoryMetadata?.dataset_type === 'synthetic' && factoryMetadata.dataset_profile === 'compact'
      ? 'Synthetic demo data · assumed values'
      : ((factoryMetadata && datasetLabels[factoryMetadata.dataset_type]) ??
        'Data source not confirmed')
  const [page, setPage] = useState<Page>(firstPage)
  // Pages stay mounted once opened, so a result is still there after looking elsewhere.
  const [visited, setVisited] = useState<ReadonlySet<Page>>(() => new Set([page]))
  // Changes when the dataset is replaced, which starts every page fresh.
  const [datasetEpoch, setDatasetEpoch] = useState(0)
  const pageRoot = useRef<HTMLDivElement>(null)
  const refreshButton = useRef<HTMLButtonElement>(null)
  const focusDestination = useRef(false)
  const [board, setBoard] = useState<Board | null>(null)
  const [resources, setResources] = useState<Resource[]>([])
  const [orders, setOrders] = useState<WorkOrder[]>([])
  // Kept apart from `orders`: these can be looked up but never planned.
  const [heldOrders, setHeldOrders] = useState<WorkOrder[]>([])
  const [planningStep, setPlanningStep] = useState<PlanningStep>(15)
  const lastPlanningStep = useRef<PlanningStep>(15)
  const [optimization, setOptimization] = useState<Optimization | null>(null)
  const [scenarioRun, setScenarioRun] = useState<ScenarioRun | null>(null)
  const [scenarioName, setScenarioName] = useState('')
  const [scenarioAnnouncement, setScenarioAnnouncement] = useState('')
  const [optimizationAnnouncement, setOptimizationAnnouncement] = useState('')
  const [busy, setBusy] = useState<'seed' | 'optimize' | 'simulate' | null>(null)
  // Searches started inside a page. Only one search runs at a time across the app.
  const [pageSolve, setPageSolve] = useState<'objectives' | 'quote' | null>(null)
  const solving = busy ?? pageSolve
  const [error, setError] = useState('')
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [refreshFailed, setRefreshFailed] = useState(false)
  const [optimizationFailed, setOptimizationFailed] = useState(false)
  const [scenarioFailed, setScenarioFailed] = useState(false)
  /** No plan exists with the last scenario's changes. The page shows this as its answer. */
  const [scenarioRefusal, setScenarioRefusal] = useState<{
    message: string
    inputs?: ScenarioRequest
    /** When the factory data it was planned on was loaded. */
    dataLoaded: Date | null
  } | null>(null)
  /** Which question the scenario lab shows. */
  const [labTab, setLabTab] = useState<'date' | 'disruption'>('date')
  const [outageRows, setOutageRows] = useState<OutageDraft[]>([firstOutage])
  const [orderRows, setOrderRows] = useState<OrderDraft[]>([firstOrder])
  const nextScenarioRow = useRef(1)
  const addOutageButton = useRef<HTMLButtonElement>(null)
  const addOrderButton = useRef<HTMLButtonElement>(null)
  const [demand, setDemand] = useState(0)
  const [optimizationProfile, setOptimizationProfile] = useState<ObjectiveProfile>('balanced')
  // Latest proposed plan per objective, to tell planners when objectives agree.
  const [profilePlans, setProfilePlans] = useState<
    Partial<Record<ObjectiveProfile, { snapshot: string; fingerprint: string }>>
  >({})
  const [operationPins, setOperationPins] = useState<OperationPin[]>([])
  const [timelinePinStatus, setTimelinePinStatus] = useState('')
  const [pinLoading, setPinLoading] = useState(false)
  // The run the timeline shows now, read after an await to drop stale pin requests.
  const shownScheduleId = useRef<string | null>(null)
  const savedOperations = useRef(new Map<string, Omit<OperationPin, 'scheduleId'>[]>())
  const [freezeWindow, setFreezeWindow] = useState<FreezeWindow | null>(null)
  const [scenarioProfile, setScenarioProfile] = useState<ObjectiveProfile>('balanced')
  const [optimizationSnapshotStale, setOptimizationSnapshotStale] = useState(false)
  const [scenarioSnapshotStale, setScenarioSnapshotStale] = useState(false)
  const snapshotRevision = useRef(0)
  const [scheduleTab, setScheduleTab] = useState<'optimized' | 'baseline'>('optimized')
  const [focusWorkOrderRequest, setFocusWorkOrderRequest] = useState<
    { order: string; sequence: number } | undefined
  >()
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const focusHeading = () =>
    pageRoot.current?.querySelector<HTMLElement>(':scope > :not([hidden]) h1')?.focus()

  const showPage = useCallback((destination: Page) => {
    focusDestination.current = true
    setPage(destination)
    setVisited((current) => new Set([...current, destination]))
  }, [])

  useEffect(() => {
    if (focusDestination.current) {
      focusDestination.current = false
      window.scrollTo?.(0, 0)
      focusHeading()
    }
  }, [page])

  useEffect(() => {
    function onHashChange() {
      const destination = pageFromHash()
      if (destination !== page) showPage(destination)
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [page, showPage])

  function navigateTo(destination: Page) {
    if (page === destination) {
      focusHeading()
      return
    }
    // Leaving the page also drops a `?schedule=` link, so a reload opens the page shown.
    window.history.pushState(null, '', `${window.location.pathname}#${destination}`)
    showPage(destination)
  }
  const refreshSequence = useRef(0)
  const refreshController = useRef<AbortController | null>(null)
  const scheduleRequestInFlight = useRef(false)
  // Keep a run's key after an uncertain outcome so a retry cannot create another schedule.
  const pendingOptimizationKey = useRef<string | null>(null)
  const pendingScenarioSave = useRef<{ body: string; key: string } | null>(null)
  const pendingOptimizationRevision = useRef<number | null>(null)
  const scenarioFieldRevisions = useRef<Record<string, number>>({})
  const simulation = scenarioRun?.result ?? null
  const resultPlanningStep = simulation?.provenance?.planning_step_minutes ?? 15
  const describeResources = (ids: string[]) =>
    ids
      .map((id) => {
        const resource = resources.find((item) => item.id === id)
        return resource ? `${resource.name} (${id})` : id
      })
      .join(', ') || 'none'
  const describeOrders = (ids: string[]) =>
    ids
      .map((id) => {
        const order = orders.find((item) => item.id === id)
        return order ? `${order.wo_number} (${id})` : id
      })
      .join(', ') || 'none'
  const activeResources = resources.filter((resource) => resource.status === 'ACTIVE')
  const fullOutages = outageRows.filter((row) => row.machine && !row.window)
  const timedOutages = outageRows.filter((row) => row.machine && row.window)
  const rushOrders = orderRows.filter((row) => row.order && !row.override)
  const manualOrders = orderRows.filter((row) => row.order && row.override)
  const scenarioRowsByField = {
    down_resource_ids: fullOutages,
    resource_outages: timedOutages,
    rush_order_ids: rushOrders,
    order_overrides: manualOrders,
  }
  const resourceOutages = timedOutages.flatMap(({ machine, window }) =>
    machine && window
      ? [
          {
            resource_id: machine,
            start_hour: scenarioHour(window.start, planningStep),
            end_hour: scenarioHour(window.end, planningStep),
          },
        ]
      : [],
  )
  const orderOverrides = scenarioOverrides(manualOrders, planningStep)
  const scenarioInputs: ScenarioRequest = {
    down_resource_ids: fullOutages.map((row) => row.machine),
    ...(resourceOutages.length > 0 && { resource_outages: resourceOutages }),
    rush_order_ids: rushOrders.map((row) => row.order),
    ...(orderOverrides.length > 0 && { order_overrides: orderOverrides }),
    demand_spike_pct: demand,
    time_limit_seconds: 3,
    ...(scenarioProfile !== 'balanced' && { objective_profile: scenarioProfile }),
  }
  const invalidScenarioChange =
    outageRows.some((row) =>
      Object.values(outageProblems(row, outageRows, activeResources, planningStep)).some(Boolean),
    ) ||
    orderRows.some((row) =>
      Object.values(orderProblems(row, orderRows, orders, planningStep)).some(Boolean),
    )
  const submittedScenarioInputs = scenarioRun?.inputs
  const scenarioIsStale = Boolean(
    submittedScenarioInputs &&
    (invalidScenarioChange ||
      JSON.stringify(submittedScenarioInputs) !== JSON.stringify(scenarioInputs)),
  )

  const refresh = useCallback(async () => {
    const sequence = ++refreshSequence.current
    setLoading(true)
    refreshController.current?.abort()
    const controller = new AbortController()
    refreshController.current = controller
    const timeoutError = new Error('The factory data request timed out. Try refreshing again.')
    const timeoutId = window.setTimeout(
      () => controller.abort(timeoutError),
      FACTORY_READ_TIMEOUT_MS,
    )
    try {
      const request: RequestInit = { signal: controller.signal, cache: 'no-store' }
      const boardRequest = api<Board>('/api/flow-board', request)
      const [
        b,
        { catalog, access: catalogAccess, hasWorkspaceLinks: canSwitchWorkspace },
        metadata,
      ] = await Promise.all([
        boardRequest,
        readCatalog(request),
        // An older API sends no dataset facts with the board, so they are asked for.
        boardRequest.then(
          (board) =>
            board.dataset ??
            api<FactoryMetadata>('/api/factory/metadata', {
              ...request,
              signal: AbortSignal.any([controller.signal, AbortSignal.timeout(3_000)]),
            }).catch(() => null),
        ),
      ])
      if (sequence !== refreshSequence.current) return
      snapshotRevision.current += 1
      setOptimizationSnapshotStale(true)
      setScenarioSnapshotStale(true)
      setBoard(b)
      setAccess(catalogAccess)
      setHasWorkspaceLinks(canSwitchWorkspace)
      if (metadata) setFactoryMetadata(metadata)
      setMetadataCurrent(metadata !== null)
      setResources(catalog.resources)
      setOrders(catalog.work_orders)
      setHeldOrders(catalog.held_work_orders ?? [])
      const nextPlanningStep = catalog.planning_step_minutes ?? 15
      if (lastPlanningStep.current !== nextPlanningStep) {
        lastPlanningStep.current = nextPlanningStep
        setPlanningStep(nextPlanningStep)
        setOutageRows((rows) =>
          rows.map((row) => (row.window ? { ...row, window: { start: '', end: '' } } : row)),
        )
        setOrderRows((rows) =>
          rows.map((row) =>
            row.override ? { ...row, override: { ...row.override, due_date_hours: '' } } : row,
          ),
        )
      }
      setLastUpdated(new Date())
      setRefreshFailed(false)
      setError('')
    } catch (e) {
      if (sequence !== refreshSequence.current) return
      const failure = controller.signal.aborted ? controller.signal.reason : e
      if (failure instanceof Error && failure.name === 'AbortError') return
      setMetadataCurrent(false)
      setRefreshFailed(true)
      setError(
        failure instanceof Error ? failure.message : 'Could not connect to the IndoFlow API.',
      )
    } finally {
      window.clearTimeout(timeoutId)
      controller.abort()
      if (refreshController.current === controller) refreshController.current = null
      if (sequence === refreshSequence.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    queueMicrotask(() => void refresh())
    return () => {
      refreshSequence.current += 1
      refreshController.current?.abort()
    }
  }, [refresh])

  const canRunScenario =
    !readOnly && solving === null && orders.length > 0 && !invalidScenarioChange
  const bottleneckQueue = board?.queues.reduce<Queue | null>(
    (top, queue) => (!top || queue.queue_depth > top.queue_depth ? queue : top),
    null,
  )
  const shownOperations = useMemo(
    () => [...(optimization?.gantt[scheduleTab] ?? [])].sort((a, b) => a.start_hour - b.start_hour),
    [optimization, scheduleTab],
  )
  const maxHour = scheduleEndHour(shownOperations)
  // Typed alerts from the API; older APIs send text, which keeps the earlier wording rules.
  const boardAlerts = board
    ? (board.alerts ??
      board.active_bottleneck_alerts.map((alert) => ({
        title: planningAlertTitle(alert),
        message: formatPlanningAlert(alert),
      })))
    : []
  const timelineScheduleId = optimization?.comparison[scheduleTab].schedule_version_id ?? null
  const timelinePinBlocked = !timelineScheduleId
    ? 'This result has no saved run to pin from.'
    : pinLoading
      ? 'Loading the saved run…'
      : busy !== null
        ? 'Wait for the current request to finish.'
        : operationPins.length > 0 && operationPins[0].scheduleId !== timelineScheduleId
          ? 'Existing pins come from another saved run. Clear them in the optimizer first.'
          : null

  useEffect(() => {
    shownScheduleId.current = timelineScheduleId
  }, [timelineScheduleId])

  const timelinePinAction = readOnly
    ? undefined
    : {
        isPinned: (
          operation: Pick<
            OperationPin,
            'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'
          >,
        ) =>
          operationPins.some(
            (pin) => pin.scheduleId === timelineScheduleId && samePlacement(pin, operation),
          ),
        onToggle: (
          operation: Pick<
            OperationPin,
            'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'
          >,
        ) => void toggleTimelinePin(operation),
        disabledReason: timelinePinBlocked,
        status: timelinePinStatus,
      }

  async function toggleTimelinePin(
    operation: Pick<
      OperationPin,
      'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'
    >,
  ) {
    const scheduleId = timelineScheduleId
    if (!scheduleId || timelinePinBlocked) return
    setPinLoading(true)
    try {
      let rows = savedOperations.current.get(scheduleId)
      const shown = optimization?.gantt[scheduleTab] ?? []
      // Rows that carry their saved IDs need no download of the saved run.
      if (!rows && shown.every((row) => row.operation_id)) {
        rows = shown.map((row) => ({ ...row, id: row.operation_id! }))
      }
      if (!rows) {
        const detail = await api<{ operations: Omit<OperationPin, 'scheduleId'>[] }>(
          `/api/schedules/${encodeURIComponent(scheduleId)}`,
        )
        rows = detail.operations
        savedOperations.current.set(scheduleId, rows)
        if (shownScheduleId.current !== scheduleId) {
          setTimelinePinStatus('The timeline changed while loading. Select the operation again.')
          return
        }
      }
      const match = rows.find((row) => samePlacement(row, operation))
      if (!match) {
        setTimelinePinStatus('This operation is not in the saved run. Run optimization again.')
        return
      }
      const cycle = furnaceCycleKey(match)
      const group = (cycle ? rows.filter((row) => furnaceCycleKey(row) === cycle) : [match]).map(
        (row) => ({ ...row, scheduleId }),
      )
      const removing = group.every((member) => operationPins.some((pin) => pin.id === member.id))
      const added = group.filter((member) => !operationPins.some((pin) => pin.id === member.id))
      if (!removing && operationPins.length + added.length > MAX_OPERATION_PINS) {
        setTimelinePinStatus(`Pin up to ${MAX_OPERATION_PINS} operations from one saved run.`)
        return
      }
      setOperationPins((current) => togglePinGroup(current, group))
      setTimelinePinStatus(
        removing
          ? 'Pin removed.'
          : group.length > 1
            ? `Pinned the whole furnace load (${group.length} lots). The next run keeps its furnace and times.`
            : 'Pinned. The next optimization keeps this machine and time.',
      )
    } catch (e) {
      setTimelinePinStatus(e instanceof Error ? e.message : 'Could not load the saved run.')
    } finally {
      setPinLoading(false)
    }
  }
  const optimizationChanges = useMemo(
    () =>
      optimization
        ? compareSchedules(
            optimization.gantt.baseline,
            optimization.gantt.optimized,
            optimization.why_late.optimized,
          )
        : null,
    [optimization],
  )
  const optimizedProvenance = optimization?.comparison.optimized.provenance
  const currentProfile = optimizedProvenance?.objective_profile ?? null
  const currentPlan = currentProfile ? profilePlans[currentProfile] : undefined
  // Only compare runs on a known, identical input snapshot with the same pins and freeze.
  const sameObjectivePlans =
    currentProfile && optimizedProvenance?.input_snapshot_id && currentPlan
      ? Object.entries(profilePlans)
          .filter(
            ([profile, plan]) =>
              profile !== currentProfile &&
              plan.snapshot === currentPlan.snapshot &&
              plan.fingerprint === currentPlan.fingerprint,
          )
          .map(([profile]) => objectiveLabels[profile as ObjectiveProfile])
      : []

  async function seedDemo() {
    if (!demoSeedEnabled || loading || solving) return
    if (
      !window.confirm(
        'Load the synthetic demo data? This replaces the factory data in the connected database and clears the plans shown here.',
      )
    )
      return
    setBusy('seed')
    setError('')
    try {
      await api(DEMO_SEED_PATH, { method: 'POST' })
      // Everything on screen came from the replaced data.
      setOptimization(null)
      setScenarioRun(null)
      setProfilePlans({})
      setOperationPins([])
      setFreezeWindow(null)
      setTimelinePinStatus('')
      setFocusWorkOrderRequest(undefined)
      setScheduleTab('optimized')
      setOptimizationProfile('balanced')
      setOptimizationFailed(false)
      setScenarioFailed(false)
      setScenarioRefusal(null)
      setOptimizationAnnouncement('')
      setScenarioAnnouncement('')
      setScenarioName('')
      resetScenarioInputs()
      savedOperations.current.clear()
      pendingOptimizationKey.current = null
      pendingOptimizationRevision.current = null
      pendingScenarioSave.current = null
      setFactoryMetadata(null)
      setVisited(new Set([page]))
      setDatasetEpoch((epoch) => epoch + 1)
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load demo data.')
    } finally {
      setBusy(null)
    }
  }

  async function optimize() {
    if (readOnly || solving || scheduleRequestInFlight.current || orders.length === 0) return
    scheduleRequestInFlight.current = true
    const submittedSnapshot = pendingOptimizationRevision.current ?? snapshotRevision.current
    pendingOptimizationRevision.current = submittedSnapshot
    const key = pendingOptimizationKey.current ?? randomId()
    pendingOptimizationKey.current = key
    navigateTo('optimizer')
    setBusy('optimize')
    setOptimizationAnnouncement('Searching for a plan. Results appear here when it finishes.')
    setError('')
    try {
      const result = await api<Optimization>('/api/schedule/optimize', {
        method: 'POST',
        headers: { 'Idempotency-Key': key },
        body: JSON.stringify({
          time_limit_seconds: 3,
          ...(optimizationProfile !== 'balanced' && { objective_profile: optimizationProfile }),
          ...(operationPins.length > 0 && {
            pin_operation_ids: operationPins.map((pin) => pin.id),
          }),
          ...(freezeWindow && {
            freeze_window: {
              source_schedule_id: freezeWindow.scheduleId,
              before_hour: freezeWindow.beforeHour,
            },
          }),
        }),
      })
      setOptimization(result)
      const resultProfile =
        result.comparison.optimized.provenance?.objective_profile ?? optimizationProfile
      setProfilePlans((plans) => ({
        ...plans,
        [resultProfile]: {
          // Pins and freezes change the constraints, so they are part of the comparison key.
          snapshot: [
            result.comparison.optimized.provenance?.input_snapshot_id ?? '',
            JSON.stringify(result.comparison.optimized.provenance?.operation_pins ?? null),
          ].join('|'),
          fingerprint: scheduleFingerprint(result.gantt.optimized),
        },
      }))
      pendingOptimizationKey.current = null
      pendingOptimizationRevision.current = null
      setOptimizationSnapshotStale(snapshotRevision.current !== submittedSnapshot)
      setOptimizationFailed(false)
      setOptimizationAnnouncement('Optimization complete. Results are available below.')
    } catch (e) {
      setOptimizationAnnouncement('')
      setOptimizationFailed(true)
      setError(e instanceof Error ? e.message : 'Schedule optimization failed.')
    } finally {
      scheduleRequestInFlight.current = false
      setBusy(null)
    }
  }

  /** Give up on retrying the last request, so the next run uses current data. */
  function startNewOptimization() {
    pendingOptimizationKey.current = null
    pendingOptimizationRevision.current = null
    setOptimizationFailed(false)
  }

  const nextScenarioRowKey = () => nextScenarioRow.current++

  async function runScenario(saveName?: string, replayId?: string, verifyReplay?: boolean) {
    if (
      readOnly ||
      solving ||
      scheduleRequestInFlight.current ||
      (replayId ? loading || refreshFailed : !canRunScenario)
    ) {
      return
    }
    // A saved scenario can be replayed from another page: show the tab its result lands on.
    setLabTab('disruption')
    if (replayId) navigateTo('scenario')
    scheduleRequestInFlight.current = true
    const submittedSnapshot = snapshotRevision.current
    const submittedInputs = scenarioInputs
    const submittedRevisions = { ...scenarioFieldRevisions.current }
    setBusy('simulate')
    setScenarioAnnouncement('Simulating scenario.')
    setError('')
    setFieldErrors({})
    try {
      const body = JSON.stringify(
        replayId
          ? { schedule_id: replayId, ...(verifyReplay && { source: 'verified' }) }
          : { ...submittedInputs, ...(saveName && { save_name: saveName }) },
      )
      let headers: Record<string, string> | undefined
      if (saveName) {
        const key =
          pendingScenarioSave.current?.body === body ? pendingScenarioSave.current.key : randomId()
        pendingScenarioSave.current = { body, key }
        headers = { 'Idempotency-Key': key }
      }
      const result = await api<Simulation>(
        replayId ? '/api/schedule/replay' : '/api/schedule/simulate',
        {
          method: 'POST',
          body,
          ...(headers && { headers }),
        },
      )
      if (result.saved_scenario) pendingScenarioSave.current = null
      setScenarioRun({ inputs: replayId ? undefined : submittedInputs, result })
      setScenarioSnapshotStale(snapshotRevision.current !== submittedSnapshot)
      setScenarioFailed(false)
      setScenarioRefusal(null)
      setScenarioAnnouncement(
        result.saved_scenario
          ? 'Simulation complete and saved. Results are available below.'
          : 'Simulation complete. Results are available below.',
      )
    } catch (e) {
      setScenarioAnnouncement('')
      setScenarioFailed(true)
      setScenarioRefusal(null)
      if (e instanceof ApiError && Array.isArray(e.detail)) {
        const errors: Record<string, string> = {}
        const otherMessages: string[] = []
        for (const entry of e.detail) {
          if (typeof entry === 'string') {
            otherMessages.push(entry)
            continue
          }
          if (!entry || typeof entry !== 'object') {
            otherMessages.push(String(entry))
            continue
          }
          const field =
            Array.isArray(entry.loc) &&
            entry.loc.find((part: unknown) =>
              [
                'down_resource_ids',
                'resource_outages',
                'rush_order_ids',
                'order_overrides',
                'demand_spike_pct',
              ].includes(String(part)),
            )
          const message =
            typeof entry.msg === 'string'
              ? entry.msg
              : typeof entry.message === 'string'
                ? entry.message
                : 'Invalid value'
          if (
            field &&
            scenarioFieldRevisions.current[String(field)] === submittedRevisions[String(field)]
          ) {
            const index = entry.loc[entry.loc.indexOf(field) + 1]
            const row =
              typeof index === 'number' && Object.hasOwn(scenarioRowsByField, String(field))
                ? scenarioRowsByField[field as keyof typeof scenarioRowsByField][index]
                : undefined
            const key = row ? `${field}:${row.key}` : String(field)
            errors[key] = errors[key] ? `${errors[key]}; ${message}` : message
          } else {
            otherMessages.push(message)
          }
        }
        setFieldErrors(errors)
        setError(
          [
            Object.keys(errors).length ? 'Check the highlighted scenario inputs.' : '',
            ...otherMessages,
          ]
            .filter(Boolean)
            .join(' ') || 'Scenario validation failed.',
        )
      } else if (e instanceof ApiError && isNoPlan(e.message)) {
        setScenarioRefusal({
          message: e.message,
          inputs: replayId ? undefined : submittedInputs,
          dataLoaded: lastUpdated,
        })
        setScenarioAnnouncement('No complete plan is possible. The reason is shown below.')
      } else {
        setError(e instanceof Error ? e.message : 'Scenario simulation failed.')
      }
    } finally {
      scheduleRequestInFlight.current = false
      setBusy(null)
    }
  }

  function resetScenarioInputs() {
    setOutageRows([firstOutage])
    setOrderRows([firstOrder])
    setDemand(0)
    setScenarioProfile('balanced')
    setFieldErrors({})
  }

  function clearScenarioFieldError(field: string) {
    scenarioFieldRevisions.current[field] = (scenarioFieldRevisions.current[field] ?? 0) + 1
    setFieldErrors((previous) =>
      Object.fromEntries(
        Object.entries(previous).filter(([key]) => key !== field && !key.startsWith(`${field}:`)),
      ),
    )
  }

  function errorForScenarioRow(
    field: keyof typeof scenarioRowsByField,
    key: number,
    firstKey: number,
  ) {
    return (
      fieldErrors[`${field}:${key}`] ??
      (key === (scenarioRowsByField[field][0]?.key ?? firstKey) ? fieldErrors[field] : '')
    )
  }

  return {
    access,
    hasWorkspaceLinks,
    readOnly,
    demoSeedEnabled,
    datasetLabel,
    page,
    visited,
    datasetEpoch,
    pageRoot,
    solving,
    setPageSolve,
    allSynthetic: factoryMetadata?.dataset_type === 'synthetic',
    hasSyntheticData:
      factoryMetadata?.dataset_type === 'synthetic' || factoryMetadata?.dataset_type === 'mixed',
    refreshButton,
    board,
    resources,
    orders,
    heldOrders,
    planningStep,
    optimization,
    scenarioName,
    setScenarioName,
    scenarioAnnouncement,
    optimizationAnnouncement,
    busy,
    error,
    setError,
    fieldErrors,
    loading,
    refreshFailed,
    optimizationFailed,
    scenarioFailed,
    scenarioRefusal,
    labTab,
    setLabTab,
    outageRows,
    setOutageRows,
    orderRows,
    setOrderRows,
    nextScenarioRowKey,
    addOutageButton,
    addOrderButton,
    demand,
    setDemand,
    optimizationProfile,
    setOptimizationProfile,
    operationPins,
    setOperationPins,
    setTimelinePinStatus,
    freezeWindow,
    setFreezeWindow,
    scenarioProfile,
    setScenarioProfile,
    optimizationSnapshotStale,
    scenarioSnapshotStale,
    scheduleTab,
    setScheduleTab,
    focusWorkOrderRequest,
    setFocusWorkOrderRequest,
    lastUpdated,
    navigateTo,
    startNewOptimization,
    simulation,
    resultPlanningStep,
    describeResources,
    describeOrders,
    activeResources,
    resourceOutages,
    orderOverrides,
    scenarioInputs,
    submittedScenarioInputs,
    scenarioIsStale,
    refresh,
    canRunScenario,
    bottleneckQueue,
    shownOperations,
    maxHour,
    boardAlerts,
    timelinePinAction,
    optimizationChanges,
    optimizedProvenance,
    sameObjectivePlans,
    seedDemo,
    optimize,
    runScenario,
    resetScenarioInputs,
    clearScenarioFieldError,
    errorForScenarioRow,
  }
}

export type Workbench = ReturnType<typeof useWorkbench>
