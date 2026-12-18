import { describe, expect, it } from 'vitest'

import type { SearchHit } from '../../types/knowledge'
import { plainSnippet, splitAnswer, splitCodeBlocks, toReference, whereOf } from './passages'

const HIT = {
  evidence_id: 'EV-DOC-3#c2',
  document_id: 3,
  document_title: 'Pool SOP',
  chunk_index: 2,
  section: 'Pool SOP > Recovery > Step 2',
  page: null,
  text: 'Restart the pods.',
  score: 0.7,
} as SearchHit

describe('splitAnswer', () => {
  it('turns EV-DOC markers into citation parts and keeps everything else as text', () => {
    expect(splitAnswer('Raise it [EV-DOC-3#c2]. Then [EV-DOC-3#c2, EV-DOC-4#c0] done')).toEqual([
      { kind: 'text', text: 'Raise it ' },
      { kind: 'citation', ids: ['EV-DOC-3#c2'] },
      { kind: 'text', text: '. Then ' },
      { kind: 'citation', ids: ['EV-DOC-3#c2', 'EV-DOC-4#c0'] },
      { kind: 'text', text: ' done' },
    ])
  })

  it('leaves other brackets, log IDs and HTML alone', () => {
    const text = 'See [step 2] and [EV-LOG-1:4] <script>x</script>'
    expect(splitAnswer(text)).toEqual([{ kind: 'text', text }])
    expect(splitAnswer('')).toEqual([])
  })
})

describe('whereOf and toReference', () => {
  it('shows the heading path without the title, and the page for a PDF', () => {
    expect(whereOf(HIT)).toBe('Recovery > Step 2')
    expect(whereOf({ ...HIT, section: null, page: 4 })).toBe('page 4')
    expect(whereOf({ ...HIT, section: 'Pool SOP' })).toBe('')
  })

  it('builds the item the passage panel shows', () => {
    expect(toReference(HIT)).toMatchObject({
      evidence_id: 'EV-DOC-3#c2',
      kind: 'document',
      title: 'Pool SOP',
      where: 'Recovery > Step 2',
      text: 'Restart the pods.',
      document_id: 3,
      chunk_index: 2,
    })
  })
})

describe('plainSnippet', () => {
  it('removes code fences, quote markers, headings and bold, keeping the words', () => {
    const text = [
      '## Renew',
      '> Fictional document.',
      'Run ```bash curl -X PATCH https://x ``` now, **carefully**, as `svc-certbot`.',
    ].join('\n')
    expect(plainSnippet(text)).toBe(
      [
        'Renew',
        'Fictional document.',
        'Run curl -X PATCH https://x now, carefully, as svc-certbot.',
      ].join('\n'),
    )
  })

  it('turns table rows into "a · b" and drops separator rows', () => {
    const text = ['| Field | Value |', '|---|---|', '| Owner | Platform team |'].join('\n')
    expect(plainSnippet(text)).toBe(['Field · Value', 'Owner · Platform team'].join('\n'))
  })

  it('cleans a table flattened onto one line', () => {
    expect(plainSnippet('made up. | Field | Value | |---|---| | Owner | Platform |')).toBe(
      'made up. · Field · Value · Owner · Platform',
    )
  })

  it('keeps the spaces and line breaks at the edges of answer pieces', () => {
    expect(plainSnippet('\n- step one ')).toBe('\n- step one ')
  })

  it('leaves comparison signs inside a sentence alone', () => {
    expect(plainSnippet('If a>b then 2 > 1 is true')).toBe('If a>b then 2 > 1 is true')
  })
})

describe('splitCodeBlocks', () => {
  it('separates fenced code from the text around it', () => {
    const text = [
      'Check the expiry:',
      '```bash',
      'openssl x509 -noout -dates',
      '```',
      'Then renew.',
    ]
    expect(splitCodeBlocks(text.join('\n'))).toEqual([
      { kind: 'text', text: 'Check the expiry:' },
      { kind: 'code', text: 'openssl x509 -noout -dates' },
      { kind: 'text', text: 'Then renew.' },
    ])
  })

  it('treats a passage without fences as text', () => {
    expect(splitCodeBlocks('Just text.')).toEqual([{ kind: 'text', text: 'Just text.' }])
  })

  it('makes the rest code when a fence is cut off by the chunk end', () => {
    expect(splitCodeBlocks(['Run:', '```', 'kubectl get pods'].join('\n'))).toEqual([
      { kind: 'text', text: 'Run:' },
      { kind: 'code', text: 'kubectl get pods' },
    ])
  })
})
