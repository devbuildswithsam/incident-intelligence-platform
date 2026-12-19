import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { GuardrailNotice } from './GuardrailNotice'

describe('GuardrailNotice', () => {
  it('shows nothing when no guardrail acted', () => {
    const { container } = render(<GuardrailNotice entries={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('says what was removed, where and why, as text', () => {
    render(
      <GuardrailNotice
        entries={[
          {
            rule: 'role_tag',
            reason: 'imitates a chat role or system message',
            excerpt: '<system>',
            source: 'logs',
            action: 'neutralised',
          },
          {
            rule: 'unredacted_email',
            reason: 'the answer held 1 unredacted email value(s)',
            excerpt: '',
            source: 'report',
            action: 'redacted',
          },
        ]}
      />,
    )
    expect(screen.getByText('🛡 Guardrails acted 2 times')).toBeInTheDocument()
    expect(screen.getByText(/Removed from the logs: imitates a chat role/)).toBeInTheDocument()
    expect(screen.getByText('<system>')).toBeInTheDocument() // rendered as text, not HTML
    expect(screen.getByText(/Redacted in the report: the answer held 1/)).toBeInTheDocument()
  })
})
