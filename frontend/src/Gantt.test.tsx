import { readFileSync } from 'node:fs'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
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

const openFilters = () => fireEvent.click(screen.getByRole('button', { name: 'Filter' }))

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

  it('shows the order number on bars and the stage in details for narrow operations', () => {
    // One hour near the end of a two-month plan.
    const narrow = {
      ...first,
      start_hour: 1438,
      end_hour: 1439,
      is_late: true,
      delay_reason: 'Capacity constraint',
    }
    render(<Gantt operations={[narrow]} maxHour={1440} />)
    const bar = screen.getByRole('button', {
      name: /^Sintering · WO-1, A,.*late.*Capacity constraint/,
    })
    expect(bar.textContent).toBe('1')
    expect(Number.parseFloat(bar.style.width)).toBeCloseTo(0.0694, 3)
    expect(Number.parseFloat(bar.style.left)).toBeCloseTo(99.8611, 3)
    expect(bar.querySelector('span')).toHaveAttribute('aria-hidden', 'true')
    fireEvent.mouseEnter(bar)
    expect(document.querySelector('.gantt-hover')).toHaveTextContent('Sintering on Furnace')
    fireEvent.click(bar)
    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(detail).toHaveTextContent('Sintering')
    expect(detail).toHaveTextContent('Capacity constraint')
  })

  it('shows dismissible hover details without moving focus or replacing an activated selection', async () => {
    render(<Gantt operations={[first, second]} maxHour={24} />)
    const firstBar = screen.getByRole('button', { name: /· WO-1, A,/ })
    const secondBar = screen.getByRole('button', { name: /· WO-2, B,/ })
    expect(screen.getByRole('region', { name: /schedule timeline/i })).toHaveAttribute(
      'tabindex',
      '0',
    )
    expect(firstBar).toHaveAccessibleName(/on time.*load code B1/i)
    expect(firstBar).toHaveAttribute('aria-expanded', 'false')
    openFilters()
    const status = screen.getByLabelText('Status')
    status.focus()
    fireEvent.mouseEnter(firstBar)
    expect(status).toHaveFocus()
    const card = document.querySelector('.gantt-hover')
    expect(card).toHaveTextContent('WO-1Sintering on FurnaceHour 0 to 10Order finishes on time')
    expect(card).toHaveAttribute('aria-hidden', 'true')
    expect(firstBar).not.toHaveAttribute('title')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.querySelector('.gantt-hover')).toBeNull()
    expect(status).toHaveFocus()

    fireEvent.click(firstBar)
    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(detail).toHaveTextContent('WO-1')
    expect(detail).toHaveTextContent('Furnace load code: B1')
    expect(detail).toHaveTextContent('A step in this model, not a committed production order.')
    expect(detail).toHaveFocus()
    expect(firstBar).toHaveAttribute('aria-expanded', 'true')
    expect(firstBar).toHaveAttribute('aria-controls', detail.id)
    expect(detail).toHaveAccessibleDescription(
      'Order WO-1 A Step Sintering on Furnace Plant A Time Hour 0 to 10 Day 1, 10 h Order finishes On time Hour 10, day 1',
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

  it('describes a furnace step without a recorded load and its duration', () => {
    render(<Gantt operations={[{ ...second, batch_id: null }]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-2, B,/ }))
    const detail = screen.getByRole('region', { name: 'Selected operation details' })
    expect(detail).toHaveTextContent('Furnace load code: not recorded')
    expect(detail).toHaveTextContent('Day 1, 6 h')
    expect(detail).toHaveAccessibleDescription(
      'Order WO-2 B Step Sintering on Furnace Plant A Time Hour 2 to 8 Day 1, 6 h Order finishes Late Hour 8, day 1',
    )
  })

  it('filters, reports empty matches, and clears filters without changing the timeline scale', () => {
    render(<Gantt operations={[first, second]} maxHour={24} />)
    openFilters()
    const filters = within(screen.getByRole('group', { name: 'Timeline filters' }))
    fireEvent.change(filters.getByLabelText('Status'), { target: { value: 'late' } })
    expect(screen.getByText(/1 operation on 1 machine until hour 8\./)).toBeTruthy()
    expect(screen.getByRole('button', { name: /WO-2, B/ })).toHaveStyle({ width: '25%' })
    fireEvent.change(filters.getByLabelText('Work order'), { target: { value: 'WO-1' } })
    expect(screen.getByText(/No operations match/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters (2)' }))
    expect(screen.getByText(/2 operations on 1 machine until hour 10\./)).toBeTruthy()
    expect(screen.getByRole('button', { name: /WO-2, B/ })).toHaveStyle({ width: '25%' })
  })

  it('does not restore a hidden selection or lose focus when filters are cleared', () => {
    render(<Gantt operations={[first, second]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    openFilters()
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
    openFilters()
    const filters = within(screen.getByRole('group', { name: 'Timeline filters' }))
    const resource = filters.getByRole('combobox', { name: 'Machine' })
    const workOrder = filters.getByRole('combobox', { name: 'Work order' })
    const resourceQuery = filters.getByRole('searchbox', { name: 'Find machine' })
    const orderQuery = filters.getByRole('searchbox', { name: 'Find work order' })
    expect(within(resource).getAllByRole('option')).toHaveLength(51)
    expect(within(workOrder).getAllByRole('option')).toHaveLength(51)
    expect(orderQuery).toHaveAccessibleDescription('50 of 120 work orders shown')

    fireEvent.change(resourceQuery, { target: { value: ' RESOURCE-120 ' } })
    expect(resourceQuery).toHaveAccessibleDescription('1 of 1 machines shown')
    expect(within(resource).getByRole('option', { name: 'Furnace 120' })).toBeInTheDocument()
    expect(screen.getByText(/120 operations on 120 machines/)).toBeInTheDocument()
    fireEvent.change(resource, { target: { value: 'resource-120' } })
    fireEvent.change(resourceQuery, { target: { value: 'unavailable' } })
    expect(resourceQuery).toHaveAccessibleDescription(
      'No matching machines. Current selection is also shown.',
    )
    expect(resource).toHaveValue('resource-120')
    expect(screen.getByText(/1 operation on 1 machine/)).toBeInTheDocument()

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
    expect(screen.getByText(/1 operation on 1 machine/)).toBeInTheDocument()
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
    openFilters()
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

    await waitFor(() => expect(screen.getByRole('button', { name: 'Filter' })).toHaveFocus())
    expect(screen.getByRole('status')).toHaveTextContent(
      'selected operation is no longer available',
    )
    rerender(<Gantt operations={[first]} maxHour={24} />)
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
  })

  it('updates a rescheduled operation without moving focus from the status filter', () => {
    const { rerender } = render(<Gantt operations={[first]} maxHour={24} />)
    fireEvent.click(screen.getByRole('button', { name: /· WO-1, A,/ }))
    openFilters()
    const status = screen.getByLabelText('Status')
    status.focus()
    rerender(<Gantt operations={[{ ...first, end_hour: 12 }]} maxHour={24} />)

    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveTextContent(
      '12 h',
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
    expect(details).toHaveTextContent('11 h')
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
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(600)
    expect(screen.getByText(/Timeline showing 1 to 600 of 1200 operations/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(600)
    expect(screen.getByText(/Timeline showing 601 to 1200 of 1200 operations/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Previous timeline operations' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Skip timeline operations' }))
    expect(screen.getByText('End of timeline')).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: /· WO-1199,/ }))
    expect(screen.getByRole('region', { name: 'Selected operation details' })).toHaveTextContent(
      'WO-1199',
    )
    openFilters()
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find work order' }), {
      target: { value: 'WO-1199' },
    })
    fireEvent.change(screen.getByLabelText('Work order'), { target: { value: 'WO-1199' } })
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(1)
    expect(screen.queryByRole('navigation', { name: 'Timeline operation pages' })).toBeNull()
  })

  it('resets timeline pages on filters and clears selection and hover during navigation', () => {
    const operations = Array.from({ length: 1201 }, (_, index) => ({
      ...first,
      work_order_id: String(index),
      wo_number: `WO-${index}`,
      start_hour: index,
      end_hour: index + 1,
      is_late: index >= 600,
    }))
    const { container, rerender } = render(<Gantt operations={operations} maxHour={1500} />)
    expect(
      screen.getByText(/Other pages can hold more work on the same machines/),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /· WO-0, A,/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    fireEvent.mouseEnter(screen.getByRole('button', { name: /· WO-600, A,/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    expect(document.querySelector('.gantt-hover')).toBeNull()
    expect(screen.getByRole('button', { name: 'Previous timeline operations' })).toHaveFocus()
    openFilters()
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'late' } })
    expect(screen.getByText(/Timeline showing 1 to 600 of 601 operations/)).toBeInTheDocument()
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(600)
    expect(screen.getByRole('button', { name: /· WO-750, A,/ })).toHaveStyle({ left: '50%' })
    rerender(<Gantt operations={operations.slice(600, 650)} maxHour={1500} />)
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(50)
  })

  it('clamps the timeline page when schedule data shrinks', () => {
    const operations = Array.from({ length: 1201 }, (_, index) => ({
      ...first,
      work_order_id: String(index),
      wo_number: `WO-${index}`,
      start_hour: index,
      end_hour: index + 1,
    }))
    const { container, rerender } = render(<Gantt operations={operations} maxHour={1500} />)
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    fireEvent.click(screen.getByRole('button', { name: /· WO-1200, A,/ }))
    rerender(<Gantt operations={operations.slice(0, 650)} maxHour={1500} />)
    expect(screen.getByText(/Timeline showing 601 to 650 of 650 operations/)).toBeInTheDocument()
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(50)
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Filter' })).toHaveFocus()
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

  it('keeps the filters closed behind one button that shows how many are active', () => {
    render(<Gantt operations={[first, second]} maxHour={24} />)
    const button = screen.getByRole('button', { name: 'Filter' })
    expect(button).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('group', { name: 'Timeline filters' })).toBeNull()
    fireEvent.click(button)
    const group = screen.getByRole('group', { name: 'Timeline filters' })
    fireEvent.change(within(group).getByLabelText('Status'), { target: { value: 'late' } })
    expect(button).toHaveTextContent('Filter (1)')
    expect(screen.getByText(/Filtered from 2: 1 operation/)).toBeInTheDocument()
  })
})

describe('Gantt routes, loads and plans', () => {
  const step = (
    order: string,
    stage: string,
    machine: string,
    start: number,
    end: number,
    extra: Partial<ScheduledOperation> = {},
  ): ScheduledOperation => ({
    ...first,
    operation_key: `${order}-${stage}`,
    work_order_id: order,
    wo_number: `WO-X-${order}`,
    stage,
    resource_id: machine,
    resource_name: machine,
    batch_id: null,
    start_hour: start,
    end_hour: end,
    ...extra,
  })
  const shared = [
    step('001', 'Finishing', 'FIN-1', 30, 32, { is_late: true }),
    step('001', 'Sintering', 'F-1', 10, 20, { batch_id: 'L1', is_late: true }),
    step('002', 'Sintering', 'F-1', 10, 20, { batch_id: 'L1' }),
    step('002', 'Finishing', 'FIN-1', 34, 36),
    step('001', 'Molding', 'M-10', 0, 4, { is_late: true }),
    step('002', 'Molding', 'M-2', 0, 5),
  ]
  const separate = shared.map((item) =>
    item.operation_key === '002-Sintering'
      ? { ...item, resource_id: 'F-2', resource_name: 'F-2', batch_id: 'L2' }
      : item,
  )
  const bars = (container: HTMLElement, state: string) =>
    [...container.querySelectorAll(`.gantt-bar.${state}`)].map((bar) => bar.textContent)
  const detail = () => screen.getByRole('region', { name: 'Selected operation details' })

  it('orders machines by route stage, then plant, then number, and names every bar once', () => {
    const { container } = render(
      <Gantt
        operations={[...shared, step('003', 'Molding', 'A-1', 0, 1, { plant: 'Plant B' })]}
        maxHour={48}
      />,
    )
    expect(screen.getAllByRole('heading', { level: 3 }).map((item) => item.textContent)).toEqual([
      'Molding',
      'Sintering',
      'Finishing',
    ])
    expect(
      [...container.querySelectorAll('.gantt-resource')].map((item) => item.textContent),
    ).toEqual(['M-2Plant A', 'M-10Plant A', 'A-1Plant B', 'F-1Plant A', 'FIN-1Plant A'])
    expect(screen.getByText('Day 1')).toBeInTheDocument()
    expect(screen.getByText('Day 2')).toBeInTheDocument()
    expect(screen.queryByText('Day 3')).toBeNull()
  })

  it('draws one bar per furnace load and reaches each of its orders', async () => {
    const { container } = render(<Gantt operations={shared} maxHour={48} />)
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(5)
    expect(screen.getByText(/2 lots in 1 furnace load\./)).toBeInTheDocument()
    const load = screen.getByRole('button', {
      name: '2 lots in one furnace load, Sintering, F-1, 10 to 20 hours. Orders: WO-X-001 (late), WO-X-002',
    })
    expect(load).toHaveTextContent('2 lots')
    fireEvent.click(load)
    expect(detail()).toHaveTextContent('One furnace load on F-1')
    expect(detail()).toHaveTextContent('1 of 2 late')
    fireEvent.click(within(detail()).getByRole('button', { name: 'WO-X-002, on time' }))
    expect(detail()).toHaveTextContent('WO-X-002')
    expect(detail()).toHaveFocus()
    fireEvent.click(within(detail()).getByRole('button', { name: '1 of 2 lots in this load' }))
    expect(detail()).toHaveTextContent('Follow one order')
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(load).toHaveFocus())
  })

  it('highlights the whole route, dims the rest and marks the due hour', () => {
    const { container } = render(
      <Gantt operations={shared} maxHour={48} dueHours={new Map([['001', 24]])} />,
    )
    expect(bars(container, 'is-late')).toEqual(['001'])
    expect(container.querySelector('.gantt-late-label')).toHaveTextContent('8 h late')
    expect(
      screen.getByRole('button', { name: /^Molding · WO-X-001,.*order finishes 8 h late/ }),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /^Finishing · WO-X-001,.*, 8 h late/ }))
    expect(bars(container, 'is-on')).toEqual(['001', '2 lots', '001'])
    expect(bars(container, 'is-dim')).toEqual(['002', '002'])
    expect(container.querySelectorAll('.gantt-route path')).toHaveLength(2)
    expect(container.querySelector('.gantt-due-label')).toHaveTextContent('Due hour 24')
    expect(detail()).toHaveTextContent('Order dueHour 24')
    const route = within(screen.getByRole('list', { name: 'Route of WO-X-001' }))
    expect(route.getAllByRole('button').map((item) => item.textContent)).toEqual([
      'Molding M-10',
      'Sintering F-1',
      'Finishing FIN-1',
    ])
    fireEvent.click(route.getByRole('button', { name: 'Molding M-10' }))
    expect(detail()).toHaveTextContent('Molding on M-10')
    fireEvent.click(container.querySelector('.gantt-lane')!)
    expect(screen.queryByRole('region', { name: 'Selected operation details' })).toBeNull()
    expect(bars(container, 'is-dim')).toEqual([])
  })

  it('does not draw a due hour that is unknown or outside the chart', () => {
    const { container, rerender } = render(<Gantt operations={shared} maxHour={48} />)
    fireEvent.click(screen.getByRole('button', { name: /^Finishing · WO-X-001/ }))
    expect(container.querySelector('.gantt-due')).toBeNull()
    expect(detail()).not.toHaveTextContent('Order due')
    rerender(<Gantt operations={shared} maxHour={48} dueHours={new Map([['002', 90]])} />)
    fireEvent.click(screen.getByRole('button', { name: /^Finishing · WO-X-002/ }))
    expect(container.querySelector('.gantt-due')).toBeNull()
    expect(detail()).toHaveTextContent('Order dueHour 90')
  })

  it('leaves out a due hour that contradicts the late status of the plan', () => {
    const dueHours = new Map([
      ['001', 40],
      ['002', 30],
    ])
    const { container } = render(<Gantt operations={shared} maxHour={48} dueHours={dueHours} />)
    fireEvent.click(screen.getByRole('button', { name: /^Finishing · WO-X-001,.*, late$/ }))
    expect(detail()).not.toHaveTextContent('Order due')
    fireEvent.click(screen.getByRole('button', { name: /^Finishing · WO-X-002,.*, on time$/ }))
    expect(detail()).toHaveTextContent('On time')
    expect(detail()).not.toHaveTextContent('Order due')
    expect(container.querySelector('.gantt-due')).toBeNull()
  })

  it('puts the late hours in the due label when both start at the left edge', () => {
    const { container } = render(
      <Gantt operations={shared} maxHour={48} dueHours={new Map([['001', 2]])} />,
    )
    fireEvent.click(screen.getByRole('button', { name: /^Finishing · WO-X-001/ }))
    expect(container.querySelector('.gantt-due-label')?.textContent).toBe('Due hour 2, 30 h late')
    expect(container.querySelector('.gantt-late-span')?.textContent).toBe('')
  })

  it('says when a filter hides part of a furnace load', () => {
    const third = step('003', 'Sintering', 'F-1', 10, 20, { batch_id: 'L1', is_late: true })
    render(<Gantt operations={[...shared, third]} maxHour={48} />)
    expect(screen.getByRole('button', { name: /^3 lots in one furnace load/ })).toBeInTheDocument()
    openFilters()
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'late' } })
    fireEvent.click(screen.getByRole('button', { name: /^2 of 3 lots in one furnace load/ }))
    expect(detail()).toHaveTextContent('Plant A, with 1 other lot')
  })

  it('ignores Escape while its page is hidden behind another one', () => {
    const view = (hidden: boolean) => (
      <div hidden={hidden}>
        <Gantt operations={shared} maxHour={48} />
      </div>
    )
    const { rerender } = render(view(false))
    fireEvent.click(screen.getByRole('button', { name: /^Finishing · WO-X-001/ }))
    rerender(view(true))
    expect(fireEvent.keyDown(window, { key: 'Escape' })).toBe(true)
    rerender(view(false))
    expect(detail()).toHaveTextContent('WO-X-001')
    expect(fireEvent.keyDown(window, { key: 'Escape' })).toBe(false)
  })

  it('switches plans and keeps the selected order and the orders of a selected load', () => {
    const onPlanChange = vi.fn()
    const view = (plan: 'optimized' | 'baseline') => (
      <Gantt
        operations={plan === 'optimized' ? shared : separate}
        maxHour={48}
        plan={plan}
        onPlanChange={onPlanChange}
      />
    )
    const { container, rerender } = render(view('optimized'))
    expect(screen.getByRole('button', { name: 'Proposed plan' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    fireEvent.click(screen.getByRole('button', { name: /^2 lots/ }))
    fireEvent.click(screen.getByRole('button', { name: 'FIFO reference' }))
    expect(onPlanChange).toHaveBeenCalledWith('baseline')
    rerender(view('baseline'))
    expect(detail()).toHaveTextContent('2 different furnace loads')
    expect(bars(container, 'is-dim')).toEqual([])
    fireEvent.click(within(detail()).getByRole('button', { name: 'WO-X-002, on time' }))
    expect(detail()).toHaveTextContent('Sintering on F-2')
    rerender(view('optimized'))
    expect(detail()).toHaveTextContent('WO-X-002')
    expect(detail()).toHaveTextContent('Sintering on F-1')
  })

  it('shows outages and idle machines on their own rows', () => {
    const { container } = render(
      <Gantt
        operations={shared}
        maxHour={48}
        outages={[
          { resource_id: 'F-1', start_hour: 24, end_hour: 60 },
          { resource_id: 'F-2' },
          { resource_id: 'GONE' },
        ]}
        machines={[
          { id: 'F-2', name: 'F-2', plant: 'Plant A', stage: 'Sintering' },
          { id: 'M-3', name: 'M-3', plant: 'Plant A', stage: 'Molding' },
        ]}
      />,
    )
    const timed = screen.getByRole('img', { name: 'F-1 is unavailable from hour 24 to hour 60' })
    expect(timed).toHaveStyle({ left: '50%', width: '50%' })
    expect(screen.getByRole('img', { name: 'F-2 is unavailable for the whole plan' })).toHaveStyle({
      width: '100%',
    })
    expect(screen.getByRole('img', { name: /^GONE is unavailable/ })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'M-3, Plant A' })).toHaveTextContent('No work planned')
    openFilters()
    fireEvent.change(screen.getByLabelText('Work order'), { target: { value: 'WO-X-002' } })
    expect(container.querySelectorAll('.gantt-row')).toHaveLength(3)
  })
})

describe('Gantt on the optimizer page', () => {
  it('keeps the stage headings on their row when the page styles its own headings', () => {
    // The optimizer sheet loads last here: the order that once pushed the headings out of view.
    const style = document.createElement('style')
    style.textContent = ['src/Gantt.css', 'src/Optimizer.css']
      .map((path) => readFileSync(path, 'utf8'))
      .join('\n')
      .replaceAll('var(--space-4)', '16px')
    document.head.append(style)
    try {
      render(
        <div className="optimizer-results">
          <section className="panel">
            <h3>Page heading</h3>
          </section>
          <Gantt operations={[first]} maxHour={24} />
        </div>,
      )
      const top = (name: string) =>
        getComputedStyle(screen.getByRole('heading', { level: 3, name })).marginTop
      expect(top('Page heading')).toBe('16px')
      expect(top('Sintering')).toMatch(/^0(px)?$/)
    } finally {
      style.remove()
    }
  })
})
