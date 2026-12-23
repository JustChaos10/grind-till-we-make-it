import { useState, type ReactNode } from 'react'
import {
  ArrowLeft,
  ClipboardCheck,
  Factory,
  FileInput,
  History,
  Send,
  type LucideIcon,
} from 'lucide-react'
import { AdminDataset } from './AdminDataset'
import { downloadFile } from './api'
import { Feedback, useAction } from './AdminShared'
import { ImportForm, ImportRejections } from './AdminIntake'
import { ScheduleRetention, ScheduleExpiration, ScheduleArchive } from './AdminHistory'
import { ScheduleDispatch, TransportPreview, ExecutionAdherence } from './AdminRelease'
import {
  QualityInspections,
  ExecutionWip,
  WorkOrderLotSplit,
  WorkOrderTransfers,
  MasterDataChange,
} from './AdminFloor'
import './Shell.css'
import './Admin.css'

const ADMIN_GROUPS = [
  {
    id: 'admin-intake',
    title: 'Data intake',
    icon: FileInput,
    summary: 'Bring approved factory records in and review rejected rows.',
  },
  {
    id: 'admin-release',
    title: 'Release and verification',
    icon: Send,
    summary:
      'Check transport capacity, release a plan to ERP or MES, compare plan with actual, export replays.',
  },
  {
    id: 'admin-floor',
    title: 'Shop floor and quality',
    icon: ClipboardCheck,
    summary:
      'Quality holds, work in progress from receipts, lot splits, cross-plant routes and registered master data.',
  },
  {
    id: 'admin-history',
    title: 'Schedule history',
    icon: History,
    summary: 'Retention, archive and permanent expiration of saved schedules.',
  },
] as const satisfies { id: string; title: string; icon: LucideIcon; summary: string }[]

function AdminGroup({
  id,
  children,
}: {
  id: (typeof ADMIN_GROUPS)[number]['id']
  children: ReactNode
}) {
  const group = ADMIN_GROUPS.find((item) => item.id === id)!
  return (
    <section className="admin-group" aria-labelledby={id}>
      <div className="admin-group-heading">
        <h2 id={id}>{group.title}</h2>
        <p>{group.summary}</p>
      </div>
      <div className="admin-grid">{children}</div>
    </section>
  )
}

function ReplayExport() {
  const action = useAction<string>()
  const [schedule, setSchedule] = useState('')
  return (
    <section className="admin-card" aria-labelledby="replay-export-heading">
      <h3 id="replay-export-heading">Export scenario replay</h3>
      <p>
        Download the saved factory inputs and result fingerprints for verification with the original
        solver.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          const params = new URLSearchParams({ schedule_id: schedule.trim() })
          void action.run(() => downloadFile(`/api/admin/schedule-replay-bundle?${params}`))
        }}
      >
        <fieldset disabled={action.busy}>
          <label>
            Saved scenario ID
            <input
              value={schedule}
              required
              maxLength={128}
              pattern={'[A-Za-z0-9_\\-]+'}
              onChange={(event) => {
                setSchedule(event.target.value)
                action.clear()
              }}
            />
          </label>
          <button type="submit" disabled={!schedule.trim()}>
            Download replay bundle
          </button>
        </fieldset>
      </form>
      <Feedback {...action}>{action.result && <p>Downloaded {action.result}.</p>}</Feedback>
    </section>
  )
}

export default function Admin() {
  const [batchId, setBatchId] = useState('')
  // An import can change where the records come from, so the label is read again after one.
  const [imports, setImports] = useState(0)
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a className="brand" href="/" aria-label="IndoFlow, back to planning">
          <span className="brand-mark">
            <Factory size={19} strokeWidth={2.4} aria-hidden="true" />
          </span>
          <span className="brand-name">
            indo<span>flow</span>
          </span>
        </a>
        <nav className="nav-list" aria-label="Administration sections">
          {ADMIN_GROUPS.map(({ id, title, icon: Icon }) => (
            <a key={id} className="nav-item" href={`#${id}`}>
              <Icon size={18} aria-hidden="true" />
              <span>{title}</span>
            </a>
          ))}
        </nav>
        <p className="sidebar-note">
          IndoFlow proposes plans. A named administrator releases them.
        </p>
      </aside>
      <main className="main-area">
        <header className="topbar admin-topbar">
          <span className="topbar-page">Factory administration</span>
          <AdminDataset refreshKey={imports} />
          <div className="top-actions">
            <a className="secondary-button" href="/">
              <ArrowLeft size={16} aria-hidden="true" />
              Back to planning
            </a>
          </div>
        </header>
        <div className="page-content admin-page">
          <div className="page-heading">
            <div>
              <h1>Factory administration</h1>
              <p className="heading-sub">
                Changes here affect factory records and are saved with your administrator account.
                Read each preview before you confirm.
              </p>
            </div>
          </div>
          <AdminGroup id="admin-intake">
            <ImportForm
              onBatch={(batch) => {
                setBatchId(batch)
                setImports((count) => count + 1)
              }}
            />
            <ImportRejections batchId={batchId} setBatchId={setBatchId} />
          </AdminGroup>
          <AdminGroup id="admin-release">
            <TransportPreview />
            <ScheduleDispatch />
            <ExecutionAdherence />
            <ReplayExport />
          </AdminGroup>
          <AdminGroup id="admin-floor">
            <QualityInspections />
            <ExecutionWip />
            <WorkOrderLotSplit />
            <WorkOrderTransfers />
            <MasterDataChange />
          </AdminGroup>
          <AdminGroup id="admin-history">
            <ScheduleRetention />
            <ScheduleArchive />
            <ScheduleExpiration />
          </AdminGroup>
        </div>
      </main>
    </div>
  )
}
