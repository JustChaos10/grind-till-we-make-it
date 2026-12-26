import { useRef, useState, type FocusEvent, type KeyboardEvent } from 'react'
import { FactoryReadiness } from './FactoryReadiness'
import { ImportHistory } from './ImportHistory'
import { MetricDefinitions } from './MetricDefinitions'
import { SavedSchedule, type PlanActions, type PlanReference } from './SavedSchedule'
import { SavedScheduleList } from './SavedScheduleList'
import type { Operation } from './savedSchedules'
import type { Resource, WorkOrder } from './types'
import { WorkOrderList } from './WorkOrderList'
import './DataDetails.css'

export type OperationPin = Omit<Operation, 'modeled_wait_hours'> & { scheduleId: string }
export type FreezeWindow = { scheduleId: string; beforeHour: number }

const sections = [
  { id: 'orders', label: 'Work orders' },
  { id: 'schedules', label: 'Saved schedules' },
  { id: 'readiness', label: 'Readiness' },
  { id: 'imports', label: 'Imports' },
  { id: 'definitions', label: 'Definitions' },
] as const
type Section = (typeof sections)[number]['id']

export function DataDetails({
  active = true,
  refreshKey,
  resources,
  orders,
  ...actions
}: {
  /** False while another page is shown: nothing loads until this page is opened again. */
  active?: boolean
  /** Changing this value reads the open section again. */
  refreshKey?: number
  resources: Resource[]
  orders: WorkOrder[]
} & PlanActions) {
  const [scheduleId, setScheduleId] = useState(() =>
    new URLSearchParams(window.location.search).get('schedule'),
  )
  const [section, setSection] = useState<Section>(scheduleId ? 'schedules' : 'orders')
  const [visited, setVisited] = useState<ReadonlySet<Section>>(() => new Set([section]))
  const [reference, setReference] = useState<PlanReference | null>(null)
  const tabs = useRef<HTMLDivElement>(null)

  /** The address follows the open plan, so a reload or a copied link shows it again. */
  function openSchedule(id: string | null) {
    setScheduleId(id)
    const query = id === null ? '' : `?schedule=${encodeURIComponent(id)}`
    window.history.replaceState(null, '', `${window.location.pathname}${query}#data`)
  }

  function openSection(next: Section) {
    setSection(next)
    setVisited((current) => new Set([...current, next]))
  }

  function moveTab(event: KeyboardEvent) {
    const last = sections.length - 1
    const index = sections.findIndex((item) => item.id === section)
    const next = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    }[event.key]
    if (next === undefined) return
    event.preventDefault()
    openSection(sections[next].id)
    tabs.current?.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus()
  }

  /** On a phone the tabs scroll sideways: focus alone can leave one half outside the screen. */
  function showTab(event: FocusEvent<HTMLElement>) {
    event.target.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }

  const shared = (id: Section) => ({ active: active && section === id, refreshKey })
  const content = {
    orders: <WorkOrderList {...shared('orders')} />,
    schedules: (
      <>
        <div hidden={scheduleId !== null}>
          <SavedScheduleList
            active={active && section === 'schedules' && scheduleId === null}
            refreshKey={refreshKey}
            reference={reference?.name ?? ''}
            onClearReference={() => setReference(null)}
            onOpen={openSchedule}
          />
        </div>
        {scheduleId !== null && (
          <SavedSchedule
            key={scheduleId}
            id={scheduleId}
            resources={resources}
            orders={orders}
            reference={reference}
            onReference={setReference}
            onOpen={openSchedule}
            onBack={() => {
              openSchedule(null)
              // The opened plan goes away, so focus returns to the section it came from.
              tabs.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus()
            }}
            actions={actions}
          />
        )}
      </>
    ),
    readiness: <FactoryReadiness {...shared('readiness')} />,
    imports: <ImportHistory {...shared('imports')} resources={resources} />,
    definitions: <MetricDefinitions {...shared('definitions')} />,
  }

  return (
    <div className="data-details">
      <div
        ref={tabs}
        className="data-tabs"
        role="tablist"
        aria-label="Factory data sections"
        onKeyDown={moveTab}
        onFocus={showTab}
      >
        {sections.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            role="tab"
            id={`data-tab-${id}`}
            aria-controls={`data-panel-${id}`}
            aria-selected={section === id}
            tabIndex={section === id ? 0 : -1}
            onClick={() => openSection(id)}
          >
            {label}
          </button>
        ))}
      </div>
      {sections.map(({ id }) => (
        <div
          key={id}
          role="tabpanel"
          id={`data-panel-${id}`}
          aria-labelledby={`data-tab-${id}`}
          hidden={section !== id}
        >
          {visited.has(id) && content[id]}
        </div>
      ))}
    </div>
  )
}
