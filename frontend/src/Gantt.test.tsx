import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { Gantt } from './Gantt'
import type { ScheduledOperation } from './types'

const first: ScheduledOperation = {
  work_order_id: '1',
  wo_number: 'WO-1',
  sku_code: 'A',
  resource_id: 'r1',
  resource_name: 'Furnace',
  plant: 'Plant A',
  stage: 'Sintering',
  start_hour: 0,
  end_hour: 10,
  batch_id: 'B1',
  is_late: false,
  delay_reason: null,
}
const second: ScheduledOperation = {
  ...first,
  work_order_id: '2',
  wo_number: 'WO-2',
  sku_code: 'B',
  start_hour: 2,
  end_hour: 8,
  is_late: true,
}

afterEach(cleanup)

describe('Gantt controls', () => {
  it('shows separate offsets for repeated resource-local hours and skips unknown zones', () => {
    render(
      <Gantt
        operations={[
          { ...first, end_hour: 1 },
          { ...second, resource_id: 'r2', resource_name: 'Second furnace' },
        ]}
        maxHour={24}
        provenance={{
          input_snapshot_id: 'snapshot',
          captured_at: '2026-11-01T06:30:00Z',
          metric_definition_version: 'v1',
          time_origin: 'planning_snapshot_relative_hours',
          model_hour_zero: '2026-11-01T06:30:00Z',
          resource_calendar_timezones: { r1: 'America/Chicago' },
        }}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(within(detail).getByText('1 Nov 2026, 01:30 GMT-5')).toHaveAttribute(
      'datetime',
      '2026-11-01T06:30:00.000Z',
    )
    expect(within(detail).getByText('1 Nov 2026, 01:30 GMT-6')).toHaveAttribute(
      'datetime',
      '2026-11-01T07:30:00.000Z',
    )
    fireEvent.click(screen.getByRole('button', { name: /· WO-2, B,/ }))
    expect(detail.querySelector('time')).toBeNull()
  })

  it('shows the stage on bars and in details for narrow operations', () => {
    const narrow = { ...first, end_hour: 0.1 }
    render(<Gantt operations={[narrow]} maxHour={24} />)
    const bar = screen.getByRole('button', { name: /^Sintering · WO-1, A,/ })
    expect(bar).toHaveTextContent('Sintering · WO-1')
    fireEvent.mouseEnter(bar)
    expect(document.querySelector('.gantt-detail')).toHaveTextContent('Sintering')
    fireEvent.click(bar)
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveTextContent(
      'Sintering',
    )
  })

  it('shows dismissible hover details without moving focus or replacing an activated selection', async () => {
    render(<Gantt operations={[first, second]} maxHour={24} />)
    const firstBar = screen.getByRole('button', { name: /· WO-1, A,/ })
    const secondBar = screen.getByRole('button', { name: /· WO-2, B,/ })
    const status = screen.getByLabelText('Status')
    status.focus()
    fireEvent.mouseEnter(firstBar)
    expect(status).toHaveFocus()
    expect(screen.getByText('Batch B1')).toBeInTheDocument()
    expect(screen.getByText('Batch B1').closest('.gantt-detail')).toHaveStyle({ position: 'fixed' })
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByText('Batch B1')).not.toBeInTheDocument()
    expect(status).toHaveFocus()

    fireEvent.click(firstBar)
    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(detail).toHaveTextContent('WO-1')
    expect(detail).toHaveFocus()
    expect(detail).toHaveAccessibleDescription(
      'WO-1 A Sintering Batch B1 Furnace · Plant A 0–10h Duration: 10 hours On time at scheduled completion Modeled operation · not a committed production order',
    )
    fireEvent.mouseEnter(secondBar)
    fireEvent.mouseLeave(secondBar.closest('.gantt')!.parentElement!)
    expect(detail).toHaveTextContent('WO-1')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    await waitFor(() => expect(firstBar).toHaveFocus())

    fireEvent.click(secondBar)
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Clear selection' }))
    await waitFor(() => expect(secondBar).toHaveFocus())
  })

  it('describes an operation without a batch and its duration', () => {
    render(<Gantt operations={[{ ...second, batch_id: null }]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-2, B,/ }))
    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(detail).toHaveTextContent('No batch')
    expect(detail).toHaveTextContent('Duration: 6 hours')
    expect(detail).toHaveAccessibleDescription(
      'WO-2 B Sintering No batch Furnace · Plant A 2–8h Duration: 6 hours Late Modeled operation · not a committed production order',
    )
  })

  it('filters, reports empty matches, and clears filters without changing the timeline scale', () => {
    render(<Gantt operations={[first, second]} maxHour={24} />)
    const filters = within(screen.getByRole('group', { name: 'Timeline filters' }))
    fireEvent.change(filters.getByLabelText('Status'), { target: { value: 'late' } })
    expect(screen.getByText(/1 operation across 1 resource/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /WO-2, B/ })).toBeTruthy()
    fireEvent.change(filters.getByLabelText('Work order'), { target: { value: 'WO-1' } })
    expect(screen.getByText(/No operations match/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters (2)' }))
    expect(screen.getByText(/2 operations across 1 resource · Timeline: 0–24h/)).toBeTruthy()
  })

  it('does not restore a hidden selection or lose focus when filters are cleared', () => {
    render(<Gantt operations={[first, second]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    const status = screen.getByLabelText('Status')
    status.focus()
    fireEvent.change(status, { target: { value: 'late' } })
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    const clear = screen.getByRole('button', { name: 'Clear filters (1)' })
    clear.focus()
    fireEvent.click(clear)
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    expect(screen.getByLabelText('Stage')).toHaveFocus()
  })

  it('finds resource and work-order options beyond the first 50 without changing active filters', () => {
    const operations = Array.from({ length: 120 }, (_, index) => {
      const suffix = String(index + 1).padStart(3, '0')
      return {
        ...first,
        work_order_id: suffix,
        wo_number: `WO-${suffix}`,
        resource_id: `resource-${suffix}`,
        resource_name: `Furnace ${suffix}`,
      }
    })
    const { rerender } = render(<Gantt operations={operations} maxHour={24} />)
    const filters = within(screen.getByRole('group', { name: 'Timeline filters' }))
    const resource = filters.getByRole('combobox', { name: 'Resource' })
    const workOrder = filters.getByRole('combobox', { name: 'Work order' })
    const resourceQuery = filters.getByRole('searchbox', { name: 'Find resource' })
    const orderQuery = filters.getByRole('searchbox', { name: 'Find work order' })
    expect(within(resource).getAllByRole('option')).toHaveLength(51)
    expect(within(workOrder).getAllByRole('option')).toHaveLength(51)
    expect(orderQuery).toHaveAccessibleDescription('50 of 120 work orders shown')

    fireEvent.change(resourceQuery, { target: { value: ' RESOURCE-120 ' } })
    expect(resourceQuery).toHaveAccessibleDescription('1 of 1 resources shown')
    expect(within(resource).getByRole('option', { name: 'Furnace 120' })).toBeInTheDocument()
    expect(screen.getByText(/120 operations across 120 resources/)).toBeInTheDocument()
    fireEvent.change(resource, { target: { value: 'resource-120' } })
    fireEvent.change(resourceQuery, { target: { value: 'unavailable' } })
    expect(resourceQuery).toHaveAccessibleDescription(
      'No matching resources. Current selection is also shown.',
    )
    expect(resource).toHaveValue('resource-120')
    expect(screen.getByText(/1 operation across 1 resource/)).toBeInTheDocument()

    fireEvent.click(filters.getByRole('button', { name: 'Clear filters (1)' }))
    expect(resourceQuery).toHaveValue('')
    expect(screen.getByLabelText('Stage')).toHaveFocus()
    fireEvent.change(orderQuery, { target: { value: 'wo-120' } })
    expect(within(workOrder).getByRole('option', { name: 'WO-120' })).toBeInTheDocument()
    fireEvent.click(filters.getByRole('button', { name: 'Clear filters', exact: true }))
    expect(orderQuery).toHaveValue('')

    rerender(
      <Gantt
        operations={operations}
        maxHour={24}
        focusWorkOrderRequest={{ order: 'WO-120', sequence: 1 }}
      />,
    )
    expect(workOrder).toHaveFocus()
    expect(workOrder).toHaveValue('WO-120')
    expect(within(workOrder).getAllByRole('option')).toHaveLength(52)
    expect(screen.getByText(/1 operation across 1 resource/)).toBeInTheDocument()
  })

  it('retains selected details and focus when refreshed with equivalent operation objects', async () => {
    const { rerender } = render(<Gantt operations={[first]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveFocus()

    rerender(<Gantt operations={[{ ...first }]} maxHour={24} />)

    await waitFor(() =>
      expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveFocus(),
    )
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveTextContent(
      'WO-1',
    )
    const status = screen.getByLabelText('Status')
    status.focus()
    rerender(<Gantt operations={[{ ...first }]} maxHour={24} />)
    expect(status).toHaveFocus()
  })

  it('returns focus and announces when a selected operation disappears', async () => {
    const { rerender } = render(<Gantt operations={[first]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveFocus()

    rerender(<Gantt operations={[]} maxHour={24} />)

    await waitFor(() => expect(screen.getByLabelText('Stage')).toHaveFocus())
    expect(screen.getByRole('status')).toHaveTextContent(
      'selected operation is no longer available',
    )
    rerender(<Gantt operations={[first]} maxHour={24} />)
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
  })

  it('updates a rescheduled operation without moving focus from the status filter', () => {
    const { rerender } = render(<Gantt operations={[first]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    const status = screen.getByLabelText('Status')
    status.focus()
    rerender(<Gantt operations={[{ ...first, end_hour: 12 }]} maxHour={24} />)

    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveTextContent(
      'Duration: 12 hours',
    )
    expect(status).toHaveFocus()
  })

  it('returns focus to the selected operation on its new machine when the details close', async () => {
    const { rerender } = render(<Gantt operations={[first, second]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    const moved = {
      ...first,
      resource_id: 'r2',
      resource_name: 'Backup furnace',
      start_hour: 4,
      end_hour: 15,
    }
    rerender(<Gantt operations={[second, moved]} maxHour={24} />)

    const details = screen.getByRole('region', { name: 'Selected operation details' })
    expect(details).toHaveFocus()
    expect(details).toHaveTextContent('Backup furnace')
    expect(details).toHaveTextContent('Duration: 11 hours')
    fireEvent.keyDown(details, { key: 'Escape' })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /· WO-1, A,.*Backup furnace/ })).toHaveFocus(),
    )
  })

  it('does not switch the selection to an ambiguous work order stage', () => {
    const { rerender } = render(<Gantt operations={[first]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    rerender(
      <Gantt
        operations={[
          { ...first, end_hour: 11 },
          { ...first, end_hour: 12 },
        ]}
        maxHour={24}
      />,
    )

    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent(
      'selected operation is no longer available',
    )
  })

  it('keeps a repeated operation selected when its resource and times change', () => {
    const original = { ...first, operation_key: 'first-pass' }
    const rework = { ...first, operation_key: 'rework', start_hour: 10, end_hour: 12 }
    const { rerender } = render(<Gantt operations={[original, rework]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /10 to 12 hours/ }))
    rerender(
      <Gantt
        operations={[
          {
            ...rework,
            resource_id: 'r2',
            resource_name: 'Second furnace',
            start_hour: 14,
            end_hour: 16,
          },
          { ...original, start_hour: 10, end_hour: 12 },
        ]}
        maxHour={24}
      />,
    )

    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(detail).toHaveTextContent('Second furnace')
    expect(detail).toHaveFocus()
    rerender(<Gantt operations={[original]} maxHour={24} />)
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
  })

  it('keeps overlapping operations discoverable and supports zoom and table selection', () => {
    const { container, rerender } = render(<Gantt operations={[first, second]} maxHour={24} />)
    const bars = container.querySelectorAll<HTMLButtonElement>('.gantt-bar')
    expect(bars[0].style.top).not.toBe(bars[1].style.top)
    fireEvent.change(screen.getByLabelText('Zoom'), { target: { value: '2' } })
    expect((container.querySelector('.gantt-canvas') as HTMLElement).style.width).toBe('200%')
    rerender(
      <Gantt
        operations={[first, second]}
        maxHour={24}
        focusWorkOrderRequest={{ order: 'WO-2', sequence: 1 }}
      />,
    )
    expect(screen.getByLabelText('Work order')).toHaveValue('WO-2')
    expect(screen.getByLabelText('Work order')).toHaveFocus()
    expect(screen.queryByRole('button', { name: /WO-1, A/ })).toBeNull()
  })
  it('renders and inspects a schedule of 1,200 operations', () => {
    const operations = Array.from({ length: 1200 }, (_, index) => ({
      ...first,
      work_order_id: String(index),
      wo_number: `WO-${index}`,
      start_hour: index,
      end_hour: index + 1,
    }))
    const { container } = render(<Gantt operations={operations} maxHour={1200} />)
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(100)
    expect(screen.getByText(/Timeline showing 1 to 100 of 1200 operations/)).toBeInTheDocument()
    for (let page = 1; page < 12; page++) {
      fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    }
    expect(screen.getByText(/Timeline showing 1101 to 1200 of 1200 operations/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Previous timeline operations' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Skip timeline operations' }))
    expect(screen.getByText('End of timeline')).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: /· WO-1199,/ }))
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveTextContent(
      'WO-1199',
    )
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find work order' }), {
      target: { value: 'WO-1199' },
    })
    fireEvent.change(screen.getByLabelText('Work order'), { target: { value: 'WO-1199' } })
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(1)
    expect(screen.queryByRole('navigation', { name: 'Timeline operation pages' })).toBeNull()
  })

  it('resets timeline pages on filters and clears selection and hover during navigation', () => {
    const operations = Array.from({ length: 201 }, (_, index) => ({
      ...first,
      work_order_id: String(index),
      wo_number: `WO-${index}`,
      start_hour: index,
      end_hour: index + 1,
      is_late: index >= 100,
    }))
    const { container, rerender } = render(<Gantt operations={operations} maxHour={500} />)
    expect(screen.getByText(/Other pages may contain operations/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /· WO-0, A,/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    fireEvent.mouseEnter(screen.getByRole('button', { name: /· WO-100, A,/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    expect(screen.queryByText('Batch B1')).toBeNull()
    expect(screen.getByRole('button', { name: 'Previous timeline operations' })).toHaveFocus()
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'late' } })
    expect(screen.getByText(/Timeline showing 1 to 100 of 101 operations/)).toBeInTheDocument()
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(100)
    expect(screen.getByText('500h')).toBeInTheDocument()
    rerender(<Gantt operations={operations.slice(100, 150)} maxHour={500} />)
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(50)
  })

  it('clamps the timeline page when schedule data shrinks', () => {
    const operations = Array.from({ length: 201 }, (_, index) => ({
      ...first,
      work_order_id: String(index),
      wo_number: `WO-${index}`,
      start_hour: index,
      end_hour: index + 1,
    }))
    const { container, rerender } = render(<Gantt operations={operations} maxHour={500} />)
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    fireEvent.click(screen.getByRole('button', { name: /· WO-200, A,/ }))
    rerender(<Gantt operations={operations.slice(0, 150)} maxHour={500} />)
    expect(screen.getByText(/Timeline showing 101 to 150 of 150 operations/)).toBeInTheDocument()
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(50)
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    expect(screen.getByLabelText('Stage')).toHaveFocus()
  })

  it('offers paged, text-labelled controls for short operations and respects timeline filters', async () => {
    const operations = Array.from({ length: 51 }, (_, index) => ({
      ...first,
      work_order_id: String(index),
      wo_number: `WO-${index}`,
      start_hour: index,
      end_hour: index + 0.01,
      is_late: index === 50,
    }))
    render(<Gantt operations={operations} maxHour={1200} />)
    const disclosure = screen.getByText('Browse operations as a list').closest('details')!
    disclosure.open = true
    fireEvent(disclosure, new Event('toggle'))
    expect(screen.getByText('Showing 1–50 of 51 operations')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next operations' }))
    expect(screen.getByText('Showing 51–51 of 51 operations')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Previous operations' })).toHaveFocus()
    const listButton = screen.getByRole('button', { name: /WO-50 · Sintering · Furnace.*Late/ })
    expect(listButton).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(listButton)
    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(detail).toHaveFocus()
    expect(listButton).toHaveAttribute('aria-expanded', 'true')
    expect(listButton).toHaveAttribute('aria-controls', detail.id)
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(listButton).toHaveFocus())
    expect(listButton).toHaveAttribute('aria-expanded', 'false')
    expect(listButton).not.toHaveAttribute('aria-controls')
    fireEvent.click(listButton)
    fireEvent.click(screen.getByRole('button', { name: 'Clear selection' }))
    await waitFor(() => expect(listButton).toHaveFocus())
    fireEvent.click(screen.getByRole('button', { name: 'Previous operations' }))
    expect(screen.getByText('Showing 1–50 of 51 operations')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next operations' })).toHaveFocus()
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'late' } })
    expect(screen.getByText('Showing 1–1 of 1 operations')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /WO-50 · Sintering/ })).toBeInTheDocument()
  })

  it('returns focus to the list when the selected list item is no longer mounted', async () => {
    const operations = Array.from({ length: 51 }, (_, index) => ({
      ...first,
      work_order_id: String(index),
      wo_number: `WO-${index}`,
    }))
    render(<Gantt operations={operations} maxHour={1200} />)
    const summary = screen.getByText('Browse operations as a list')
    const disclosure = summary.closest('details')!
    disclosure.open = true
    fireEvent(disclosure, new Event('toggle'))
    fireEvent.click(screen.getByRole('button', { name: /WO-0 · Sintering/ }))
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Next operations' }))
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(summary).toHaveFocus())
  })
})
