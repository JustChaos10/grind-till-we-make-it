import { useState, type KeyboardEvent } from 'react'
import { ChevronRight } from 'lucide-react'
import { goalNotes } from './format'
import { OrderPromise } from './OrderPromise'
import { OrderRow, OrderValues, OutageRow } from './ScenarioChanges'
import {
  describeScenario,
  firstOrder,
  firstOutage,
  noPlanReason,
  orderProblems,
  outageProblems,
  scenarioChangeLimit,
  type OrderDraft,
} from './scenarioDrafts'
import { ObjectiveSelect } from './ObjectiveSelect'
import { ScenarioRefusal, ScenarioResults } from './ScenarioResults'
import { SolveProgress } from './ui'
import './Scenario.css'
import type { Workbench } from './workbench'

const tabs = [
  { id: 'date', label: 'Check a delivery date' },
  { id: 'disruption', label: 'Plan for a disruption' },
] as const
type Tab = (typeof tabs)[number]['id']

export function ScenarioPage({ w }: { w: Workbench }) {
  const { readOnly, resources, orders, scenarioAnnouncement, busy, solving } = w
  const [tab, setTab] = useState<Tab>('date')
  const [lastBusy, setLastBusy] = useState<typeof busy>(null)
  // A saved scenario can be replayed from another page: show the tab its result lands on.
  if (busy !== lastBusy) {
    setLastBusy(busy)
    if (busy === 'simulate') setTab('disruption')
  }

  function moveTab(event: KeyboardEvent) {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key]
    const next =
      event.key === 'Home'
        ? tabs[0]
        : event.key === 'End'
          ? tabs[tabs.length - 1]
          : step &&
            tabs[(tabs.findIndex((item) => item.id === tab) + step + tabs.length) % tabs.length]
    if (!next) return
    event.preventDefault()
    setTab(next.id)
    document.getElementById(`lab-tab-${next.id}`)?.focus()
  }

  if (readOnly)
    return (
      <div className="page-heading">
        <div>
          <h1 tabIndex={-1}>Scenario lab</h1>
          <p className="heading-sub">
            Open a saved scenario in Factory data to review its results.
          </p>
        </div>
      </div>
    )
  return (
    <>
      <div className="page-heading lab-heading">
        <div>
          <h1 tabIndex={-1}>Scenario lab</h1>
          <p className="heading-sub">
            See what a new order or a lost machine would do to the plan. This does not change
            factory data.
          </p>
        </div>
      </div>
      <div className="lab-tabs" role="tablist" aria-label="Questions" onKeyDown={moveTab}>
        {tabs.map(({ id, label }) => (
          <button
            key={id}
            id={`lab-tab-${id}`}
            type="button"
            role="tab"
            aria-selected={tab === id}
            aria-controls={`lab-panel-${id}`}
            tabIndex={tab === id ? 0 : -1}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>
      <p className="sr-only" role="status" aria-label="Scenario run status" aria-atomic="true">
        {scenarioAnnouncement}
      </p>
      <div
        id="lab-panel-date"
        role="tabpanel"
        aria-labelledby="lab-tab-date"
        className="lab-panel"
        hidden={tab !== 'date'}
      >
        <OrderPromise
          orders={orders}
          plants={[
            ...new Set(resources.flatMap((resource) => (resource.plant ? [resource.plant] : []))),
          ].sort()}
          disabled={solving !== null}
          dataRevision={w.lastUpdated}
          onSolving={(running) => w.setPageSolve(running ? 'quote' : null)}
        />
      </div>
      <div
        id="lab-panel-disruption"
        role="tabpanel"
        aria-labelledby="lab-tab-disruption"
        className="lab-panel"
        hidden={tab !== 'disruption'}
      >
        <Disruption w={w} />
      </div>
    </>
  )
}

function Disruption({ w }: { w: Workbench }) {
  const {
    demoSeedEnabled,
    resources,
    orders,
    planningStep,
    scenarioName,
    setScenarioName,
    busy,
    solving,
    fieldErrors,
    scenarioFailed,
    scenarioRefusal,
    outageRows,
    setOutageRows,
    orderRows,
    setOrderRows,
    nextScenarioRowKey,
    addOutageButton,
    addOrderButton,
    demand,
    setDemand,
    scenarioProfile,
    setScenarioProfile,
    scenarioSnapshotStale,
    navigateTo,
    simulation,
    resultPlanningStep,
    activeResources,
    scenarioInputs,
    submittedScenarioInputs,
    scenarioIsStale,
    canRunScenario,
    runScenario,
    resetScenarioInputs,
    clearScenarioFieldError,
    errorForScenarioRow,
  } = w
  const [moreOpen, setMoreOpen] = useState(false)
  // What the running search was asked. Empty for a replay started on another page.
  const [asked, setAsked] = useState('')
  const running = busy === 'simulate'

  async function run(saveName?: string) {
    setAsked(describeScenario(scenarioInputs, resources, orders, planningStep).lead)
    await runScenario(saveName)
    setAsked('')
  }

  const outageControls = (row: (typeof outageRows)[number], index: number) => (
    <OutageRow
      key={row.key}
      row={row}
      rows={outageRows}
      index={index}
      resources={activeResources}
      planningStep={planningStep}
      fieldErrors={{
        down_resource_ids: errorForScenarioRow('down_resource_ids', row.key, outageRows[0].key),
        resource_outages: errorForScenarioRow('resource_outages', row.key, outageRows[0].key),
      }}
      onChange={(next, fields) => {
        setOutageRows((rows) => rows.map((item) => (item.key === next.key ? next : item)))
        fields.forEach(clearScenarioFieldError)
      }}
      onRemove={() => {
        setOutageRows((rows) => rows.filter((item) => item.key !== row.key))
        clearScenarioFieldError('down_resource_ids')
        clearScenarioFieldError('resource_outages')
        requestAnimationFrame(() => addOutageButton.current?.focus())
      }}
    />
  )
  const orderControls = (row: OrderDraft, index: number) => ({
    row,
    rows: orderRows,
    index,
    orders,
    planningStep,
    fieldErrors: {
      rush_order_ids: errorForScenarioRow('rush_order_ids', row.key, orderRows[0].key),
      order_overrides: errorForScenarioRow('order_overrides', row.key, orderRows[0].key),
    },
    onChange: (next: OrderDraft, fields: string[]) => {
      setOrderRows((rows) => rows.map((item) => (item.key === next.key ? next : item)))
      fields.forEach(clearScenarioFieldError)
    },
  })

  const optionsInUse =
    outageRows.length -
    1 +
    orderRows.length -
    1 +
    (orderRows[0].override ? 1 : 0) +
    (scenarioProfile === 'balanced' ? 0 : 1)
  // Something under More options stops the run, so it must be visible.
  const optionsNeedAttention =
    outageRows.slice(1).some((row) => {
      const problems = outageProblems(row, outageRows, activeResources, planningStep)
      return (
        problems.missing ||
        problems.conflict ||
        problems.invalidWindow ||
        fieldErrors[`down_resource_ids:${row.key}`] ||
        fieldErrors[`resource_outages:${row.key}`]
      )
    }) ||
    orderRows.some((row, index) => {
      const problems = orderProblems(row, orderRows, orders, planningStep)
      return (
        problems.invalidOverride ||
        fieldErrors[`order_overrides:${row.key}`] ||
        (index > 0 &&
          (problems.missing || problems.conflict || fieldErrors[`rush_order_ids:${row.key}`]))
      )
    })
  const untouched =
    optionsInUse === 0 && !outageRows[0].machine && !orderRows[0].order && demand === 0
  const refusalReason = scenarioRefusal && noPlanReason(scenarioRefusal.message)

  return (
    <>
      <section className="panel" aria-labelledby="disruption-heading">
        <div className="panel-heading">
          <h2 id="disruption-heading">What happens if something changes?</h2>
        </div>
        <div className="disruption-form">
          {outageControls(outageRows[0], 0)}
          <OrderRow {...orderControls(orderRows[0], 0)} />
          <div className="lab-field">
            <div className="lab-label-row">
              <label htmlFor="demand-spike">More demand</label>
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
              aria-valuetext={`${demand}% more demand`}
              className="range-input"
              type="range"
              min="0"
              max="300"
              step="1"
              value={demand}
              onChange={(event) => {
                setDemand(Number(event.target.value))
                clearScenarioFieldError('demand_spike_pct')
              }}
            />
            <p className="field-help" id="demand-spike-help">
              Raises every open order quantity.
            </p>
            {fieldErrors.demand_spike_pct && (
              <p className="field-error" id="demand-spike-error">
                {fieldErrors.demand_spike_pct}
              </p>
            )}
          </div>
          <button
            className="primary-button"
            type="button"
            onClick={() => void run()}
            disabled={!canRunScenario}
          >
            {running ? 'Planning…' : 'Run scenario'}
          </button>
        </div>
        {orders.length === 0 && (
          <div className="scenario-no-data" role="status">
            <b>No schedulable work orders are available.</b>
            <span>
              {demoSeedEnabled
                ? 'Load the synthetic demo data from the Flow board first.'
                : 'Ask your factory data administrator to add schedulable work orders, then refresh the Flow board.'}
            </span>
            <button className="link-button" onClick={() => navigateTo('board')}>
              Go to Flow board
            </button>
          </div>
        )}
        <div className="disruption-more">
          <details
            className="disclosure"
            open={moreOpen || Boolean(optionsNeedAttention)}
            onToggle={(event) => setMoreOpen(event.currentTarget.open)}
          >
            <summary>
              <ChevronRight size={16} aria-hidden="true" /> More options
              {optionsInUse > 0 && ` (${optionsInUse} in use)`}
              {optionsNeedAttention && ': check the values'}
            </summary>
            <div className="disruption-options">
              <div>
                <ObjectiveSelect
                  value={scenarioProfile}
                  onChange={setScenarioProfile}
                  disabled={solving !== null || orders.length === 0}
                />
                <p className="field-help">{goalNotes[scenarioProfile]}</p>
              </div>
              <div>
                <p className="lab-group-title">More machines</p>
                {outageRows.slice(1).map((row, index) => outageControls(row, index + 1))}
                <button
                  className="secondary-button"
                  type="button"
                  ref={addOutageButton}
                  disabled={
                    outageRows.length >= scenarioChangeLimit || activeResources.length === 0
                  }
                  onClick={() => {
                    const key = nextScenarioRowKey()
                    setOutageRows((rows) => [...rows, { ...firstOutage, key }])
                    requestAnimationFrame(() =>
                      document.getElementById('machine-down-' + key)?.focus(),
                    )
                  }}
                >
                  Add another machine
                </button>
                {outageRows.length >= scenarioChangeLimit && (
                  <p className="field-help" role="status">
                    You can enter up to {scenarioChangeLimit} machines.
                  </p>
                )}
              </div>
              <div>
                <p className="lab-group-title">Order changes</p>
                {!orderRows[0].order && (
                  <p className="field-help">
                    Choose a rush order above to set its quantity, due hour or priority yourself.
                  </p>
                )}
                <OrderValues {...orderControls(orderRows[0], 0)} />
                {orderRows.slice(1).map((row, index) => (
                  <div className="lab-order-change" key={row.key}>
                    <OrderRow {...orderControls(row, index + 1)} />
                    <OrderValues {...orderControls(row, index + 1)} />
                    <button
                      className="text-button"
                      type="button"
                      onClick={() => {
                        setOrderRows((rows) => rows.filter((item) => item.key !== row.key))
                        clearScenarioFieldError('rush_order_ids')
                        clearScenarioFieldError('order_overrides')
                        requestAnimationFrame(() => addOrderButton.current?.focus())
                      }}
                    >
                      Remove order {index + 2}
                    </button>
                  </div>
                ))}
                <button
                  className="secondary-button"
                  type="button"
                  ref={addOrderButton}
                  disabled={orderRows.length >= scenarioChangeLimit || orders.length === 0}
                  onClick={() => {
                    const key = nextScenarioRowKey()
                    setOrderRows((rows) => [...rows, { ...firstOrder, key }])
                    requestAnimationFrame(() =>
                      document.getElementById('rush-order-' + key)?.focus(),
                    )
                  }}
                >
                  Add another order
                </button>
                {orderRows.length >= scenarioChangeLimit && (
                  <p className="field-help" role="status">
                    You can enter up to {scenarioChangeLimit} orders.
                  </p>
                )}
              </div>
              <div className="lab-field">
                <label htmlFor="scenario-name">Scenario name</label>
                <input
                  id="scenario-name"
                  className="lab-input"
                  type="text"
                  maxLength={80}
                  autoComplete="off"
                  value={scenarioName}
                  aria-describedby="scenario-name-help"
                  onChange={(event) => setScenarioName(event.target.value)}
                  disabled={solving !== null}
                />
                <p className="field-help" id="scenario-name-help">
                  A saved scenario can be opened and replayed from Factory data.
                </p>
                <button
                  className="secondary-button"
                  type="button"
                  onClick={() => void run(scenarioName.trim())}
                  disabled={!canRunScenario || !scenarioName.trim()}
                >
                  Run and save scenario
                </button>
              </div>
            </div>
          </details>
          <button
            className="text-button"
            type="button"
            onClick={resetScenarioInputs}
            disabled={solving !== null || untouched}
          >
            Reset inputs
          </button>
        </div>
      </section>
      {running && (
        <SolveProgress title={asked ? `${asked}: planning again` : 'Planning the saved scenario'}>
          IndoFlow plans the open orders twice, without and with the change, and compares the two.
        </SolveProgress>
      )}
      {scenarioRefusal && refusalReason && !running ? (
        <ScenarioRefusal
          refusal={scenarioRefusal}
          reason={refusalReason}
          resources={resources}
          orders={orders}
          planningStep={planningStep}
        />
      ) : simulation ? (
        <ScenarioResults
          simulation={simulation}
          submittedInputs={submittedScenarioInputs}
          resources={resources}
          orders={orders}
          planningStep={resultPlanningStep}
          dimmed={running}
          failed={scenarioFailed}
          snapshotStale={scenarioSnapshotStale}
          inputsStale={scenarioIsStale}
        />
      ) : (
        !running && (
          <p className="lab-empty">
            You will see which orders become late, how much later the plan finishes, and the new
            timeline.
          </p>
        )
      )}
    </>
  )
}
