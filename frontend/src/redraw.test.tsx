import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'
import { hourNumber } from './format'
import { emptyBoard, makeCatalog, makeOperations, makeSimulation } from './test/fixtures'

// Every bar, table row and order option writes at least one hour, so these calls count the drawing.
vi.mock('./format', async (load) => {
  const actual = await load<typeof import('./format')>()
  return { ...actual, hourNumber: vi.fn(actual.hourNumber) }
})

afterEach(() => {
  cleanup()
  window.history.replaceState(null, '', window.location.pathname)
  vi.unstubAllGlobals()
})

const metrics = {
  late_orders: 1,
  avg_wip_age_hours: 12,
  throughput: 2,
  furnace_batch_efficiency_pct: 72,
  makespan_hours: 42,
  resource_busy_hours: {},
}
const comparison = {
  comparison: {
    baseline: metrics,
    optimized: metrics,
    delta: { late_orders: 0, avg_wip_age_hours: 0, throughput: 0, furnace_batch_efficiency_pct: 0 },
  },
  gantt: { baseline: makeOperations(40), optimized: makeOperations(40) },
  why_late: { baseline: [], optimized: [] },
}

/** An API whose orders the test can change between refreshes. */
function api(openOrders = 1) {
  const state = { orders: openOrders }
  const catalogOrders = () =>
    Array.from({ length: state.orders }, (_, index) => ({
      ...makeCatalog().work_orders[0],
      id: `wo-${index + 1}`,
      wo_number: `WO-${String(index + 1).padStart(3, '0')}`,
    }))
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input)
    if (path.endsWith('/api/flow-board'))
      return Response.json({ ...emptyBoard, total_wip_orders: state.orders })
    if (path.endsWith('/api/catalog'))
      return Response.json({ ...makeCatalog(), work_orders: catalogOrders() })
    if (path.includes('/api/work-orders'))
      return Response.json({ items: [], total: state.orders, offset: 0, limit: 50 })
    if (path.endsWith('/api/schedule/optimize')) return Response.json(comparison)
    if (path.endsWith('/api/exceptions'))
      return Response.json({
        items: [],
        total: state.orders - 1,
        counts_by_kind: { late_risk: state.orders - 1 },
        dataset_type: 'synthetic',
        generated_at: '2026-12-22T17:00:00Z',
      })
    return Response.json(makeSimulation())
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock }
}

const openPage = (name: string) =>
  fireEvent.click(
    within(screen.getByRole('navigation', { name: 'Pages' })).getByRole('button', { name }),
  )

it('does not redraw results or the order list while a scenario name is typed', async () => {
  // Enough orders that writing the list again would show in the count.
  api(30)
  render(<App />)
  await screen.findByRole('heading', { name: 'Production flow overview' })
  fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
  await screen.findByRole('region', { name: 'Decision summary' })
  openPage('Scenario lab')
  fireEvent.click(screen.getByRole('tab', { name: 'Plan for a disruption' }))
  fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
  await screen.findByRole('heading', { name: 'Scenario schedule' })

  vi.mocked(hourNumber).mockClear()
  for (const value of ['F', 'Fu', 'Fur']) {
    fireEvent.change(screen.getByLabelText('Scenario name'), { target: { value } })
  }
  expect(screen.getByLabelText('Scenario name')).toHaveValue('Fur')
  // The form writes an hour or so per keystroke; the result and the 40-bar timeline write hundreds.
  expect(vi.mocked(hourNumber).mock.calls.length).toBeLessThan(10)
})

