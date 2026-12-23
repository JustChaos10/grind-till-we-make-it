import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Admin from './Admin'
import { api } from './api'

vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  api: vi.fn(),
}))

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('labels synthetic records on the administration page and links back to planning', async () => {
  vi.mocked(api).mockResolvedValue({ dataset_type: 'synthetic', seed_safe: true })
  render(<Admin />)
  expect(await screen.findByText('Synthetic demo data')).toBeVisible()
  expect(vi.mocked(api).mock.calls[0]?.[0]).toBe('/api/factory/metadata')
  expect(screen.getByRole('link', { name: 'Back to planning' })).toHaveAttribute('href', '/')
})

it('does not guess where the records come from when the check fails', async () => {
  vi.mocked(api).mockRejectedValue(new Error('offline'))
  render(<Admin />)
  expect(await screen.findByText('Data source not confirmed')).toBeVisible()
})
