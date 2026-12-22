import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Gantt } from './Gantt'
import { makeOperations } from './test/fixtures'

afterEach(() => {
  cleanup()
  window.history.replaceState(null, '', window.location.pathname)
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('timeline operations', () => {
  it('renders and exposes every operation, including a long horizon', () => {
    const operations = makeOperations(120)
    const { container } = render(<Gantt operations={operations} maxHour={240} />)

    expect(screen.getByText(/120 operations across 1 resource · Timeline: 0–240h/)).toBeTruthy()
    const bars = container.querySelectorAll('.gantt-bar')
    expect(bars).toHaveLength(100)
    fireEvent.click(screen.getByRole('button', { name: 'Next timeline operations' }))
    expect(container.querySelectorAll('.gantt-bar')).toHaveLength(20)
    const last = screen.getByRole('button', { name: /WO-120, SKU-120.*late.*Capacity constraint/ })
    expect(Number.parseFloat((last as HTMLButtonElement).style.width)).toBeCloseTo(0.4167, 3)
    expect(last.querySelector('span')).toHaveAttribute('aria-hidden', 'true')
    fireEvent.click(last)
    expect(document.querySelector('.gantt-detail')?.textContent).toContain('Capacity constraint')
  })

  it('shows batch and on-time details and returns focus after Escape', async () => {
    const operation = { ...makeOperations(1)[0], batch_id: 'B-42', is_late: false }
    render(<Gantt operations={[operation]} maxHour={24} />)
    const bar = screen.getByRole('button', { name: /on time.*batch B-42/i })
    expect(screen.getByRole('region', { name: /schedule timeline/i })).toHaveAttribute(
      'tabindex',
      '0',
    )
    expect(bar).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(bar)
    const details = screen.getByRole('region', { name: /selected operation details/i })
    expect(bar).toHaveAttribute('aria-expanded', 'true')
    expect(bar).toHaveAttribute('aria-controls', details.id)
    expect(details).toHaveFocus()
    expect(screen.getByText('Batch B-42')).toBeTruthy()
    expect(screen.getByText('On time at scheduled completion')).toBeTruthy()
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(bar).toHaveFocus())
  })
})
