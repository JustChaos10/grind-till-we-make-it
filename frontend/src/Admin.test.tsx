import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Admin from './Admin'
import { api } from './api'

vi.mock('./api', () => ({ api: vi.fn() }))

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('requires a fresh ERP preview and confirmation, then opens the applied batch report', async () => {
  const request = vi.mocked(api)
  request
    .mockResolvedValueOnce({ created: 2, rejected: 1 })
    .mockResolvedValueOnce({ created: 2, rejected: 1 })
    .mockResolvedValueOnce({ batch_id: 'erp-batch', created: 2, rejected: 1 })
    .mockResolvedValueOnce({ total: 1, items: [{ line: 4, reason: 'Unknown SKU' }] })
  render(<Admin />)
  const file = new File(['order_id\nA'], 'orders.csv', { type: 'text/csv' })
  fireEvent.change(screen.getByLabelText('Source file'), { target: { files: [file] } })
  const timestamp = screen.getByRole('textbox', { name: /source timestamp/i })
  fireEvent.change(timestamp, { target: { value: '2026-01-02T08:00:00Z' } })
  const approve = screen.getByRole('checkbox', { name: 'Apply this import to the factory' })
  const apply = screen.getByRole('button', { name: 'Apply import' })
  expect(approve).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Preview import' }))
  await screen.findByText(/Preview ready/)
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
  await screen.findByText('1 rejected rows in batch erp-batch.')
  expect(request.mock.calls[3]?.[0]).toBe(
    '/api/import/batches/erp-batch/rejections?offset=0&limit=50',
  )
})

it('requires a positive retention preview and clears confirmation when the cutoff changes', async () => {
  const request = vi.mocked(api)
  request.mockResolvedValue({ items: [{ id: 'saved-one' }], has_more: false })
  render(<Admin />)
  const cutoff = screen.getByLabelText(/cutoff with utc offset/i)
  const preview = screen.getByRole('button', { name: 'Preview archive by creation date' })
  const approve = screen.getByRole('checkbox', { name: /Archive an eligible batch/ })
  const apply = screen.getByRole('button', { name: 'Archive eligible batch' })
  fireEvent.change(cutoff, { target: { value: '2026-02-01T00:00:00Z' } })
  fireEvent.click(preview)
  await screen.findByText('1 schedules found in this batch.')
  fireEvent.click(approve)
  expect(apply).toBeEnabled()
  fireEvent.change(cutoff, { target: { value: '2026-02-02T00:00:00Z' } })
  expect(apply).toBeDisabled()
  fireEvent.click(preview)
  await screen.findByText('1 schedules found in this batch.')
  fireEvent.click(approve)
  fireEvent.click(apply)
  await screen.findByText('1 schedules archived in this batch.')
  expect(request.mock.calls[2]?.[1]?.body).toBe(
    JSON.stringify({ created_through: '2026-02-02T00:00:00Z', apply: true, limit: 50 }),
  )
})
