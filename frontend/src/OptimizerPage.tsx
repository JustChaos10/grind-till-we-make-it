import { GitCompareArrows, Play, RefreshCw } from 'lucide-react'
import { fmt, furnaceCycleKey } from './api'
import { ObjectiveCompare } from './ObjectiveCompare'
import { ObjectiveSelect } from './ObjectiveSelect'
import { OptimizerResults } from './OptimizerResults'
import './Optimizer.css'
import type { Workbench } from './workbench'

export function OptimizerPage({ w }: { w: Workbench }) {
  const {
    readOnly,
    datasetLabel,
    destinationHeading,
    orders,
    optimization,
    optimizationAnnouncement,
    busy,
    optimizationFailed,
    setOptimizationFailed,
    optimizationProfile,
    setOptimizationProfile,
    operationPins,
    setOperationPins,
    setTimelinePinStatus,
    freezeWindow,
    setFreezeWindow,
    optimizationSnapshotStale,
    scheduleTab,
    setScheduleTab,
    focusWorkOrderRequest,
    setFocusWorkOrderRequest,
    navigateTo,
    pendingOptimizationKey,
    pendingOptimizationRevision,
    shownOperations,
    maxHour,
    timelinePinAction,
    optimizationChanges,
    optimizedProvenance,
    sameObjectivePlans,
    optimize,
  } = w
  return (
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
      {!readOnly && <ObjectiveCompare disabled={busy !== null || orders.length === 0} />}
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
                          cycle === null ? item.id !== pin.id : furnaceCycleKey(item) !== cycle,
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
          <p>Preserve operations starting before model hour {fmt(freezeWindow.beforeHour)}.</p>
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
      <p className="sr-only" role="status" aria-label="Optimization run status" aria-atomic="true">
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
                Work orders are needed before the model can run. Review the Flow board to get
                started.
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
                <button className="primary-button" onClick={optimize} disabled={busy !== null}>
                  <Play size={15} fill="currentColor" />
                  {busy === 'optimize' ? 'Running…' : 'Optimize now'}
                </button>
              )}
            </>
          )}
        </div>
      ) : (
        <OptimizerResults
          optimization={optimization}
          datasetLabel={datasetLabel}
          canDecide={!readOnly}
          optimizationFailed={optimizationFailed}
          optimizationSnapshotStale={optimizationSnapshotStale}
          optimizationProfile={optimizationProfile}
          optimizedProvenance={optimizedProvenance}
          optimizationChanges={optimizationChanges}
          sameObjectivePlans={sameObjectivePlans}
          scheduleTab={scheduleTab}
          onScheduleTab={(tab) => {
            setScheduleTab(tab)
            setTimelinePinStatus('')
          }}
          shownOperations={shownOperations}
          maxHour={maxHour}
          focusWorkOrderRequest={focusWorkOrderRequest}
          onFocusWorkOrder={(order) => {
            setScheduleTab('optimized')
            setFocusWorkOrderRequest((previous) => ({
              order,
              sequence: (previous?.sequence ?? 0) + 1,
            }))
          }}
          pinAction={timelinePinAction}
        />
      )}
    </>
  )
}
