// Fictional test data shared by the page tests.

import type { AuditEvent, Incident } from '../types/incident'
import type { ErrorGroup, LogEntry, LogFile } from '../types/logs'

export function makeIncident(overrides: Partial<Incident> = {}): Incident {
  return {
    id: 1,
    external_ref: 'INC-10025',
    title: 'POS transactions failing intermittently',
    description: '',
    priority: 'P1',
    status: 'New',
    category: 'application',
    affected_system: 'Retail POS application',
    environment: 'production',
    started_at: '2026-11-28T10:02:00Z',
    detected_at: '2026-11-28T10:09:00Z',
    resolved_at: null,
    created_at: '2026-11-28T10:09:00Z',
    updated_at: '2026-11-28T10:09:00Z',
    ...overrides,
  }
}

export function makeAuditEvent(overrides: Partial<AuditEvent> = {}): AuditEvent {
  return {
    id: 1,
    occurred_at: '2026-11-28T10:09:00Z',
    actor: 'local-engineer',
    action: 'incident.created',
    entity_type: 'incident',
    entity_id: '1',
    before: null,
    after: { priority: 'P1', status: 'New', environment: 'production' },
    note: null,
    ...overrides,
  }
}

export function makeLogFile(overrides: Partial<LogFile> = {}): LogFile {
  return {
    id: 3,
    incident_id: 1,
    original_name: 'pos-gateway.log',
    size_bytes: 48_213,
    sha256: 'a'.repeat(64),
    content_type: 'text/plain',
    status: 'parsed',
    format: 'text',
    entry_count: 250,
    parse_error: null,
    uploaded_at: '2026-11-28T10:20:00Z',
    ...overrides,
  }
}

export function makeLogEntry(overrides: Partial<LogEntry> = {}): LogEntry {
  const fileId = overrides.log_file_id ?? 3
  const line = overrides.line_no ?? 1
  return {
    id: line,
    log_file_id: fileId,
    evidence_id: `EV-LOG-${fileId}:${line}`,
    line_no: line,
    end_line_no: line,
    timestamp: '2026-11-28T10:02:00Z',
    level: 'INFO',
    service: 'pos-gateway',
    host: 'pos-app-01',
    logger: null,
    message: `Message on line ${line}`,
    trace_id: null,
    request_id: null,
    transaction_id: null,
    stack_trace: null,
    attributes: {},
    ...overrides,
  }
}

export function makeErrorGroup(overrides: Partial<ErrorGroup> = {}): ErrorGroup {
  return {
    id: 1,
    incident_id: 1,
    evidence_id: 'EV-GRP-1-3f2a9c01b4de',
    rank: 1,
    template: 'Timeout calling card processor after <NUM> ms',
    service: 'pos-gateway',
    level: 'ERROR',
    count: 182,
    first_seen: '2026-11-28T10:02:00Z',
    last_seen: '2026-11-28T10:40:00Z',
    sample_entry_ids: [101, 102],
    sample_evidence_ids: ['EV-LOG-3:47', 'EV-LOG-3:120'],
    last_entry_id: 150,
    count_before: 0,
    count_during: 182,
    is_spike: true,
    computed_at: '2026-11-28T10:20:00Z',
    ...overrides,
  }
}
