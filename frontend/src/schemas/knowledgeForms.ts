// Validation rules for the Knowledge page forms (OPS-44). They mirror the
// backend (DocumentService, schemas/knowledge.py), which checks again: the size
// limit, duplicates and the file's content are only checked there.

import { z } from 'zod'

import { DOCUMENT_CATEGORIES, DOCUMENT_EXTENSIONS } from '../types/knowledge'

/** A message for a file we already know the backend will refuse, or null. */
export function checkDocumentFile(file: File): string | null {
  const name = file.name.toLowerCase()
  if (!DOCUMENT_EXTENSIONS.some((extension) => name.endsWith(extension))) {
    return `"${file.name}" is not a supported document. Allowed: ${DOCUMENT_EXTENSIONS.join(', ')}.`
  }
  if (file.size === 0) return `"${file.name}" is empty.`
  return null
}

export const documentUploadSchema = z.object({
  // The file input's FileList (React Hook Form's value for <input type="file">).
  files: z.custom<FileList | null | undefined>().superRefine((files, context) => {
    const file = files?.[0]
    if (!file) {
      context.addIssue({ code: 'custom', message: 'Choose a file to upload' })
      return
    }
    const problem = checkDocumentFile(file)
    if (problem) context.addIssue({ code: 'custom', message: problem })
  }),
  title: z.string().trim().max(200, 'The title must be at most 200 characters'),
  category: z.enum(DOCUMENT_CATEGORIES),
})

export type DocumentUploadValues = z.input<typeof documentUploadSchema>
export type DocumentUploadField = 'files' | 'title' | 'category'

export const EMPTY_DOCUMENT_UPLOAD: DocumentUploadValues = {
  files: undefined,
  title: '',
  category: 'sop',
}

/** The search box and the question box: same limits as QueryText in the backend. */
export const queryFormSchema = z.object({
  text: z.string().trim().min(1, 'Type something first').max(2000, 'At most 2,000 characters'),
})

export type QueryFormValues = z.input<typeof queryFormSchema>
