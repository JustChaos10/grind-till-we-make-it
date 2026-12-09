import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App, { Gantt, type Operation } from './App'
import { api, fmt } from './api'

const emptyBoard = {
  total_wip_orders: 0,
  avg_wip_age_hours: 0,
  queues: [],
  active_bottleneck_alerts: [],
}

function mockApi(datasetType = 'empty', seedSafe = true, datasetProfile?: string) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input)
    const body = path.endsWith('/api/flow-board')
      ? emptyBoard
      : path.endsWith('/api/catalog')
        ? { resources: [], work_orders: [] }
        : path.endsWith('/api/factory/metadata')
          ? { dataset_type: datasetType, dataset_profile: datasetProfile, seed_safe: seedSafe }
          : { message: 'Synthetic demo data loaded' }
    return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function makeCatalog() {
  return {
    resources: [
      {
        id: 'res-1',
        name: 'Furnace 1',
        plant: 'Example plant',
        stage: 'Sintering',
        status: 'ACTIVE',
      },
    ],
    work_orders: [
      {
        id: 'wo-1',
        wo_number: 'WO-001',
        sku_code: 'SKU-1',
        stage: 'Sintering',
        status: 'QUEUED',
        due_date_hours: 24,
        priority: 2,
      },
    ],
  }
}

function makeSimulation(
  dueDateImpact: Array<{
    work_order_id: string
    wo_number: string
    due_date_before_hours: number
    due_date_scenario_hours: number
    completion_before_hours: number
    completion_scenario_hours: number
    completion_delta_hours: number
    late_before: boolean
    late_scenario: boolean
    delay_delta_hours: number
  }> = [],
) {
  const operation = makeOperations(1)[0]
  return {
    scenario_inputs: { down_resource_ids: [], rush_order_ids: [], demand_spike_pct: 0 },
    reference_metrics: { late_orders: 1, avg_wip_age_hours: 12, throughput: 2 },
    scenario_metrics: { late_orders: 1, avg_wip_age_hours: 12, throughput: 2 },
    delta: {
      late_orders: 0,
      avg_wip_age_hours: 0,
      throughput: 0,
      bottleneck_before: null,
      bottleneck_after: null,
    },
    due_date_impact: dueDateImpact,
    why_late: [],
    gantt: [{ ...operation, batch_id: 'BATCH-1' }],
  }
}

