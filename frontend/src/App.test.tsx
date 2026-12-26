import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { api, fmt } from './api'
import { emptyBoard, mockApi, makeCatalog } from './test/fixtures'

afterEach(() => {
  cleanup()
  window.history.replaceState(null, '', window.location.pathname)
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('frontend data states', () => {
  it('labels the compact synthetic metal-injection scenario and discloses its assumptions', async () => {
    mockApi('synthetic', false, 'compact')
    render(<App />)

    expect(await screen.findByText('Synthetic demo data · assumed values')).toBeVisible()
    expect(screen.getByText(/not production records or validated machine settings/)).toBeVisible()
  })

  it('takes the dataset facts from the board without a request of their own', async () => {
    const fetchMock = mockApi()
    const answer = fetchMock.getMockImplementation()!
    const dataset = { dataset_type: 'synthetic', dataset_profile: 'compact', seed_safe: true }
    fetchMock.mockImplementation(async (input) =>
      String(input).endsWith('/api/flow-board')
        ? Response.json({ ...emptyBoard, dataset })
        : answer(input),
    )
    render(<App />)

    expect(await screen.findByText('Synthetic demo data · assumed values')).toBeVisible()
    expect(screen.getByText(/not production records or validated machine settings/)).toBeVisible()
    expect(fetchMock.mock.calls.map(([input]) => String(input)).sort()).toEqual([
      '/api/catalog',
      '/api/flow-board',
    ])
  })

  it('keeps a populated workspace readable without offering scheduling to a reviewer', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _options?: RequestInit) => {
      switch (String(input)) {
        case '/api/catalog':
          return Response.json(makeCatalog(), { headers: { 'X-IndoFlow-Access': 'reviewer' } })
        case '/api/factory/metadata':
          return Response.json({ dataset_type: 'synthetic', seed_safe: true })
        default:
          return Response.json({ ...emptyBoard, total_wip_orders: 1 })
      }
    })
    vi.stubGlobal('fetch', fetchMock)
    window.history.replaceState(null, '', '#board')
    render(<App />)
    expect(await screen.findByText(/Read-only reviewer access/)).toBeVisible()
    expect(screen.queryByText('Switch workspace')).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([input]) => String(input) === '/api/workspaces')).toBe(false)
    expect(screen.getByRole('button', { name: 'Run comparison' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /load synthetic/i })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Schedule optimizer' }))
    expect(screen.getByRole('button', { name: 'Run optimization' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Optimize now' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(screen.getByRole('heading', { name: 'Scenario lab' })).toHaveFocus()
    expect(screen.getByText(/open a saved scenario in factory data/i)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Run scenario' })).toBeNull()
    expect(fetchMock.mock.calls.every(([, options]) => options?.method !== 'POST')).toBe(true)
  })

  it('links to the workspaces approved by the gateway for the current account', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        switch (String(input)) {
          case '/api/catalog':
            return Response.json(makeCatalog(), {
              headers: { 'X-IndoFlow-Access': 'planner', 'X-IndoFlow-Workspace-Links': 'yes' },
            })
          case '/api/workspaces':
            return Response.json({
              destinations: ['https://south.test', 'http://old.test', 'https://user@south.test'],
            })
          case '/api/factory/metadata':
            return Response.json({ dataset_type: 'synthetic', seed_safe: true })
          default:
            return Response.json(emptyBoard)
        }
      }),
    )
    window.history.replaceState(null, '', '#board')
    render(<App />)
    const summary = await screen.findByText('Switch workspace')
    fireEvent.click(summary)
    const navigation = screen.getByRole('navigation', { name: 'Factory workspaces' })
    const links = within(navigation).getAllByRole('link')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', 'https://south.test/')
    expect(links[0]).toHaveAttribute('referrerpolicy', 'no-referrer')
  })

  it('keeps the synthetic label when a later refresh or dataset check fails', async () => {
    const fetchMock = mockApi('synthetic', true, 'compact')
    render(<App />)
    const label = 'Synthetic demo data · assumed values'
    expect(await screen.findByText(label)).toBeVisible()

    const answer = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input) => {
      if (String(input).endsWith('/api/factory/metadata')) throw new TypeError('Network error')
      return answer(input)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText(/^Loaded /)).toBeVisible()
    expect(screen.getByText(label)).toBeVisible()

    fetchMock.mockRejectedValue(new TypeError('Network error'))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText('Refresh failed · previous data')).toBeVisible()
    expect(screen.getByText(label)).toBeVisible()
  })

  it('offers the demo reset only while the dataset check is current', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    const fetchMock = mockApi('synthetic', true, 'compact')
    window.history.replaceState(null, '', '#data')
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Load synthetic demo data' })).toBeEnabled()

    const answer = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input) => {
      if (String(input).endsWith('/api/factory/metadata')) throw new TypeError('Network error')
      return answer(input)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Load synthetic demo data' })).toBeNull(),
    )
  })

  it('opens Factory data for a saved schedule link and drops the link when leaving', async () => {
    const fetchMock = mockApi()
    const answer = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input) =>
      String(input).includes('/api/schedules/')
        ? Response.json({ detail: 'Schedule not found' }, { status: 404 })
        : answer(input),
    )
    window.history.replaceState(null, '', '?schedule=run-1#board')
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Factory data' })).toBeVisible()
    expect(await screen.findByText('Schedule not found')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Flow board' }))
    expect(screen.getByRole('heading', { name: 'Production flow overview' })).toHaveFocus()
    expect(window.location.search).toBe('')
    expect(window.location.hash).toBe('#board')
  })

  it('shows how many decisions are open beside the navigation item', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        Response.json(
          String(input).endsWith('/api/catalog')
            ? makeCatalog()
            : {
                ...emptyBoard,
                total_wip_orders: 1,
                needs_decision: { total: 3, counts_by_kind: { quality_hold: 3 }, items: [] },
              },
        ),
      ),
    )
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Needs decision, 3 open' })).toBeVisible()
  })

  it('identifies and focuses the selected screen when the API is unavailable', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'false')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Network error')))
    window.history.replaceState(null, '', '#board')
    render(<App />)
    await screen.findByRole('heading', { name: 'Connect to the IndoFlow API' })
    expect(screen.queryByRole('button', { name: /load synthetic/i })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Schedule optimizer' }))
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    expect(
      screen.getByText(/Connect to the IndoFlow API to generate a proposed schedule/),
    ).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(screen.getByRole('heading', { name: 'Scenario lab' })).toHaveFocus()
    expect(
      screen.getByText(
        /Connect to the IndoFlow API to check a delivery date or plan for a disruption/,
      ),
    ).toBeVisible()
    expect(screen.getByRole('button', { name: 'Retry API connection' })).toBeEnabled()
  })

  it('opens a direct screen hash and falls back to the board for an unknown hash', async () => {
    mockApi()
    window.history.replaceState(null, '', '#scenario')
    const view = render(<App />)
    expect(await screen.findByRole('heading', { name: 'Scenario lab' })).toBeVisible()
    view.unmount()
    window.history.replaceState(null, '', '#unknown')
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Production flow overview' })).toBeVisible()
  })

  it('restores screens and focus with browser history without duplicating repeated selections', async () => {
    mockApi()
    window.history.replaceState(null, '', '#board')
    const push = vi.spyOn(window.history, 'pushState')
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })

    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(window.location.hash).toBe('#scenario')
    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(push).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Flow board' }))
    expect(window.location.hash).toBe('#board')

    act(() => window.history.back())
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Scenario lab' })).toHaveFocus())
    act(() => window.history.forward())
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Production flow overview' })).toHaveFocus(),
    )
  })

  it('shows unavailable WIP ages without a misleading unit', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        Response.json(
          String(input).endsWith('/api/catalog')
            ? makeCatalog()
            : {
                ...emptyBoard,
                total_wip_orders: 1,
                avg_wip_age_hours: null,
                queues: [{ stage: 'Molding', queue_depth: 1 }],
                route_map: {
                  plants: ['Plant-A'],
                  stages: ['Molding'],
                  cells: [{ plant: 'Plant-A', stage: 'Molding', orders: 1 }],
                  transfers: [],
                  unassigned_orders: 0,
                },
              },
        ),
      ),
    )
    render(<App />)

    const ages = await screen.findByRole('row', { name: /^Average age/ })
    const shown = within(ages).getAllByRole('cell')
    expect(shown.map((cell) => cell.textContent)).toEqual(shown.map(() => '—'))
  })

  it('opens the schedule without starting an optimization', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const body = String(input).endsWith('/api/catalog')
        ? makeCatalog()
        : { ...emptyBoard, total_wip_orders: 1 }
      return Response.json(body)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)

    fireEvent.click(await screen.findByRole('button', { name: 'Schedule optimizer' }))
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    expect(screen.getByRole('heading', { name: 'No plan yet' })).toBeVisible()
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).endsWith('/api/schedule/optimize')),
    ).toBe(false)
  })

  it('moves focus to the scenario heading when the board shortcut opens it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        Response.json(
          String(input).endsWith('/api/catalog')
            ? makeCatalog()
            : { ...emptyBoard, total_wip_orders: 1 },
        ),
      ),
    )
    render(<App />)

    fireEvent.click(await screen.findByRole('button', { name: /plan for a disruption/i }))
    expect(screen.getByRole('heading', { name: 'Scenario lab' })).toHaveFocus()
  })

  it('moves focus to the selected workspace heading, including on repeat activation', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        Response.json(
          String(input).endsWith('/api/catalog')
            ? makeCatalog()
            : { ...emptyBoard, total_wip_orders: 1 },
        ),
      ),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })

    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(screen.getByRole('heading', { name: 'Scenario lab' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(screen.getByRole('heading', { name: 'Scenario lab' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Flow board' }))
    expect(screen.getByRole('heading', { name: 'Production flow overview' })).toHaveFocus()
  })

  it('does not offer seeding when the flow snapshot and catalog disagree', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    const catalog = makeCatalog()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        Response.json(String(input).endsWith('/api/catalog') ? catalog : emptyBoard),
      ),
    )
    render(<App />)

    expect(await screen.findByRole('heading', { name: 'No open work orders' })).toBeVisible()
    expect(screen.queryByRole('button', { name: /load synthetic/i })).toBeNull()
    expect(screen.getByText('Data source not confirmed')).toBeVisible()
    expect(screen.queryByText('DEMO DATA ONLY', { exact: false })).toBeNull()
  })

  it('directs users to add work orders when demo seeding is off', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'false')
    const fetchMock = mockApi()
    render(<App />)

    expect(await screen.findByRole('heading', { name: 'No open work orders' })).toBeTruthy()
    expect(
      screen.getByText(/ask your factory data administrator to add work orders/i),
    ).toBeVisible()
    expect(screen.queryByRole('button', { name: /load synthetic/i })).toBeNull()
    expect(screen.queryByText('Clear for now')).toBeNull()
    // No orders means no figures at all, so nothing can read as a measured zero.
    expect(screen.queryByText('0')).toBeNull()

    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith('/api/seed'))).toBe(false)
  })

  it('does not infer dataset identity from a seed or catalog', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    const fetchMock = mockApi()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    expect(screen.getByText('No factory data loaded')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Load synthetic demo data' }))
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/seed?only_safe=true&profile=compact',
        expect.objectContaining({ method: 'POST' }),
      ),
    )
    expect(await screen.findByText('No factory data loaded')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText(/^Loaded /)).toBeVisible()
    expect(screen.getByText('No factory data loaded')).toBeVisible()

    fetchMock.mockImplementation(async (input) =>
      Response.json(String(input).endsWith('/api/catalog') ? makeCatalog() : emptyBoard),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText('Data source not confirmed')).toBeVisible()
  })

  it('shows the API dataset classification and respects its demo reset guard', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    mockApi('mixed', false)
    render(<App />)

    expect(await screen.findByText('Synthetic and imported data')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Load synthetic demo data' })).toBeNull()
  })

  it('does not seed when the user cancels the confirmation', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    const fetchMock = mockApi()
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })

    fireEvent.click(screen.getByRole('button', { name: 'Load synthetic demo data' }))

    expect(window.confirm).toHaveBeenCalledOnce()
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/api/seed'))).toBe(false)
    expect(screen.getByText('No factory data loaded')).toBeVisible()
  })

  it('shows API failures and recovers on a user refresh without inventing zeros', async () => {
    let failed = true
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      if (failed && path.endsWith('/api/flow-board')) {
        return {
          ok: false,
          status: 503,
          statusText: 'Service Unavailable',
          json: async () => ({ detail: 'Planning API is unavailable' }),
        } as Response
      }
      const body = path.endsWith('/api/flow-board')
        ? emptyBoard
        : { resources: [], work_orders: [] }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Planning API is unavailable')
    const dismiss = screen.getByRole('button', { name: 'Dismiss' })
    dismiss.focus()
    fireEvent.click(dismiss)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh data' })).toHaveFocus())
    expect(screen.queryByRole('heading', { name: 'Production flow overview' })).toBeNull()
    failed = false
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByRole('heading', { name: 'No open work orders' })).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('keeps the last snapshot when a refresh returns a malformed catalog and recovers', async () => {
    let malformed = false
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      const body = path.endsWith('/api/flow-board')
        ? emptyBoard
        : malformed
          ? { resources: {} }
          : { resources: [], work_orders: [] }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })

    malformed = true
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/response/i)
    expect(screen.getByText('Refresh failed · previous data')).toHaveAttribute('role', 'status')
    expect(screen.getByRole('heading', { name: 'No open work orders' })).toBeTruthy()
    expect(
      screen.getByText('Showing the last successfully loaded data. Retry to update it.'),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByText('Refresh failed')).toBeTruthy()

    malformed = false
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    await waitFor(() => expect(screen.queryByText('Refresh failed')).toBeNull())
    expect(screen.queryByText('Refresh failed · previous data')).toBeNull()
    expect(screen.getByRole('heading', { name: 'No open work orders' })).toBeTruthy()
  })

  it('shows progress while refreshing an existing snapshot', async () => {
    let resolveRefresh: ((response: Response) => void) | undefined
    let flowRequests = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/flow-board')) {
          flowRequests += 1
          if (flowRequests === 2) {
            return await new Promise<Response>((resolve) => {
              resolveRefresh = resolve
            })
          }
          return { ok: true, json: async () => emptyBoard } as Response
        }
        return { ok: true, json: async () => ({ resources: [], work_orders: [] }) } as Response
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(screen.getByText('Refreshing data…')).toHaveAttribute('role', 'status')
    await act(async () => {
      resolveRefresh?.({ ok: true, json: async () => emptyBoard } as Response)
    })
    expect(screen.queryByText('Refreshing data…')).toBeNull()
    expect(screen.getByText(/^Loaded /)).toBeTruthy()
  })

  it('does not let an older refresh replace a newer API snapshot', async () => {
    let resolveFirst: ((response: Response) => void) | undefined
    let flowRequests = 0
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      if (path.endsWith('/api/flow-board')) {
        flowRequests += 1
        if (flowRequests === 1) {
          return await new Promise<Response>((resolve) => {
            resolveFirst = resolve
          })
        }
        return {
          ok: true,
          status: 200,
          statusText: 'OK',
          json: async () => ({
            ...emptyBoard,
            total_wip_orders: 7,
            queues: [{ stage: 'Molding', queue_depth: 7, avg_wip_age_hours: 4 }],
          }),
        } as Response
      }
      return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({ resources: [], work_orders: [] }),
      } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)

    await waitFor(() => expect(resolveFirst).toBeTypeOf('function'))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText('7 open orders. 7 are at Molding.')).toBeTruthy()

    await act(async () => {
      resolveFirst?.({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => emptyBoard,
      } as Response)
    })

    expect(screen.getByText('7 open orders. 7 are at Molding.')).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'No open work orders' })).toBeNull()
  })

  it('prefers typed board alerts over legacy alert text', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'false')
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      const body = path.endsWith('/api/flow-board')
        ? {
            total_wip_orders: 4,
            avg_wip_age_hours: 9.5,
            queues: [{ stage: 'Molding', queue_depth: 4, avg_wip_age_hours: 7 }],
            active_bottleneck_alerts: ['Latest schedule identifies D-3 as the active bottleneck'],
            alerts: [
              {
                kind: 'modeled_busy_hours',
                title: 'Most modeled busy hours',
                message: 'The latest saved schedule gives D-3 the most modeled busy hours.',
                subject_id: 'D-3',
              },
            ],
          }
        : { resources: [], work_orders: [] }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)

    await screen.findByRole('heading', { name: 'Production flow overview' })
    expect(screen.getByText('Most modeled busy hours')).toBeTruthy()
    expect(
      screen.getByText('The latest saved schedule gives D-3 the most modeled busy hours.'),
    ).toBeTruthy()
    expect(screen.queryByText(/active bottleneck/)).toBeNull()
  })

  it('shows populated queue signals as snapshot counts, not proven bottlenecks', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'false')
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      const body = path.endsWith('/api/flow-board')
        ? {
            total_wip_orders: 4,
            avg_wip_age_hours: 9.5,
            queues: [
              { stage: 'Molding', queue_depth: 2, avg_wip_age_hours: 7 },
              { stage: 'Sintering', queue_depth: 4, avg_wip_age_hours: 9.5 },
            ],
            active_bottleneck_alerts: [
              'Molding queue has 56 work orders',
              'Latest schedule identifies D-3 as the active bottleneck',
            ],
          }
        : { resources: [], work_orders: [] }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)

    await screen.findByRole('heading', { name: 'Production flow overview' })
    expect(screen.getByText('4 open orders. 4 are at Sintering.')).toBeTruthy()
    expect(screen.getByText('At Sintering').parentElement).toHaveTextContent('4')
    expect(
      screen.getByText('Latest schedule identifies D-3 as the modeled busy-hours signal'),
    ).toBeTruthy()
    expect(screen.getByText('Stage queue')).toBeTruthy()
    expect(screen.getByText('Modeled busy-hours signal')).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Signals to check with a planner' })).toBeTruthy()
    expect(screen.getByText('Data source not confirmed')).toBeTruthy()
  })

  it('explains the plant from one response: totals, stages, decisions and next due orders', async () => {
    const hold = {
      id: 'quality_hold:wo-5',
      kind: 'quality_hold',
      severity: 'medium',
      title: 'WO-005 is on quality hold',
      detail: 'WO-005 at Molding (Plant-A) is on quality hold.',
      subject_id: 'wo-5',
      age_hours: 1.9,
      due_date_hours: 64.4,
      priority: 3,
      quantity: 36,
      action: { label: 'Resolve the hold in your quality system or ERP', target: null },
    }
    const fetchMock = vi.fn(async (input: RequestInfo | URL) =>
      Response.json(
        String(input).endsWith('/api/catalog')
          ? makeCatalog()
          : {
              ...emptyBoard,
              total_wip_orders: 5,
              queues: [
                { stage: 'Molding', queue_depth: 3, avg_wip_age_hours: 7 },
                { stage: 'Sintering', queue_depth: 2, avg_wip_age_hours: 9 },
              ],
              route_map: {
                plants: ['Plant-A', 'Plant-B', 'Plant-C'],
                stages: ['Molding', 'Sintering'],
                cells: [
                  { plant: 'Plant-A', stage: 'Molding', orders: 3 },
                  { plant: 'Plant-B', stage: 'Sintering', orders: 1 },
                ],
                transfers: [],
                unassigned_orders: 1,
              },
              orders_on_hold: 1,
              due_within_72h: 2,
              due_next: [
                {
                  wo_number: 'WO-009',
                  stage: 'Sintering',
                  plant: null,
                  due_date_hours: -3,
                  priority: 4,
                },
              ],
              needs_decision: { total: 6, counts_by_kind: { quality_hold: 6 }, items: [hold] },
            },
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)

    // Plant-C has no open orders, so the sentence does not count it.
    expect(
      await screen.findByText(
        '5 open orders across 2 plants, 1 with no plant recorded. 3 are at Molding, 1 is on quality hold.',
      ),
    ).toBeVisible()
    expect(screen.getByText('Plant-A 3, Plant-B 1, no plant 1')).toBeVisible()
    expect(screen.getByText('60% of open orders')).toBeVisible()
    expect(screen.getByText('Due within 72 h').parentElement).toHaveTextContent('2')
    expect(screen.getByText('Includes past-due orders, not orders on hold')).toBeVisible()

    const decisions = screen.getByRole('region', { name: 'Needs a decision' })
    expect(decisions).toHaveTextContent('WO-005 is on quality hold')
    expect(decisions).toHaveTextContent('Due hour 64.4, priority 3, 36 parts')
    expect(within(decisions).getByRole('link', { name: 'See all 6' })).toHaveAttribute(
      'href',
      '#inbox',
    )
    const due = within(screen.getByRole('region', { name: 'Due next' }))
    // Held orders are left out of this list, so the list says so.
    expect(due.getByText(/^Orders not on hold\./)).toBeVisible()
    expect(due.getByRole('row', { name: /^WO-009/ })).toHaveTextContent(
      'Sintering, plant not recorded3 h past due4',
    )
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('exceptions'))).toBe(false)
  })

  it('shows a dash, never zero, for figures an older server does not send', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        Response.json(
          String(input).endsWith('/api/catalog')
            ? makeCatalog()
            : { ...emptyBoard, total_wip_orders: 2 },
        ),
      ),
    )
    render(<App />)
    expect(await screen.findByText('2 open orders.')).toBeVisible()
    for (const label of ['Largest stage', 'On quality hold', 'Due within 72 h']) {
      expect(screen.getByText(label).parentElement).toHaveTextContent('—')
    }
    expect(screen.queryByRole('region', { name: 'Needs a decision' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'Due next' })).toBeNull()
  })
})

describe('API and metric formatting', () => {
  it('renders missing and non-finite metrics as unavailable, not zero', () => {
    expect(fmt(null)).toBe('—')
    expect(fmt(undefined)).toBe('—')
    expect(fmt(Number.NaN)).toBe('—')
  })

  it('renders Pydantic array detail with field locations', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          ({
            ok: false,
            status: 422,
            statusText: 'Unprocessable Entity',
            json: async () => ({
              detail: [
                {
                  loc: ['body', 'demand_spike_pct'],
                  msg: 'Input should be less than or equal to 300',
                },
              ],
            }),
          }) as Response,
      ),
    )
    await expect(api('/api/schedule/simulate')).rejects.toThrow(
      'body → demand_spike_pct: Input should be less than or equal to 300',
    )
  })

  it('renders object-shaped API error details', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          ({
            ok: false,
            status: 409,
            statusText: 'Conflict',
            json: async () => ({ detail: { message: 'No schedulable work orders' } }),
          }) as Response,
      ),
    )
    await expect(api('/api/schedule/optimize')).rejects.toThrow('No schedulable work orders')
  })
})
