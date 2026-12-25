// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { throughputCaption, verifiableReplay } from './appHelpers'

describe('throughputCaption', () => {
  it('uses the name of the measure on screen and refuses a comparison of different hours', () => {
    expect(throughputCaption(168, 168, 'scenario')).toBe(
      'Orders completed counts planned orders that finish within 168 hours.',
    )
    expect(throughputCaption(168, null, 'scenario')).toBe(
      'Orders completed is counted over different hours: reference 168 hours; scenario not provided. The two counts cannot be compared.',
    )
  })
})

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
