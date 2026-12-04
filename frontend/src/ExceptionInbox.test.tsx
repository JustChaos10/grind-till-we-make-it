import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ExceptionInbox } from './ExceptionInbox'
import { api } from './api'
import type { ExceptionsResponse } from './types'

vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  api: vi.fn(),
}))

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

const response: ExceptionsResponse = {
  total: 3,
  counts_by_kind: { resource_down: 1, quality_hold: 1, late_risk: 1 },
  dataset_type: 'synthetic',
  generated_at: '2026-12-03T00:00:00+00:00',
  items: [
    {
      id: 'resource_down:F-2',
      kind: 'resource_down',
      severity: 'high',
      title: 'F-2 is down',
      detail: 'F-2 at Plant-A (Sintering) is marked down in the resource catalog.',
      subject_id: 'F-2',
      age_hours: null,
      action: { label: 'Review the flow board', target: '#board' },
    },
    {
      id: 'quality_hold:wo-5',
      kind: 'quality_hold',
      severity: 'medium',
      title: 'WO-DEMO-005 is on quality hold',
      detail: 'WO-DEMO-005 at Molding (Plant-A) is on quality hold.',
      subject_id: 'wo-5',
      age_hours: 12.5,
      action: { label: 'Open quality inspections', target: '/admin#admin-floor' },
    },
    {
      id: 'late_risk:wo-9',
      kind: 'late_risk',
      severity: 'low',
      title: 'WO-DEMO-009 is late or at risk',
      detail: 'WO-DEMO-009 at Finishing is flagged LATE_RISK in the work-order data.',
      subject_id: 'wo-9',
      age_hours: 4,
      action: { label: 'Review in the schedule optimizer', target: '#optimizer' },
    },
  ],
}

it('lists exceptions by severity with their actions and filters by kind', async () => {
  vi.mocked(api).mockResolvedValue(response)
  render(<ExceptionInbox canOpenAdmin />)

  const list = await screen.findByRole('list', { name: 'Exceptions needing a decision' })
  const items = within(list).getAllByRole('listitem')
  expect(items.map((item) => within(item).getByRole('heading').textContent)).toEqual([
    'F-2 is down',
    'WO-DEMO-005 is on quality hold',
    'WO-DEMO-009 is late or at risk',
  ])
  expect(items[0]).toHaveTextContent('High severity')
  expect(items[0]).toHaveTextContent('Start time not recorded')
  expect(items[1]).toHaveTextContent('On hold 12.5 h')
  expect(
    screen.getByRole('link', { name: 'Open quality inspections: WO-DEMO-005 is on quality hold' }),
  ).toHaveAttribute('href', '/admin#admin-floor')
  expect(screen.getByText('Synthetic demo data')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Quality hold (1)' }))
  expect(screen.getByRole('button', { name: 'Quality hold (1)' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  expect(within(list).getAllByRole('listitem')).toHaveLength(1)
  expect(screen.getByText('Showing 1 of 3 exceptions')).toBeInTheDocument()
})

it('tells non-administrators who can act on administrator-only items', async () => {
  vi.mocked(api).mockResolvedValue(response)
  render(<ExceptionInbox canOpenAdmin={false} />)
  expect(
    await screen.findByText('Needs a named administrator: open quality inspections'),
  ).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /Open quality inspections/ })).toBeNull()
  expect(
    screen.getByRole('link', { name: 'Review the flow board: F-2 is down' }),
  ).toBeInTheDocument()
})

it('shows the empty state when nothing needs a decision', async () => {
  vi.mocked(api).mockResolvedValue({ ...response, items: [], total: 0, counts_by_kind: {} })
  render(<ExceptionInbox canOpenAdmin />)
  expect(await screen.findByText('Nothing needs a decision right now')).toBeInTheDocument()
})

it('reports a failure and retries', async () => {
  vi.mocked(api).mockRejectedValueOnce(new Error('API unavailable')).mockResolvedValueOnce(response)
  render(<ExceptionInbox canOpenAdmin />)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('API unavailable')
  fireEvent.click(within(alert).getByRole('button', { name: 'Retry loading exceptions' }))
  expect(
    await screen.findByRole('list', { name: 'Exceptions needing a decision' }),
  ).toBeInTheDocument()
  expect(api).toHaveBeenCalledTimes(2)
})
