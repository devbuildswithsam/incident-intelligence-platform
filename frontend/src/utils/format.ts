// Shared display helpers.

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

/** An ISO time from the API in the user's local time, or "—" if missing. */
export function formatTime(value: string | null): string {
  return value ? dateFormat.format(new Date(value)) : '—'
}

/** JSON answers are easier to read indented; anything else is shown as it is. */
export function prettyJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}
