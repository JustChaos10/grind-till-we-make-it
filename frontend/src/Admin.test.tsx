import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Admin from './Admin'
import { api, downloadFile } from './api'

vi.mock('./api', () => ({ api: vi.fn(), downloadFile: vi.fn() }))
// The label reads the API on its own; these tests script the answers to each form in order.
vi.mock('./AdminDataset', () => ({ AdminDataset: () => null }))

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('requires a fresh preview and confirmation before updating registered master data', async () => {
  const request = vi.mocked(api)
  const before = { cycle_times_mins: { Finishing: 1 } }
  const after = { cycle_times_mins: { Finishing: 2 } }
  request
    .mockResolvedValueOnce({ applied: false, preview_token: 'first', before, after })
    .mockResolvedValueOnce({ applied: false, preview_token: 'second', before, after })
    .mockResolvedValueOnce({ applied: true, actor_id: 'alice', change_id: 42, before, after })
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Registered SKU'), { target: { value: 'SKU-7' } })
  fireEvent.change(screen.getByLabelText('Route stages in order, separated by commas'), {
    target: { value: 'Finishing' },
  })
  fireEvent.change(screen.getByLabelText('Cycle times in minutes (JSON object)'), {
    target: { value: '{"Finishing":2}' },
  })
  const reason = screen.getByLabelText('Master data change reason')
  fireEvent.change(reason, { target: { value: 'First reason' } })
  const preview = screen.getByRole('button', { name: 'Preview master data change' })
  fireEvent.click(preview)
  await screen.findByText('Master data preview ready.')
  expect(screen.getByRole('button', { name: 'Apply master data change' })).toBeDisabled()
  fireEvent.change(reason, { target: { value: 'Revised process sheet' } })
  expect(screen.queryByRole('button', { name: 'Apply master data change' })).toBeNull()
  fireEvent.click(preview)
  await screen.findByText('Master data preview ready.')
  fireEvent.click(screen.getByRole('checkbox', { name: 'Confirm this master data change' }))
  fireEvent.click(screen.getByRole('button', { name: 'Apply master data change' }))
  await screen.findByText('Master data updated by alice. Change #42.')
  const [path, options] = request.mock.lastCall!
  expect(path).toBe('/api/admin/master-data-change')
  expect(JSON.parse(String(options?.body))).toMatchObject({
    sku_code: 'SKU-7',
    process_route: ['Finishing'],
    cycle_times_mins: { Finishing: 2 },
    reason: 'Revised process sheet',
    preview_token: 'second',
  })
})

it('checks the fleet and docks for a saved schedule and clears stale results', async () => {
  const request = vi.mocked(api)
  request
    .mockResolvedValueOnce({
      status: 'feasible',
      detail: null,
      model_hour_zero: '2026-12-03T14:00:00Z',
      transfer_count: 1,
      trips: [
        {
          work_order_id: 'wo-3',
          work_order_number: 'LOT-3',
          stage: 'Sintering',
          origin: 'A',
          destination: 'B',
          load_start_hour: 1,
          depart_hour: 1.25,
          arrive_hour: 2.75,
          unload_end_hour: 3,
          fleet: { name: 'Shared fleet', home_plant: 'A', start_hour: 1, return_hour: 3.5 },
        },
      ],
    })
    .mockResolvedValueOnce({
      status: 'infeasible',
      detail: 'Two trips compete for one dock.',
      transfer_count: 2,
      trips: [],
    })
  render(<Admin />)
  const schedule = screen.getByRole('textbox', { name: 'Transport schedule ID' })
  const check = screen.getByRole('button', { name: 'Check transport capacity' })
  expect(check).toBeDisabled()
  fireEvent.change(schedule, { target: { value: 'saved-plan_1' } })
  fireEvent.click(check)
  await screen.findByText('LOT-3 before Sintering')
  expect(screen.getByText(/Arrive 2.75/)).toBeVisible()
  expect(screen.getByText(/Shared fleet from A · Reserved 1 to 3.5/)).toBeVisible()
  expect(request).toHaveBeenCalledWith('/api/admin/transport-preview?schedule_id=saved-plan_1', {
    method: 'POST',
  })
  fireEvent.change(schedule, { target: { value: 'different' } })
  expect(screen.queryByText('LOT-3 before Sintering')).not.toBeInTheDocument()
  fireEvent.click(check)
  await screen.findByText('Two trips compete for one dock.')
})

