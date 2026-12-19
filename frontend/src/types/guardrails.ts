/** IIAPP-8: one thing a guardrail removed, and why (app/schemas/guardrails.py). */
export interface GuardrailEntry {
  /** e.g. "override_instructions", "unredacted_email" */
  rule: string
  /** In plain words, e.g. "tells the AI to ignore its instructions". */
  reason: string
  /** The removed text, shortened; empty for redacted output. */
  excerpt: string
  /** Where: "logs", "knowledge", "tool_results", "report", "answer". */
  source: string
  action: 'neutralised' | 'redacted'
}
