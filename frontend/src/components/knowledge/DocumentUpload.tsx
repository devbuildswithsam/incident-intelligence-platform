import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'

import { useUploadDocument } from '../../hooks/useKnowledge'
import {
  documentUploadSchema,
  EMPTY_DOCUMENT_UPLOAD,
  type DocumentUploadField,
  type DocumentUploadValues,
} from '../../schemas/knowledgeForms'
import { ApiError } from '../../services/api'
import {
  DOCUMENT_CATEGORIES,
  DOCUMENT_CATEGORY_LABELS,
  DOCUMENT_EXTENSIONS,
  type DocumentDetail,
} from '../../types/knowledge'

/**
 * Upload a document to the knowledge base: the file, an optional title and a
 * category. Same pattern as the other forms: React Hook Form holds the values,
 * Zod checks them, and the backend's message (duplicate, too large, unreadable)
 * is shown as is. Ingestion then runs in the background: `onUploaded` opens
 * the document so its progress is visible.
 */
export function DocumentUpload(props: { onUploaded: (document: DocumentDetail) => void }) {
  const upload = useUploadDocument()
  const {
    register,
    handleSubmit,
    reset,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<DocumentUploadValues>({
    resolver: zodResolver(documentUploadSchema),
    defaultValues: EMPTY_DOCUMENT_UPLOAD,
  })

  const submit = handleSubmit(async (values) => {
    const file = values.files?.[0]
    if (!file) return
    try {
      const document = await upload.mutateAsync({
        file,
        title: values.title.trim() || null,
        category: values.category,
      })
      reset({ ...EMPTY_DOCUMENT_UPLOAD, category: values.category })
      props.onUploaded(document)
    } catch (error) {
      const fieldErrors = error instanceof ApiError ? error.fieldErrors : {}
      const known = Object.entries(fieldErrors).filter(([field]) =>
        ['title', 'category'].includes(field),
      )
      for (const [field, message] of known) setError(field as DocumentUploadField, { message })
      if (known.length === 0) {
        setError('root.server', {
          message: error instanceof Error ? error.message : 'Upload failed',
        })
      }
    }
  })

  const a11y = (name: DocumentUploadField) => ({
    id: `document-${name}`,
    'aria-invalid': errors[name] ? true : undefined,
    'aria-describedby': errors[name] ? `document-${name}-error` : undefined,
  })
  const fieldError = (name: DocumentUploadField) =>
    errors[name] && (
      <p id={`document-${name}-error`} className="form-error" role="alert">
        {errors[name].message}
      </p>
    )

  return (
    <form
      className="incident-form document-upload"
      aria-label="Upload a document"
      onSubmit={(event) => void submit(event)}
      noValidate
    >
      <h2>Upload a document</h2>
      <div className="form-field">
        <label htmlFor="document-files">File</label>
        <input
          type="file"
          accept={DOCUMENT_EXTENSIONS.join(',')}
          {...a11y('files')}
          {...register('files')}
        />
        <p className="muted">
          {DOCUMENT_EXTENSIONS.join(', ')} · text is redacted before it is stored or embedded
        </p>
        {fieldError('files')}
      </div>
      <div className="form-row">
        <div className="form-field">
          <label htmlFor="document-title">Title (optional)</label>
          <input
            type="text"
            placeholder="Default: from the file name"
            {...a11y('title')}
            {...register('title')}
          />
          {fieldError('title')}
        </div>
        <div className="form-field">
          <label htmlFor="document-category">Category</label>
          <select {...a11y('category')} {...register('category')}>
            {DOCUMENT_CATEGORIES.map((category) => (
              <option key={category} value={category}>
                {DOCUMENT_CATEGORY_LABELS[category]}
              </option>
            ))}
          </select>
          {fieldError('category')}
        </div>
      </div>

      {isSubmitting && (
        <progress
          className="log-upload__progress"
          max={1}
          value={upload.progress}
          aria-label="Upload progress"
        >
          {Math.round(upload.progress * 100)}%
        </progress>
      )}
      {errors.root?.server && (
        <div role="alert" className="panel panel--error">
          {errors.root.server.message}
        </div>
      )}

      <div className="form-actions">
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Uploading…' : 'Upload'}
        </button>
      </div>
    </form>
  )
}
