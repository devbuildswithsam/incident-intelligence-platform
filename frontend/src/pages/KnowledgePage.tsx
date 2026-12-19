import { Can } from '../auth/Can'
import { useState } from 'react'

import { ReferencePanel } from '../components/investigations/KnowledgeUsed'
import { AskBox } from '../components/knowledge/AskBox'
import { DocumentList } from '../components/knowledge/DocumentList'
import { DocumentPanel } from '../components/knowledge/DocumentPanel'
import { DocumentUpload } from '../components/knowledge/DocumentUpload'
import { IndexStatusPanel } from '../components/knowledge/IndexStatusPanel'
import { KnowledgeSearch } from '../components/knowledge/KnowledgeSearch'
import { toReference } from '../components/knowledge/passages'
import type { RetrievedItem } from '../types/investigation'
import type { SearchHit } from '../types/knowledge'

/**
 * The knowledge base (OPS-44): ask a question or search, upload SOPs and past
 * RCAs, and follow their ingestion. A citation or a search result opens the
 * passage in the same panel the investigation report uses (OPS-42).
 */
export function KnowledgePage() {
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [passage, setPassage] = useState<RetrievedItem | null>(null)
  const open = (hit: SearchHit) => setPassage(toReference(hit))

  return (
    <section>
      <div className="page-header">
        <div>
          <h1>Knowledge base</h1>
          <p className="muted">
            SOPs, runbooks and past RCAs. Answers come only from these documents, with citations.
          </p>
        </div>
      </div>

      <div className="knowledge-grid">
        <AskBox onOpen={open} />
        <KnowledgeSearch onOpen={open} />
      </div>

      <h2>Documents</h2>
      <div className="knowledge-grid">
        <Can permission="knowledge:write">
          <DocumentUpload onUploaded={(document) => setSelectedId(document.id)} />
        </Can>
        <IndexStatusPanel />
      </div>
      <DocumentList selectedId={selectedId} onSelect={setSelectedId} />
      {selectedId !== null && (
        <DocumentPanel
          key={selectedId}
          documentId={selectedId}
          onClose={() => setSelectedId(null)}
        />
      )}

      {passage && <ReferencePanel item={passage} onClose={() => setPassage(null)} />}
    </section>
  )
}