it('requires a fresh ERP preview and confirmation, then opens the applied batch report', async () => {
  const request = vi.mocked(api)
  request
    .mockResolvedValueOnce({
      accepted: 2,
      created: 2,
      rejected: 1,
      rejected_rows: [{ row: 4, work_order_id: 'BAD-4', errors: ['unknown SKU; check sku_code'] }],
    })
    .mockResolvedValueOnce({ created: 2, rejected: 1 })
    .mockResolvedValueOnce({ batch_id: 'erp-batch', created: 2, rejected: 1 })
    .mockResolvedValueOnce({
      total: 1,
      items: [{ row: 4, work_order_id: 'BAD-4', errors: ['unknown SKU'] }],
    })
  render(<Admin />)
  const file = new File(['order_id\nA'], 'orders.csv', { type: 'text/csv' })
  expect(
    screen.getByText(/Preview checks this CSV against the current factory data and saves nothing/),
  ).toBeVisible()
  expect(screen.getByRole('link', { name: 'Download header-only CSV template' })).toHaveAttribute(
    'href',
    '/erp-import-template.csv',
  )
  fireEvent.change(screen.getByLabelText('Source file'), { target: { files: [file] } })
  const timestamp = screen.getByRole('textbox', { name: /source timestamp/i })
  fireEvent.change(timestamp, { target: { value: '2026-01-02T08:00:00Z' } })
  const approve = screen.getByRole('checkbox', { name: 'Apply this import to the factory' })
  const apply = screen.getByRole('button', { name: 'Apply import' })
  expect(approve).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Preview import' }))
  await screen.findByText(/Preview ready/)
  expect(screen.getByText(/CSV row 4 \(BAD-4\): unknown SKU; check sku_code/)).toBeVisible()
  fireEvent.click(approve)
  expect(apply).toBeEnabled()
  fireEvent.change(timestamp, { target: { value: '2026-01-02T09:00:00Z' } })
  expect(apply).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Preview import' }))
  await screen.findByText(/Preview ready/)
  fireEvent.click(approve)
  fireEvent.click(apply)
  await screen.findByText(/Import complete/)
  expect(request.mock.calls[2]?.[0]).toBe('/api/import/erp-csv')
  expect(new Headers(request.mock.calls[2]?.[1]?.headers).get('X-Source-Timestamp')).toBe(
    '2026-01-02T09:00:00Z',
  )
  expect(screen.getByLabelText('Import batch ID')).toHaveValue('erp-batch')
  fireEvent.click(screen.getByRole('button', { name: 'Review rejected rows' }))
  await screen.findByText('1 rejected row in batch erp-batch.')
  expect(screen.getByText('Row 4 (BAD-4): unknown SKU')).toBeVisible()
  expect(request.mock.calls[3]?.[0]).toBe(
    '/api/import/batches/erp-batch/rejections?offset=0&limit=50',
  )
})

it('requires a positive retention preview and clears confirmation when the cutoff changes', async () => {
  const request = vi.mocked(api)
  request.mockResolvedValue({ items: [{ id: 'saved-one' }], has_more: false })
  render(<Admin />)
  const cutoff = screen.getByLabelText('Cutoff with UTC offset')
  const preview = screen.getByRole('button', { name: 'Preview archive by creation date' })
  const approve = screen.getByRole('checkbox', { name: /Archive an eligible batch/ })
  const apply = screen.getByRole('button', { name: 'Archive eligible batch' })
  fireEvent.change(cutoff, { target: { value: '2026-02-01T00:00:00Z' } })
  fireEvent.click(preview)
  await screen.findByText('1 schedule found in this batch.')
  fireEvent.click(approve)
  expect(apply).toBeEnabled()
  fireEvent.change(cutoff, { target: { value: '2026-02-02T00:00:00Z' } })
  expect(apply).toBeDisabled()
  fireEvent.click(preview)
  await screen.findByText('1 schedule found in this batch.')
  fireEvent.click(approve)
  fireEvent.click(apply)
  await screen.findByText('1 schedule archived in this batch.')
  expect(request.mock.calls[2]?.[1]?.body).toBe(
    JSON.stringify({ created_through: '2026-02-02T00:00:00Z', apply: true, limit: 50 }),
  )
})

