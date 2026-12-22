import {
  Activity,
  AlertTriangle,
  Factory,
  GitCompareArrows,
  History,
  Layers3,
  Play,
  RefreshCw,
  ShieldCheck,
  GitBranch,
  ListChecks,
  X,
} from 'lucide-react'
import { DataDetails } from './DataDetails'
import { WorkspaceSwitcher } from './WorkspaceSwitcher'
import { ExceptionInbox } from './ExceptionInbox'
import { OrderTrace } from './OrderTrace'
import { togglePinGroup } from './appHelpers'
export { Gantt } from './Gantt'
import { useWorkbench } from './workbench'
import { BoardPage } from './BoardPage'
import { OptimizerPage } from './OptimizerPage'
import { ScenarioPage } from './ScenarioPage'

function App() {
  const w = useWorkbench()
  const {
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
    busy,
    error,
    setError,
    loading,
    refreshFailed,
    optimizationFailed,
    operationPins,
    setOperationPins,
    freezeWindow,
    setFreezeWindow,
    lastUpdated,
    navigateTo,
    refresh,
    seedDemo,
    runScenario,
  } = w
  const activePageLabel =
    page === 'board'
      ? 'Flow board'
      : page === 'inbox'
        ? 'Needs decision'
        : page === 'optimizer'
          ? 'Schedule optimizer'
          : page === 'trace'
            ? 'Order trace'
            : 'Scenario lab'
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
            className={page === 'inbox' ? 'nav-item selected' : 'nav-item'}
            aria-current={page === 'inbox' ? 'page' : undefined}
            onClick={() => navigateTo('inbox')}
          >
            <ListChecks size={17} />
            <span>Needs decision</span>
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
          <button
            className={page === 'trace' ? 'nav-item selected' : 'nav-item'}
            aria-current={page === 'trace' ? 'page' : undefined}
            onClick={() => navigateTo('trace')}
          >
            <History size={17} />
            <span>Order trace</span>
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
          {factoryMetadata?.dataset_type === 'synthetic' &&
            factoryMetadata.dataset_profile === 'compact' && (
              <aside className="demo-assumption-note" role="note">
                <b>Synthetic MIM-style demonstration</b>
                <span>
                  Work orders, alloy recipes, processing times, capacities, due dates and outages
                  are illustrative assumptions. They are not Indo MIM production records or
                  validated machine settings.
                </span>
              </aside>
            )}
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
                    : page === 'inbox'
                      ? 'Needs decision'
                      : page === 'trace'
                        ? 'Order trace'
                        : 'Connect to the IndoFlow API'}
              </h1>
              <p className="welcome-copy">
                {page === 'optimizer'
                  ? 'Connect to the IndoFlow API and load factory data to generate a proposed schedule.'
                  : page === 'scenario'
                    ? 'Connect to the IndoFlow API and load factory data to explore operational what-if scenarios.'
                    : page === 'inbox'
                      ? 'Connect to the IndoFlow API to see the exceptions that need a decision.'
                      : page === 'trace'
                        ? 'Connect to the IndoFlow API to compare saved plans with production events.'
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

          {board && page === 'board' && <BoardPage w={w} board={board} />}
          {board && page === 'trace' && (
            <OrderTrace orders={orders} headingRef={destinationHeading} />
          )}

          {board && page === 'inbox' && (
            <ExceptionInbox
              headingRef={destinationHeading}
              refreshToken={lastUpdated}
              canOpenAdmin={access === null || access === 'admin'}
            />
          )}

          {board && page === 'optimizer' && <OptimizerPage w={w} />}
          {board && page === 'scenario' && <ScenarioPage w={w} />}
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

export default App
