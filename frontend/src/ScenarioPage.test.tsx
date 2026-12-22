import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { emptyBoard, mockApi, makeCatalog, makeSimulation } from './test/fixtures'

afterEach(() => {
  cleanup()
  window.history.replaceState(null, '', window.location.pathname)
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('scenario lab page', () => {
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
