import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { RouteMap } from './RouteMap'
import type { RouteMap as RouteMapData } from './types'

afterEach(cleanup)

const map: RouteMapData = {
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

it('shows every count in an accessible plant by stage table with pending moves', () => {
  render(<RouteMap map={map} />)
  const table = screen.getByRole('table', { name: 'Open work orders by plant and current stage' })
  // Stages with no open orders anywhere are left out.
  expect(
    within(table)
      .getAllByRole('columnheader')
      .map((cell) => cell.textContent),
  ).toEqual(['Plant', 'Molding', 'Sintering', 'Total'])
  const plantA = within(table).getByRole('row', { name: /Plant-A/ })
  expect(
    within(plantA)
      .getAllByRole('cell')
      .map((cell) => cell.textContent),
  ).toEqual(['8', '2', '10'])
  const plantB = within(table).getByRole('row', { name: /Plant-B/ })
  const [molding, sintering] = within(plantB).getAllByRole('cell')
  expect(molding).toHaveClass('shade-2')
  expect(sintering).toHaveTextContent('0')
  expect(sintering).toHaveClass('shade-0')
  expect(
    screen.getByText('2 open orders have no plant recorded and are not shown.'),
  ).toBeInTheDocument()
  const move = screen.getByRole('listitem')
  expect(move).toHaveTextContent('Plant-A to Plant-B before CNC Machining · 1 order')
})

it('says when no moves are planned and renders nothing without plants', () => {
  const { rerender } = render(<RouteMap map={{ ...map, transfers: [], unassigned_orders: 0 }} />)
  expect(screen.getByText('No open order has a planned move between plants.')).toBeInTheDocument()
  rerender(<RouteMap map={{ ...map, plants: [] }} />)
  expect(screen.queryByRole('table')).toBeNull()
})
