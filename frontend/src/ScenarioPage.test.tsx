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

function openDisruption() {
  fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
  fireEvent.click(screen.getByRole('tab', { name: 'Plan for a disruption' }))
}

describe('scenario lab page', () => {
  it('keeps the demand control within the documented API range', async () => {
    mockApi()
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    openDisruption()

    const demand = screen.getByRole('slider', {
      name: 'More demand',
    }) as HTMLInputElement
    expect(demand.min).toBe('0')
    expect(demand.max).toBe('300')
    expect(demand.value).toBe('0')
    fireEvent.change(demand, { target: { value: '150' } })
    expect(demand.value).toBe('150')
    expect(screen.getByText('150%')).toBeVisible()
    expect(demand).toHaveAttribute('aria-valuetext', '150% more demand')
  })

  it('does not offer scenario simulation when the API has no work orders', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_SEED', 'false')
    const fetchMock = mockApi()
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    openDisruption()

    expect(
      screen.getByText('No schedulable work orders are available.').closest('[role="status"]'),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: /run scenario/i })).toBeDisabled()
    expect(
      screen.getByText(/ask your factory data administrator to add schedulable work orders/i),
    ).toBeVisible()
    expect(screen.queryByText(/load the synthetic demo data/i)).toBeNull()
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
    openDisruption()
    const machine = screen.getByRole('combobox', { name: 'Machine unavailable' })
    const rush = screen.getByRole('combobox', { name: 'Rush order' })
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
    openDisruption()
    const run = screen.getByRole('button', { name: 'Run scenario' })
    const firstOrder = screen.getByRole('combobox', { name: 'Rush order' })
    fireEvent.change(firstOrder, { target: { value: 'wo-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add another order' }))
    const secondOrder = screen.getByRole('combobox', { name: 'Rush order 2' })
    fireEvent.change(secondOrder, { target: { value: 'wo-1' } })
    expect(run).toBeDisabled()
    expect(secondOrder).toHaveAccessibleDescription(/Choose each work order once/)
    fireEvent.change(secondOrder, { target: { value: 'wo-2' } })

    fireEvent.change(screen.getByRole('combobox', { name: 'Machine unavailable' }), {
      target: { value: 'res-1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add another machine' }))
    fireEvent.change(screen.getByRole('combobox', { name: 'Machine unavailable 2' }), {
      target: { value: 'res-2' },
    })
    fireEvent.click(
      within(screen.getByRole('group', { name: 'How long 2' })).getByRole('radio', {
        name: 'Set hours',
      }),
    )
    const start = screen.getByRole('spinbutton', { name: 'From hour 2' })
    fireEvent.change(start, { target: { value: '0' } })
    expect(start).toHaveAccessibleDescription(/Enter a valid start and end hour/)
    expect(run).toBeDisabled()
    fireEvent.change(screen.getByRole('spinbutton', { name: 'To hour 2' }), {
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
    openDisruption()
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))
    const slider = screen.getByRole('slider', { name: 'More demand' })
    await waitFor(() => expect(slider).toHaveAttribute('aria-invalid', 'true'))
    expect(slider).toHaveAccessibleDescription(/Invalid demand/)
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Check the highlighted scenario inputs. Other problem')
    expect(alert).not.toHaveTextContent(/Invalid demand|Invalid machine|Invalid order|body|other →/)
    const machine = screen.getByRole('combobox', { name: 'Machine unavailable' })
    const rush = screen.getByRole('combobox', { name: 'Rush order' })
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
    openDisruption()
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))
    const slider = screen.getByRole('slider', { name: 'More demand' })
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
    openDisruption()
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Check the highlighted scenario inputs.',
    )
    expect(screen.getByRole('alert')).not.toHaveTextContent(/Invalid demand|demand_spike_pct|body/)
    expect(screen.getByRole('slider', { name: 'More demand' })).toHaveAccessibleDescription(
      /Invalid demand/,
    )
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
    openDisruption()
    fireEvent.change(screen.getByLabelText('Machine unavailable'), { target: { value: 'res-1' } })
    fireEvent.change(screen.getByLabelText('Rush order'), { target: { value: 'wo-1' } })
    fireEvent.change(screen.getByRole('slider', { name: 'More demand' }), {
      target: { value: '25' },
    })
    fireEvent.click(screen.getByRole('button', { name: /run scenario/i }))

    expect(
      await screen.findByRole('heading', {
        name: /^With these 4 changes, the number of late orders stays at 1\./,
      }),
    ).toBeTruthy()
    const inputs = screen.getByText(/^Inputs used:/)
    expect(inputs).toHaveTextContent(
      /Inputs used: Furnace 1 unavailable for the whole plan · unknown-resource unavailable for the whole plan · unknown-order rushed.* · Order quantities raised by 10%\./,
    )
    expect(inputs).toHaveTextContent(
      /Inputs entered: Furnace 1 unavailable for the whole plan · WO-001 rushed.* · Order quantities raised by 25%\./,
    )
    expect(inputs).not.toHaveTextContent(/res-1|wo-1/)
    expect(
      screen.getByText(/reference 168 hours; scenario 72 hours.*cannot be compared/),
    ).toBeTruthy()
    const completed = screen.getByRole('row', { name: /^Orders completed/ })
    expect(within(completed).getAllByRole('cell').at(-1)).toHaveTextContent('—')
    expect(screen.getByText(/contain different amounts of work/)).toBeTruthy()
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
    expect(screen.getByLabelText('Rush order')).toHaveValue('')
    expect(screen.getByRole('slider', { name: 'More demand' })).toHaveValue('0')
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
    openDisruption()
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
      screen.getByText('The latest run failed. Showing the last successful result.'),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    await act(async () => finish?.(Response.json(makeSimulation())))
    expect(
      screen.queryByText('The latest run failed. Showing the last successful result.'),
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
    openDisruption()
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
      Array.from(row.querySelectorAll('th, td')).map(
        (cell) =>
          (cell.firstChild?.nodeType === 3 && cell.tagName === 'TH' ? cell.firstChild : cell)
            .textContent,
      ),
    )
    // Newly late orders come first; a missing plant or priority is unknown, not zero.
    expect(rows).toEqual([
      ['WO-LATER', '—', '—', '24', '22 → 25', '3 h later', 'Newly late'],
      ['WO-DUE-CHANGE', '—', '—', '24 → 20', '22 → 22', 'No change', 'Newly late'],
      ['WO-EARLIER', '—', '—', '24', '30 → 28', '2 h earlier', 'Still late'],
    ])
    expect(screen.getByText('2 newly late, 0 no longer late, 1 more moved.')).toBeVisible()
  })

  it('offers two questions as tabs, keeps both mounted and moves between them by keyboard', async () => {
    mockApi()
    render(<App />)
    await screen.findByRole('heading', { name: 'No open work orders' })
    fireEvent.click(screen.getAllByRole('button', { name: /scenario lab/i })[0])
    const date = screen.getByRole('tab', { name: 'Check a delivery date' })
    const disruption = screen.getByRole('tab', { name: 'Plan for a disruption' })
    expect(date).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel', { name: 'Check a delivery date' })).toBeVisible()
    fireEvent.change(screen.getByLabelText('Part number'), { target: { value: 'SKU-9' } })
    fireEvent.keyDown(date, { key: 'ArrowRight' })
    expect(disruption).toHaveFocus()
    expect(disruption).toHaveAttribute('aria-selected', 'true')
    expect(date).toHaveAttribute('tabindex', '-1')
    expect(screen.getByLabelText('Part number')).not.toBeVisible()
    fireEvent.keyDown(disruption, { key: 'ArrowRight' })
    expect(date).toHaveFocus()
    expect(screen.getByLabelText('Part number')).toHaveValue('SKU-9')
  })

  function stubSimulation(reply: () => Response) {
    const catalog = makeCatalog()
    catalog.resources[0] = { ...catalog.resources[0], id: 'F-3', name: 'F-3', plant: 'Plant-B' }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input)
        if (path.endsWith('/api/schedule/simulate')) return reply()
        return Response.json(
          path.endsWith('/api/catalog') ? catalog : { ...emptyBoard, total_wip_orders: 1 },
        )
      }),
    )
  }

  it('states what an outage costs and that moves elsewhere can come from the search', async () => {
    const row = {
      due_date_before_hours: 100,
      due_date_scenario_hours: 100,
      completion_before_hours: 90,
      delay_delta_hours: 0,
      late_before: false,
      late_scenario: false,
    }
    const impact = [
      {
        ...row,
        work_order_id: 'a',
        wo_number: 'WO-A',
        plant: 'Plant-A',
        priority: 3,
        completion_scenario_hours: 80,
        completion_delta_hours: -10,
      },
      {
        ...row,
        work_order_id: 'b',
        wo_number: 'WO-B',
        plant: 'Plant-B',
        priority: 5,
        completion_scenario_hours: 104,
        completion_delta_hours: 14,
        late_scenario: true,
        delay_delta_hours: 4,
      },
    ]
    stubSimulation(() =>
      Response.json({
        ...makeSimulation(impact),
        scenario_inputs: { down_resource_ids: ['F-3'], rush_order_ids: [], demand_spike_pct: 0 },
        reference_metrics: { late_orders: 0, makespan_hours: 127.5 },
        scenario_metrics: { late_orders: 1, makespan_hours: 129.75 },
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    openDisruption()
    fireEvent.change(screen.getByLabelText('Machine unavailable'), { target: { value: 'F-3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    expect(screen.getByText('With F-3 down: planning again')).toBeVisible()
    expect(
      await screen.findByRole('heading', {
        name: 'With F-3 down, 1 more order is late. The last order finishes 2.25 h later.',
      }),
    ).toBeVisible()
    expect(screen.getByText('1 newly late, 0 no longer late, 1 more moved.')).toBeVisible()
    expect(screen.getByText(/^1 of these is at Plant-A, where nothing was changed/)).toBeVisible()
    // Not reported by this response: unknown, not zero.
    expect(
      screen.getByText('Priority-weighted late hours', { selector: '.tile-label' }).parentElement,
    ).toHaveTextContent('Not availableLate hours times order priority')
  })

  it('does not show a lower figure as a gain when the search did not prove both plans', async () => {
    stubSimulation(() =>
      Response.json({
        ...makeSimulation(),
        provenance: {
          reference: { solver_status: 'OPTIMAL' },
          scenario: { solver_status: 'FEASIBLE' },
        },
        scenario_inputs: { down_resource_ids: [], rush_order_ids: ['wo-1'], demand_spike_pct: 0 },
        reference_metrics: {
          late_orders: 1,
          weighted_tardiness_hours: 12,
          makespan_hours: 90,
          furnace_batch_efficiency_pct: 30,
        },
        scenario_metrics: {
          late_orders: 1,
          weighted_tardiness_hours: 9.5,
          makespan_hours: 90,
          furnace_batch_efficiency_pct: 28,
        },
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    openDisruption()
    fireEvent.change(screen.getByLabelText('Rush order'), { target: { value: 'wo-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    expect(
      await screen.findByText(/can come from the search.* not both proven best\.$/),
    ).toBeVisible()
    const weighted = screen.getByText('Priority-weighted late hours', { selector: '.tile-label' })
    expect(weighted.parentElement).toHaveTextContent('2.5 h less')
    expect(screen.getByText(/^2\.5 h less/)).toHaveClass('tile-note')
    expect(screen.getByText(/^2\.5 h less/)).not.toHaveClass('better')
    const lastCell = (name: RegExp) =>
      within(screen.getByRole('row', { name })).getAllByRole('cell').at(-1)
    expect(lastCell(/^Priority-weighted late hours/)).toHaveTextContent('−2.5 h')
    expect(lastCell(/^Last order finishes/)).toHaveTextContent('No change')
    expect(lastCell(/^Average furnace fill/)).toHaveTextContent('−2 points')
  })

  it('answers plainly when no other machine can do the work', async () => {
    stubSimulation(() =>
      Response.json(
        { detail: 'No active compatible resource for WO-001 at Sintering' },
        { status: 422 },
      ),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    openDisruption()
    fireEvent.change(screen.getByLabelText('Machine unavailable'), { target: { value: 'F-3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    expect(
      await screen.findByRole('heading', {
        name: 'With F-3 down, the open orders cannot all be finished.',
      }),
    ).toBeVisible()
    expect(screen.getByText('No other machine can do the Sintering step of WO-001.')).toBeVisible()
    expect(screen.getByText(/No active compatible resource for WO-001 at Sintering/)).toBeVisible()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByRole('status', { name: 'Scenario run status' })).toHaveTextContent(
      'No complete plan is possible',
    )
    // The answer belongs to the inputs and data it was run with.
    expect(screen.queryByText('Inputs changed since this run')).toBeNull()
    fireEvent.click(screen.getByRole('radio', { name: 'Set hours' }))
    expect(screen.getByText('Inputs changed since this run')).toHaveAttribute('role', 'status')
    fireEvent.click(screen.getByRole('button', { name: 'Refresh data' }))
    expect(
      await screen.findByText(/refreshed since this run. Run the scenario again/),
    ).toBeVisible()
  })

  it('does not blame the change when the open orders have no plan without it either', async () => {
    stubSimulation(() =>
      Response.json(
        { detail: 'No active compatible resource for WO-001 at Debinding' },
        { status: 422 },
      ),
    )
    render(<App />)
    await screen.findByRole('heading', { name: 'Production flow overview' })
    openDisruption()
    fireEvent.change(screen.getByLabelText('Machine unavailable'), { target: { value: 'F-3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run scenario' }))
    expect(
      await screen.findByRole('heading', { name: 'The open orders cannot all be finished.' }),
    ).toBeVisible()
    expect(
      screen.getByText('No available machine can do the Debinding step of WO-001.'),
    ).toBeVisible()
    expect(screen.getByText(/The change you entered is not the cause/)).toBeVisible()
  })
})
