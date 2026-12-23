import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { StageFlow } from './StageFlow'
import type { RouteMap } from './types'

afterEach(cleanup)

/** The cell where a stage's column meets a row. */
function cell(row: string, stage: string) {
  const table = screen.getByRole('table', { name: 'Open work orders by plant and current stage' })
  const column = within(table)
    .getAllByRole('columnheader')
    .findIndex((header) => header.getAttribute('aria-label') === stage)
  const cells = within(within(table).getByRole('row', { name: new RegExp(`^${row}`) }))
  return cells.getAllByRole('cell')[column - 1]
}

describe('production stage flow', () => {
  it('shows inspection only when the factory reports that stage', () => {
    const { rerender } = render(<StageFlow queues={[]} />)
    expect(
      screen.queryByRole('button', { name: 'Help for Quality Inspection' }),
    ).not.toBeInTheDocument()

    rerender(
      <StageFlow
        queues={[{ stage: 'Quality Inspection', queue_depth: 4, avg_wip_age_hours: 2 }]}
      />,
    )
    const help = screen.getByRole('button', { name: 'Help for Quality Inspection' })
    expect(cell('All orders', 'Quality Inspection')).toHaveTextContent('4')
    fireEvent.focus(help)
    expect(screen.getByText(/Quality inspection checks finished parts/)).toBeInTheDocument()
  })

  it('distinguishes a zero queue from a missing reading and explains optional CNC', () => {
    render(<StageFlow queues={[{ stage: 'Molding', queue_depth: 0, avg_wip_age_hours: 0 }]} />)
    expect(cell('All orders', 'Molding')).toHaveTextContent('0')
    expect(cell('All orders', 'CNC Machining')).toHaveTextContent('—')
    expect(cell('Average age', 'CNC Machining')).toHaveTextContent('—')
    // An empty stage has no orders to average, so its zero is not shown as an age.
    expect(cell('Average age', 'Molding')).toHaveTextContent('—')
    expect(screen.getByText(/Some parts skip a stage with a hollow marker/)).toBeInTheDocument()
    const help = screen.getByRole('button', { name: 'Help for CNC Machining' })
    fireEvent.focus(help)
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/CNC machining is optional/)).toBeInTheDocument()
    fireEvent.blur(help)
    fireEvent.mouseEnter(help)
    expect(screen.getByText(/CNC machining is optional/)).toBeInTheDocument()
  })

  it('lets a focused user close and reopen stage help', () => {
    render(<StageFlow queues={[]} />)
    const help = screen.getByRole('button', { name: 'Help for Molding' })
    fireEvent.focus(help)
    fireEvent.click(help)
    expect(help).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText(/Molding forms parts from feedstock/)).not.toBeInTheDocument()
    fireEvent.click(help)
    expect(help).toHaveAttribute('aria-expanded', 'true')
    fireEvent.keyDown(help, { key: 'Escape' })
    expect(help).toHaveAttribute('aria-expanded', 'false')
  })

  it('hides the controlled detail when no stage help is active', () => {
    render(<StageFlow queues={[]} />)
    const help = screen.getByRole('button', { name: 'Help for Molding' })
    const detail = document.getElementById('stage-help-detail')

    expect(help).toHaveAttribute('aria-expanded', 'false')
    expect(detail).toHaveAttribute('hidden')

    fireEvent.focus(help)
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(detail).not.toHaveAttribute('hidden')
  })

  it('keeps stage help open on the first pointer activation', () => {
    render(<StageFlow queues={[]} />)
    const help = screen.getByRole('button', { name: 'Help for Molding' })
    fireEvent.pointerDown(help)
    fireEvent.focus(help)
    fireEvent.click(help, { detail: 1 })
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/Molding forms parts from feedstock/)).toBeInTheDocument()
  })

  it('keeps help open while either focus or hover remains', () => {
    render(<StageFlow queues={[]} />)
    const help = screen.getByRole('button', { name: 'Help for Molding' })
    fireEvent.mouseEnter(help)
    fireEvent.focus(help)
    fireEvent.mouseLeave(help)
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/Molding forms parts from feedstock/)).toBeInTheDocument()

    fireEvent.mouseEnter(help)
    fireEvent.blur(help)
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/Molding forms parts from feedstock/)).toBeInTheDocument()
    fireEvent.mouseLeave(help)
    expect(help).toHaveAttribute('aria-expanded', 'false')
  })

  it('keeps keyboard-dismissed help closed when the pointer enters another stage', () => {
    render(<StageFlow queues={[]} />)
    const molding = screen.getByRole('button', { name: 'Help for Molding' })
    const debinding = screen.getByRole('button', { name: 'Help for Debinding' })
    fireEvent.focus(molding)
    fireEvent.keyDown(molding, { key: 'Escape' })
    fireEvent.mouseEnter(debinding)
    expect(molding).toHaveAttribute('aria-expanded', 'false')
    expect(debinding).toHaveAttribute('aria-expanded', 'true')
    expect(screen.queryByText(/Molding forms parts from feedstock/)).not.toBeInTheDocument()
    expect(screen.getByText(/Debinding removes binder/)).toBeInTheDocument()
  })
})

