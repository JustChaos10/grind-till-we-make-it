import {
  Activity,
  AlertTriangle,
  Database,
  Factory,
  FlaskConical,
  GitCompareArrows,
  History,
  Layers3,
  ListChecks,
  Play,
  RefreshCw,
  ShieldCheck,
  X,
  type LucideIcon,
} from 'lucide-react'
import { memo, type ReactNode } from 'react'
import { BoardPage } from './BoardPage'
import { DataDetails } from './DataDetails'
import { ExceptionInbox } from './ExceptionInbox'
import { OptimizerPage } from './OptimizerPage'
import { OrderTrace } from './OrderTrace'
import { ScenarioPage } from './ScenarioPage'
import { WorkspaceSwitcher } from './WorkspaceSwitcher'
import { togglePinGroup } from './appHelpers'
import { useWorkbench, type Page } from './workbench'
import './Shell.css'

/** Navigation order, and what each page needs when there is no data to show yet. */
const pages: { id: Page; label: string; icon: LucideIcon; purpose: string }[] = [
  {
    id: 'board',
    label: 'Flow board',
    icon: Layers3,
    purpose: 'to see open work orders and where they are',
  },
  {
    id: 'inbox',
    label: 'Needs decision',
    icon: ListChecks,
    purpose: 'to see the exceptions that need a decision',
  },
  {
    id: 'optimizer',
    label: 'Schedule optimizer',
    icon: GitCompareArrows,
    purpose: 'to generate a proposed schedule',
  },
  {
    id: 'scenario',
    label: 'Scenario lab',
    icon: FlaskConical,
    purpose: 'to check a delivery date or plan for a disruption',
  },
  {
    id: 'trace',
    label: 'Order trace',
    icon: History,
    purpose: 'to compare a saved plan with production events',
  },
  {
    id: 'data',
    label: 'Factory data',
    icon: Database,
    purpose: 'to inspect orders, saved schedules and definitions',
  },
]

/**
 * A page stays mounted once opened. While it is hidden it keeps its last drawing, so typing on one
 * page does not redraw the others; it catches up in the same update that shows it again.
 * A search that starts or ends is drawn at once, or its elapsed time would run on into the next one.
 */
const PageSlot = memo(
  function PageSlot({
    active,
    children,
  }: {
    active: boolean
    busy: string | null
    children: ReactNode
  }) {
    return <div hidden={!active}>{children}</div>
  },
  (before, after) => !before.active && !after.active && before.busy === after.busy,
)

// The inbox is told when it is hidden and then reads nothing, so it needs no frozen page slot.
const Inbox = memo(ExceptionInbox)

