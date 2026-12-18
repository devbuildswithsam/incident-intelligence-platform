// Helpers for knowledge base passages (kept out of the component files, so
// React's fast refresh keeps working: a component file should only export components).

import type { RetrievedItem } from '../../types/investigation'
import type { SearchHit } from '../../types/knowledge'
import { isDocumentEvidenceId } from '../../utils/evidence'

/** Where a passage is in its document: "page 2", "Diagnosis > Step 3", or both. */
export function whereOf(hit: SearchHit): string {
  const parts: string[] = []
  if (hit.page) parts.push(`page ${hit.page}`)
  const title = hit.document_title
  if (hit.section && hit.section !== title) parts.push(hit.section.replace(`${title} > `, ''))
  return parts.join(' · ')
}

/** A search hit in the shape the passage panel (ReferencePanel, OPS-42) shows. */
export function toReference(hit: SearchHit): RetrievedItem {
  return {
    evidence_id: hit.evidence_id,
    kind: 'document',
    title: hit.document_title,
    where: whereOf(hit),
    text: hit.text,
    score: hit.score,
    document_id: hit.document_id,
    chunk_index: hit.chunk_index,
    incident_id: null,
    external_ref: null,
    has_resolution: false,
  }
}

/**
 * Snippet text without markdown syntax, for display only. Passages are stored
 * as written (often Markdown), so a short preview would otherwise show raw
 * table pipes, code fences and quote markers. This keeps the words, keeps
 * line breaks, and never changes the stored text.
 */
export function plainSnippet(text: string): string {
  return text
    .split('\n')
    .map((line) => {
      let out = line
      // Table separator rows ("|---|:--:|") carry no words.
      if (/^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(out)) return null
      out = out.replace(/^\s*(>\s*)+/, '') // quote markers
      out = out.replace(/^\s*#{1,6}\s+/, '') // heading markers
      // Table cells: "| a | b |" becomes "a · b".
      if (/\|/.test(out) && /^\s*\|/.test(out)) {
        out = out
          .replace(/^\s*\|/, '')
          .replace(/\|\s*$/, '')
          .split('|')
          .map((cell) => cell.trim())
          .filter(Boolean)
          .join(' · ')
      }
      return out
    })
    .filter((line): line is string => line !== null)
    .join('\n')
    .replace(/```[\w-]*/g, '') // code fences, with an optional language tag
    .replace(/\|?(:?-{3,}:?\|)+(:?-{3,}:?)?/g, ' ') // separator rows flattened into a line
    .replace(/[ \t]\|(?=[ \t]|$)|(^|[ \t])\|[ \t]/gm, '$1 · ') // pipes between table cells
    .replace(/(^|["'“:][ \t]?)>[ \t]/gm, '$1') // quote markers after a quote mark or colon
    .replace(/(\*\*|__)(.+?)\1/g, '$2') // bold
    .replace(/`([^`\n]+)`/g, '$1') // inline code
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/·( ·)+/g, '·') // empty cells
    .replace(/(^|\n) ?· /g, '$1') // a row that started with a pipe
    .replace(/ ·[ \t]*(?=\n|$)/g, '') // a row that ended with a pipe
  // No trim: answer text comes in pieces between citation markers, and the
  // line breaks and spaces at their edges belong to the layout.
}

export type PassagePart = { kind: 'text' | 'code'; text: string }

/**
 * Split a passage at its fenced code blocks (```), so the passage panel can
 * show code in its own scrolling box and the rest as wrapping text.
 * An unclosed fence makes the rest of the passage code, as Markdown does.
 */
export function splitCodeBlocks(text: string): PassagePart[] {
  const parts: PassagePart[] = []
  const pieces = text.split(/^[ \t]*```[\w-]*[ \t]*$/m)
  pieces.forEach((piece, index) => {
    const kind = index % 2 === 1 ? 'code' : 'text'
    const trimmed = kind === 'code' ? piece.replace(/^\n|\n$/g, '') : piece.trim()
    if (trimmed) parts.push({ kind, text: trimmed })
  })
  return parts
}

export type AnswerPart = { kind: 'text'; text: string } | { kind: 'citation'; ids: string[] }

/**
 * Split the model's answer into plain text and citation markers. A marker is
 * a bracket holding only EV-DOC IDs: "[EV-DOC-3#c2]" or "[EV-DOC-3#c2, EV-DOC-4#c0]".
 * Any other bracketed text stays plain text. The answer is never parsed as
 * HTML: React shows every text part as text.
 */
export function splitAnswer(answer: string): AnswerPart[] {
  const parts: AnswerPart[] = []
  let last = 0
  for (const match of answer.matchAll(/\[([^[\]]{1,500})\]/g)) {
    const ids = match[1].split(/[,;]/).map((id) => id.trim())
    if (!ids.every(isDocumentEvidenceId)) continue
    if (match.index > last) parts.push({ kind: 'text', text: answer.slice(last, match.index) })
    parts.push({ kind: 'citation', ids })
    last = match.index + match[0].length
  }
  if (last < answer.length) parts.push({ kind: 'text', text: answer.slice(last) })
  return parts
}
