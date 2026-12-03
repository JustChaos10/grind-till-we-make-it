import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  Boxes,
  Check,
  ChevronDown,
  Clock3,
  Factory,
  Gauge,
  GitCompareArrows,
  Layers3,
  Play,
  RefreshCw,
  ShieldCheck,
  GitBranch,
  X,
  Zap,
} from 'lucide-react'
import {
  api,
  ApiError,
  fmt,
  furnaceCycleKey,
  objectiveLabels,
  readCatalog,
  solverSummary,
  type BrowserRole,
} from './api'
import { Gantt } from './Gantt'
import { StageFlow } from './StageFlow'
import { DataDetails, type FreezeWindow, type OperationPin } from './DataDetails'
import { PlanningClock } from './PlanningClock'
import { WorkspaceSwitcher } from './WorkspaceSwitcher'
import { DecisionSummary } from './DecisionSummary'
import {
  capacityOnlyImprovement,
  compareSchedules,
  crossPlantOrders,
  scenarioChanges,
  scheduleFingerprint,
} from './decisionSummaryData'
import { OrderRow, OutageRow } from './ScenarioChanges'
import {
  firstOrder,
  firstOutage,
  orderProblems,
  outageProblems,
  scenarioChangeLimit,
  scenarioHour,
  scenarioOrderSummary,
  scenarioOutageTime,
  scenarioOverrides,
  type OrderDraft,
  type OutageDraft,
} from './scenarioDrafts'
import { scheduleEndHour } from './scheduleRange'
import './Optimizer.css'
import './Scenario.css'
export { Gantt } from './Gantt'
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
type Page = 'board' | 'optimizer' | 'scenario'
// The founder demo uses the compact synthetic profile, sized for the exact CP-SAT model.
const DEMO_SEED_PATH = '/api/seed?only_safe=true&profile=compact'
const MAX_OPERATION_PINS = 100

/** Add a pin group, or remove it when every member is already pinned. */
function togglePinGroup(current: OperationPin[], group: OperationPin[]) {
  const selected = new Set(current.map((item) => item.id))
  const additions = group.filter((item) => !selected.has(item.id))
  if (additions.length > 0) return [...current, ...additions]
  const groupIds = new Set(group.map((item) => item.id))
  return current.filter((item) => !groupIds.has(item.id))
}

const samePlacement = (
  a: Pick<OperationPin, 'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'>,
  b: Pick<OperationPin, 'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'>,
) =>
  a.work_order_id === b.work_order_id &&
  a.stage === b.stage &&
  a.resource_id === b.resource_id &&
  Math.abs(a.start_hour - b.start_hour) < 1e-6 &&
  Math.abs(a.end_hour - b.end_hour) < 1e-6
const FACTORY_READ_TIMEOUT_MS = 20_000

