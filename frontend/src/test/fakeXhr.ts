// A fake XMLHttpRequest for upload tests. jsdom's real one would try to reach
// a server. Each request waits until the test answers it, so a test can check
// the progress bar first, then finish the upload.

import { vi } from 'vitest'

export class FakeXhr {
  static requests: FakeXhr[] = []

  method = ''
  url = ''
  body: FormData | null = null
  status = 0
  responseText = ''
  upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null

  open(method: string, url: string) {
    this.method = method
    this.url = url
  }

  setRequestHeader() {}

  send(body: FormData) {
    this.body = body
    FakeXhr.requests.push(this)
  }

  /** Report upload progress, e.g. progress(50, 100). */
  progress(loaded: number, total: number) {
    this.upload.onprogress?.({ lengthComputable: true, loaded, total } as ProgressEvent)
  }

  /** Answer the request with a status and a JSON body. */
  respond(status: number, body: unknown) {
    this.status = status
    this.responseText = JSON.stringify(body)
    this.onload?.()
  }

  /** The file sent in the "file" form field. */
  get file(): File | null {
    const value = this.body?.get('file')
    return value instanceof File ? value : null
  }
}

/** Replace XMLHttpRequest with FakeXhr for this test. */
export function installFakeXhr() {
  FakeXhr.requests = []
  vi.stubGlobal('XMLHttpRequest', FakeXhr)
  return FakeXhr.requests
}
