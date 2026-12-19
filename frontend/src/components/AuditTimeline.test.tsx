import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { makeAuditEvent } from '../test/fixtures'
import { AuditTimeline } from './AuditTimeline'

const MARKER = {
  id: 5,
  incident_id: 1,
  time: '2026-10-02T03:05:00Z',
  kind: 'deployment',
  title: 'Deployed checkout v2.14',
  details: null,
  created_by: 'local-engineer',
}

const EVENTS = [
  makeAuditEvent(),
  makeAuditEvent({
    id: 2,
    action: 'log_file.uploaded',
    entity_type: 'log_file',
    entity_id: '3',
    after: {
      incident_id: 1,
      original_name: 'pos-gateway.log',
      size_bytes: 2048,
      status: 'uploaded',
    },
  }),
  makeAuditEvent({
    id: 3,
    action: 'log_file.parsed',
    entity_type: 'log_file',
    entity_id: '3',
    after: { status: 'parsed', format: 'text', entry_count: 1210 },
  }),
  makeAuditEvent({
    id: 4,
    action: 'log_file.parse_failed',
    entity_type: 'log_file',
    entity_id: '4',
    after: { status: 'failed', format: null, entry_count: null },
  }),
  makeAuditEvent({
    id: 5,
    action: 'timeline_marker.created',
    entity_type: 'timeline_marker',
    entity_id: '5',
    after: MARKER,
  }),
  makeAuditEvent({
    id: 6,
    action: 'timeline_marker.deleted',
    entity_type: 'timeline_marker',
    entity_id: '5',
    before: MARKER,
    after: null,
  }),
]

function items() {
  render(<AuditTimeline events={EVENTS} />)
  return within(screen.getByRole('list', { name: 'Audit history' })).getAllByRole('listitem')
}

describe('AuditTimeline', () => {
  it('shows log file events with the file name, in the given order', () => {
    const [created, uploaded, parsed, failed] = items()

    expect(created).toHaveTextContent('Created the incident')
    expect(created).toHaveTextContent('Priority: P1')
    expect(uploaded).toHaveTextContent('Uploaded pos-gateway.log')
    expect(uploaded).toHaveTextContent('2 KB')
    // The upload status isn't shown as an incident field ("Status: uploaded").
    expect(uploaded).not.toHaveTextContent('Status')
    // The parse event has no name; it comes from the same file's upload event.
    expect(parsed).toHaveTextContent('Parsed pos-gateway.log')
    expect(parsed).toHaveTextContent('1,210 entries · format: text')
    // No upload event in the list: fall back to the file's ID.
    expect(failed).toHaveTextContent('Could not parse log file 4')
  })

  it('shows marker additions and deletions with what the marker said', () => {
    const [, , , , added, deleted] = items()

    expect(added).toHaveTextContent('Added marker: Deployed checkout v2.14')
    expect(added).toHaveTextContent('Deployment')
    expect(added).toHaveTextContent('EV-MRK-5')
    expect(added).toHaveTextContent('by local-engineer')
    expect(deleted).toHaveTextContent('Deleted marker: Deployed checkout v2.14')
    expect(deleted).toHaveTextContent('EV-MRK-5')
  })

  it('still shows unknown actions by their name', () => {
    render(
      <AuditTimeline events={[makeAuditEvent({ action: 'something.new', entity_type: 'x' })]} />,
    )

    expect(screen.getByText('something.new')).toBeInTheDocument()
  })
})

describe('AuditTimeline with investigation events', () => {
  it('labels investigations, root causes and actions', () => {
    render(
      <AuditTimeline
        events={[
          makeAuditEvent({
            id: 10,
            action: 'investigation.started',
            entity_type: 'investigation',
            entity_id: '4',
            after: { incident_id: 1, prompt_version: 'rca_v1' },
          }),
          makeAuditEvent({
            id: 9,
            action: 'investigation.answered',
            entity_type: 'investigation',
            entity_id: '4',
            after: { incident_id: 1, answer: 'continue' },
          }),
          makeAuditEvent({
            id: 11,
            actor: 'incident-intelligence-ai',
            action: 'root_cause.created',
            entity_type: 'root_cause',
            entity_id: '7',
            after: { incident_id: 1, title: 'Connection pool too small', status: 'suspected' },
          }),
          makeAuditEvent({
            id: 12,
            action: 'root_cause.status_changed',
            entity_type: 'root_cause',
            entity_id: '7',
            before: { status: 'suspected', incident_id: 1 },
            after: { status: 'confirmed', incident_id: 1 },
            note: 'Pool size confirmed.',
          }),
          makeAuditEvent({
            id: 13,
            action: 'pending_action.executed',
            entity_type: 'pending_action',
            entity_id: '21',
            before: { status: 'approved', type: 'work_note', incident_id: 1 },
            after: {
              status: 'executed',
              type: 'work_note',
              incident_id: 1,
              result: { external_ref: 'MOCK-WN-21' },
            },
          }),
        ]}
      />,
    )

    expect(screen.getByText('Started AI investigation #4')).toBeInTheDocument()
    expect(screen.getByText("Answered AI investigation #4's question")).toBeInTheDocument()
    expect(screen.getByText('Continue without the missing evidence')).toBeInTheDocument()
    expect(screen.getByText('AI suggested a cause: Connection pool too small')).toBeInTheDocument()
    expect(screen.getByText('Root cause #7: Suspected → Confirmed')).toBeInTheDocument()
    expect(screen.getByText('“Pool size confirmed.”')).toBeInTheDocument()
    expect(screen.getByText('Sent work note #21')).toBeInTheDocument()
    expect(screen.getByText('MOCK-WN-21')).toBeInTheDocument()
  })
})

describe('AuditTimeline with feedback and resolutions', () => {
  it('labels report feedback and the validated resolution', () => {
    render(
      <AuditTimeline
        events={[
          makeAuditEvent({
            id: 20,
            action: 'report_feedback.created',
            entity_type: 'report_feedback',
            entity_id: '3',
            after: {
              incident_id: 1,
              rating: 'not_useful',
              prompt_version: 'rca_v1',
              comment: 'Wrong cause',
            },
          }),
          makeAuditEvent({
            id: 21,
            action: 'validated_resolution.saved',
            entity_type: 'validated_resolution',
            entity_id: '1',
            after: { incident_id: 1, text: 'Raised the pool to 50.' },
          }),
        ]}
      />,
    )
    expect(screen.getByText('Rated an AI report: Not useful')).toBeInTheDocument()
    expect(screen.getByText('rca_v1 · “Wrong cause”')).toBeInTheDocument()
    expect(screen.getByText('Added the validated resolution')).toBeInTheDocument()
    expect(screen.getByText('Raised the pool to 50.')).toBeInTheDocument()
  })
})
