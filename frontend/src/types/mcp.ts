// External MCP servers Incident Intelligence may call (OPS-70). Mirrors backend/app/schemas/mcp.py.

export type McpAccess = 'read' | 'write' | 'not_allowed'

export interface McpTool {
  name: string
  /** The server's own words: untrusted text, shown as plain text only. */
  description: string
  read_only_hint: boolean | null
  access: McpAccess
  warning: string | null
  /** False: listed in MCP_SERVERS, but the server doesn't offer it. */
  offered: boolean
}

/** One call Incident Intelligence made (or refused) to an external tool (OPS-70). Evidence EV-TOOL-<id>. */
export interface McpToolCall {
  id: number
  evidence_id: string
  created_at: string
  /** "mcp" or "rest" (an integration adapter, P7) */
  transport: 'mcp' | 'rest'
  server: string
  tool: string
  access: string
  arguments: Record<string, unknown>
  status: 'succeeded' | 'failed' | 'refused'
  error: string | null
  /** The tool's answer, redacted and shortened. Untrusted text: plain text only. */
  result: string | null
  truncated: boolean
  duration_ms: number
  actor: string
  investigation_id: number | null
  action_id: number | null
}

/** OPS-71: which tool results went into the evidence pack. */
export interface ToolEvidence {
  budget_chars: number
  used_chars: number
  in_pack: string[]
  left_out: string[]
}

export interface McpServer {
  name: string
  transport: 'http' | 'stdio'
  target: string
  reachable: boolean
  error: string | null
  tools: McpTool[]
}

// --- integrations (P7, ADR 0016) ---

export type IntegrationMode = 'off' | 'mock' | 'real'
export type IntegrationState = 'off' | 'not_configured' | 'not_available' | 'ok' | 'unreachable'

export interface Integration {
  name: string
  mode: IntegrationMode
  state: IntegrationState
  detail: string | null
  /** Setting names real mode still needs (never their values). */
  missing: string[]
  operations: { name: string; description: string }[]
}

/** One issue in a Jira read's answer (OPS-76). Untrusted text: plain text only. */
export interface JiraIssue {
  key: string
  summary: string
  type: string | null
  status: string | null
  resolution: string | null
  created: string | null
  resolved: string | null
  labels: string[]
  components: string[]
  description: string
  url: string | null
}
