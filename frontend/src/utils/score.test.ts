import { describe, expect, it } from 'vitest'

import { formatScore, similarityLabel } from './score'

describe('formatScore', () => {
  it('shows two decimals and never goes outside 0–1', () => {
    expect(formatScore(0.456)).toBe('0.46')
    expect(formatScore(1.03)).toBe('1.00')
    expect(formatScore(-0.2)).toBe('0.00')
  })
})

describe('similarityLabel', () => {
  it('names the validated-resolution bonus separately', () => {
    expect(similarityLabel(0.98, 0.05)).toBe('similarity 0.98 · +0.05 validated resolution')
  })

  it('shows only the similarity when no bonus was added', () => {
    expect(similarityLabel(0.81, 0)).toBe('similarity 0.81')
  })
})
