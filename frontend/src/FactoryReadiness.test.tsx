import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FactoryReadiness } from './FactoryReadiness'

afterEach(() => vi.unstubAllGlobals())

describe('factory readiness', () => {
  it('shows data coverage gaps with actionable steps', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({
          status: 'review',
          dataset_type: 'mixed',
          counts: {
            resources: 8,
            active_resources: 7,
            parts: 12,
            work_orders: 40,
            schedulable_work_orders: 37,
            excluded_work_orders: 3,
            orders_by_current_stage: { Molding: 20 },
            resources_with_calendar_coverage: 2,
            molding_parts: 12,
            molding_parts_with_tool_id: 4,
          },
          checks: [
            {
              level: 'warning',
              key: 'calendar_coverage',
              title: 'Shift and maintenance coverage is incomplete',
              detail: '5 of 7 active resources have no calendar coverage.',
              next_step: 'Import approved shifts and maintenance windows.',
              affected_count: 5,
            },
            {
              level: 'warning',
              key: 'mold_identity',
              title: 'Physical mold identity is missing',
              detail: '8 of 12 molding SKUs do not identify a physical tool.',
              next_step: 'Name the mold for each part.',
              affected_count: 8,
            },
          ],
          interpretation: 'Readiness is not proof of actual performance.',
        }),
      })),
    )
    render(<FactoryReadiness />)
    expect(
      await screen.findByText(/5 of 7 active resources have no calendar coverage/),
    ).toBeVisible()
    expect(screen.getByText(/Import approved shifts and maintenance windows/)).toBeVisible()
    expect(screen.getByText(/Readiness is not proof of actual performance/)).toBeVisible()
    expect(screen.getByText('Planning can run, with gaps to review first')).toBeVisible()
    // Every count names what it is counted out of.
    expect(screen.getByText('of 7 active')).toBeVisible()
    expect(screen.getByText('of 12 molded parts')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2))
  })
})
