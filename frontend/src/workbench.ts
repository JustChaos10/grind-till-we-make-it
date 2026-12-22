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
type FactoryMetadata = {
  dataset_type: 'empty' | 'synthetic' | 'mixed' | 'import_activity' | 'unknown'
  dataset_profile?: 'standard' | 'compact' | null
  seed_safe: boolean
}
const datasetLabels: Partial<Record<FactoryMetadata['dataset_type'], string>> = {
  synthetic: 'Synthetic demo data',
  mixed: 'Synthetic and imported data',
  import_activity: 'API data with recorded imports',
}
type Page = 'board' | 'inbox' | 'optimizer' | 'scenario' | 'trace'
// The founder demo uses the compact synthetic profile, sized for the exact CP-SAT model.
const DEMO_SEED_PATH = '/api/seed?only_safe=true&profile=compact'
const MAX_OPERATION_PINS = 100

const FACTORY_READ_TIMEOUT_MS = 20_000

const pageFromHash = (): Page => {
  const hash = window.location.hash
  return hash === '#optimizer'
    ? 'optimizer'
    : hash === '#scenario'
      ? 'scenario'
      : hash === '#inbox'
        ? 'inbox'
        : hash === '#trace'
          ? 'trace'
          : 'board'
}

export function useWorkbench() {
  const [factoryMetadata, setFactoryMetadata] = useState<FactoryMetadata | null>(null)
  const [access, setAccess] = useState<BrowserRole | null>(null)
  const [hasWorkspaceLinks, setHasWorkspaceLinks] = useState(false)
  const readOnly = access === 'reviewer' || access === 'admin'
  const demoSeedEnabled =
    access === null &&
    import.meta.env.VITE_ENABLE_DEMO_SEED === 'true' &&
    factoryMetadata?.seed_safe === true
  const datasetLabel =
    factoryMetadata?.dataset_type === 'synthetic' && factoryMetadata.dataset_profile === 'compact'
      ? 'Synthetic MIM scenario · assumed values'
      : ((factoryMetadata && datasetLabels[factoryMetadata.dataset_type]) ?? 'API data')
  const [page, setPage] = useState<Page>(pageFromHash)
  const destinationHeading = useRef<HTMLHeadingElement>(null)
  const refreshButton = useRef<HTMLButtonElement>(null)
  const focusDestination = useRef(false)
  const [board, setBoard] = useState<Board | null>(null)
  const [resources, setResources] = useState<Resource[]>([])
  const [orders, setOrders] = useState<WorkOrder[]>([])
  const [planningStep, setPlanningStep] = useState<PlanningStep>(15)
  const lastPlanningStep = useRef<PlanningStep>(15)
  const [optimization, setOptimization] = useState<Optimization | null>(null)
  const [scenarioRun, setScenarioRun] = useState<ScenarioRun | null>(null)
  const [scenarioName, setScenarioName] = useState('')
  const [scenarioAnnouncement, setScenarioAnnouncement] = useState('')
  const [optimizationAnnouncement, setOptimizationAnnouncement] = useState('')
  const [busy, setBusy] = useState<'seed' | 'optimize' | 'simulate' | null>(null)
  const [error, setError] = useState('')
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [refreshFailed, setRefreshFailed] = useState(false)
  const [optimizationFailed, setOptimizationFailed] = useState(false)
  const [scenarioFailed, setScenarioFailed] = useState(false)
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
  useEffect(() => {
    if (focusDestination.current) {
      destinationHeading.current?.focus()
      focusDestination.current = false
    }
  }, [page])

  useEffect(() => {
    function onHashChange() {
      const destination = pageFromHash()
      if (destination !== page) {
        focusDestination.current = true
        setPage(destination)
      }
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [page])

  function navigateTo(destination: Page) {
    if (pageFromHash() !== destination) {
      window.history.pushState(null, '', `#${destination}`)
    }
    if (page === destination) {
      destinationHeading.current?.focus()
    } else {
      focusDestination.current = true
      setPage(destination)
    }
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
      const [
        b,
        { catalog, access: catalogAccess, hasWorkspaceLinks: canSwitchWorkspace },
        metadata,
      ] = await Promise.all([
        api<Board>('/api/flow-board', request),
        readCatalog(request),
        api<FactoryMetadata>('/api/factory/metadata', {
          ...request,
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(3_000)]),
        }).catch(() => null),
      ])
      if (sequence !== refreshSequence.current) return
      snapshotRevision.current += 1
      setOptimizationSnapshotStale(true)
      setScenarioSnapshotStale(true)
      setBoard(b)
      setAccess(catalogAccess)
      setHasWorkspaceLinks(canSwitchWorkspace)
      setFactoryMetadata(metadata)
      setResources(catalog.resources)
      setOrders(catalog.work_orders)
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
      setFactoryMetadata(null)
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

  const canRunScenario = !readOnly && busy === null && orders.length > 0 && !invalidScenarioChange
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
            ? `Pinned the whole furnace batch (${group.length} lots). The next run keeps its furnace and times.`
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
    if (!demoSeedEnabled || loading || busy) return
    if (
      !window.confirm(
        'Load the synthetic demo dataset? This resets factory rows in the database currently configured for the API.',
      )
    )
      return
    setBusy('seed')
    setError('')
    try {
      await api(DEMO_SEED_PATH, { method: 'POST' })
      setOptimization(null)
      setScenarioRun(null)
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load demo data.')
    } finally {
      setBusy(null)
    }
  }

  async function optimize() {
    if (readOnly || scheduleRequestInFlight.current || orders.length === 0) return
    scheduleRequestInFlight.current = true
    const submittedSnapshot = pendingOptimizationRevision.current ?? snapshotRevision.current
    pendingOptimizationRevision.current = submittedSnapshot
    const key = pendingOptimizationKey.current ?? crypto.randomUUID()
    pendingOptimizationKey.current = key
    navigateTo('optimizer')
    setBusy('optimize')
    setOptimizationAnnouncement('The model is running. Results will appear when the API responds.')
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

  async function runScenario(saveName?: string, replayId?: string, verifyReplay?: boolean) {
    if (
      readOnly ||
      scheduleRequestInFlight.current ||
      (replayId ? loading || refreshFailed : !canRunScenario)
    ) {
      return
    }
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
          pendingScenarioSave.current?.body === body
            ? pendingScenarioSave.current.key
            : crypto.randomUUID()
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
      setScenarioAnnouncement(
        result.saved_scenario
          ? 'Simulation complete and saved. Results are available below.'
          : 'Simulation complete. Results are available below.',
      )
    } catch (e) {
      setScenarioAnnouncement('')
      setScenarioFailed(true)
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
    factoryMetadata,
    access,
    hasWorkspaceLinks,
    readOnly,
    demoSeedEnabled,
    datasetLabel,
    page,
    destinationHeading,
    refreshButton,
    board,
    resources,
    orders,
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
    setOptimizationFailed,
    scenarioFailed,
    outageRows,
    setOutageRows,
    orderRows,
    setOrderRows,
    nextScenarioRow,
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
    pendingOptimizationKey,
    pendingOptimizationRevision,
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
