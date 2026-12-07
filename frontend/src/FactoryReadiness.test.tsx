import { fireEvent, render, screen } from '@testing-library/react'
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
          ],
          interpretation: 'Readiness is not proof of actual performance.',
        }),
      })),
    )
    render(<FactoryReadiness />)
    fireEvent.click(screen.getByRole('button', { name: 'Check factory readiness' }))
    expect(
      await screen.findByText(/5 of 7 active resources have no calendar coverage/),
    ).toBeVisible()
    expect(screen.getByText(/Import approved shifts and maintenance windows/)).toBeVisible()
    expect(screen.getByText(/Readiness is not proof of actual performance/)).toBeVisible()
  })
})
