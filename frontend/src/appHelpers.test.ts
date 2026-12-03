import { describe, expect, it } from 'vitest'
import { verifiableReplay } from './appHelpers'

describe('verifiableReplay', () => {
  it('offers exact replay only for records that can be reproduced', () => {
    expect(verifiableReplay({ version: 1 })).toBe(true)
    expect(verifiableReplay({ version: 2, reproducible: true })).toBe(true)
    expect(verifiableReplay({ version: 2, reproducible: false })).toBe(false)
    expect(verifiableReplay({ version: 2 })).toBe(false)
    expect(verifiableReplay({ version: 3, reproducible: true })).toBe(false)
    expect(verifiableReplay(null)).toBe(false)
    expect(verifiableReplay(undefined)).toBe(false)
  })
})
