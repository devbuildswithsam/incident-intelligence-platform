import { type ReactNode, useState } from 'react'

import type {
  CitationItem,
  Investigation,
  RcaReportRecord,
  ReportSection,
  RetrievedItem,
  RootCause,
} from '../../types/investigation'
import type { McpToolCall } from '../../types/mcp'
import { NO_ANALYSIS_MODEL, ROOT_CAUSE_STATUS_LABELS } from '../../types/investigation'
import { formatTime } from '../../utils/format'
import { CitationLinks } from './CitationLinks'
import { EvidenceCheckPanel } from './EvidenceCheckPanel'
import { SecondPassPanel } from './SecondPassPanel'
import { ToolResultPanel, ToolResultsUsed } from './ToolResults'
import { FeedbackPanel } from './FeedbackPanel'
import { KnowledgeUsed, ReferencePanel } from './KnowledgeUsed'
import { referencesOf } from './references'
import { RootCauseStatusForm } from './RootCauseStatusForm'

/**
 * The AI's RCA report. Every claim shows its evidence as links. A claim the
 * citation check couldn't back up gets an "Unsupported" warning; it isn't
 * hidden, so engineers see what the AI said and that nothing supports it.
 */
export function ReportView(props: { investigation: Investigation; report: RcaReportRecord }) {
  const { investigation, report } = props
  const content = report.content
  const incidentId = investigation.incident_id
  const checks = new Map(
    (report.citation_check?.items ?? []).map((item) => [`${item.section}:${item.index}`, item]),
  )
  const check = (section: ReportSection, index: number) => checks.get(`${section}:${index}`)
  const causes = new Map(investigation.root_causes.map((c) => [c.report_index, c]))
  const unsupported = report.citation_check?.unsupported_claims ?? 0
  const references = referencesOf(investigation.retrieval)
  const [openReference, setOpenReference] = useState<RetrievedItem | null>(null)
  const toolCalls = new Map(investigation.tool_calls.map((call) => [call.evidence_id, call]))
  const [openToolCall, setOpenToolCall] = useState<McpToolCall | null>(null)
  // Nothing to analyse: the report was written without a model (OPS-62).
  const noAnalysis = report.model === NO_ANALYSIS_MODEL

  const cited = (section: ReportSection, index: number, ids: string[]) => (
    <Cited check={check(section, index)}>
      <CitationLinks
        incidentId={incidentId}
        ids={ids}
        check={check(section, index)}
        references={references}
        onOpenReference={setOpenReference}
        toolCalls={toolCalls}
        onOpenToolCall={setOpenToolCall}
      />
    </Cited>
  )

  return (
    <article className="report" aria-label="RCA report">
      {noAnalysis ? (
        <p className="report__meta muted">
          No AI model was called: there was nothing to analyse. Written by the evidence check.
        </p>
      ) : (
        <>
          <p className="report__meta muted">
            Model {report.model} ({report.provider}) · prompt {report.prompt_version} · schema v
            {report.schema_version}
            {report.repaired && ' · repaired once'} · evidence {report.evidence_hash.slice(0, 12)}
          </p>
          <p className="report__score">
            <strong>Citations:</strong> <CitationScore report={report} />
            {unsupported > 0 && (
              <span role="note" className="warning">
                {' '}
                ⚠ {unsupported} claim{unsupported === 1 ? '' : 's'} without valid evidence
              </span>
            )}
          </p>
        </>
      )}

      {investigation.attempts && <SecondPassPanel attempts={investigation.attempts} />}

      <h3>Summary</h3>
      <p>{content.summary}</p>

      {content.timeline.length > 0 && (
        <>
          <h3>Timeline</h3>
          <ol className="report__list">
            {content.timeline.map((item, i) => (
              <li key={i}>
                <span className="muted">{formatTime(item.time)}</span> {item.description}{' '}
                {cited('timeline', i, item.evidence_ids)}
              </li>
            ))}
          </ol>
        </>
      )}

      <h3>Findings</h3>
      {content.findings.length === 0 ? (
        <p className="muted">No findings.</p>
      ) : (
        <ul className="report__list">
          {content.findings.map((finding, i) => (
            <li key={i}>
              {finding.statement} {cited('findings', i, finding.evidence_ids)}
            </li>
          ))}
        </ul>
      )}

      <h3>Suspected causes</h3>
      <p className="muted">
        The AI only suggests causes. An engineer confirms or rejects them, with a note.
      </p>
      {content.suspected_causes.length === 0 ? (
        <p className="muted">No suspected causes.</p>
      ) : (
        <ul className="report__causes">
          {content.suspected_causes.map((cause, i) => {
            const record = causes.get(i)
            return (
              <li key={i} className="cause">
                <p>
                  <strong>{cause.title}</strong> <RootCauseBadge cause={record} />{' '}
                  <span className="muted">confidence {cause.confidence}</span>
                </p>
                <p>{cause.explanation}</p>
                {cited('suspected_causes', i, cause.evidence_ids)}
                {record?.status_note && (
                  <p className="cause__note">
                    “{record.status_note}”{' '}
                    <span className="muted">
                      — {record.status_changed_by}, {formatTime(record.status_changed_at)}
                    </span>
                  </p>
                )}
                {record && <RootCauseStatusForm cause={record} />}
              </li>
            )
          })}
        </ul>
      )}

      <h3>Missing evidence</h3>
      {content.missing_evidence.length === 0 ? (
        <p className="muted">Nothing listed.</p>
      ) : (
        <ul className="report__list">
          {content.missing_evidence.map((item, i) => (
            <li key={i}>
              {item.description}
              {item.how_to_get && <span className="muted"> — {item.how_to_get}</span>}
            </li>
          ))}
        </ul>
      )}

      {investigation.evidence_check && <EvidenceCheckPanel check={investigation.evidence_check} />}

      <h3>Recommended checks</h3>
      {content.recommended_checks.length === 0 ? (
        <p className="muted">Nothing listed.</p>
      ) : (
        <ul className="report__list">
          {content.recommended_checks.map((item, i) => (
            <li key={i}>
              {item.action}
              {item.reason && <span className="muted"> — {item.reason}</span>}{' '}
              {cited('recommended_checks', i, item.evidence_ids)}
            </li>
          ))}
        </ul>
      )}

      {investigation.retrieval && (
        <KnowledgeUsed retrieval={investigation.retrieval} onOpenReference={setOpenReference} />
      )}

      {investigation.tool_calls.length > 0 && (
        <ToolResultsUsed
          calls={investigation.tool_calls}
          toolEvidence={investigation.tool_evidence}
          onOpen={setOpenToolCall}
        />
      )}

      {openToolCall && (
        <ToolResultPanel call={openToolCall} onClose={() => setOpenToolCall(null)} />
      )}

      {openReference && (
        <ReferencePanel item={openReference} onClose={() => setOpenReference(null)} />
      )}

      <FeedbackPanel report={report} incidentId={incidentId} />
    </article>
  )
}

/** The citations of one claim, with a warning if none of them is valid. */
function Cited(props: { check?: CitationItem; children: ReactNode }) {
  return (
    <>
      {props.check && !props.check.supported && (
        <span className="badge badge--unsupported" title="No cited evidence was found">
          Unsupported
        </span>
      )}{' '}
      {props.children}
    </>
  )
}

function CitationScore({ report }: { report: RcaReportRecord }) {
  const check = report.citation_check
  if (!check || check.score === null) return <span>none cited</span>
  return (
    <span>
      {check.valid_citations} of {check.total_citations} valid ({Math.round(check.score * 100)}%)
    </span>
  )
}

export function RootCauseBadge({ cause }: { cause?: RootCause }) {
  if (!cause) return null
  return (
    <span className={`badge badge--cause badge--cause-${cause.status}`}>
      {ROOT_CAUSE_STATUS_LABELS[cause.status]}
    </span>
  )
}
