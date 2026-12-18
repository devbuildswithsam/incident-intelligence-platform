import { describe, expect, it } from 'vitest'

import { filtersToUrl, fromLocalInput, hasFilters, toLocalInput, viewFromUrl } from './logsView'

const url = (text: string) => new URLSearchParams(text)

describe('viewFromUrl', () => {
  it('has no file, no filters and page 1 by default', () => {
    expect(viewFromUrl(url(''))).toEqual({
      fileId: null,
      target: null,
      evidenceId: null,
      filters: { levels: [] },
      page: 1,
    })
  })

  it('reads the filters and keeps levels in a known order only', () => {
    const view = viewFromUrl(
      url('file=3&level=ERROR,LOUD,WARN&service=pos&host=h1&q=%20timeout%20&page=4'),
    )
    expect(view.fileId).toBe(3)
    expect(view.filters).toEqual({
      levels: ['ERROR', 'WARN'],
      service: 'pos',
      host: 'h1',
      q: 'timeout',
      from: undefined,
      to: undefined,
    })
    expect(view.page).toBe(4)
  })

  it('takes the file from an evidence ID, over the file value', () => {
    const view = viewFromUrl(url('file=3&ev=EV-LOG-12:47'))
    expect(view.fileId).toBe(12)
    expect(view.target).toEqual({ fileId: 12, lineNo: 47 })
    expect(view.evidenceId).toBe('EV-LOG-12:47')
  })

  it('ignores invalid values', () => {
    const view = viewFromUrl(url('file=abc&ev=EV-GRP-1-abc&page=-2&from=yesterday'))
    expect(view.fileId).toBeNull()
    expect(view.target).toBeNull()
    expect(view.evidenceId).toBeNull()
    expect(view.page).toBe(1)
    expect(view.filters.from).toBeUndefined()
  })
})

describe('filtersToUrl and hasFilters', () => {
  it('joins levels and leaves out empty values', () => {
    expect(filtersToUrl({ levels: ['WARN', 'ERROR'], q: 'x' })).toEqual({
      level: 'WARN,ERROR',
      service: undefined,
      host: undefined,
      q: 'x',
      from: undefined,
      to: undefined,
    })
    expect(hasFilters({ levels: [] })).toBe(false)
    expect(hasFilters({ levels: [], host: 'h1' })).toBe(true)
  })
})

describe('local time inputs', () => {
  it('converts between the input value (local time) and UTC ISO', () => {
    const iso = fromLocalInput('2026-11-28T10:30')
    expect(iso).toBe(new Date(2026, 10, 28, 10, 30).toISOString())
    expect(toLocalInput(iso)).toBe('2026-11-28T10:30')
  })

  it('treats empty and invalid values as no time', () => {
    expect(fromLocalInput('')).toBeUndefined()
    expect(fromLocalInput('not a time')).toBeUndefined()
    expect(toLocalInput(undefined)).toBe('')
  })
})
