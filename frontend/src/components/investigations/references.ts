import type { Retrieval, RetrievedItem } from '../../types/investigation'

/** The passages and past incidents the model was shown, by evidence ID (OPS-42). */
export function referencesOf(retrieval: Retrieval | null): Map<string, RetrievedItem> {
  const shown = new Set(retrieval?.in_pack ?? [])
  const items = [
    ...(retrieval?.knowledge_search?.items ?? []),
    ...(retrieval?.similar_incidents?.items ?? []),
  ]
  return new Map(items.filter((i) => shown.has(i.evidence_id)).map((i) => [i.evidence_id, i]))
}
