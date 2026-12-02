import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { StageFlow } from './StageFlow'

afterEach(cleanup)

describe('production stage flow', () => {
  it('shows inspection only when the factory reports that stage', () => {
    const onSchedule = vi.fn()
    const { rerender } = render(<StageFlow queues={[]} onSchedule={onSchedule} />)
    expect(
      screen.queryByRole('button', { name: 'Help for Quality Inspection' }),
    ).not.toBeInTheDocument()

    rerender(
      <StageFlow
        queues={[{ stage: 'Quality Inspection', queue_depth: 4, avg_wip_age_hours: 2 }]}
        onSchedule={onSchedule}
      />,
    )
    const help = screen.getByRole('button', { name: 'Help for Quality Inspection' })
    expect(within(help.closest<HTMLElement>('.stage-column')!).getByText('4')).toBeInTheDocument()
    fireEvent.focus(help)
    expect(screen.getByText(/Quality inspection checks finished parts/)).toBeInTheDocument()
  })

  it('distinguishes a zero queue from a missing reading and explains optional CNC', () => {
    render(
      <StageFlow
        queues={[{ stage: 'Molding', queue_depth: 0, avg_wip_age_hours: 0 }]}
        onSchedule={vi.fn()}
      />,
    )
    const molding = screen
      .getByRole('button', { name: 'Help for Molding' })
      .closest('.stage-column')!
    const cnc = screen
      .getByRole('button', { name: 'Help for CNC Machining' })
      .closest('.stage-column')!
    expect(within(molding as HTMLElement).getByText('0')).toBeInTheDocument()
    expect(within(cnc as HTMLElement).getByText('—')).toBeInTheDocument()
    expect(within(cnc as HTMLElement).getByText('No stage data')).toBeInTheDocument()
    const help = screen.getByRole('button', { name: 'Help for CNC Machining' })
    fireEvent.focus(help)
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/CNC machining is optional/)).toBeInTheDocument()
    fireEvent.blur(help)
    fireEvent.mouseEnter(help)
    expect(screen.getByText(/CNC machining is optional/)).toBeInTheDocument()
  })

  it('opens the schedule when requested', () => {
    const onSchedule = vi.fn()
    render(<StageFlow queues={[]} onSchedule={onSchedule} />)
    fireEvent.click(screen.getByRole('button', { name: /View schedule/ }))
    expect(onSchedule).toHaveBeenCalledOnce()
  })

  it('lets a focused user close and reopen stage help', () => {
    render(<StageFlow queues={[]} onSchedule={vi.fn()} />)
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
    render(<StageFlow queues={[]} onSchedule={vi.fn()} />)
    const help = screen.getByRole('button', { name: 'Help for Molding' })
    const detail = document.getElementById('stage-help-detail')

    expect(help).toHaveAttribute('aria-expanded', 'false')
    expect(detail).toHaveAttribute('hidden')

    fireEvent.focus(help)
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(detail).not.toHaveAttribute('hidden')
  })

  it('keeps stage help open on the first pointer activation', () => {
    render(<StageFlow queues={[]} onSchedule={vi.fn()} />)
    const help = screen.getByRole('button', { name: 'Help for Molding' })
    fireEvent.pointerDown(help)
    fireEvent.focus(help)
    fireEvent.click(help, { detail: 1 })
    expect(help).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/Molding forms parts from feedstock/)).toBeInTheDocument()
  })

  it('keeps help open while either focus or hover remains', () => {
    render(<StageFlow queues={[]} onSchedule={vi.fn()} />)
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
    render(<StageFlow queues={[]} onSchedule={vi.fn()} />)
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
