import { Activity, ArrowRight, ShieldCheck, GitBranch, Zap } from 'lucide-react'
import { OrderPromise } from './OrderPromise'
import { OrderRow, OutageRow } from './ScenarioChanges'
import { firstOrder, firstOutage, scenarioChangeLimit } from './scenarioDrafts'
import { ObjectiveSelect } from './ObjectiveSelect'
import { ScenarioResults } from './ScenarioResults'
import './Scenario.css'
import type { Workbench } from './workbench'

export function ScenarioPage({ w }: { w: Workbench }) {
  const {
    readOnly,
    demoSeedEnabled,
    destinationHeading,
    resources,
    orders,
    planningStep,
    scenarioName,
    setScenarioName,
    scenarioAnnouncement,
    busy,
    fieldErrors,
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
    scenarioProfile,
    setScenarioProfile,
    scenarioSnapshotStale,
    navigateTo,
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
    canRunScenario,
    runScenario,
    resetScenarioInputs,
    clearScenarioFieldError,
    errorForScenarioRow,
  } = w
  return readOnly ? (
    <div className="page-heading">
      <div>
        <h1 ref={destinationHeading} tabIndex={-1}>
          Scenario lab
        </h1>
        <p className="heading-sub">Open a saved scenario in Data details to review its results.</p>
      </div>
    </div>
  ) : (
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
      <OrderPromise
        skus={[...new Set(orders.map((order) => order.sku_code))].sort()}
        plants={[
          ...new Set(resources.flatMap((resource) => (resource.plant ? [resource.plant] : []))),
        ].sort()}
      />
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
          ))}
          <button
            className="secondary-button scenario-add-change"
            type="button"
            ref={addOutageButton}
            disabled={outageRows.length >= scenarioChangeLimit || activeResources.length === 0}
            onClick={() => {
              const key = nextScenarioRow.current++
              setOutageRows((rows) => [...rows, { ...firstOutage, key }])
              requestAnimationFrame(() => document.getElementById('machine-down-' + key)?.focus())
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
                rush_order_ids: errorForScenarioRow('rush_order_ids', row.key, orderRows[0].key),
                order_overrides: errorForScenarioRow('order_overrides', row.key, orderRows[0].key),
              }}
              onChange={(next, fields) => {
                setOrderRows((rows) => rows.map((item) => (item.key === next.key ? next : item)))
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
              requestAnimationFrame(() => document.getElementById('rush-order-' + key)?.focus())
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
                    .map(([count, label]) => count + ' ' + label + (count === 1 ? '' : 's')),
                  demand ? `${demand}% higher volume` : 'baseline demand',
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </small>
            </div>
          </div>
          <p className="field-help" id="demand-spike-help">
            Demand scales scenario quantities by 1 + the selected percentage. It does not add
            forecast orders.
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
          <p className="sr-only" role="status" aria-label="Scenario run status" aria-atomic="true">
            {scenarioAnnouncement}
          </p>
        </section>
        <section className="scenario-results">
          {simulation ? (
            <ScenarioResults
              simulation={simulation}
              submittedScenarioInputs={submittedScenarioInputs}
              resources={resources}
              resultPlanningStep={resultPlanningStep}
              describeResources={describeResources}
              describeOrders={describeOrders}
              scenarioFailed={scenarioFailed}
              scenarioSnapshotStale={scenarioSnapshotStale}
              scenarioIsStale={scenarioIsStale}
            />
          ) : (
            <div className="scenario-placeholder panel">
              <span className="placeholder-orbit">
                <GitBranch size={23} />
              </span>
              <h2>Choose a disruption to model</h2>
              <p>
                Select an outage, rush order, or demand change, then run the API simulation to
                review its modeled effect on late orders, WIP, and throughput.
              </p>
            </div>
          )}
        </section>
      </div>
    </>
  )
}