function App() {
  const w = useWorkbench()
  const {
    access,
    hasWorkspaceLinks,
    readOnly,
    demoSeedEnabled,
    datasetLabel,
    hasSyntheticData,
    allSynthetic,
    page,
    visited,
    datasetEpoch,
    pageRoot,
    refreshButton,
    board,
    resources,
    orders,
    heldOrders,
    busy,
    solving,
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
  const activePage = pages.find((item) => item.id === page) ?? pages[0]
  const decisions = board?.needs_decision?.total ?? 0
  const seedButton = (className: string, describedBy: string) => (
    <button
      className={className}
      onClick={() => void seedDemo()}
      disabled={solving !== null || loading || !lastUpdated}
      aria-describedby={describedBy}
    >
      <Play size={16} aria-hidden="true" />
      {busy === 'seed' ? 'Loading demo data…' : 'Load synthetic demo data'}
    </button>
  )

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a
          className="brand"
          href="#board"
          onClick={(event) => {
            event.preventDefault()
            navigateTo('board')
          }}
        >
          <span className="brand-mark">
            <Factory size={19} strokeWidth={2.4} aria-hidden="true" />
          </span>
          <span className="brand-name">
            indo<span>flow</span>
          </span>
        </a>
        <nav className="nav-list" aria-label="Pages">
          {pages.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              className={page === id ? 'nav-item selected' : 'nav-item'}
              aria-current={page === id ? 'page' : undefined}
              aria-label={
                id === 'inbox' && decisions > 0 ? `${label}, ${decisions} open` : undefined
              }
              onClick={() => navigateTo(id)}
            >
              <Icon size={18} aria-hidden="true" />
              <span>{label}</span>
              {id === 'inbox' && decisions > 0 && <span className="nav-badge">{decisions}</span>}
            </button>
          ))}
        </nav>
        <p className="sidebar-note">
          IndoFlow proposes plans. A named administrator releases them.
        </p>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <span className="topbar-page">{activePage.label}</span>
          <span className={hasSyntheticData ? 'data-chip synthetic' : 'data-chip'}>
            {datasetLabel}
          </span>
          <div className="top-actions">
            <span className="updated" role="status">
              {loading
                ? lastUpdated
                  ? 'Refreshing data…'
                  : 'Loading data'
                : refreshFailed && lastUpdated
                  ? 'Refresh failed · previous data'
                  : lastUpdated
                    ? `Loaded ${lastUpdated.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`
                    : 'Not connected'}
            </span>
            <button
              ref={refreshButton}
              className="icon-button"
              onClick={() => void refresh()}
              aria-label="Refresh data"
              title="Refresh data"
            >
              <RefreshCw size={17} className={loading ? 'spin' : ''} aria-hidden="true" />
            </button>
          </div>
        </header>
        <div className="page-content">
          {hasWorkspaceLinks && <WorkspaceSwitcher />}
          {allSynthetic && (page === 'board' || page === 'data') && (
            <p className="demo-note" role="note">
              <b>Synthetic demonstration.</b> Every value is an illustrative assumption, not
              production records or validated machine settings from any company.
            </p>
          )}
          {readOnly && (
            <div className="trust-note">
              <ShieldCheck size={16} aria-hidden="true" />
              {access === 'admin' ? (
                <a href="/admin">Open factory administration</a>
              ) : (
                <span>Read-only reviewer access. Open Factory data to review saved schedules.</span>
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
              <AlertTriangle size={17} aria-hidden="true" />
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

          <div ref={pageRoot} key={datasetEpoch}>
            {!board && loading && (
              <section className="welcome-panel" role="status">
                <h1 tabIndex={-1}>Loading factory data</h1>
                <p>Connecting to IndoFlow and loading the latest data.</p>
              </section>
            )}
            {!board && !loading && (
              <section className="welcome-panel">
                <div className="welcome-icon">
                  <Activity size={24} aria-hidden="true" />
                </div>
                <h1 tabIndex={-1}>
                  {page === 'board' ? 'Connect to the IndoFlow API' : activePage.label}
                </h1>
                <p>Connect to the IndoFlow API {activePage.purpose}.</p>
                <div className="welcome-actions">
                  {demoSeedEnabled && seedButton('primary-button', 'welcome-seed-help')}
                  <button
                    className={demoSeedEnabled ? 'text-button' : 'primary-button'}
                    onClick={() => {
                      refreshButton.current?.focus()
                      void refresh()
                    }}
                  >
                    <RefreshCw size={15} aria-hidden="true" /> Retry API connection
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

            {board && visited.has('board') && (
              <PageSlot active={page === 'board'} busy={busy}>
                <BoardPage w={w} board={board} />
              </PageSlot>
            )}
            {board && visited.has('inbox') && (
              <div hidden={page !== 'inbox'}>
                <Inbox
                  refreshToken={lastUpdated}
                  active={page === 'inbox'}
                  canOpenAdmin={access === null || access === 'admin'}
                />
              </div>
            )}
            {board && visited.has('optimizer') && (
              <PageSlot active={page === 'optimizer'} busy={busy}>
                <OptimizerPage w={w} />
              </PageSlot>
            )}
            {board && visited.has('scenario') && (
              <PageSlot active={page === 'scenario'} busy={busy}>
                <ScenarioPage w={w} />
              </PageSlot>
            )}
            {board && visited.has('trace') && (
              <PageSlot active={page === 'trace'} busy={busy}>
                <OrderTrace
                  orders={orders}
                  heldOrders={heldOrders}
                  active={page === 'trace'}
                  refreshKey={lastUpdated?.getTime()}
                />
              </PageSlot>
            )}
            {board && visited.has('data') && (
              <PageSlot active={page === 'data'} busy={busy}>
                <div className="page-heading">
                  <div>
                    <h1 tabIndex={-1}>Factory data</h1>
                    <p className="heading-sub">
                      Orders, saved schedules and the definitions behind every number.
                    </p>
                  </div>
                  {demoSeedEnabled && seedButton('secondary-button', 'data-seed-help')}
                </div>
                {demoSeedEnabled && (
                  <p className="field-help" id="data-seed-help">
                    Loading the demo data replaces the factory data in the connected database. Use a
                    dedicated local demo database.
                  </p>
                )}
                <DataDetails
                  active={page === 'data'}
                  refreshKey={lastUpdated?.getTime()}
                  resources={resources}
                  orders={orders}
                  onReplay={(id, verify) => void runScenario(undefined, id, verify)}
                  canReplay={!readOnly && !solving && !loading && !refreshFailed}
                  pins={operationPins}
                  freezeWindow={freezeWindow}
                  canEditPins={!readOnly && !solving && !optimizationFailed}
                  onSetFreezeWindow={setFreezeWindow}
                  onTogglePin={(group) =>
                    setOperationPins((current) => togglePinGroup(current, group))
                  }
                  onOpenOptimizer={() => navigateTo('optimizer')}
                />
              </PageSlot>
            )}
          </div>
          <footer className="page-footer">
            Plans are model results for decision support. Scheduling never changes source work
            orders.
          </footer>
        </div>
      </main>
    </div>
  )
}

export default App