it('keeps a hidden page as it was and brings it up to date when it is shown', async () => {
  const { state, fetchMock } = api()
  render(<App />)
  await screen.findByRole('heading', { name: 'Production flow overview' })
  fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
  await screen.findByRole('region', { name: 'Decision summary' })
  openPage('Needs decision')
  await screen.findByText('Nothing needs a decision right now')
  const inboxReads = () =>
    fetchMock.mock.calls.filter(([path]) => String(path).endsWith('/api/exceptions')).length
  openPage('Scenario lab')

  state.orders = 7
  const readsBefore = inboxReads()
  fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
  await waitFor(() => expect(screen.queryByText('Refreshing data…')).toBeNull())
  await act(async () => {})
  // The inbox is not on screen, so it is not read.
  expect(inboxReads()).toBe(readsBefore)
  // The board is not on screen either, and is left as it was.
  expect(screen.getByText('Open orders').parentElement).toHaveTextContent('1')

  // Shown again, the inbox reads once and lists what a reload while hidden would have listed.
  openPage('Needs decision')
  await screen.findByRole('heading', { name: '6 orders late or at risk need a decision.' })
  expect(inboxReads()).toBe(readsBefore + 1)
  // Without another Refresh, a second visit reads nothing.
  openPage('Scenario lab')
  openPage('Needs decision')
  await act(async () => {})
  expect(inboxReads()).toBe(readsBefore + 1)

  openPage('Flow board')
  expect(screen.getByText('Open orders').parentElement).toHaveTextContent('7')
  expect(screen.getByRole('heading', { name: 'Production flow overview' })).toHaveFocus()
  openPage('Schedule optimizer')
  expect(screen.getByText(/Factory data was refreshed after this plan was made/)).toBeVisible()
})

it('keeps typed text through a refresh made elsewhere and shows the new data on return', async () => {
  const { state, fetchMock } = api()
  render(<App />)
  await screen.findByRole('heading', { name: 'Production flow overview' })
  openPage('Factory data')
  fireEvent.change(screen.getByLabelText('Order number or SKU'), { target: { value: 'WO-9' } })
  await waitFor(() => expect(screen.getByRole('button', { name: 'Search' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'Search' }))
  const searches = () =>
    fetchMock.mock.calls.filter(([path]) => String(path).includes('query=WO-9')).length
  await waitFor(() => expect(searches()).toBe(1))
  openPage('Scenario lab')
  fireEvent.click(screen.getByRole('tab', { name: 'Plan for a disruption' }))
  fireEvent.change(screen.getByLabelText('Scenario name'), { target: { value: 'Furnace down' } })
  openPage('Flow board')

  state.orders = 2
  fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
  await waitFor(() => expect(screen.getByText('Open orders').parentElement).toHaveTextContent('2'))

  openPage('Scenario lab')
  expect(screen.getByLabelText('Scenario name')).toHaveValue('Furnace down')
  expect(screen.getAllByRole('option', { name: /^WO-002 / }).length).toBeGreaterThan(0)
  openPage('Factory data')
  expect(screen.getByLabelText('Order number or SKU')).toHaveValue('WO-9')
  await waitFor(() => expect(searches()).toBe(2))
})

it('keeps a selected bar usable from the keyboard across a visit to another page', async () => {
  api()
  const user = userEvent.setup()
  render(<App />)
  await screen.findByRole('heading', { name: 'Production flow overview' })
  fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
  await screen.findByRole('region', { name: 'Decision summary' })
  const bar = document.querySelector<HTMLButtonElement>('.gantt-bar')!
  act(() => bar.focus())
  await user.keyboard('{Enter}')
  const details = screen.getByRole('region', { name: 'Selected operation details' })
  expect(details).toHaveFocus()

  openPage('Flow board')
  await user.keyboard('{Escape}')
  openPage('Schedule optimizer')
  expect(screen.getByRole('region', { name: 'Selected operation details' })).toBeVisible()
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
  await waitFor(() => expect(bar).toHaveFocus())
})

it('starts the elapsed time again when a run left behind has finished', async () => {
  const { fetchMock } = api()
  const answer = fetchMock.getMockImplementation()!
  const finish: (() => void)[] = []
  fetchMock.mockImplementation(async (input) => {
    if (String(input).endsWith('/api/schedule/optimize'))
      await new Promise<void>((resolve) => finish.push(resolve))
    return answer(input)
  })
  const progress = () => document.querySelector('.solve-progress')
  render(<App />)
  await screen.findByRole('heading', { name: 'Production flow overview' })
  fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
  expect(progress()).toBeInTheDocument()

  // The planner looks at the board while the search ends on the page they left.
  openPage('Flow board')
  await waitFor(() => expect(finish).toHaveLength(1))
  finish[0]()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Run comparison' })).toBeEnabled())
  // Its counter must go, or the next run would carry on from the old time.
  expect(progress()).toBeNull()

  fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
  expect(progress()).toHaveTextContent('0 s elapsed')
  await waitFor(() => expect(finish).toHaveLength(2))
  finish[1]()
  await screen.findByRole('region', { name: 'Decision summary' })
})