function makeOperations(count: number): Operation[] {
  return Array.from({ length: count }, (_, index) => ({
    work_order_id: `id-${index}`,
    wo_number: `WO-${String(index + 1).padStart(3, '0')}`,
    sku_code: `SKU-${index + 1}`,
    resource_id: 'machine-1',
    resource_name: 'Molding Cell 1',
    plant: 'Synthetic plant',
    stage: 'Molding',
    batch_id: null,
    start_hour: index * 2,
    end_hour: index * 2 + 1,
    is_late: index === count - 1,
    delay_reason: index === count - 1 ? 'Capacity constraint' : null,
  }))
}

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

    expect(
      await screen.findByText('Synthetic MIM scenario · assumed values · no live ERP'),
    ).toBeVisible()
    expect(
      screen.getByText(/not Indo MIM production records or validated machine settings/),
    ).toBeVisible()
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
    expect(screen.getByText(/open a saved scenario in data details/i)).toBeVisible()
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

  it('identifies and focuses the selected screen when the API is unavailable', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'false')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Network error')))
    window.history.replaceState(null, '', '#board')
    render(<App />)
    await screen.findByRole('heading', { name: 'Connect to the IndoFlow API' })
    expect(screen.queryByRole('button', { name: /load synthetic/i })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Schedule optimizer' }))
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    expect(screen.getByText(/load factory data to generate a proposed schedule/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(screen.getByRole('heading', { name: 'Scenario lab' })).toHaveFocus()
    expect(
      screen.getByText(/load factory data to explore operational what-if scenarios/),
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
              },
        ),
      ),
    )
    render(<App />)

    expect(await screen.findByText('Age unavailable')).toBeVisible()
    expect(screen.queryByText(/—h/)).not.toBeInTheDocument()
    expect(screen.getByText('Average WIP age').parentElement).toHaveTextContent('—')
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

    fireEvent.click(await screen.findByRole('button', { name: /view schedule/i }))
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    expect(screen.getByRole('heading', { name: 'Generate a proposed schedule' })).toBeVisible()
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
    expect(screen.queryByRole('button', { name: /load synthetic example/i })).toBeNull()
    expect(screen.getByText('API data · no live ERP')).toBeVisible()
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
    expect(screen.queryByRole('button', { name: /load synthetic example/i })).toBeNull()
    expect(screen.queryByText('Clear for now')).toBeNull()
    expect(screen.getAllByText('—')).toHaveLength(2)

    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith('/api/seed'))).toBe(false)
  })

  it('does not infer dataset identity from a seed or catalog', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    const fetchMock = mockApi()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    expect(screen.getByText('API data · no live ERP')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Load synthetic example' }))
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/seed?only_safe=true&profile=compact',
        expect.objectContaining({ method: 'POST' }),
      ),
    )
    expect(await screen.findByText('API data · no live ERP')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText(/^Fetched /)).toBeVisible()
    expect(screen.getByText('API data · no live ERP')).toBeVisible()

    fetchMock.mockImplementation(async (input) =>
      Response.json(String(input).endsWith('/api/catalog') ? makeCatalog() : emptyBoard),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText('API data · no live ERP')).toBeVisible()
  })

  it('shows the API dataset classification and respects its demo reset guard', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    mockApi('mixed', false)
    render(<App />)

    expect(await screen.findByText('Synthetic and imported data · no live ERP')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Load synthetic example' })).toBeNull()
  })

  it('does not seed when the user cancels the confirmation', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'true')
    const fetchMock = mockApi()
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })

    fireEvent.click(screen.getByRole('button', { name: 'Load synthetic example' }))

    expect(window.confirm).toHaveBeenCalledOnce()
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/api/seed'))).toBe(false)
    expect(screen.getByText('API data · no live ERP')).toBeVisible()
  })

  it('keeps the demand control within the documented API range', async () => {
    mockApi()
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])

    const demand = screen.getByRole('slider', {
      name: 'Increase quantities in this model',
    }) as HTMLInputElement
    expect(demand.min).toBe('0')
    expect(demand.max).toBe('300')
    expect(demand.value).toBe('0')
    fireEvent.change(demand, { target: { value: '150' } })
    expect(demand.value).toBe('150')
    expect(screen.getAllByText('150%')).toHaveLength(2)
  })

  it('explains why optimization is unavailable and returns to the board when there are no work orders', async () => {
    const fetchMock = mockApi()
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    fireEvent.click(screen.getByRole('button', { name: 'Schedule optimizer' }))

    expect(screen.getByRole('heading', { name: 'No work orders to schedule' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run optimization' })).toBeDisabled()
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).endsWith('/api/schedule/optimize')),
    ).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Go to Flow board' }))
    expect(screen.getByRole('heading', { name: 'Production flow overview' })).toHaveFocus()
  })

  it('does not offer scenario simulation when the API has no work orders', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'false')
    const fetchMock = mockApi()
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])

    expect(
      screen.getByText('No schedulable work orders are available.').closest('[role="status"]'),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: /run scenario/i })).toBeDisabled()
    expect(
      screen.getByText(/ask your factory data administrator to add schedulable work orders/i),
    ).toBeVisible()
    expect(screen.queryByText(/load the synthetic example/i)).toBeNull()
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).endsWith('/api/schedule/simulate')),
    ).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Go to Flow board' }))
    expect(screen.getByRole('heading', { name: 'Production flow overview' })).toHaveFocus()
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

  it('marks model results as potentially out of date after a successful refresh', async () => {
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
        optimized: { ...metrics, furnace_batch_efficiency_pct: 77 },
        delta: {
          late_orders: 0,
          avg_wip_age_hours: 0,
          throughput: 0,
          furnace_batch_efficiency_pct: 5,
        },
      },
      gantt: { baseline: [], optimized: [] },
      why_late: { baseline: [], optimized: [] },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input)
        const body = path.endsWith('/api/flow-board')
          ? { ...emptyBoard, total_wip_orders: 1 }
          : path.endsWith('/api/catalog')
            ? makeCatalog()
            : path.endsWith('/api/schedule/optimize')
              ? comparison
              : makeSimulation()
        return Response.json(body)
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
    await screen.findByText('Proposed model schedule ready')
    const furnaceCard = screen.getByText('Furnace batch fill').closest('article')!
    expect(furnaceCard).toHaveTextContent('72%')
    expect(furnaceCard).toHaveTextContent('77%')
    expect(furnaceCard).toHaveTextContent('+5 pp')
    expect(
      screen.getByText('No late-order explanations were returned for this schedule.'),
    ).toBeTruthy()
    expect(screen.getByText('0 EXPLANATIONS')).toBeTruthy()
    expect(screen.queryByText('No late orders projected')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    expect(screen.queryByText(/Data was refreshed since this model run/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText(/Run optimization again after refreshing/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Run optimization' }))
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    await waitFor(() =>
      expect(screen.queryByText(/Run optimization again after refreshing/)).toBeNull(),
    )
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    await screen.findByRole('heading', { name: 'Simulation results' })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText(/Run the scenario again after refreshing/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    await waitFor(() =>
      expect(screen.queryByText(/Run the scenario again after refreshing/)).toBeNull(),
    )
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
    expect(screen.getByText('Refreshing API data…')).toHaveAttribute('role', 'status')
    await act(async () => {
      resolveRefresh?.({ ok: true, json: async () => emptyBoard } as Response)
    })
    expect(screen.queryByText('Refreshing API data…')).toBeNull()
    expect(screen.getByText(/^Fetched /)).toBeTruthy()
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
    expect(await screen.findByText('7 open work orders in this API snapshot')).toBeTruthy()

    await act(async () => {
      resolveFirst?.({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => emptyBoard,
      } as Response)
    })

    expect(screen.getByText('7 open work orders in this API snapshot')).toBeTruthy()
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
    expect(screen.getByText('Largest stage queue')).toBeTruthy()
    expect(screen.getByText('4 open work orders in this API snapshot')).toBeTruthy()
    expect(
      screen.getByText('Latest schedule identifies D-3 as the modeled busy-hours signal'),
    ).toBeTruthy()
    expect(screen.getByText('Stage queue')).toBeTruthy()
    expect(screen.getByText('Modeled busy-hours signal')).toBeTruthy()
    expect(screen.getByText(/validate constraints with a planner/i)).toBeTruthy()
    expect(screen.getByText('API data · no live ERP')).toBeTruthy()
  })

  it('renders and exposes every operation, including a long horizon', () => {
    const operations = makeOperations(120)
    const { container } = render(<Gantt operations={operations} maxHour={240} />)

    expect(screen.getByText(/120 operations across 1 resource · Timeline: 0–240h/)).toBeTruthy()
    const bars = container.querySelectorAll('.gantt-bar')
    expect(bars).toHaveLength(100)
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(20)
    const last = screen.getByRole('button', { name: /WO-120, SKU-120.*late.*Capacity constraint/ })
    expect(Number.parseFloat((last as HTMLButtonElement).style.width)).toBeCloseTo(0.4167, 3)
    expect(last.querySelector('span')).toHaveAttribute('aria-hidden', 'true')
    fireEvent.click(last)
    expect(document.querySelector('.gantt-detail')?.textContent).toContain('Capacity constraint')
  })

  it('shows batch and on-time details and returns focus after Escape', async () => {
    const operation = { ...makeOperations(1)[0], batch_id: 'B-42', is_late: false }
    render(<Gantt operations={[operation]} maxHour={24} />)
    const bar = screen.getByRole('button', { name: /on time.*batch B-42/i })
    expect(screen.getByRole('region', { name: /schedule timeline/i })).toHaveAttribute(
      'tabindex',
      '0',
    )
    expect(bar).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(bar)
    const details = screen.getByRole('region', { name: /selected operation details/i })
    expect(bar).toHaveAttribute('aria-expanded', 'true')
    expect(bar).toHaveAttribute('aria-controls', details.id)
    expect(details).toHaveFocus()
    expect(screen.getByText('Batch B-42')).toBeTruthy()
    expect(screen.getByText('On time at scheduled completion')).toBeTruthy()
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(bar).toHaveFocus())
  })

  it('prevents submitting selections removed by a catalog refresh', async () => {
    let refreshed = false
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      if (path.endsWith('/api/schedule/simulate')) return Response.json(makeSimulation())
      if (path.endsWith('/api/catalog')) {
        const catalog = makeCatalog()
        if (refreshed) {
          catalog.resources[0].status = 'DOWN'
          catalog.work_orders[0].id = 'wo-2'
        }
        return Response.json(catalog)
      }
      return Response.json({ ...emptyBoard, total_wip_orders: 1 })
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    const machine = screen.getByRole('combobox', { name: 'Machine unavailable' })
    const rush = screen.getByRole('combobox', { name: 'Priority rush order' })
    fireEvent.change(machine, { target: { value: 'res-1' } })
    fireEvent.change(rush, { target: { value: 'wo-1' } })
    refreshed = true
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    await waitFor(() => expect(machine).toHaveAccessibleDescription(/no longer available/i))
    expect(rush).toHaveAccessibleDescription(/no longer available/i)
    expect(machine).toHaveValue('res-1')
    expect(rush).toHaveValue('wo-1')
    expect(screen.getByRole('button', { name: /run scenario/i })).toBeDisabled()
    expect(
      fetchMock.mock.calls.some(([path]) => String(path).endsWith('/api/schedule/simulate')),
    ).toBe(false)
    fireEvent.change(machine, { target: { value: '' } })
    fireEvent.change(rush, { target: { value: 'wo-2' } })
    expect(screen.getByRole('button', { name: /run scenario/i })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([path]) => String(path).endsWith('/api/schedule/simulate')),
      ).toBe(true),
    )
  })

  it('sends distinct scenario changes and links indexed errors to the submitted row', async () => {
    const catalog = makeCatalog()
    catalog.resources.push({ ...catalog.resources[0], id: 'res-2', name: 'Furnace 2' })
    catalog.work_orders.push({ ...catalog.work_orders[0], id: 'wo-2', wo_number: 'WO-002' })
    const requests: unknown[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input)
        if (path.endsWith('/api/schedule/simulate')) {
          requests.push(JSON.parse(String(init?.body)))
          return Response.json(
            {
              detail: [
                { loc: ['body', 'rush_order_ids', 1], msg: 'WO-002 is no longer available' },
              ],
            },
            { status: 422 },
          )
        }
        return Response.json(
          path.endsWith('/api/catalog') ? catalog : { ...emptyBoard, total_wip_orders: 2 },
        )
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    const run = screen.getByRole('button', { name: 'Run scenario' })
    const firstOrder = screen.getByRole('combobox', { name: 'Priority rush order' })
    fireEvent.change(firstOrder, { target: { value: 'wo-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add work order change' }))
    const secondOrder = screen.getByRole('combobox', { name: 'Priority rush order 2' })
    fireEvent.change(secondOrder, { target: { value: 'wo-1' } })
    expect(run).toBeDisabled()
    expect(secondOrder).toHaveAccessibleDescription(/Choose each work order once/)
    fireEvent.change(secondOrder, { target: { value: 'wo-2' } })

    fireEvent.change(screen.getByRole('combobox', { name: 'Machine unavailable' }), {
      target: { value: 'res-1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add machine outage' }))
    fireEvent.change(screen.getByRole('combobox', { name: 'Machine unavailable 2' }), {
      target: { value: 'res-2' },
    })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Limit outage to a time window 2' }))
    const start = screen.getByRole('spinbutton', { name: 'Outage start hour 2' })
    fireEvent.change(start, { target: { value: '0' } })
    expect(start).toHaveAccessibleDescription(/Enter a valid start and end hour/)
    expect(run).toBeDisabled()
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Outage end hour 2' }), {
      target: { value: '4.5' },
    })
    fireEvent.click(run)

    await waitFor(() =>
      expect(secondOrder).toHaveAccessibleDescription(/WO-002 is no longer available/),
    )
    expect(firstOrder).toHaveAttribute('aria-invalid', 'false')
    expect(requests).toEqual([
      {
        down_resource_ids: ['res-1'],
        resource_outages: [{ resource_id: 'res-2', start_hour: 0, end_hour: 4.5 }],
        rush_order_ids: ['wo-1', 'wo-2'],
        demand_spike_pct: 0,
        time_limit_seconds: 3,
      },
    ])
    fireEvent.click(screen.getByRole('button', { name: 'Reset inputs' }))
    expect(secondOrder).not.toBeInTheDocument()
    expect(
      screen.queryByRole('combobox', { name: 'Machine unavailable 2' }),
    ).not.toBeInTheDocument()
  })

  it('associates scenario validation errors with controls and retains other errors', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input)
        if (path.endsWith('/api/schedule/simulate')) {
          return Response.json(
            {
              detail: [
                { loc: ['body', 'demand_spike_pct'], msg: 'Invalid demand' },
                { loc: ['body', 'down_resource_ids', 0], msg: 'Invalid machine' },
                { loc: ['body', 'rush_order_ids', 0], msg: 'Invalid order' },
                { loc: ['body', 'other'], msg: 'Other problem' },
              ],
            },
            { status: 422 },
          )
        }
        return Response.json(
          path.endsWith('/api/catalog') ? makeCatalog() : { ...emptyBoard, total_wip_orders: 1 },
        )
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))
    const slider = screen.getByRole('slider', { name: 'Increase quantities in this model' })
    await waitFor(() => expect(slider).toHaveAttribute('aria-invalid', 'true'))
    expect(slider).toHaveAccessibleDescription(/Invalid demand/)
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Check the highlighted scenario inputs. Other problem')
    expect(alert).not.toHaveTextContent(/Invalid demand|Invalid machine|Invalid order|body|other →/)
    const machine = screen.getByRole('combobox', { name: 'Machine unavailable' })
    const rush = screen.getByRole('combobox', { name: 'Priority rush order' })
    expect(machine).toHaveAccessibleDescription(/Invalid machine/)
    expect(rush).toHaveAccessibleDescription(/Invalid order/)
    fireEvent.change(machine, { target: { value: 'res-1' } })
    expect(machine).toHaveAttribute('aria-invalid', 'false')
    expect(machine).not.toHaveAccessibleDescription(/Invalid machine/)
    expect(rush).toHaveAttribute('aria-invalid', 'true')
    fireEvent.change(rush, { target: { value: 'wo-1' } })
    fireEvent.change(slider, { target: { value: '25' } })
    expect(rush).toHaveAttribute('aria-invalid', 'false')
    expect(slider).toHaveAttribute('aria-invalid', 'false')
    expect(rush).not.toHaveAccessibleDescription(/Invalid order/)
    expect(slider).not.toHaveAccessibleDescription(/Invalid demand/)
  })

  it('does not attach a late validation error to an edited scenario field', async () => {
    let reply!: (response: Response) => void
    const pending = new Promise<Response>((resolve) => {
      reply = resolve
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input)
        if (path.endsWith('/api/schedule/simulate')) return pending
        return Response.json(
          path.endsWith('/api/catalog') ? makeCatalog() : { ...emptyBoard, total_wip_orders: 1 },
        )
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))
    const slider = screen.getByRole('slider', { name: 'Increase quantities in this model' })
    fireEvent.change(slider, { target: { value: '25' } })
    reply(
      Response.json(
        { detail: [{ loc: ['body', 'demand_spike_pct'], msg: 'Invalid demand' }] },
        { status: 422 },
      ),
    )
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid demand')
    expect(screen.getByRole('alert')).not.toHaveTextContent('demand_spike_pct')
    expect(slider).toHaveAttribute('aria-invalid', 'false')
    expect(slider).not.toHaveAccessibleDescription(/Invalid demand/)
  })

  it('summarizes mapped validation errors without repeating inline messages', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input)
        if (path.endsWith('/api/schedule/simulate')) {
          return Response.json(
            { detail: [{ loc: ['body', 'demand_spike_pct'], msg: 'Invalid demand' }] },
            { status: 422 },
          )
        }
        return Response.json(
          path.endsWith('/api/catalog') ? makeCatalog() : { ...emptyBoard, total_wip_orders: 1 },
        )
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Check the highlighted scenario inputs.',
    )
    expect(screen.getByRole('alert')).not.toHaveTextContent(/Invalid demand|demand_spike_pct|body/)
    expect(
      screen.getByRole('slider', { name: 'Increase quantities in this model' }),
    ).toHaveAccessibleDescription(/Invalid demand/)
  })

  it('distinguishes returned scenario inputs from the submitted request', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      const body = path.endsWith('/api/flow-board')
        ? { ...emptyBoard, total_wip_orders: 1 }
        : path.endsWith('/api/catalog')
          ? makeCatalog()
          : path.endsWith('/api/schedule/simulate')
            ? {
                ...makeSimulation(),
                reference_metrics: {
                  late_orders: 1,
                  avg_wip_age_hours: 12,
                  throughput: 2,
                  throughput_horizon_hours: 168,
                },
                scenario_metrics: {
                  late_orders: 1,
                  avg_wip_age_hours: 12,
                  throughput: 3,
                  throughput_horizon_hours: 72,
                },
                delta: { ...makeSimulation().delta, throughput: 1 },
                scenario_inputs: {
                  down_resource_ids: ['res-1', 'unknown-resource'],
                  rush_order_ids: ['unknown-order'],
                  demand_spike_pct: 10,
                },
              }
            : { message: 'ok' }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    fireEvent.change(screen.getByLabelText('Machine unavailable'), { target: { value: 'res-1' } })
    fireEvent.change(screen.getByLabelText('Priority rush order'), { target: { value: 'wo-1' } })
    fireEvent.change(screen.getByRole('slider', { name: 'Increase quantities in this model' }), {
      target: { value: '25' },
    })
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))

    expect(
      await screen.findByText(
        /Resource outages: Furnace 1 \(res-1\), unknown-resource · Priority orders: unknown-order · Demand increase: 10%/,
      ),
    ).toBeTruthy()
    expect(
      screen.getByText(
        /Submitted inputs: Resource outage: Furnace 1 \(res-1\) · Priority order: WO-001 \(wo-1\) · Demand increase: 25%/,
      ),
    ).toBeTruthy()
    expect(
      screen.getByText(/reference 168 hours; scenario 72 hours.*cannot be compared/),
    ).toBeTruthy()
    const throughputCard = screen.getByText('Throughput').closest('article')!
    expect(within(throughputCard).getByText('Unavailable:')).toBeTruthy()
    expect(screen.getByText('Projected effect under the modeled scenario quantities')).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Scenario schedule' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /WO-001.*late.*BATCH-1/i })).toBeTruthy()
    const request = fetchMock.mock.calls.find(([input]) =>
      String(input).endsWith('/api/schedule/simulate'),
    )
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({
      down_resource_ids: ['res-1'],
      rush_order_ids: ['wo-1'],
      demand_spike_pct: 25,
      time_limit_seconds: 3,
    })
    fireEvent.click(screen.getByRole('button', { name: 'Reset inputs' }))
    expect(screen.getByLabelText('Machine unavailable')).toHaveValue('')
    expect(screen.getByLabelText('Priority rush order')).toHaveValue('')
    expect(screen.getByRole('slider', { name: 'Increase quantities in this model' })).toHaveValue(
      '0',
    )
    expect(
      screen.getByText(/Inputs changed since this run/).closest('[role="status"]'),
    ).toBeTruthy()
    expect(
      fetchMock.mock.calls.filter(([input]) => String(input).endsWith('/api/schedule/simulate')),
    ).toHaveLength(1)
  })

  it('reuses the optimization key after a failed request and starts a new key on request', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _options?: RequestInit) => {
      const path = String(input)
      if (path.endsWith('/api/schedule/optimize'))
        return Response.json({ detail: 'Try again' }, { status: 503 })
      return Response.json(
        path.endsWith('/api/flow-board') ? { ...emptyBoard, total_wip_orders: 1 } : makeCatalog(),
      )
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
    await screen.findByRole('button', { name: 'Retry optimization' })
    fireEvent.click(screen.getByRole('button', { name: 'Retry optimization' }))
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([path]) => String(path).endsWith('/api/schedule/optimize')),
      ).toHaveLength(2),
    )
    await screen.findByRole('button', { name: 'Retry optimization' })
    const calls = fetchMock.mock.calls.filter(([path]) =>
      String(path).endsWith('/api/schedule/optimize'),
    )
    const key = (calls[0][1] as RequestInit).headers as Record<string, string>
    expect(
      ((calls[1][1] as RequestInit).headers as Record<string, string>)['Idempotency-Key'],
    ).toBe(key['Idempotency-Key'])
    const profile = screen.getByLabelText('Solver objective')
    expect(
      within(profile).getByRole('option', { name: 'Maximize on-time orders' }),
    ).toBeInTheDocument()
    expect(profile).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'start a new optimization' }))
    fireEvent.change(profile, { target: { value: 'due_dates' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run optimization' }))
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([path]) => String(path).endsWith('/api/schedule/optimize')),
      ).toHaveLength(3),
    )
    const latest = fetchMock.mock.calls.filter(([path]) =>
      String(path).endsWith('/api/schedule/optimize'),
    )[2]
    expect(
      ((latest[1] as RequestInit).headers as Record<string, string>)['Idempotency-Key'],
    ).not.toBe(key['Idempotency-Key'])
    expect(JSON.parse(String(latest[1]?.body))).toEqual({
      time_limit_seconds: 3,
      objective_profile: 'due_dates',
    })
  })

  it('pins a timeline operation and sends its saved operation ID with the next run', async () => {
    const operation = makeOperations(1)[0]
    const metrics = {
      late_orders: 0,
      avg_wip_age_hours: 10,
      throughput: 1,
      throughput_horizon_hours: 168,
      furnace_batch_efficiency_pct: 0,
      makespan_hours: 1,
      bottleneck_resource_id: null,
      resource_busy_hours: {},
      weighted_tardiness_hours: 0,
    }
    const optimizeBodies: string[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input)
      if (path.endsWith('/api/schedule/optimize')) optimizeBodies.push(String(init?.body))
      const body = path.endsWith('/api/flow-board')
        ? { ...emptyBoard, total_wip_orders: 1 }
        : path.endsWith('/api/catalog')
          ? makeCatalog()
          : path.endsWith('/api/schedule/optimize')
            ? {
                comparison: {
                  baseline: { ...metrics, schedule_version_id: 'baseline-1' },
                  optimized: { ...metrics, schedule_version_id: 'proposed-1' },
                  delta: {
                    late_orders: 0,
                    avg_wip_age_hours: 0,
                    throughput: 0,
                    furnace_batch_efficiency_pct: 0,
                  },
                },
                gantt: { baseline: [operation], optimized: [operation] },
                why_late: { baseline: [], optimized: [] },
              }
            : path.endsWith('/api/schedules/proposed-1')
              ? {
                  operations: [
                    {
                      id: 'saved-op-7',
                      work_order_id: operation.work_order_id,
                      resource_id: operation.resource_id,
                      stage: operation.stage,
                      start_hour: operation.start_hour,
                      end_hour: operation.end_hour,
                      batch_id: null,
                      modeled_wait_hours: 0,
                    },
                  ],
                }
              : { message: 'ok' }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
    await screen.findByText('Proposed model schedule ready')
    fireEvent.click(screen.getAllByRole('button', { name: /WO-001/ })[0])
    fireEvent.click(
      await screen.findByRole('button', { name: 'Pin this machine and time for the next run' }),
    )
    expect(
      await screen.findByText('Pinned. The next optimization keeps this machine and time.'),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Remove pin' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /^Run optimization$/ }))
    await waitFor(() => expect(optimizeBodies).toHaveLength(2))
    expect(JSON.parse(optimizeBodies[1]).pin_operation_ids).toEqual(['saved-op-7'])
  })

  it('drops a timeline pin when the shown run changes while the saved run loads', async () => {
    const operation = makeOperations(1)[0]
    const metrics = {
      late_orders: 0,
      avg_wip_age_hours: 10,
      throughput: 1,
      throughput_horizon_hours: 168,
      furnace_batch_efficiency_pct: 0,
      makespan_hours: 1,
      bottleneck_resource_id: null,
      resource_busy_hours: {},
      weighted_tardiness_hours: 0,
    }
    const optimizeBodies: string[] = []
    let openGate: () => void = () => {}
    const detailGate = new Promise<void>((resolve) => {
      openGate = resolve
    })
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input)
      if (path.endsWith('/api/schedule/optimize')) optimizeBodies.push(String(init?.body))
      if (path.endsWith('/api/schedules/proposed-1')) await detailGate
      const body = path.endsWith('/api/flow-board')
        ? { ...emptyBoard, total_wip_orders: 1 }
        : path.endsWith('/api/catalog')
          ? makeCatalog()
          : path.endsWith('/api/schedule/optimize')
            ? {
                comparison: {
                  baseline: { ...metrics, schedule_version_id: 'baseline-1' },
                  optimized: { ...metrics, schedule_version_id: 'proposed-1' },
                  delta: {
                    late_orders: 0,
                    avg_wip_age_hours: 0,
                    throughput: 0,
                    furnace_batch_efficiency_pct: 0,
                  },
                },
                gantt: { baseline: [operation], optimized: [operation] },
                why_late: { baseline: [], optimized: [] },
              }
            : path.endsWith('/api/schedules/proposed-1')
              ? {
                  operations: [
                    {
                      id: 'saved-op-7',
                      work_order_id: operation.work_order_id,
                      resource_id: operation.resource_id,
                      stage: operation.stage,
                      start_hour: operation.start_hour,
                      end_hour: operation.end_hour,
                      batch_id: null,
                      modeled_wait_hours: 0,
                    },
                  ],
                }
              : { message: 'ok' }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
    await screen.findByText('Proposed model schedule ready')
    fireEvent.click(screen.getAllByRole('button', { name: /WO-001/ })[0])
    fireEvent.click(
      await screen.findByRole('button', { name: 'Pin this machine and time for the next run' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Baseline' }))
    await act(async () => openGate())
    fireEvent.click(screen.getByRole('button', { name: /^Run optimization$/ }))
    await waitFor(() => expect(optimizeBodies).toHaveLength(2))
    expect(JSON.parse(optimizeBodies[1]).pin_operation_ids).toBeUndefined()
  })

  it('posts one optimizer request and labels the API result as a proposed schedule', async () => {
    let finishOptimize: ((response: Response) => void) | undefined
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      if (path.endsWith('/api/schedule/optimize')) {
        return await new Promise<Response>((resolve) => {
          finishOptimize = resolve
        })
      }
      const body = path.endsWith('/api/flow-board')
        ? { ...emptyBoard, total_wip_orders: 1 }
        : path.endsWith('/api/catalog')
          ? makeCatalog()
          : { message: 'ok' }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getByRole('button', { name: 'Run comparison' }))
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([input]) => String(input).endsWith('/api/schedule/optimize')),
      ).toHaveLength(1),
    )
    const optimizeButton = screen.getByRole('button', { name: /running model/i })
    expect(optimizeButton).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Flow board' }))

    const metrics = {
      late_orders: 1,
      avg_wip_age_hours: 12,
      throughput: 2,
      throughput_horizon_hours: 168,
      furnace_batch_efficiency_pct: 72,
      makespan_hours: 42,
      bottleneck_resource_id: 'res-1',
      resource_busy_hours: { 'res-1': 18 },
      weighted_tardiness_hours: 4,
    }
    const operations = makeOperations(1)
    await act(async () =>
      finishOptimize?.({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({
          comparison: {
            baseline: {
              ...metrics,
              late_orders: 2,
              avg_wip_age_hours: 12,
              schedule_version_id: 'baseline-1',
            },
            optimized: {
              ...metrics,
              late_orders: 1,
              avg_wip_age_hours: 13,
              throughput: 2,
              furnace_batch_efficiency_pct: null,
              schedule_version_id: 'proposed-1',
            },
            delta: {
              late_orders: -1,
              avg_wip_age_hours: 1,
              throughput: 0,
              furnace_batch_efficiency_pct: null,
            },
          },
          gantt: { baseline: operations, optimized: operations },
          why_late: {
            baseline: [],
            optimized: Array.from({ length: 10 }, (_, index) => ({
              work_order_id: `wo-${index + 1}`,
              wo_number: `WO-${String(index + 1).padStart(3, '0')}`,
              due_date_hours: 24,
              completion_hours: 30,
              delay_hours: 6,
              priority: 2,
              explanation: 'Capacity constraint',
            })),
          },
        }),
      } as Response),
    )

    expect(screen.getByRole('heading', { name: 'Production flow overview' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Schedule optimizer' }))
    expect(await screen.findByText('Proposed model schedule ready')).toBeTruthy()
    expect(
      screen.getByText('All returned operations · hours from the model planning origin'),
    ).toBeTruthy()
    expect(screen.getByText(/completed within 168 hours/)).toBeTruthy()
    expect(screen.getByText(/not utilization or OEE/)).toBeTruthy()
    const deltaLabels = Array.from(document.querySelectorAll('.delta-chip')).map((chip) =>
      chip.textContent?.replace(/\s+/g, ' ').trim(),
    )
    expect(deltaLabels).toEqual([
      'Improved · -1 orders',
      'Unchanged · 0 h',
      'Worsened · +1 hours',
      'Unchanged · 0 orders',
      'Unavailable',
    ])
    const summary = screen.getByRole('region', { name: 'Decision summary' })
    expect(summary).toHaveTextContent(
      'Better on lateness: 1 fewer late order, the same priority-weighted late hours.',
    )
    expect(summary).toHaveTextContent('Validation receipt not recorded for this run')
    const lateOrders = screen.getByRole('region', { name: 'Late order explanations' })
    expect(lateOrders).toHaveAttribute('tabindex', '0')
    expect(within(lateOrders).getByRole('table')).toBeTruthy()
    expect(within(lateOrders).getByRole('columnheader', { name: 'Due' })).toBeTruthy()
    expect(within(lateOrders).getByRole('columnheader', { name: 'Completion' })).toBeTruthy()
    const lastOrder = within(lateOrders).getByRole('row', { name: /WO-010/ })
    expect(within(lastOrder).getByText('24h')).toBeTruthy()
    expect(within(lastOrder).getByText('30h')).toBeTruthy()
    expect(within(lastOrder).getByText('2')).toBeTruthy()
    fireEvent.click(within(lateOrders).getByRole('button', { name: 'WO-001' }))
    expect(screen.getByLabelText('Work order')).toHaveValue('WO-001')
    expect(screen.getByText(/baseline-1/)).toBeTruthy()
    expect(screen.getByText(/proposed-1/)).toBeTruthy()
    const request = fetchMock.mock.calls.find(([input]) =>
      String(input).endsWith('/api/schedule/optimize'),
    )
    expect(request?.[1]?.method).toBe('POST')
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({ time_limit_seconds: 3 })
  })

  it('announces optimization progress and completion on each run, and reports failures', async () => {
    let finish: ((response: Response) => void) | undefined
    const metrics = {
      late_orders: 1,
      avg_wip_age_hours: 12,
      throughput: 2,
      furnace_batch_efficiency_pct: 72,
      makespan_hours: 42,
      resource_busy_hours: {},
    }
    const result = {
      comparison: {
        baseline: metrics,
        optimized: metrics,
        delta: {
          late_orders: 0,
          avg_wip_age_hours: 0,
          throughput: 0,
          furnace_batch_efficiency_pct: 0,
        },
      },
      gantt: { baseline: [], optimized: [] },
      why_late: { baseline: [], optimized: [] },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/schedule/optimize')) {
          return await new Promise<Response>((resolve) => {
            finish = resolve
          })
        }
        return Response.json(
          String(input).endsWith('/api/catalog')
            ? makeCatalog()
            : { ...emptyBoard, total_wip_orders: 1 },
        )
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getByRole('button', { name: 'Schedule optimizer' }))
    const status = screen.getByRole('status', { name: 'Optimization run status' })
    expect(status).toBeEmptyDOMElement()

    for (let run = 0; run < 2; run++) {
      fireEvent.click(screen.getByRole('button', { name: 'Run optimization' }))
      expect(status).toHaveTextContent('The model is running.')
      await act(async () => finish?.(Response.json(result)))
      expect(status).toHaveTextContent('Optimization complete. Results are available below.')
    }
    fireEvent.click(screen.getByRole('button', { name: 'Run optimization' }))
    await act(async () =>
      finish?.(Response.json({ detail: 'Optimization failed' }, { status: 500 })),
    )
    expect(status).toBeEmptyDOMElement()
    expect(screen.getByRole('alert')).toHaveTextContent('Optimization failed')
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(
      screen.getByText('The latest optimization failed. Showing the last successful result.'),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry optimization' }))
    await act(async () => finish?.(Response.json(result)))
    expect(
      screen.queryByText('The latest optimization failed. Showing the last successful result.'),
    ).not.toBeInTheDocument()
  })

  it('announces scenario progress and completion on each run, and reports failures', async () => {
    let finish: ((response: Response) => void) | undefined
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/schedule/simulate')) {
          return await new Promise<Response>((resolve) => {
            finish = resolve
          })
        }
        return Response.json(
          String(input).endsWith('/api/catalog')
            ? makeCatalog()
            : { ...emptyBoard, total_wip_orders: 1 },
        )
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    const status = screen.getByRole('status', { name: 'Scenario run status' })
    expect(status).toBeEmptyDOMElement()

    for (let run = 0; run < 2; run++) {
      fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
      expect(status).toHaveTextContent('Simulating scenario.')
      await act(async () => finish?.(Response.json(makeSimulation())))
      expect(status).toHaveTextContent('Simulation complete. Results are available below.')
    }

    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    expect(status).toHaveTextContent('Simulating scenario.')
    await act(async () => finish?.(Response.json({ detail: 'Simulation failed' }, { status: 500 })))
    expect(status).toBeEmptyDOMElement()
    expect(screen.getByRole('alert')).toHaveTextContent('Simulation failed')
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(
      screen.getByText('The latest simulation failed. Showing the last successful result.'),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    await act(async () => finish?.(Response.json(makeSimulation())))
    expect(
      screen.queryByText('The latest simulation failed. Showing the last successful result.'),
    ).not.toBeInTheDocument()
  })

  it('sends only one scenario request when Run is clicked repeatedly while pending', async () => {
    let finishSimulation: ((response: Response) => void) | undefined
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      if (path.endsWith('/api/schedule/simulate')) {
        return await new Promise<Response>((resolve) => {
          finishSimulation = resolve
        })
      }
      const body = path.endsWith('/api/flow-board')
        ? { ...emptyBoard, total_wip_orders: 1 }
        : path.endsWith('/api/catalog')
          ? makeCatalog()
          : { message: 'ok' }
      return { ok: true, status: 200, statusText: 'OK', json: async () => body } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    const run = screen.getByRole('button', { name: /run scenario/i })

    fireEvent.click(run)
    fireEvent.click(run)

    expect(
      fetchMock.mock.calls.filter(([input]) => String(input).endsWith('/api/schedule/simulate')),
    ).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Flow board' }))
    await act(async () =>
      finishSimulation?.({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () =>
          makeSimulation([
            {
              work_order_id: 'impact-1',
              wo_number: 'WO-EARLIER',
              due_date_before_hours: 24,
              due_date_scenario_hours: 24,
              completion_before_hours: 30,
              completion_scenario_hours: 28,
              completion_delta_hours: -2,
              late_before: true,
              late_scenario: true,
              delay_delta_hours: -2,
            },
            {
              work_order_id: 'impact-2',
              wo_number: 'WO-LATER',
              due_date_before_hours: 24,
              due_date_scenario_hours: 24,
              completion_before_hours: 22,
              completion_scenario_hours: 25,
              completion_delta_hours: 3,
              late_before: false,
              late_scenario: true,
              delay_delta_hours: 1,
            },
            {
              work_order_id: 'impact-3',
              wo_number: 'WO-DUE-CHANGE',
              due_date_before_hours: 24,
              due_date_scenario_hours: 20,
              completion_before_hours: 22,
              completion_scenario_hours: 22,
              completion_delta_hours: 0,
              late_before: false,
              late_scenario: true,
              delay_delta_hours: 2,
            },
          ]),
      } as Response),
    )
    expect(screen.getByRole('heading', { name: 'Production flow overview' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Scenario lab' }))
    expect(await screen.findByRole('heading', { name: 'Scenario schedule' })).toBeTruthy()
    const impact = screen.getByRole('region', { name: 'Due-date impact by work order' })
    expect(impact).toHaveAttribute('tabindex', '0')
    expect(impact.querySelector('table')).toBeTruthy()
    const rows = Array.from(impact.querySelectorAll('tbody tr')).map((row) =>
      Array.from(row.querySelectorAll('th, td')).map((cell) => cell.textContent),
    )
    expect(rows).toEqual([
      ['WO-EARLIER', '24h', '24h', '30h', '28h', 'Late', 'Late', '-2h', '-2h'],
      ['WO-LATER', '24h', '24h', '22h', '25h', 'On track', 'Late', '+3h', '+1h'],
      ['WO-DUE-CHANGE', '24h', '20h', '22h', '22h', 'On track', 'Late', '0h', '+2h'],
    ])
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
