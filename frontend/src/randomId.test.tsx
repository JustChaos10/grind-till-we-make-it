import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from './App'
import { randomId } from './randomId'
import { emptyBoard, makeCatalog, makeSimulation } from './test/fixtures'

// What a browser offers a page opened over plain http from another computer.
beforeEach(() => {
  const getRandomValues = crypto.getRandomValues.bind(crypto)
  vi.stubGlobal('crypto', { getRandomValues })
})

afterEach(() => {
  cleanup()
  window.history.replaceState(null, '', window.location.pathname)
  vi.unstubAllGlobals()
})

it('makes a different version 4 UUID each time without crypto.randomUUID', () => {
  expect('randomUUID' in crypto).toBe(false)
  const ids = Array.from({ length: 1000 }, randomId)
  for (const id of ids) {
    expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  }
  expect(new Set(ids).size).toBe(ids.length)
})

it.each([
  [0x00, '00000000-0000-4000-8000-000000000000'],
  [0xff, 'ffffffff-ffff-4fff-bfff-ffffffffffff'],
])('sets the version and variant bits when every random byte is %i', (byte, id) => {
  vi.stubGlobal('crypto', { getRandomValues: (bytes: Uint8Array) => bytes.fill(byte) })
  expect(randomId()).toBe(id)
})

it('optimizes and saves a scenario over plain http', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, _options?: RequestInit) => {
    const path = String(input)
    if (path.endsWith('/api/schedule/optimize')) {
      return Response.json({ detail: 'Try again' }, { status: 503 })
    }
    if (path.endsWith('/api/flow-board')) {
      return Response.json({ ...emptyBoard, total_wip_orders: 1 })
    }
    return Response.json(path.endsWith('/api/catalog') ? makeCatalog() : makeSimulation())
  })
  vi.stubGlobal('fetch', fetchMock)
  const keysSent = (path: string) =>
    fetchMock.mock.calls
      .filter(([input]) => String(input).endsWith(path))
      .map(([, options]) => new Headers(options?.headers).get('Idempotency-Key'))

  render(<App />)
  await screen.findByRole('heading', { name: 'Production flow overview' })
  fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
  await screen.findByRole('button', { name: 'Retry optimization' })
  expect(keysSent('/api/schedule/optimize')).toEqual([expect.stringMatching(/^[0-9a-f-]{36}$/)])

  fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
  fireEvent.click(screen.getByRole('tab', { name: 'Plan for a disruption' }))
  fireEvent.change(screen.getByLabelText('Scenario name'), { target: { value: 'Furnace down' } })
  fireEvent.click(screen.getByRole('button', { name: 'Run and save scenario', hidden: true }))
  await waitFor(() =>
    expect(keysSent('/api/schedule/simulate')).toEqual([expect.stringMatching(/^[0-9a-f-]{36}$/)]),
  )
})