const map: RouteMap = {
  plants: ['Plant-A', 'Plant-B'],
  stages: ['Molding', 'Debinding', 'Sintering', 'CNC Machining'],
  cells: [
    { plant: 'Plant-A', stage: 'Molding', orders: 8 },
    { plant: 'Plant-A', stage: 'Sintering', orders: 2 },
    { plant: 'Plant-B', stage: 'Molding', orders: 4 },
  ],
  transfers: [{ origin: 'Plant-A', destination: 'Plant-B', stage: 'CNC Machining', orders: 1 }],
  unassigned_orders: 2,
}
const queues = [
  { stage: 'Molding', queue_depth: 14, avg_wip_age_hours: 19.15 },
  { stage: 'Debinding', queue_depth: 0, avg_wip_age_hours: 0 },
  { stage: 'Sintering', queue_depth: 2, avg_wip_age_hours: 32 },
  { stage: 'CNC Machining', queue_depth: 0, avg_wip_age_hours: 0 },
  { stage: 'Finishing', queue_depth: 0, avg_wip_age_hours: 0 },
]

describe('orders by plant and stage', () => {
  it('shows every count in one table with totals, ages and pending moves', () => {
    render(<StageFlow queues={queues} routeMap={map} averageAge={22.46} />)
    const table = screen.getByRole('table', { name: 'Open work orders by plant and current stage' })
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((header) => header.getAttribute('aria-label') ?? header.textContent),
    ).toEqual([
      'Plant',
      'Molding',
      'Debinding',
      'Sintering',
      'CNC Machining',
      'Finishing',
      'All stages',
    ])
    const counts = (row: RegExp) =>
      within(within(table).getByRole('row', { name: row }))
        .getAllByRole('cell')
        .map((item) => item.textContent)
    expect(counts(/^All orders/)).toEqual(['14', '0', '2', '0', '0', '16'])
    expect(counts(/^Plant-A/)).toEqual(['8', '0', '2', '0', '0', '10'])
    expect(counts(/^Plant-B/)).toEqual(['4', '0', '0', '0', '0', '4'])
    expect(counts(/^Average age/)).toEqual(['19.2 h', '—', '32 h', '—', '—', '22.5 h'])
    expect(cell('Plant-B', 'Molding')).toHaveClass('shade-2')
    expect(cell('Plant-B', 'Sintering')).toHaveClass('shade-0')
    expect(screen.getByText('2 open orders count only under All orders.')).toBeInTheDocument()
    expect(screen.getByRole('listitem')).toHaveTextContent(
      'Plant-A to Plant-B before CNC Machining: 1 order',
    )
  })

  it('says when no moves are planned and keeps the stage counts without plants', () => {
    const { rerender } = render(
      <StageFlow queues={queues} routeMap={{ ...map, transfers: [], unassigned_orders: 0 }} />,
    )
    expect(screen.getByText('No open order has a planned move between plants.')).toBeInTheDocument()
    expect(screen.queryByText(/count only under All orders/)).toBeNull()

    rerender(<StageFlow queues={queues} routeMap={{ ...map, plants: [], cells: [] }} />)
    expect(screen.queryByRole('columnheader', { name: 'All stages' })).toBeNull()
    expect(cell('All orders', 'Molding')).toHaveTextContent('14')

    rerender(<StageFlow queues={queues} />)
    expect(cell('All orders', 'Molding')).toHaveTextContent('14')
    expect(screen.queryByText('Moves between plants still ahead')).toBeNull()
  })

  it('adds site stages without claiming one fixed route', () => {
    render(
      <StageFlow
        queues={[...queues, { stage: 'Site: LASER-MARK', queue_depth: 1, avg_wip_age_hours: 3 }]}
      />,
    )
    expect(cell('All orders', 'LASER-MARK')).toHaveTextContent('1')
    expect(screen.getByRole('button', { name: 'Help for Site: LASER-MARK' })).toBeInTheDocument()
    expect(screen.getByText(/Operation order varies by part route/)).toBeInTheDocument()
    expect(screen.getByRole('table')).not.toHaveClass('fixed-order')
  })
})
