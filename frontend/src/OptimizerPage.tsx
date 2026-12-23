import { Play, RefreshCw } from 'lucide-react'
import { furnaceCycleKey } from './api'
import { atHour, goalNotes, hourNumber, plural } from './format'
import { ObjectiveSelect } from './ObjectiveSelect'
import { OptimizerResults } from './OptimizerResults'
import { SolveProgress } from './ui'
import './Optimizer.css'
import type { Workbench } from './workbench'

/** What the next run will plan, from the loaded factory data. */
function planScope(w: Workbench) {
  const plants = new Set(w.activeResources.map((resource) => resource.plant)).size
  const held = w.board?.orders_on_hold ?? 0
  return {
    size: `${plural(w.orders.length, 'order')} on ${plural(w.activeResources.length, 'machine')}`,
    plants: plural(plants, 'plant'),
    held:
      held > 0
        ? `${plural(held, 'order')} on quality hold ${held === 1 ? 'is' : 'are'} left out.`
        : '',
  }
}

/** Steps and hours the next run must keep. */
function KeptSteps({ w }: { w: Workbench }) {
  const { operationPins, freezeWindow, orders, resources } = w
  const locked = w.solving !== null || w.optimizationFailed
  const orderName = (id: string) => orders.find((order) => order.id === id)?.wo_number ?? id
  const machineName = (id: string) => resources.find((item) => item.id === id)?.name ?? id
  return (
    <>
      {operationPins.length > 0 && (
        <section className="panel kept-steps" aria-labelledby="pins-heading">
          <h2 id="pins-heading">Pinned steps for the next run</h2>
          <ul>
            {operationPins.map((pin) => {
              const cycle = furnaceCycleKey(pin)
              const order = orderName(pin.work_order_id)
              return (
                <li key={pin.id}>
                  <span>
                    <b>{order}</b> {pin.stage} on {machineName(pin.resource_id)}, hour{' '}
                    {hourNumber(pin.start_hour)} to {hourNumber(pin.end_hour)}
                  </span>
                  <button
                    type="button"
                    className="text-button"
                    aria-label={
                      cycle
                        ? `Remove furnace load pin for ${order}`
                        : `Remove pin for ${pin.stage} on ${order}`
                    }
                    disabled={locked}
                    onClick={() =>
                      w.setOperationPins((current) =>
                        current.filter((item) =>
                          cycle === null ? item.id !== pin.id : furnaceCycleKey(item) !== cycle,
                        ),
                      )
                    }
                  >
                    {cycle ? 'Remove furnace load' : 'Remove'}
                  </button>
                </li>
              )
            })}
          </ul>
          <button
            type="button"
            className="text-button"
            disabled={locked}
            onClick={() => w.setOperationPins([])}
          >
            Clear pins
          </button>
        </section>
      )}
      {freezeWindow && (
        <section className="panel kept-steps" aria-labelledby="freeze-heading">
          <h2 id="freeze-heading">Freeze window for the next run</h2>
          <p>
            Steps that start before {atHour(freezeWindow.beforeHour)} keep their machine and time.
          </p>
          <button
            type="button"
            className="text-button"
            disabled={locked}
            onClick={() => w.setFreezeWindow(null)}
          >
            Clear freeze window
          </button>
        </section>
      )}
    </>
  )
}

export function OptimizerPage({ w }: { w: Workbench }) {
  const { readOnly, orders, optimization, busy, solving, optimizationFailed } = w
  const running = busy === 'optimize'
  const scope = planScope(w)
  const progress = (
    <SolveProgress title={`Planning ${scope.size}`}>
      IndoFlow builds the FIFO reference, searches for a plan that fits the goal, then checks both
      against the same rules.
    </SolveProgress>
  )
  return (
    <>
      <div className="page-heading optimizer-heading">
        <div>
          <h1 tabIndex={-1}>Schedule optimizer</h1>
          <p className="heading-sub">
            {orders.length > 0
              ? `${scope.size} in ${scope.plants}. ${scope.held}`
              : 'Compare a proposed plan with a simple first come, first served reference.'}
          </p>
        </div>
        <div className="optimizer-controls">
          <ObjectiveSelect
            value={w.optimizationProfile}
            onChange={w.setOptimizationProfile}
            disabled={readOnly || solving !== null || optimizationFailed || orders.length === 0}
            describedBy="planning-goal-note"
          />
          <button
            className="primary-button"
            onClick={() => void w.optimize()}
            disabled={readOnly || solving !== null || orders.length === 0}
          >
            {running ? (
              <RefreshCw size={16} className="spin" aria-hidden="true" />
            ) : (
              <Play size={16} fill="currentColor" aria-hidden="true" />
            )}
            {running
              ? 'Optimizing…'
              : optimizationFailed
                ? 'Retry optimization'
                : 'Run optimization'}
          </button>
          <p id="planning-goal-note">{goalNotes[w.optimizationProfile]}</p>
        </div>
      </div>
      <KeptSteps w={w} />
      <p className="sr-only" role="status" aria-label="Optimization run status" aria-atomic="true">
        {w.optimizationAnnouncement}
      </p>
      {optimizationFailed && !running && (
        <p className="plan-notice">
          Retry sends the same request again. To use current data instead,{' '}
          <button className="notice-link" onClick={w.startNewOptimization}>
            start a new optimization
          </button>
          .
        </p>
      )}
      {optimization ? (
        <div className="optimizer-outcome" aria-busy={running}>
          <div className="optimizer-results" inert={running}>
            <OptimizerResults w={w} optimization={optimization} />
          </div>
          {running && progress}
        </div>
      ) : running ? (
        <div className="optimizer-start">{progress}</div>
      ) : (
        <section className="panel optimizer-start">
          {orders.length === 0 ? (
            <>
              <h2>No work orders to schedule</h2>
              <p>A plan needs open work orders. The Flow board shows what is loaded.</p>
              <button className="secondary-button" onClick={() => w.navigateTo('board')}>
                Go to Flow board
              </button>
            </>
          ) : readOnly ? (
            <>
              <h2>No plan to show here</h2>
              <p>
                Reviewers and administrators cannot run a plan. Open a saved plan under Factory data
                to review it.
              </p>
            </>
          ) : (
            <>
              <h2>No plan yet</h2>
              <p>Choose a planning goal and run the optimization. IndoFlow then:</p>
              <ol>
                <li>
                  builds a simple reference plan: first come, first served at every stage, called
                  the FIFO reference
                </li>
                <li>searches for a plan that fits the goal you chose</li>
                <li>checks both plans against the same rules and shows what changes</li>
              </ol>
              <p>Nothing is released to the shop floor.</p>
            </>
          )}
        </section>
      )}
    </>
  )
}
