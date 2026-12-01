import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('shows a loading state while the first snapshot is pending', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise(() => {})),
  )
  render(<App />)
  expect(
    screen.getByRole('heading', { name: 'Loading factory data' }).closest('[role="status"]'),
  ).toBeTruthy()
  expect(screen.queryByText('Connect to the factory demo')).not.toBeInTheDocument()
})

it('keeps focus on a stable refresh control when retry replaces the connection screen', async () => {
  let calls = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(() => {
      calls += 1
      return calls <= 2 ? Promise.reject(new Error('Offline')) : new Promise(() => {})
    }),
  )
  render(<App />)
  const retry = await screen.findByRole('button', { name: 'Retry API connection' })
  retry.focus()
  await userEvent.keyboard('{Enter}')
  expect(screen.getByRole('heading', { name: 'Loading factory data' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Refresh data' })).toHaveFocus()
})

it('retains the last snapshot when a factory read stalls and recovers on refresh', async () => {
  let stallCatalog = false
  const fetchMock = vi.fn(async (url: string, options: RequestInit) => {
    if (url === '/api/flow-board') {
      return Response.json({
        total_wip_orders: 0,
        avg_wip_age_hours: 0,
        queues: [],
        active_bottleneck_alerts: [],
      })
    }
    if (url === '/api/factory/metadata') return new Response(null, { status: 404 })
    if (stallCatalog) {
      return new Promise<Response>((_, reject) => {
        options.signal?.addEventListener(
          'abort',
          () => reject(new DOMException('Response body cancelled', 'AbortError')),
          { once: true },
        )
      })
    }
    return Response.json({ resources: [], work_orders: [] })
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<App />)
  await screen.findByRole('heading', { name: 'No open work orders' })
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
    '/api/flow-board',
    '/api/catalog',
    '/api/factory/metadata',
  ])
  expect(fetchMock.mock.calls.every(([, options]) => options.cache === 'no-store')).toBe(true)

  vi.useFakeTimers()
  stallCatalog = true
  const refresh = screen.getByRole('button', { name: 'Refresh data' })
  fireEvent.click(refresh)
  await act(async () => vi.advanceTimersByTimeAsync(20_000))
  expect(screen.getByRole('alert')).toHaveTextContent('The factory data request timed out')
  expect(screen.getByRole('heading', { name: 'No open work orders' })).toBeVisible()

  stallCatalog = false
  await act(async () => fireEvent.click(refresh))
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'No open work orders' })).toBeVisible()
})

it('disables schedule actions when there are no schedulable catalog orders', async () => {
  const fetchMock = vi.fn(
    async (input: RequestInfo | URL) =>
      ({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () =>
          String(input).endsWith('/api/flow-board')
            ? {
                total_wip_orders: 0,
                avg_wip_age_hours: 0,
                queues: [],
                active_bottleneck_alerts: [],
              }
            : { resources: [], work_orders: [] },
      }) as Response,
  )
  vi.stubGlobal('fetch', fetchMock)
  render(<App />)
  await screen.findByText('No open work orders')
  expect(screen.queryByRole('button', { name: /Optimize schedule/i })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Run comparison/i })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: /Schedule optimizer/i }))
  expect(screen.getByRole('button', { name: /Run optimization/i })).toBeDisabled()
  expect(screen.getByRole('heading', { name: 'No work orders to schedule' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Go to Flow board' })).toBeEnabled()
  await waitFor(() =>
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('/api/schedule/optimize')),
    ).toBe(false),
  )
})
