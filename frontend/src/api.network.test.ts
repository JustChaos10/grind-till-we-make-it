import { afterEach, expect, it, vi } from 'vitest'
import { api, downloadFile } from './api'

afterEach(() => vi.unstubAllGlobals())

it('explains a network failure and preserves cancellation', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
  await expect(api('/api/flow-board')).rejects.toThrow(
    'Could not connect to the IndoFlow API. Check the connection and try again.',
  )

  const abort = new DOMException('Cancelled', 'AbortError')
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(abort))
  await expect(api('/api/flow-board')).rejects.toBe(abort)
})

it.each([502, 503, 504])(
  'offers recovery steps for a non-JSON HTTP %i response',
  async (status) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status })))

    await expect(api('/api/flow-board')).rejects.toThrow(
      'The IndoFlow API is unavailable. Try again. If the problem continues, ask your administrator to check the API connection.',
    )
  },
)

it('sends the headers of a Headers instance, so a CSV import keeps its type and source time', async () => {
  const fetchMock = vi.fn<typeof fetch>(async () => Response.json({}))
  vi.stubGlobal('fetch', fetchMock)
  const headers = new Headers({ 'Content-Type': 'text/csv', 'X-Source-Timestamp': '2026-01-01Z' })
  await api('/api/import/erp-csv', { method: 'POST', headers })
  const sent = new Headers(fetchMock.mock.calls[0]?.[1]?.headers)
  expect(sent.get('Content-Type')).toBe('text/csv')
  expect(sent.get('X-Source-Timestamp')).toBe('2026-01-01Z')
  await api('/api/work-orders', { method: 'POST', body: '{}' })
  expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get('Content-Type')).toBe(
    'application/json',
  )
})

it('saves an attachment under the name it was sent with, and reports a refused one', async () => {
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
  URL.createObjectURL = vi.fn(() => 'blob:replay')
  const attachment = { 'Content-Disposition': 'attachment; filename="indoflow-replay-1.json"' }
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce(new Response('{}', { headers: attachment }))
      .mockResolvedValueOnce(
        Response.json({ detail: 'Saved scenario not found' }, { status: 404 }),
      ),
  )
  await expect(downloadFile('/bundle')).resolves.toBe('indoflow-replay-1.json')
  await expect(downloadFile('/bundle')).rejects.toThrow('Saved scenario not found')
  expect(click).toHaveBeenCalledTimes(1)
  click.mockRestore()
})
