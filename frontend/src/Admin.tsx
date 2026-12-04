import { useState, type ReactNode } from 'react'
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
import './Admin.css'

const ADMIN_GROUPS = [
  {
    id: 'admin-intake',
    title: 'Data intake',
    summary: 'Bring approved factory records in and review rejected rows.',
  },
  {
    id: 'admin-release',
    title: 'Release and verification',
    summary:
      'Check transport capacity, release a plan to ERP or MES, compare plan with actual, export replays.',
  },
  {
    id: 'admin-floor',
    title: 'Shop floor and quality',
    summary:
      'Quality holds, work in progress from receipts, lot splits, cross-plant routes and registered master data.',
  },
  {
    id: 'admin-history',
    title: 'Schedule history',
    summary: 'Retention, archive and permanent expiration of saved schedules.',
  },
] as const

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

export default function Admin() {
  const [batchId, setBatchId] = useState('')
  return (
    <main className="admin-page">
      <header>
        <a href="/">Back to planning</a>
        <h1>Factory administration</h1>
        <p className="admin-intro">
          Changes here affect factory records. Each write shows a preview first, needs your
          confirmation and records your administrator account.
        </p>
        <nav className="admin-nav" aria-label="Administration sections">
          <ul>
            {ADMIN_GROUPS.map((group) => (
              <li key={group.id}>
                <a href={`#${group.id}`}>{group.title}</a>
              </li>
            ))}
          </ul>
        </nav>
      </header>
      <AdminGroup id="admin-intake">
        <ImportForm onBatch={setBatchId} />
        <ImportRejections batchId={batchId} setBatchId={setBatchId} />
      </AdminGroup>
      <AdminGroup id="admin-release">
        <TransportPreview />
        <ScheduleDispatch />
        <ExecutionAdherence />
        <section className="admin-card" aria-labelledby="replay-export-heading">
          <h3 id="replay-export-heading">Export scenario replay</h3>
          <p>
            Download the saved factory inputs and result fingerprints for verification with the
            original solver.
          </p>
          <form action="/api/admin/schedule-replay-bundle" method="get">
            <label>
              Saved scenario ID
              <input name="schedule_id" required maxLength={128} pattern="[A-Za-z0-9_\\-]+" />
            </label>
            <button type="submit">Download replay bundle</button>
          </form>
        </section>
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
    </main>
  )
}
