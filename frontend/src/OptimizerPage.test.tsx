import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { emptyBoard, mockApi, makeCatalog, makeSimulation, makeOperations } from './test/fixtures'

afterEach(() => {
  cleanup()
  window.history.replaceState(null, '', window.location.pathname)
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('schedule optimizer page', () => {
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
    await screen.findByRole('region', { name: 'Decision summary' })
    const fill = screen.getByRole('row', { name: /Average furnace fill/, hidden: true })
    expect(fill).toHaveTextContent('72%77%')
    expect(fill).toHaveTextContent('Better+5 points')
    // One order is late but no reason came back, so the page must not read as "none late".
    expect(
      screen.getByText('No late-order details were returned for the proposed plan.'),
    ).toBeTruthy()
    expect(screen.queryByText('No order is late in the proposed plan.')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    expect(screen.queryByText(/Factory data was refreshed after this plan was made/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(
      await screen.findByText(/Factory data was refreshed after this plan was made/),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Run optimization' }))
    expect(screen.getByRole('heading', { name: 'Schedule optimizer' })).toHaveFocus()
    await waitFor(() =>
      expect(screen.queryByText(/Factory data was refreshed after this plan was made/)).toBeNull(),
    )
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    fireEvent.click(screen.getByRole('tab', { name: 'Plan for a disruption' }))
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    await screen.findByRole('heading', { name: /^With nothing changed,/ })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(await screen.findByText(/refreshed since this run. Run the scenario again/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    await waitFor(() =>
      expect(screen.queryByText(/refreshed since this run. Run the scenario again/)).toBeNull(),
    )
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
    const profile = screen.getByLabelText('Planning goal')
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

  it.each([
    ['from the timeline row, without a download', 'saved-op-7', 0],
    ['from the saved run when an older answer has none', undefined, 1],
  ])('pins an operation and sends its saved ID %s', async (_, rowId, downloads) => {
    const operation = { ...makeOperations(1)[0], operation_id: rowId }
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
    await screen.findByRole('region', { name: 'Decision summary' })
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
    expect(
      fetchMock.mock.calls.filter(([path]) => String(path).endsWith('/api/schedules/proposed-1')),
    ).toHaveLength(downloads)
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
                  optimized: {
                    ...metrics,
                    schedule_version_id: `proposed-${optimizeBodies.length}`,
                  },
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
    await screen.findByRole('region', { name: 'Decision summary' })
    fireEvent.click(screen.getAllByRole('button', { name: /WO-001/ })[0])
    fireEvent.click(
      await screen.findByRole('button', { name: 'Pin this machine and time for the next run' }),
    )
    // A second run replaces the shown plan before the first plan's saved steps arrive.
    fireEvent.click(screen.getByRole('button', { name: /^Run optimization$/ }))
    expect(await screen.findByText(/proposed-2/)).toBeInTheDocument()
    await act(async () => openGate())
    fireEvent.click(screen.getByRole('button', { name: /^Run optimization$/ }))
    await waitFor(() => expect(optimizeBodies).toHaveLength(3))
    expect(JSON.parse(optimizeBodies[2]).pin_operation_ids).toBeUndefined()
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
    const optimizeButton = screen.getByRole('button', { name: /optimizing/i })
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
    expect(await screen.findByRole('region', { name: 'Decision summary' })).toBeTruthy()
    const summary = screen.getByRole('region', { name: 'Decision summary' })
    expect(
      within(summary).getByRole('heading', {
        level: 2,
        name: 'The proposed plan has 1 late order. The FIFO reference has 2.',
      }),
    ).toBeInTheDocument()
    expect(summary).toHaveTextContent('The cost: orders are 1 h older on average when they finish.')
    expect(summary).toHaveTextContent('No record of the independent checks for this plan')
    expect(summary).toHaveTextContent('Average fill not reported')
    const change = (name: RegExp) =>
      within(screen.getByRole('row', { name, hidden: true }))
        .getAllByRole('cell', { hidden: true })
        .at(-1)?.textContent
    expect(change(/^Late orders/)).toBe('Better−1 order')
    expect(change(/^Priority-weighted late hours/)).toBe('Same')
    expect(change(/^Average order age/)).toBe('Worse+1 h')
    expect(change(/^Orders completed within 168 h/)).toBe('Same')
    expect(change(/^Average furnace fill/)).toBe('Unavailable')
    expect(screen.getByText(/Not measured utilization/)).toBeTruthy()
    const lateOrders = screen.getByRole('region', { name: 'Late orders in the proposed plan' })
    expect(lateOrders).toHaveAttribute('tabindex', '0')
    expect(within(lateOrders).getByRole('table')).toBeTruthy()
    expect(within(lateOrders).getByRole('columnheader', { name: 'Due' })).toBeTruthy()
    expect(within(lateOrders).getByRole('columnheader', { name: 'Finishes' })).toBeTruthy()
    const lastOrder = within(lateOrders).getByRole('row', { name: /WO-010/ })
    expect(within(lastOrder).getByText('hour 24')).toBeTruthy()
    expect(within(lastOrder).getByText('hour 30')).toBeTruthy()
    expect(within(lastOrder).getByText('2')).toBeTruthy()
    expect(screen.getByText(/^Proposed plan: every planned step/)).toBeInTheDocument()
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
      expect(status).toHaveTextContent('Searching for a plan.')
      await act(async () => finish?.(Response.json(result)))
      expect(status).toHaveTextContent('Optimization complete. Results are available below.')
    }
    // The result is still there after a look at another page.
    fireEvent.click(screen.getByRole('button', { name: 'Flow board' }))
    expect(screen.getByRole('heading', { name: 'Production flow overview' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Schedule optimizer' }))
    expect(screen.queryByText('No plan yet')).toBeNull()
    expect(screen.getByRole('status', { name: 'Optimization run status' })).toBe(status)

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
})