function ObjectiveSelect({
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

const pageFromHash = (): Page => {
  const hash = window.location.hash
  return hash === '#optimizer' ? 'optimizer' : hash === '#scenario' ? 'scenario' : 'board'
}

const planningAlertTitle = (message: string) => {
  if (/active bottleneck/i.test(message)) return 'Modeled busy-hours signal'
  if (/queue has/i.test(message)) return 'Stage queue'
  return 'Planning signal'
}
const formatPlanningAlert = (alert: string) =>
  alert.replace(/active bottleneck/gi, 'modeled busy-hours signal')

const comparableHorizons = (
  reference: number | null | undefined,
  result: number | null | undefined,
) => reference != null && result != null && reference === result

function throughputCaption(
  reference: number | null | undefined,
  result: number | null | undefined,
  resultLabel: string,
) {
  if (comparableHorizons(reference, result)) {
    return `Throughput counts modeled work orders completed within ${reference} hours.`
  }
  const horizon = (value: number | null | undefined) =>
    value == null ? 'not provided' : `${value} hours`
  return `Throughput horizons: reference ${horizon(reference)}; ${resultLabel} ${horizon(result)}. Throughput changes cannot be compared without matching horizons.`
}

function App() {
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
      ? 'Synthetic demo data · compact profile'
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
    : busy !== null
      ? 'Wait for the current request to finish.'
      : operationPins.length > 0 && operationPins[0].scheduleId !== timelineScheduleId
        ? 'Existing pins come from another saved run. Clear them in the optimizer first.'
        : null

  async function toggleTimelinePin(
    operation: Pick<
      OperationPin,
      'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'
    >,
  ) {
    const scheduleId = timelineScheduleId
    if (!scheduleId || timelinePinBlocked) return
    try {
      let rows = savedOperations.current.get(scheduleId)
      if (!rows) {
        const detail = await api<{ operations: Omit<OperationPin, 'scheduleId'>[] }>(
          `/api/schedules/${encodeURIComponent(scheduleId)}`,
        )
        rows = detail.operations
        savedOperations.current.set(scheduleId, rows)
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

  const activePageLabel =
    page === 'board' ? 'Flow board' : page === 'optimizer' ? 'Schedule optimizer' : 'Scenario lab'
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a
          className="brand"
          href="#board"
          onClick={(e) => {
            e.preventDefault()
            navigateTo('board')
          }}
        >
          <span className="brand-mark">
            <Factory size={19} strokeWidth={2.4} />
          </span>
          <span className="brand-name">
            indo<span>flow</span>
          </span>
        </a>
        <div className="side-label">WORKSPACE</div>
        <nav className="nav-list">
          <button
            className={page === 'board' ? 'nav-item selected' : 'nav-item'}
            aria-current={page === 'board' ? 'page' : undefined}
            onClick={() => navigateTo('board')}
          >
            <Layers3 size={17} />
            <span>Flow board</span>
          </button>
          <button
            className={page === 'optimizer' ? 'nav-item selected' : 'nav-item'}
            aria-current={page === 'optimizer' ? 'page' : undefined}
            onClick={() => navigateTo('optimizer')}
          >
            <GitCompareArrows size={17} />
            <span>Schedule optimizer</span>
          </button>
          <button
            className={page === 'scenario' ? 'nav-item selected' : 'nav-item'}
            aria-current={page === 'scenario' ? 'page' : undefined}
            onClick={() => navigateTo('scenario')}
          >
            <GitBranch size={17} />
            <span>Scenario lab</span>
          </button>
        </nav>
        <div className="sidebar-bottom">
          <div className="plant-card">
            <span className="plant-icon">
              <Factory size={16} />
            </span>
            <div>
              <b>Factory data</b>
              <small>API catalog</small>
            </div>
          </div>
          <div className="side-user">
            <div className="avatar">IF</div>
            <div>
              <b>IndoFlow</b>
              <small>Operations workspace</small>
            </div>
          </div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="crumb">
            Workspace <span>/</span> <b>{activePageLabel}</b>
          </div>
          <div className="top-actions">
            <span className="live-indicator">
              <i /> {datasetLabel} · no live ERP
            </span>
            <span className="top-divider" />
            <span className="updated" role="status">
              {loading
                ? lastUpdated
                  ? 'Refreshing API data…'
                  : 'Loading API data'
                : refreshFailed && lastUpdated
                  ? 'Refresh failed · previous data'
                  : lastUpdated
                    ? `Fetched ${lastUpdated.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · source age unknown`
                    : 'API unavailable'}
            </span>
            <button
              ref={refreshButton}
              className="icon-button"
              onClick={() => void refresh()}
              aria-label="Refresh data"
              title="Refresh data"
            >
              <RefreshCw size={16} className={loading ? 'spin' : ''} />
            </button>
            <div className="avatar top-avatar">IF</div>
          </div>
        </header>
        <div className="page-content">
          {hasWorkspaceLinks && <WorkspaceSwitcher />}
          {readOnly && (
            <div className="trust-note">
              <ShieldCheck size={16} aria-hidden="true" />
              {access === 'admin' ? (
                <a href="/admin">Open factory administration</a>
              ) : (
                <span>Read-only reviewer access. Open Data details to review saved schedules.</span>
              )}
            </div>
          )}
          {refreshFailed && board && (
            <div className="error-banner" role="status">
              <AlertTriangle size={17} aria-hidden="true" />
              <div>
                <b>Refresh failed</b>
                <span>Showing the last successfully loaded data. Retry to update it.</span>
              </div>
            </div>
          )}
          {error && (
            <div className="error-banner" role="alert">
              <AlertTriangle size={17} />
              <div>
                <b>Something needs attention</b>
                <span>{error}</span>
              </div>
              <button
                onClick={() => {
                  setError('')
                  requestAnimationFrame(() => refreshButton.current?.focus())
                }}
                aria-label="Dismiss"
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>
          )}
          {!board && loading && (
            <section className="welcome-panel" role="status">
              <h1 ref={destinationHeading} tabIndex={-1}>
                Loading factory data
              </h1>
              <p>Connecting to the API and loading the latest snapshot.</p>
            </section>
          )}
          {!board && !loading && (
            <section className="welcome-panel">
              <div className="welcome-icon">
                <Activity size={24} />
              </div>
              <h1 ref={destinationHeading} tabIndex={-1}>
                {page === 'optimizer'
                  ? 'Schedule optimizer'
                  : page === 'scenario'
                    ? 'Scenario lab'
                    : 'Connect to the IndoFlow API'}
              </h1>
              <p className="welcome-copy">
                {page === 'optimizer'
                  ? 'Connect to the IndoFlow API and load factory data to generate a proposed schedule.'
                  : page === 'scenario'
                    ? 'Connect to the IndoFlow API and load factory data to explore operational what-if scenarios.'
                    : 'Connect to the IndoFlow API to view work orders and resource availability.'}
              </p>
              <div className="welcome-actions">
                {demoSeedEnabled && (
                  <button
                    className="primary-button"
                    onClick={seedDemo}
                    disabled={busy !== null || !lastUpdated}
                    aria-describedby="welcome-seed-help"
                  >
                    <Play size={16} fill="currentColor" />
                    {busy === 'seed' ? 'Loading demo data…' : 'Load synthetic demo data'}
                  </button>
                )}
                <button
                  className={demoSeedEnabled ? 'text-button' : 'primary-button'}
                  onClick={() => {
                    refreshButton.current?.focus()
                    void refresh()
                  }}
                >
                  <RefreshCw size={15} /> Retry API connection
                </button>
              </div>
              {demoSeedEnabled && (
                <p className="field-help" id="welcome-seed-help">
                  Connect to the API before loading demo records. Use a dedicated local demo
                  database.
                </p>
              )}
            </section>
          )}

          {board && page === 'board' && (
            <>
              <div className="page-heading">
                <div>
                  <h1 ref={destinationHeading} tabIndex={-1}>
                    Production flow overview
                  </h1>
                  <p className="heading-sub">
                    Work orders and resource queues from the latest API snapshot.
                  </p>
                </div>
              </div>
              <div className="stat-grid">
                <StatCard
                  label="Open work orders"
                  value={fmt(board.total_wip_orders, 0)}
                  icon={<Boxes size={18} />}
                  foot="Includes quality holds"
                  tone="blue"
                />
                <StatCard
                  label="Average WIP age"
                  value={
                    board.total_wip_orders && board.avg_wip_age_hours != null
                      ? `${fmt(board.avg_wip_age_hours)}h`
                      : '—'
                  }
                  icon={<Clock3 size={18} />}
                  foot="Average age of open orders in this snapshot"
                  tone="amber"
                />
                <StatCard
                  label="Largest stage queue"
                  value={board.total_wip_orders ? (bottleneckQueue?.stage ?? '—') : '—'}
                  icon={<Gauge size={18} />}
                  foot={
                    board.total_wip_orders
                      ? bottleneckQueue
                        ? `${bottleneckQueue.queue_depth} open work orders in this API snapshot`
                        : 'Stage queue data unavailable'
                      : 'No queued work orders'
                  }
                  tone="violet"
                  compact
                />
                <StatCard
                  label="Configured resources"
                  value={`${activeResources.length} / ${resources.length}`}
                  icon={<Activity size={18} />}
                  foot="Marked active in the resource catalog"
                  tone="green"
                />
              </div>
              {board.total_wip_orders === 0 ? (
                <section className="panel empty-board">
                  <span className="placeholder-orbit">
                    <Boxes size={22} />
                  </span>
                  <h2>No open work orders</h2>
                  {orders.length > 0 ? (
                    <p>
                      The catalog contains work orders. Select Refresh data to check for updates.
                    </p>
                  ) : demoSeedEnabled ? (
                    <>
                      <p>
                        Loading the synthetic example resets factory data. Use only a dedicated
                        local demo database.
                      </p>
                      <button
                        className="primary-button"
                        onClick={seedDemo}
                        disabled={busy !== null || loading || !lastUpdated}
                      >
                        <GitBranch size={16} />{' '}
                        {busy === 'seed' ? 'Loading example…' : 'Load synthetic example'}
                      </button>
                    </>
                  ) : (
                    <p>
                      Ask your factory data administrator to add work orders to the connected API.
                      Then select Refresh data.
                    </p>
                  )}
                </section>
              ) : (
                <div className="content-grid board-grid">
                  <StageFlow queues={board.queues} onSchedule={() => navigateTo('optimizer')} />
                  <section className="panel alerts-panel">
                    <div className="panel-heading">
                      <div>
                        <h2>Needs attention</h2>
                        <p>
                          Model signals from this data snapshot; validate constraints with a planner
                        </p>
                      </div>
                      <span className="alert-count">{boardAlerts.length}</span>
                    </div>
                    {boardAlerts.length ? (
                      <div className="alert-list">
                        {boardAlerts.map((alert) => (
                          <div className="alert-row" key={`${alert.title}:${alert.message}`}>
                            <span className="alert-symbol">
                              <AlertTriangle size={15} />
                            </span>
                            <div>
                              <b>{alert.title}</b>
                              <span>{alert.message}</span>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div className="empty-alert">
                        <span>
                          <Check size={18} />
                        </span>
                        <div>
                          <b>Clear for now</b>
                          <small>No planning alerts in this API snapshot.</small>
                        </div>
                      </div>
                    )}
                    <button className="scenario-shortcut" onClick={() => navigateTo('scenario')}>
                      <span className="shortcut-icon">
                        <GitBranch size={16} />
                      </span>
                      <span>
                        <b>Plan for a disruption</b>
                        <small>Try a machine outage or rush order</small>
                      </span>
                      <ArrowRight size={15} />
                    </button>
                  </section>
                </div>
              )}
              <div className="bottom-grid">
                <section className="panel capability-panel">
                  <div className="capability-icon">
                    <GitCompareArrows size={19} />
                  </div>
                  <div>
                    <h2>Compare production schedules</h2>
                    <p>
                      Compare an illustrative FIFO baseline with a proposed schedule based on the
                      resource constraints supplied by the API.
                    </p>
                  </div>
                  <button
                    className="secondary-button"
                    onClick={optimize}
                    disabled={readOnly || busy !== null || orders.length === 0}
                  >
                    {busy === 'optimize' ? 'Working…' : 'Run comparison'} <ArrowRight size={14} />
                  </button>
                </section>
                <div className="trust-note">
                  <ShieldCheck size={16} />
                  <span>
                    <b>Planners decide</b>
                    <br />
                    Scheduling never changes source work orders. Only a named administrator can
                    release a plan.
                  </span>
                </div>
              </div>
            </>
          )}

          {board && page === 'optimizer' && (
            <>
              <div className="page-heading">
                <div>
                  <h1 ref={destinationHeading} tabIndex={-1}>
                    Schedule optimizer
                  </h1>
                  <p className="heading-sub">
                    Compare an illustrative FIFO reference with a proposed model schedule.
                  </p>
                </div>
                <button
                  className="primary-button"
                  onClick={optimize}
                  disabled={readOnly || busy !== null || orders.length === 0}
                >
                  <RefreshCw size={15} className={busy === 'optimize' ? 'spin' : ''} />
                  {busy === 'optimize'
                    ? 'Running model…'
                    : optimizationFailed
                      ? 'Retry optimization'
                      : 'Run optimization'}
                </button>
              </div>
              <ObjectiveSelect
                value={optimizationProfile}
                onChange={setOptimizationProfile}
                disabled={readOnly || busy !== null || optimizationFailed || orders.length === 0}
              />
              {operationPins.length > 0 && (
                <div className="panel" aria-label="Operation pins">
                  <h2>Operation pins</h2>
                  <ul>
                    {operationPins.map((pin) => {
                      const cycle = furnaceCycleKey(pin)
                      return (
                        <li key={pin.id}>
                          {pin.work_order_id} · {pin.stage} · {pin.resource_id} · Hours{' '}
                          {fmt(pin.start_hour)}–{fmt(pin.end_hour)}{' '}
                          <button
                            type="button"
                            className="link-button"
                            aria-label={
                              cycle
                                ? `Remove batch pin for ${pin.work_order_id}`
                                : `Remove pin for ${pin.stage} on ${pin.work_order_id}`
                            }
                            disabled={busy !== null || optimizationFailed}
                            onClick={() =>
                              setOperationPins((current) =>
                                current.filter((item) =>
                                  cycle === null
                                    ? item.id !== pin.id
                                    : furnaceCycleKey(item) !== cycle,
                                ),
                              )
                            }
                          >
                            {cycle ? 'Remove batch pin' : 'Remove'}
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                  <button
                    type="button"
                    className="link-button"
                    disabled={busy !== null || optimizationFailed}
                    onClick={() => setOperationPins([])}
                  >
                    Clear pins
                  </button>
                </div>
              )}
              {freezeWindow && (
                <div className="panel" aria-label="Operation freeze window">
                  <h2>Operation freeze window</h2>
                  <p>
                    Preserve operations starting before model hour {fmt(freezeWindow.beforeHour)}.
                  </p>
                  <button
                    type="button"
                    className="link-button"
                    disabled={busy !== null || optimizationFailed}
                    onClick={() => setFreezeWindow(null)}
                  >
                    Clear freeze window
                  </button>
                </div>
              )}
              <p
                className="sr-only"
                role="status"
                aria-label="Optimization run status"
                aria-atomic="true"
              >
                {optimizationAnnouncement}
              </p>
              {optimizationFailed && busy !== 'optimize' && (
                <p>
                  Retry checks the same request. To run with current data,{' '}
                  <button
                    className="link-button"
                    onClick={() => {
                      pendingOptimizationKey.current = null
                      pendingOptimizationRevision.current = null
                      setOptimizationFailed(false)
                    }}
                  >
                    start a new optimization
                  </button>
                  .
                </p>
              )}
              {busy === 'optimize' && (
                <p className="optimizer-progress" aria-hidden="true">
                  The model is running. Results will appear when the API responds.
                </p>
              )}
              {!optimization ? (
                <div className="empty-run panel">
                  <div className="empty-run-icon">
                    <GitCompareArrows size={21} />
                  </div>
                  {orders.length === 0 ? (
                    <>
                      <h2>No work orders to schedule</h2>
                      <p>
                        Work orders are needed before the model can run. Review the Flow board to
                        get started.
                      </p>
                      <button className="primary-button" onClick={() => navigateTo('board')}>
                        Go to Flow board
                      </button>
                    </>
                  ) : (
                    <>
                      <h2>Generate a proposed schedule</h2>
                      <p>
                        {readOnly
                          ? 'Open a saved optimization in Data details to review its schedule and comparison.'
                          : 'Run the model to compare late orders, WIP age, and flow time against an illustrative FIFO reference.'}
                      </p>
                      {!readOnly && (
                        <button
                          className="primary-button"
                          onClick={optimize}
                          disabled={busy !== null}
                        >
                          <Play size={15} fill="currentColor" />
                          {busy === 'optimize' ? 'Running…' : 'Optimize now'}
                        </button>
                      )}
                    </>
                  )}
                </div>
              ) : (
                <>
                  {optimizationFailed && (
                    <p className="optimizer-progress" role="status">
                      The latest optimization failed. Showing the last successful result.
                    </p>
                  )}
                  {optimizationSnapshotStale && (
                    <p className="optimizer-progress" role="status">
                      Data was refreshed since this model run. Run optimization again after
                      refreshing.
                    </p>
                  )}
                  {optimization.comparison.optimized.provenance?.objective_profile &&
                    optimization.comparison.optimized.provenance.objective_profile !==
                      optimizationProfile && (
                      <p className="optimizer-progress" role="status">
                        Run optimization again to apply the selected solver objective.
                      </p>
                    )}
                  <div className="result-banner">
                    <span className="result-icon">
                      <GitBranch size={18} />
                    </span>
                    <div>
                      <b>Proposed model schedule ready</b>
                      <small>
                        Based on the work orders and resource constraints returned by this API.
                      </small>
                    </div>
                    <span className="result-time">API RESULT</span>
                  </div>
                  <DecisionSummary
                    kind="optimization"
                    before={optimization.comparison.baseline}
                    after={optimization.comparison.optimized}
                    beforeLabel="FIFO reference"
                    afterLabel="Proposed"
                    provenance={optimizedProvenance}
                    changes={optimizationChanges}
                    sameAsProfiles={sameObjectivePlans}
                    crossPlant={crossPlantOrders(optimization.gantt.optimized)}
                  />
                  <details className="optimizer-metadata">
                    <summary>Saved model versions</summary>
                    <p>
                      Illustrative FIFO reference:{' '}
                      {optimization.comparison.baseline.schedule_version_id || 'Not provided'}
                    </p>
                    <p>
                      Proposed schedule:{' '}
                      {optimization.comparison.optimized.schedule_version_id || 'Not provided'}
                    </p>
                    {optimization.comparison.baseline.provenance && (
                      <p>
                        Reference solver ·{' '}
                        {solverSummary(optimization.comparison.baseline.provenance)}
                      </p>
                    )}
                    {optimization.comparison.optimized.provenance && (
                      <p>
                        Proposed solver ·{' '}
                        {solverSummary(optimization.comparison.optimized.provenance)}
                      </p>
                    )}
                    <p>These IDs identify saved model results for planner review.</p>
                    <PlanningClock provenance={optimization.comparison.optimized.provenance} />
                  </details>
                  {optimization.comparison.optimized.provenance?.operation_pins && (
                    <p>
                      Pins preserved in this run{' '}
                      {
                        optimization.comparison.optimized.provenance.operation_pins
                          .source_operation_ids.length
                      }
                    </p>
                  )}
                  <div className="comparison-grid">
                    <CompareCard
                      title="Late work orders"
                      before={optimization.comparison.baseline.late_orders}
                      after={optimization.comparison.optimized.late_orders}
                      delta={optimization.comparison.delta.late_orders}
                      unit="orders"
                      goodDown
                    />
                    <CompareCard
                      title="Priority-weighted late hours"
                      before={optimization.comparison.baseline.weighted_tardiness_hours}
                      after={optimization.comparison.optimized.weighted_tardiness_hours}
                      delta={
                        optimization.comparison.optimized.weighted_tardiness_hours -
                        optimization.comparison.baseline.weighted_tardiness_hours
                      }
                      unit="h"
                      goodDown
                    />
                    <CompareCard
                      title="Average WIP age"
                      before={optimization.comparison.baseline.avg_wip_age_hours}
                      after={optimization.comparison.optimized.avg_wip_age_hours}
                      delta={optimization.comparison.delta.avg_wip_age_hours}
                      unit="hours"
                      goodDown
                    />
                    <CompareCard
                      title="Throughput"
                      comparable={comparableHorizons(
                        optimization.comparison.baseline.throughput_horizon_hours,
                        optimization.comparison.optimized.throughput_horizon_hours,
                      )}
                      before={optimization.comparison.baseline.throughput}
                      after={optimization.comparison.optimized.throughput}
                      delta={
                        comparableHorizons(
                          optimization.comparison.baseline.throughput_horizon_hours,
                          optimization.comparison.optimized.throughput_horizon_hours,
                        )
                          ? optimization.comparison.delta.throughput
                          : null
                      }
                      unit="orders"
                      goodDown={false}
                    />
                    <CompareCard
                      title="Furnace batch fill"
                      before={optimization.comparison.baseline.furnace_batch_efficiency_pct}
                      after={optimization.comparison.optimized.furnace_batch_efficiency_pct}
                      delta={optimization.comparison.delta.furnace_batch_efficiency_pct}
                      unit="pp"
                      valueUnit="%"
                      goodDown={false}
                    />
                  </div>
                  <p className="metric-caption">
                    Late orders are projected, not confirmed customer misses. Priority-weighted late
                    hours multiply each order's hours late by its priority; the solver minimizes
                    this lateness term. Average WIP age includes modeled time through completion,
                    unlike current WIP age on the flow board.{' '}
                    {throughputCaption(
                      optimization.comparison.baseline.throughput_horizon_hours,
                      optimization.comparison.optimized.throughput_horizon_hours,
                      'proposed',
                    )}{' '}
                    Furnace batch fill is a modeled load ratio; it is not utilization or OEE. Deltas
                    show proposed minus reference, in percentage points for batch fill.
                  </p>
                  <section className="panel schedule-panel">
                    <div className="panel-heading schedule-heading">
                      <div>
                        <h2>Production timeline</h2>
                        <p>All returned operations · hours from the model planning origin</p>
                      </div>
                      <div className="segmented" role="group" aria-label="Schedule view">
                        <button
                          className={scheduleTab === 'optimized' ? 'active' : ''}
                          aria-pressed={scheduleTab === 'optimized'}
                          onClick={() => setScheduleTab('optimized')}
                        >
                          Optimized
                        </button>
                        <button
                          className={scheduleTab === 'baseline' ? 'active' : ''}
                          aria-pressed={scheduleTab === 'baseline'}
                          onClick={() => setScheduleTab('baseline')}
                        >
                          Baseline
                        </button>
                      </div>
                    </div>
                    <Gantt
                      operations={shownOperations}
                      maxHour={maxHour}
                      provenance={optimization.comparison.optimized.provenance}
                      focusWorkOrderRequest={focusWorkOrderRequest}
                      pinAction={
                        readOnly
                          ? undefined
                          : {
                              isPinned: (operation) =>
                                operationPins.some(
                                  (pin) =>
                                    pin.scheduleId === timelineScheduleId &&
                                    samePlacement(pin, operation),
                                ),
                              onToggle: (operation) => void toggleTimelinePin(operation),
                              disabledReason: timelinePinBlocked,
                              status: timelinePinStatus,
                            }
                      }
                    />
                  </section>
                  <section className="panel late-panel">
                    <div className="panel-heading">
                      <div>
                        <h2>Late order explanations</h2>
                        <p>
                          Projected misses in the proposed schedule, not confirmed customer misses.
                          Hours are relative to the model start.
                        </p>
                      </div>
                      <span className="neutral-pill">
                        {optimization.why_late.optimized.length} EXPLANATIONS
                      </span>
                    </div>
                    {optimization.why_late.optimized.length ? (
                      <div
                        className="late-table"
                        role="region"
                        aria-label="Late order explanations"
                        tabIndex={0}
                      >
                        <table className="optimizer-late-table">
                          <thead>
                            <tr>
                              <th scope="col">Work order</th>
                              <th scope="col">Due</th>
                              <th scope="col">Completion</th>
                              <th scope="col">Delay</th>
                              <th scope="col">Priority</th>
                              <th scope="col">Explanation</th>
                            </tr>
                          </thead>
                          <tbody>
                            {optimization.why_late.optimized.map((order) => (
                              <tr key={order.work_order_id}>
                                <th scope="row">
                                  <button
                                    className="link-button"
                                    onClick={() => {
                                      setScheduleTab('optimized')
                                      setFocusWorkOrderRequest((previous) => ({
                                        order: order.wo_number,
                                        sequence: (previous?.sequence ?? 0) + 1,
                                      }))
                                    }}
                                  >
                                    {order.wo_number}
                                  </button>
                                </th>
                                <td>
                                  {order.due_date_hours == null
                                    ? 'Not provided'
                                    : `${fmt(order.due_date_hours)}h`}
                                </td>
                                <td>
                                  {order.completion_hours == null
                                    ? 'Not provided'
                                    : `${fmt(order.completion_hours)}h`}
                                </td>
                                <td>
                                  <span className="delay-tag">+{fmt(order.delay_hours)}h</span>
                                </td>
                                <td>{order.priority ?? 'Not provided'}</td>
                                <td>{order.explanation || 'Not provided'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p>No late-order explanations were returned for this schedule.</p>
                    )}
                  </section>
                </>
              )}
            </>
          )}

          {board && page === 'scenario' && readOnly && (
            <div className="page-heading">
              <div>
                <h1 ref={destinationHeading} tabIndex={-1}>
                  Scenario lab
                </h1>
                <p className="heading-sub">
                  Open a saved scenario in Data details to review its results.
                </p>
              </div>
            </div>
          )}

          {board && page === 'scenario' && !readOnly && (
            <>
              <div className="page-heading">
                <div>
                  <h1 ref={destinationHeading} tabIndex={-1}>
                    Scenario lab
                  </h1>
                  <p className="heading-sub">
                    Model how a change in capacity or demand affects scheduled work.
                  </p>
                </div>
                <span className="read-only-tag">
                  <ShieldCheck size={14} /> Does not change factory data
                </span>
              </div>
              <div className="scenario-layout">
                <section className="panel scenario-controls">
                  <div className="panel-heading">
                    <div>
                      <h2>Scenario inputs</h2>
                      <p>Choose one or more events to simulate</p>
                    </div>
                  </div>
                  <ObjectiveSelect
                    value={scenarioProfile}
                    onChange={setScenarioProfile}
                    disabled={busy !== null || orders.length === 0}
                  />
                  {outageRows.map((row, index) => (
                    <OutageRow
                      key={row.key}
                      row={row}
                      rows={outageRows}
                      index={index}
                      resources={activeResources}
                      planningStep={planningStep}
                      fieldErrors={{
                        down_resource_ids: errorForScenarioRow(
                          'down_resource_ids',
                          row.key,
                          outageRows[0].key,
                        ),
                        resource_outages: errorForScenarioRow(
                          'resource_outages',
                          row.key,
                          outageRows[0].key,
                        ),
                      }}
                      onChange={(next, fields) => {
                        setOutageRows((rows) =>
                          rows.map((item) => (item.key === next.key ? next : item)),
                        )
                        fields.forEach(clearScenarioFieldError)
                      }}
                      onRemove={() => {
                        setOutageRows((rows) => rows.filter((item) => item.key !== row.key))
                        clearScenarioFieldError('down_resource_ids')
                        clearScenarioFieldError('resource_outages')
                        requestAnimationFrame(() => addOutageButton.current?.focus())
                      }}
                    />
                  ))}
                  <button
                    className="secondary-button scenario-add-change"
                    type="button"
                    ref={addOutageButton}
                    disabled={
                      outageRows.length >= scenarioChangeLimit || activeResources.length === 0
                    }
                    onClick={() => {
                      const key = nextScenarioRow.current++
                      setOutageRows((rows) => [...rows, { ...firstOutage, key }])
                      requestAnimationFrame(() =>
                        document.getElementById('machine-down-' + key)?.focus(),
                      )
                    }}
                  >
                    Add machine outage
                  </button>
                  {outageRows.length >= scenarioChangeLimit && (
                    <p className="field-help" role="status">
                      You can enter up to {scenarioChangeLimit} machine outage rows.
                    </p>
                  )}
                  {orderRows.map((row, index) => (
                    <OrderRow
                      key={row.key}
                      row={row}
                      rows={orderRows}
                      index={index}
                      orders={orders}
                      planningStep={planningStep}
                      fieldErrors={{
                        rush_order_ids: errorForScenarioRow(
                          'rush_order_ids',
                          row.key,
                          orderRows[0].key,
                        ),
                        order_overrides: errorForScenarioRow(
                          'order_overrides',
                          row.key,
                          orderRows[0].key,
                        ),
                      }}
                      onChange={(next, fields) => {
                        setOrderRows((rows) =>
                          rows.map((item) => (item.key === next.key ? next : item)),
                        )
                        fields.forEach(clearScenarioFieldError)
                      }}
                      onRemove={() => {
                        setOrderRows((rows) => rows.filter((item) => item.key !== row.key))
                        clearScenarioFieldError('rush_order_ids')
                        clearScenarioFieldError('order_overrides')
                        requestAnimationFrame(() => addOrderButton.current?.focus())
                      }}
                    />
                  ))}
                  <button
                    className="secondary-button scenario-add-change"
                    type="button"
                    ref={addOrderButton}
                    disabled={orderRows.length >= scenarioChangeLimit || orders.length === 0}
                    onClick={() => {
                      const key = nextScenarioRow.current++
                      setOrderRows((rows) => [...rows, { ...firstOrder, key }])
                      requestAnimationFrame(() =>
                        document.getElementById('rush-order-' + key)?.focus(),
                      )
                    }}
                  >
                    Add work order change
                  </button>
                  {orderRows.length >= scenarioChangeLimit && (
                    <p className="field-help" role="status">
                      You can enter up to {scenarioChangeLimit} work order change rows.
                    </p>
                  )}
                  <div className="slider-head">
                    <label className="field-label" htmlFor="demand-spike">
                      Increase quantities in this model
                    </label>
                    <b>{demand}%</b>
                  </div>
                  <input
                    id="demand-spike"
                    aria-describedby={
                      fieldErrors.demand_spike_pct
                        ? 'demand-spike-help demand-spike-error'
                        : 'demand-spike-help'
                    }
                    aria-invalid={Boolean(fieldErrors.demand_spike_pct)}
                    aria-valuetext={`${demand}% demand increase`}
                    className="range-input"
                    type="range"
                    min="0"
                    max="300"
                    step="1"
                    value={demand}
                    onChange={(e) => {
                      setDemand(Number(e.target.value))
                      clearScenarioFieldError('demand_spike_pct')
                    }}
                  />
                  <div className="range-scale">
                    <span>0%</span>
                    <span>150%</span>
                    <span>300%</span>
                  </div>
                  <div className="scenario-preview">
                    <span>
                      <Activity size={16} />
                    </span>
                    <div>
                      <b>Scenario preview</b>
                      <small>
                        {[
                          ...(
                            [
                              [
                                scenarioInputs.down_resource_ids.length + resourceOutages.length,
                                'machine outage',
                              ],
                              [orderOverrides.length, 'work order change'],
                              [scenarioInputs.rush_order_ids.length, 'priority order'],
                            ] as const
                          )
                            .filter(([count]) => count > 0)
                            .map(
                              ([count, label]) => count + ' ' + label + (count === 1 ? '' : 's'),
                            ),
                          demand ? `${demand}% higher volume` : 'baseline demand',
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </small>
                    </div>
                  </div>
                  <p className="field-help" id="demand-spike-help">
                    Demand scales scenario quantities by 1 + the selected percentage. It does not
                    add forecast orders.
                  </p>
                  {fieldErrors.demand_spike_pct && (
                    <p className="field-error" id="demand-spike-error">
                      Error: {fieldErrors.demand_spike_pct}
                    </p>
                  )}
                  {orders.length === 0 && (
                    <div className="scenario-no-data" role="status">
                      <b>No schedulable work orders are available.</b>
                      <span>
                        {demoSeedEnabled
                          ? 'Load the synthetic example from the Flow board before simulating.'
                          : 'Ask your factory data administrator to add schedulable work orders, then refresh the Flow board.'}
                      </span>
                      <button className="link-button" onClick={() => navigateTo('board')}>
                        Go to Flow board
                      </button>
                    </div>
                  )}
                  <div className="scenario-actions">
                    <button
                      className="secondary-button"
                      onClick={resetScenarioInputs}
                      disabled={
                        busy !== null ||
                        (outageRows.length === 1 &&
                          !outageRows[0].machine &&
                          orderRows.length === 1 &&
                          !orderRows[0].order &&
                          demand === 0 &&
                          scenarioProfile === 'balanced')
                      }
                    >
                      Reset inputs
                    </button>
                    <button
                      className="primary-button run-scenario"
                      onClick={() => void runScenario()}
                      disabled={!canRunScenario}
                    >
                      <Zap size={15} fill="currentColor" />
                      {busy === 'simulate' ? 'Simulating scenario…' : 'Run scenario'}
                      <ArrowRight size={15} />
                    </button>
                  </div>
                  <div className="scenario-actions scenario-save">
                    <label className="field-label" htmlFor="scenario-name">
                      Scenario name
                      <input
                        id="scenario-name"
                        type="text"
                        maxLength={80}
                        value={scenarioName}
                        onChange={(event) => setScenarioName(event.target.value)}
                        disabled={busy !== null}
                      />
                    </label>
                    <button
                      className="secondary-button"
                      type="button"
                      onClick={() => void runScenario(scenarioName.trim())}
                      disabled={!canRunScenario || !scenarioName.trim()}
                    >
                      Run and save scenario
                    </button>
                  </div>
                  <p
                    className="sr-only"
                    role="status"
                    aria-label="Scenario run status"
                    aria-atomic="true"
                  >
                    {scenarioAnnouncement}
                  </p>
                </section>
                <section className="scenario-results">
                  {simulation ? (
                    <>
                      {scenarioFailed && (
                        <p className="optimizer-progress" role="status">
                          The latest simulation failed. Showing the last successful result.
                        </p>
                      )}
                      {scenarioSnapshotStale && (
                        <p className="optimizer-progress" role="status">
                          Data was refreshed since this model run. Run the scenario again after
                          refreshing.
                        </p>
                      )}
                      {scenarioIsStale && (
                        <div className="result-banner" role="status">
                          <span className="result-icon">
                            <AlertTriangle size={18} />
                          </span>
                          <div>
                            <b>Inputs changed since this run</b>
                            <small>
                              The result still reflects the submitted inputs below. Run again to
                              update it.
                            </small>
                          </div>
                          <span className="result-time">STALE INPUTS</span>
                        </div>
                      )}
                      <div className="scenario-result-top">
                        <div>
                          <h2>Simulation results</h2>
                          {simulation.replayed_scenario && (
                            <p>
                              Replayed{' '}
                              <a
                                href={`?schedule=${encodeURIComponent(simulation.replayed_scenario.id)}#board`}
                              >
                                {simulation.replayed_scenario.name}
                              </a>
                              {simulation.replayed_scenario.verified_result
                                ? ' and verified that both plans match the saved run.'
                                : simulation.replayed_scenario.source === 'saved'
                                  ? ' on its original factory inputs.'
                                  : simulation.replayed_scenario.same_snapshot
                                    ? ' on matching current factory inputs.'
                                    : ' on changed current factory inputs.'}
                            </p>
                          )}
                          {simulation.saved_scenario && (
                            <a
                              href={`?schedule=${encodeURIComponent(simulation.saved_scenario.id)}#board`}
                            >
                              Open saved scenario {simulation.saved_scenario.name}
                            </a>
                          )}
                        </div>
                      </div>
                      <div className="scenario-insight">
                        <span>
                          <Activity size={16} />
                        </span>
                        <div>
                          <b>Scenario inputs returned by the API</b>
                          <small>
                            Resource outages:{' '}
                            {[
                              ...(simulation.scenario_inputs.down_resource_ids.length
                                ? [describeResources(simulation.scenario_inputs.down_resource_ids)]
                                : []),
                              ...(simulation.scenario_inputs.resource_outages ?? []).map(
                                (window) =>
                                  `${describeResources([window.resource_id])}, ${scenarioOutageTime(window, resultPlanningStep)}`,
                              ),
                            ].join(', ') || describeResources([])}{' '}
                            · Priority orders:{' '}
                            {describeOrders(simulation.scenario_inputs.rush_order_ids)} · Demand
                            increase: {simulation.scenario_inputs.demand_spike_pct}%
                          </small>
                          {submittedScenarioInputs && (
                            <small>
                              Submitted inputs: Resource outage:{' '}
                              {[
                                ...submittedScenarioInputs.down_resource_ids.map((id) =>
                                  describeResources([id]),
                                ),
                                ...(submittedScenarioInputs.resource_outages ?? []).map(
                                  (outage) =>
                                    `${describeResources([outage.resource_id])}, ${scenarioOutageTime(outage, resultPlanningStep)}`,
                                ),
                              ].join(', ') || 'none'}{' '}
                              · Priority order:{' '}
                              {describeOrders(submittedScenarioInputs.rush_order_ids)} · Demand
                              increase: {submittedScenarioInputs.demand_spike_pct}%
                              {submittedScenarioInputs.order_overrides?.map((change) => (
                                <span key={change.work_order_id}>
                                  {' '}
                                  · {describeOrders([change.work_order_id])} ·{' '}
                                  {scenarioOrderSummary(change, resultPlanningStep)}
                                </span>
                              ))}
                            </small>
                          )}
                          {simulation.scenario_inputs.order_overrides?.map((change) => (
                            <small key={change.work_order_id}>
                              {describeOrders([change.work_order_id])} ·{' '}
                              {scenarioOrderSummary(change, resultPlanningStep)}
                            </small>
                          ))}
                        </div>
                      </div>
                      <DecisionSummary
                        kind="scenario"
                        stacked
                        before={simulation.reference_metrics}
                        after={simulation.scenario_metrics}
                        beforeLabel="Reference"
                        afterLabel="Scenario"
                        provenance={simulation.provenance?.scenario}
                        scenario={scenarioChanges(simulation.due_date_impact)}
                        crossPlant={crossPlantOrders(simulation.gantt)}
                        capacityNoise={capacityOnlyImprovement(
                          simulation.scenario_inputs,
                          simulation.provenance?.reference,
                          simulation.provenance?.scenario,
                        )}
                      />
                      {simulation.provenance && (
                        <details className="optimizer-metadata">
                          <summary>Scenario solver details</summary>
                          <p>Reference solver · {solverSummary(simulation.provenance.reference)}</p>
                          <p>Scenario solver · {solverSummary(simulation.provenance.scenario)}</p>
                          <PlanningClock provenance={simulation.provenance} />
                        </details>
                      )}
                      <div className="scenario-kpis">
                        <ImpactCard
                          label="Late orders"
                          baseline={simulation.reference_metrics.late_orders}
                          scenario={simulation.scenario_metrics.late_orders}
                          delta={simulation.delta.late_orders}
                          unit="orders"
                        />
                        <ImpactCard
                          label="Average WIP age"
                          baseline={simulation.reference_metrics.avg_wip_age_hours}
                          scenario={simulation.scenario_metrics.avg_wip_age_hours}
                          delta={simulation.delta.avg_wip_age_hours}
                          unit="h"
                        />
                        <ImpactCard
                          label="Throughput"
                          baseline={simulation.reference_metrics.throughput}
                          scenario={simulation.scenario_metrics.throughput}
                          delta={
                            comparableHorizons(
                              simulation.reference_metrics.throughput_horizon_hours,
                              simulation.scenario_metrics.throughput_horizon_hours,
                            )
                              ? simulation.delta.throughput
                              : null
                          }
                          unit="orders"
                        />
                      </div>
                      <p className="metric-caption">
                        {throughputCaption(
                          simulation.reference_metrics.throughput_horizon_hours,
                          simulation.scenario_metrics.throughput_horizon_hours,
                          'scenario',
                        )}{' '}
                        WIP age here is model-derived through completion, not the current age shown
                        on the Flow Board. When quantities change, the two schedules contain
                        different amounts of work; compare these measures in that context.
                      </p>
                      <section className="scenario-insight">
                        <div>
                          <b>Resource with most modeled busy hours</b>
                          <small>
                            Reference:{' '}
                            {resources.find((r) => r.id === simulation.delta.bottleneck_before)
                              ?.name ??
                              simulation.delta.bottleneck_before ??
                              'None reported'}{' '}
                            · Scenario:{' '}
                            {resources.find((r) => r.id === simulation.delta.bottleneck_after)
                              ?.name ??
                              simulation.delta.bottleneck_after ??
                              'None reported'}
                            . This is a busy-hours signal, not proof of a bottleneck or utilization.
                          </small>
                        </div>
                      </section>
                      <section className="panel impact-panel">
                        <div className="panel-heading">
                          <div>
                            <h2>What changes</h2>
                            <p>Projected effect under the modeled scenario quantities</p>
                          </div>
                        </div>
                        {simulation.due_date_impact.length ? (
                          <div
                            className="impact-list"
                            role="region"
                            aria-label="Due-date impact by work order"
                            tabIndex={0}
                          >
                            <table>
                              <caption>
                                Modeled due-date impact by work order (hours relative to planning
                                origin)
                              </caption>
                              <thead>
                                <tr>
                                  <th scope="col">Work order</th>
                                  <th scope="col">Due before</th>
                                  <th scope="col">Due scenario</th>
                                  <th scope="col">Completion before</th>
                                  <th scope="col">Completion scenario</th>
                                  <th scope="col">Status before</th>
                                  <th scope="col">Status scenario</th>
                                  <th scope="col">Completion change</th>
                                  <th scope="col">Delay change</th>
                                </tr>
                              </thead>
                              <tbody>
                                {simulation.due_date_impact.map((row) => (
                                  <tr key={row.work_order_id}>
                                    <th scope="row">{row.wo_number}</th>
                                    <td>{fmt(row.due_date_before_hours)}h</td>
                                    <td>{fmt(row.due_date_scenario_hours)}h</td>
                                    <td>{fmt(row.completion_before_hours)}h</td>
                                    <td>{fmt(row.completion_scenario_hours)}h</td>
                                    <td>{row.late_before ? 'Late' : 'On track'}</td>
                                    <td>{row.late_scenario ? 'Late' : 'On track'}</td>
                                    <td>
                                      {row.completion_delta_hours > 0 ? '+' : ''}
                                      {fmt(row.completion_delta_hours)}h
                                    </td>
                                    <td>
                                      {row.delay_delta_hours > 0 ? '+' : ''}
                                      {fmt(row.delay_delta_hours)}h
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        ) : (
                          <div className="empty-alert">
                            <span>
                              <Check size={18} />
                            </span>
                            <div>
                              <b>No due-date changes met the API reporting threshold</b>
                              <small>
                                The API reports work orders when modeled completion or delay changes
                                by at least 0.25 hours. Smaller changes may not appear here.
                              </small>
                            </div>
                          </div>
                        )}
                      </section>
                      <section className="panel late-panel">
                        <div className="panel-heading">
                          <div>
                            <h2>Scenario late-order explanations</h2>
                            <p>Model-generated reasons for projected late orders</p>
                          </div>
                        </div>
                        {simulation.why_late.length ? (
                          <div
                            className="scenario-late-list"
                            role="region"
                            aria-label="Scenario late-order explanations"
                            tabIndex={0}
                          >
                            <ul>
                              {simulation.why_late.map((order) => (
                                <li key={order.work_order_id}>
                                  <b>{order.wo_number}</b> · {fmt(order.delay_hours)}h late ·{' '}
                                  {order.explanation}
                                </li>
                              ))}
                            </ul>
                          </div>
                        ) : (
                          <p>No late-order explanations were returned for this scenario.</p>
                        )}
                      </section>
                      <section className="scenario-insight">
                        <span>
                          <GitBranch size={16} />
                        </span>
                        <div>
                          <b>How to read this</b>
                          <small>
                            {simulation.scenario_inputs.down_resource_ids.length ||
                            simulation.scenario_inputs.resource_outages?.length
                              ? 'The API reports resource outages for this scenario. '
                              : 'The API reports no resource outage for this scenario. '}
                            The simulation does not update source work orders.
                          </small>
                        </div>
                      </section>
                      <section className="panel scenario-gantt-panel">
                        <div className="panel-heading">
                          <div>
                            <h2>Scenario schedule</h2>
                            <p>Operations returned for the submitted scenario</p>
                          </div>
                        </div>
                        <Gantt
                          operations={simulation.gantt}
                          maxHour={scheduleEndHour(simulation.gantt)}
                          provenance={simulation.provenance}
                        />
                      </section>
                    </>
                  ) : (
                    <div className="scenario-placeholder panel">
                      <span className="placeholder-orbit">
                        <GitBranch size={23} />
                      </span>
                      <h2>Choose a disruption to model</h2>
                      <p>
                        Select an outage, rush order, or demand change, then run the API simulation
                        to review its modeled effect on late orders, WIP, and throughput.
                      </p>
                    </div>
                  )}
                </section>
              </div>
            </>
          )}
          {board && (
            <DataDetails
              resources={resources}
              onReplay={(id, verify) => void runScenario(undefined, id, verify)}
              canReplay={!readOnly && !busy && !loading && !refreshFailed}
              pins={operationPins}
              freezeWindow={freezeWindow}
              canEditPins={!readOnly && !busy && !optimizationFailed}
              onSetFreezeWindow={setFreezeWindow}
              onTogglePin={(group) => setOperationPins((current) => togglePinGroup(current, group))}
              onOpenOptimizer={() => navigateTo('optimizer')}
            />
          )}
          <footer className="page-footer">
            <span>
              INDOFLOW <i>·</i> FACTORY FLOW INTELLIGENCE
            </span>
            <span>DECISION SUPPORT · PLANNER-APPROVED RELEASE</span>
          </footer>
        </div>
      </main>
    </div>
  )
}

function StatCard({
  label,
  value,
  icon,
  foot,
  tone,
  compact = false,
}: {
  label: string
  value: string
  icon: React.ReactNode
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

function CompareCard({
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

function ImpactCard({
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

export default App