it('deletes only the batch the administrator previewed and confirmed', async () => {
  const request = vi.mocked(api)
  request
    .mockResolvedValueOnce({ items: [{ id: 'archived-schedule' }], preview_token: 'preview-hash' })
    .mockResolvedValueOnce({ items: [{ id: 'archived-schedule' }], applied: true })
  render(<Admin />)
  const cutoff = '2025-01-01T00:00:00Z'
  fireEvent.change(screen.getByLabelText('Archive cutoff with UTC offset'), {
    target: { value: cutoff },
  })
  const confirm = screen.getByRole('checkbox', { name: /confirm permanent deletion/ })
  const apply = screen.getByRole('button', { name: 'Permanently delete previewed schedules' })
  expect(confirm).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Preview permanent deletion' }))
  await screen.findByText('1 schedule eligible for deletion.')
  expect(apply).toBeDisabled()
  fireEvent.click(confirm)
  fireEvent.click(apply)
  await screen.findByText('1 schedule permanently deleted.')
  expect(request.mock.calls[1]?.[1]?.body).toBe(
    JSON.stringify({ archived_through: cutoff, preview_token: 'preview-hash' }),
  )
  expect(apply).toBeDisabled()
})

it('records an inspection and approves the passing result for the current hold', async () => {
  const request = vi.mocked(api)
  const item = {
    inspection_id: 'inspection-01',
    reference: 'QA-481',
    actor_id: 'quality-admin',
    passed: true,
    release_batch_id: null,
  }
  const hold = {
    wo_number: 'WO-01',
    stage: 'Quality Inspection',
    status: 'Quality Hold',
    can_inspect: true,
    release_codes: ['ACCEPTED'],
    releasable_inspection_id: null,
    items: [],
  }
  request
    .mockResolvedValueOnce(hold)
    .mockResolvedValueOnce(item)
    .mockResolvedValueOnce({ ...hold, releasable_inspection_id: item.inspection_id, items: [item] })
    .mockResolvedValueOnce({ batch_id: 'release-01' })
    .mockResolvedValueOnce({
      ...hold,
      can_inspect: false,
      status: 'Completed',
      items: [{ ...item, release_batch_id: 'release-01' }],
    })
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Work order number'), { target: { value: 'WO-01' } })
  fireEvent.click(screen.getByRole('button', { name: 'Find work order' }))
  fireEvent.change(await screen.findByLabelText('Inspection reference'), {
    target: { value: 'QA-481' },
  })
  fireEvent.change(screen.getByLabelText('Result'), { target: { value: 'pass' } })
  expect(screen.queryByRole('button', { name: 'Approve quality release' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Record inspection' }))
  fireEvent.change(await screen.findByLabelText('Release code'), {
    target: { value: 'ACCEPTED' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Approve quality release' }))
  await screen.findByText('QA-481 · Pass · quality-admin · Released')
  expect(request.mock.calls[1]?.[1]?.body).toBe(
    JSON.stringify({ wo_number: 'WO-01', reference: 'QA-481', passed: true }),
  )
  expect(request.mock.calls[3]?.[0]).toBe('/api/admin/quality/releases')
  expect(request.mock.calls[3]?.[1]?.body).toBe(
    JSON.stringify({ inspection_id: 'inspection-01', code: 'ACCEPTED' }),
  )
})

it('shows the approved destination and records a quality transfer arrival', async () => {
  const request = vi.mocked(api)
  const arrivedAt = '2026-12-03T09:00:00-06:00'
  const releasedAt = '2026-12-03T14:00:00Z'
  const item = {
    inspection_id: 'inspection-01',
    reference: 'QA-481',
    actor_id: 'quality-admin',
    passed: true,
    release_batch_id: 'release-01',
    released_at: releasedAt,
    transfer: {
      origin_plant: 'Factory A',
      destination_plant: 'Factory B',
      destination_stage: 'Site: PACK',
      receipt: null,
    },
  }
  const pending = {
    wo_number: 'WO-01',
    stage: 'Quality Inspection',
    status: 'QUALITY_HOLD',
    can_inspect: false,
    release_codes: [],
    releasable_inspection_id: null,
    items: [item],
  }
  request
    .mockResolvedValueOnce(pending)
    .mockRejectedValueOnce(new Error('Arrival must follow approval'))
    .mockResolvedValueOnce({})
    .mockResolvedValueOnce({
      ...pending,
      stage: 'Site: PACK',
      status: 'QUEUED',
      items: [
        {
          ...item,
          transfer: {
            ...item.transfer,
            receipt: {
              reference: 'Delivery 01',
              arrived_at: '2026-12-03T15:00:00Z',
              actor_id: 'receiving-admin',
            },
          },
        },
      ],
    })
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Work order number'), { target: { value: 'WO-01' } })
  fireEvent.click(screen.getByRole('button', { name: 'Find work order' }))
  await screen.findByText(/remains on hold until arrival at Factory B/)
  expect(screen.queryByRole('button', { name: 'Approve quality release' })).toBeNull()
  const arrival = screen.getByLabelText('Arrival time with UTC offset')
  const submit = screen.getByRole('button', { name: 'Confirm transfer arrival' })
  expect(submit).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Arrival reference'), { target: { value: 'Delivery 01' } })
  fireEvent.change(arrival, { target: { value: arrivedAt } })
  fireEvent.click(submit)
  await screen.findByText('Arrival must follow approval')
  expect(arrival).toHaveValue(arrivedAt)
  fireEvent.click(submit)
  await screen.findByText('WO-01 · Site: PACK · Queued')
  expect(screen.queryByRole('button', { name: 'Confirm transfer arrival' })).toBeNull()
  expect(screen.getByRole('list', { name: 'Recent inspections' })).toHaveTextContent(
    /Received at Factory B.*Delivery 01.*receiving-admin/,
  )
  expect(request.mock.calls[2]?.[0]).toBe('/api/admin/quality/transfer-receipts')
  expect(request.mock.calls[2]?.[1]?.body).toBe(
    JSON.stringify({
      inspection_id: 'inspection-01',
      destination_plant: 'Factory B',
      reference: 'Delivery 01',
      arrived_at: arrivedAt,
    }),
  )
})

it('requires confirmation for the current release and pages through its execution receipts', async () => {
  const request = vi.mocked(api)
  const release = { id: 7, source: 'factory-mes', operation_count: 2 }
  const occurredAt = '2026-12-03T14:00:00Z'
  request
    .mockResolvedValueOnce(release)
    .mockResolvedValueOnce({
      ...release,
      events: [{ id: 12, operation_id: 'op-2', status: 'IN_PROGRESS', occurred_at: occurredAt }],
      next_after_id: 12,
      has_more: true,
    })
    .mockResolvedValueOnce({ ...release, events: [], next_after_id: 12, has_more: false })
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Optimized schedule ID'), { target: { value: 'plan-1' } })
  const origin = screen.getByLabelText('Planning start with time zone')
  const confirm = screen.getByRole('checkbox', { name: /Confirm release/ })
  const submit = screen.getByRole('button', { name: 'Release schedule' })
  fireEvent.change(origin, { target: { value: '2026-12-03T08:00:00-06:00' } })
  fireEvent.click(confirm)
  expect(submit).toBeEnabled()
  fireEvent.change(origin, { target: { value: '2026-12-03T14:00:00Z' } })
  expect(submit).toBeDisabled()
  fireEvent.click(confirm)
  fireEvent.click(submit)
  await screen.findByText(/Release 7 contains 2 operations/)
  expect(request.mock.calls[0]?.[0]).toBe('/api/admin/schedule-dispatch')
  expect(request.mock.calls[0]?.[1]?.body).toBe(
    JSON.stringify({ schedule_version_id: 'plan-1', planning_origin: '2026-12-03T14:00:00Z' }),
  )
  fireEvent.click(screen.getByRole('button', { name: 'Load execution updates' }))
  await screen.findByRole('list', { name: 'Execution updates' })
  fireEvent.click(screen.getByRole('button', { name: 'Next execution updates' }))
  await screen.findByText('No execution updates on this page.')
  expect(request.mock.calls[2]?.[0]).toBe(
    '/api/admin/schedule-dispatch?schedule_version_id=plan-1&after_id=12',
  )
})

it('applies only the current lot split preview and displays the administrator', async () => {
  const request = vi.mocked(api)
  const plan = {
    source_order_number: 'WO-NEW',
    quantity: 12,
    previous_lots: [{ wo_number: 'WO-NEW', quantity: 12 }],
    replacement_lots: [
      { wo_number: 'LOT-A', quantity: 7 },
      { wo_number: 'LOT-B', quantity: 5 },
    ],
    preview_token: 'preview-new',
  }
  request
    .mockResolvedValueOnce({ ...plan, source_order_number: 'WO-OLD', preview_token: 'preview-old' })
    .mockResolvedValueOnce(plan)
    .mockResolvedValueOnce({ ...plan, actor_id: 'named-admin' })
  render(<Admin />)
  const number = screen.getByLabelText('Source work order number')
  const preview = screen.getByRole('button', { name: 'Preview lot split' })
  fireEvent.change(number, { target: { value: 'WO-OLD' } })
  fireEvent.click(preview)
  await screen.findByRole('button', { name: 'Apply lot split' })
  fireEvent.change(number, { target: { value: 'WO-NEW' } })
  expect(screen.queryByRole('button', { name: 'Apply lot split' })).toBeNull()
  fireEvent.click(preview)
  fireEvent.click(await screen.findByRole('button', { name: 'Apply lot split' }))
  await screen.findByText('Applied by named-admin.')
  expect(request.mock.calls[2]?.[1]?.body).toBe(
    JSON.stringify({ wo_number: 'WO-NEW', preview_token: 'preview-new' }),
  )
  expect(screen.getByText('LOT-B (5 units)')).toBeInTheDocument()
})

it('asks for the in-process quantity before previewing an in-progress lot split', async () => {
  const request = vi.mocked(api)
  const asked = {
    kind: 'in_process',
    source_order_number: 'IP-1',
    quantity: 105,
    current_stage: 'Molding',
    retained_lock: { resource_id: 'M-1', locked_until_hour: 6 },
    requires_in_process_quantity: true,
    in_process_quantity_max: 104,
  }
  const plan = {
    ...asked,
    requires_in_process_quantity: undefined,
    in_process_quantity: 30,
    in_process_lot: 'IP-1~a-001',
    previous_lots: [{ wo_number: 'IP-1', quantity: 105 }],
    replacement_lots: [
      { wo_number: 'IP-1~a-001', quantity: 30, status: 'IN_PROGRESS', keeps_lock: true },
      { wo_number: 'IP-1~a-002', quantity: 75, status: 'QUEUED', keeps_lock: false },
    ],
    preview_token: 'preview-ip',
  }
  request
    .mockResolvedValueOnce(asked)
    .mockResolvedValueOnce(plan)
    .mockResolvedValueOnce({ ...plan, actor_id: 'named-admin' })
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Source work order number'), { target: { value: 'IP-1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview lot split' }))
  const quantity = await screen.findByLabelText('In-process quantity')
  expect(screen.getByText(/in progress at Molding on M-1 until hour 6/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Apply lot split' })).toBeNull()
  const preview = screen.getByRole('button', { name: 'Preview lot split' })
  fireEvent.change(quantity, { target: { value: '105' } })
  expect(preview).toBeDisabled()
  fireEvent.change(quantity, { target: { value: '30' } })
  fireEvent.click(preview)
  expect(
    await screen.findByText('IP-1~a-001 (30 units) - in process, keeps the lock on M-1'),
  ).toBeInTheDocument()
  expect(screen.getByText('IP-1~a-002 (75 units) - queued')).toBeInTheDocument()
  expect(request.mock.calls[1]?.[1]?.body).toBe(
    JSON.stringify({ wo_number: 'IP-1', in_process_quantity: 30 }),
  )
  fireEvent.click(screen.getByRole('button', { name: 'Apply lot split' }))
  await screen.findByText('Applied by named-admin.')
  expect(request.mock.calls[2]?.[1]?.body).toBe(
    JSON.stringify({ wo_number: 'IP-1', preview_token: 'preview-ip', in_process_quantity: 30 }),
  )
})

it('previews and confirms the current queued order transfer', async () => {
  const request = vi.mocked(api)
  const route = {
    wo_number: 'WO-ROUTE',
    plant: 'Plant A',
    remaining_route: ['Debinding', 'Sintering'],
    plants: ['Plant A', 'Plant B'],
    current_transfers: {},
  }
  const proposed = {
    ...route,
    proposed_transfers: {
      Sintering: { plant: 'Plant B', hours: 1.5, loading_minutes: 20, unloading_minutes: 10 },
    },
    preview_token: 'route-preview',
  }
  request
    .mockResolvedValueOnce(route)
    .mockResolvedValueOnce(proposed)
    .mockResolvedValueOnce({
      ...proposed,
      actor_id: 'named-admin',
    })
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Transfer work order number'), {
    target: { value: 'WO-ROUTE' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Load route' }))
  fireEvent.change(await screen.findByLabelText('Destination for Sintering'), {
    target: { value: 'Plant B' },
  })
  fireEvent.change(screen.getByLabelText('Transfer hours before Sintering'), {
    target: { value: '1.5' },
  })
  fireEvent.change(screen.getByLabelText('Loading minutes before Sintering (optional)'), {
    target: { value: '20' },
  })
  fireEvent.change(screen.getByLabelText('Unloading minutes before Sintering (optional)'), {
    target: { value: '10' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Preview route' }))
  await screen.findByText(
    'Sintering at Plant B after 1.5 transfer hours · 20 min loading · 10 min unloading',
  )
  fireEvent.click(screen.getByRole('button', { name: 'Apply route' }))
  await screen.findByText('Route applied by named-admin.')
  expect(screen.getByLabelText('Loading minutes before Sintering (optional)')).toHaveValue(20)
  expect(screen.getByLabelText('Unloading minutes before Sintering (optional)')).toHaveValue(10)
  expect(request.mock.calls[2]?.[1]?.body).toBe(
    JSON.stringify({
      wo_number: 'WO-ROUTE',
      transfers: proposed.proposed_transfers,
      preview_token: 'route-preview',
    }),
  )
})

it('confirms a recommended route and fills the saved destination and travel time', async () => {
  const request = vi.mocked(api)
  const route = {
    wo_number: 'WO-ROUTE',
    plant: 'Plant A',
    remaining_route: ['Debinding', 'Sintering'],
    plants: ['Plant A', 'Plant B'],
    current_transfers: {},
    recommendation_available: true,
  }
  const preview = {
    ...route,
    recommended: true,
    proposed_transfers: { Sintering: { plant: 'Plant B', hours: 1.5 } },
    preview_token: 'recommended-preview',
  }
  request
    .mockResolvedValueOnce(route)
    .mockResolvedValueOnce(preview)
    .mockResolvedValueOnce({ ...preview, actor_id: 'named-admin' })
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Transfer work order number'), {
    target: { value: 'WO-ROUTE' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Load route' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Recommend route' }))
  await screen.findByText('Sintering at Plant B after 1.5 transfer hours')
  fireEvent.click(screen.getByRole('button', { name: 'Apply route' }))
  await screen.findByText('Route applied by named-admin.')
  expect(screen.getByLabelText('Destination for Sintering')).toHaveValue('Plant B')
  expect(screen.getByLabelText('Transfer hours before Sintering')).toHaveValue(1.5)
  expect(JSON.parse(String(request.mock.calls[2]?.[1]?.body))).toEqual({
    wo_number: 'WO-ROUTE',
    recommend: true,
    preview_token: 'recommended-preview',
  })
})

it('groups administration sections under a navigable heading hierarchy', () => {
  render(<Admin />)
  const nav = screen.getByRole('navigation', { name: 'Administration sections' })
  const links = Array.from(nav.querySelectorAll('a')).map((link) => [
    link.textContent,
    link.getAttribute('href'),
  ])
  expect(links).toEqual([
    ['Data intake', '#admin-intake'],
    ['Release and verification', '#admin-release'],
    ['Shop floor and quality', '#admin-floor'],
    ['Schedule history', '#admin-history'],
  ])
  for (const [title, href] of links) {
    const group = screen.getByRole('region', { name: title! })
    expect(group.id || group.getAttribute('aria-labelledby')).toBe(href!.slice(1))
  }
  expect(
    screen.getByRole('heading', { level: 3, name: 'Release schedule to ERP or MES' }),
  ).toBeTruthy()
  expect(screen.getByRole('heading', { level: 3, name: 'Quality inspections' })).toBeTruthy()
})

it('previews and confirms work-in-progress updates from execution receipts', async () => {
  const request = vi.mocked(api)
  const plan = {
    dispatch_id: 7,
    model_offset_hours: 0,
    changes: [
      {
        wo_number: 'WO-1',
        receipt_status: 'COMPLETED',
        event_id: 'evt-9',
        occurred_at: '2026-12-03T10:00:00+00:00',
        before: {
          status: 'QUEUED',
          current_stage: 'Molding',
          locked_resource_id: null,
          locked_until_hour: 0,
          plant: 'Plant-A',
          stage_transfers: { Debinding: { plant: 'Plant-B', hours: 2 } },
        },
        after: {
          status: 'QUEUED',
          current_stage: 'Debinding',
          locked_resource_id: null,
          locked_until_hour: 0,
          plant: 'Plant-A',
          stage_transfers: { Debinding: { plant: 'Plant-B', hours: 2 } },
        },
      },
    ],
    unchanged: ['WO-3'],
    skipped: [
      {
        wo_number: 'WO-2',
        reason: 'The order is on quality hold; release it through quality first',
      },
    ],
    preview_token: 'f'.repeat(64),
    applied: false,
  }
  request
    .mockResolvedValueOnce(plan)
    .mockResolvedValueOnce({ ...plan, applied: true, actor_id: 'alice' })
  render(<Admin />)
  const preview = screen.getByRole('button', { name: 'Preview work-in-progress update' })
  const id = screen.getByLabelText('Release ID', { selector: '#execution-wip-dispatch' })
  fireEvent.change(id, { target: { value: 'abc' } })
  expect(preview).toBeDisabled()
  fireEvent.change(id, { target: { value: '7' } })
  fireEvent.click(preview)
  expect(
    await screen.findByText(
      'WO-1: queued at Molding in Plant-A → queued at Debinding in Plant-A, move to Plant-B pending (receipt evt-9, completed)',
    ),
  ).toBeInTheDocument()
  expect(
    screen.getByText('WO-2: The order is on quality hold; release it through quality first'),
  ).toBeInTheDocument()
  expect(screen.getByText('Already current: WO-3.')).toBeInTheDocument()
  expect(request.mock.calls[0]?.[1]?.body).toBe(JSON.stringify({ dispatch_id: 7 }))
  fireEvent.click(screen.getByRole('button', { name: 'Apply work-in-progress update' }))
  await screen.findByText('Applied by alice.')
  expect(request.mock.calls[1]?.[1]?.body).toBe(
    JSON.stringify({ dispatch_id: 7, preview_token: 'f'.repeat(64) }),
  )
  expect(screen.queryByRole('button', { name: 'Apply work-in-progress update' })).toBeNull()
})

it('reports plan versus actual for a release', async () => {
  vi.mocked(api).mockResolvedValueOnce({
    dispatch_id: 4,
    released_at: '2026-12-03T14:00:00Z',
    tolerance_minutes: 15,
    counts: {
      operations: 3,
      not_started: 1,
      in_progress: 1,
      completed: 1,
      canceled: 0,
      started_on_time: 1,
      completed_on_time: 0,
      overdue_to_start: 1,
    },
    operations: [
      {
        operation_id: 'op-1',
        wo_number: 'WO-1',
        stage: 'Molding',
        resource_id: 'M-1',
        state: 'completed',
        planned_start: '2026-12-03T14:00:00Z',
        start_delay_minutes: 5,
        end_delay_minutes: 40,
      },
    ],
    total_operations: 3,
  })
  render(<Admin />)
  const check = screen.getByRole('button', { name: 'Check plan versus actual' })
  const id = screen.getByLabelText('Release ID', { selector: '#adherence-dispatch' })
  fireEvent.change(id, { target: { value: '4' } })
  fireEvent.click(check)
  expect(
    await screen.findByText(
      /3 operations: 1 completed \(0 on time\), 1 in progress, 1 not started/,
    ),
  ).toBeInTheDocument()
  expect(vi.mocked(api).mock.calls[0]?.[0]).toBe('/api/admin/execution-adherence?dispatch_id=4')
  const row = screen.getByRole('row', { name: /WO-1/ })
  expect(row).toHaveTextContent('5 min late')
  expect(row).toHaveTextContent('40 min late')
})

it('names the exported replay file, and says on the page why an export failed', async () => {
  const download = vi.mocked(downloadFile)
  download
    .mockRejectedValueOnce(new Error('Saved scenario not found'))
    .mockResolvedValueOnce('indoflow-replay-run_1.json')
  render(<Admin />)
  const id = screen.getByLabelText<HTMLInputElement>('Saved scenario ID')
  fireEvent.change(id, { target: { value: 'run_1' } })
  // An invalid pattern is ignored by browsers, so check that it still refuses a bad ID.
  expect(new RegExp(`^(?:${id.pattern})$`, 'v').test('../run')).toBe(false)
  const submit = screen.getByRole('button', { name: 'Download replay bundle' })
  fireEvent.click(submit)
  expect(await screen.findByRole('alert')).toHaveTextContent('Saved scenario not found')
  fireEvent.click(submit)
  expect(await screen.findByText('Downloaded indoflow-replay-run_1.json.')).toBeVisible()
  expect(download).toHaveBeenLastCalledWith('/api/admin/schedule-replay-bundle?schedule_id=run_1')
})

it('checks the recorded decision for the newest schedule ID, not an earlier one', async () => {
  const waiting = new Map<string, (value: unknown) => void>()
  vi.mocked(api).mockImplementation(
    (path) => new Promise((answer) => waiting.set(String(path), answer)) as never,
  )
  const answer = (id: string, reason: string) => ({
    schedule_version_id: id,
    latest_decision: { actor: 'rev', decision: 'rejected', reason },
    override_reason_required: true,
  })
  const url = '/api/admin/schedule-dispatch/preview?schedule_version_id='
  render(<Admin />)
  const id = screen.getByLabelText('Optimized schedule ID')
  fireEvent.change(id, { target: { value: 'plan-1' } })
  fireEvent.blur(id)
  fireEvent.change(id, { target: { value: 'plan-2' } })
  fireEvent.blur(id)
  await act(async () => {
    waiting.get(`${url}plan-2`)!(answer('plan-2', 'Wrong furnace'))
    waiting.get(`${url}plan-1`)!(answer('plan-1', 'Old reason'))
  })
  expect(screen.getByText(/rejected this plan: Wrong furnace/)).toBeVisible()
  expect(screen.queryByText(/Old reason/)).toBeNull()
  expect(screen.getByLabelText('Override reason')).toBeRequired()
})

it('says how to write a time when the API refuses one', async () => {
  vi.mocked(api).mockRejectedValueOnce(
    new Error('created_through must be an ISO 8601 timestamp with timezone'),
  )
  render(<Admin />)
  fireEvent.change(screen.getByLabelText('Cutoff with UTC offset'), { target: { value: 'May' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview archive by creation date' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/UTC offset or Z, for example 2026/)
})
