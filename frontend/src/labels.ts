/** "QUALITY_HOLD" as "Quality hold": for status words the API may extend. */
export function inWords(code: string) {
  const words = code.replaceAll('_', ' ').toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** The reader's own time zone by name, for the sentence that explains local times. */
export const timeZoneName = () => new Intl.DateTimeFormat().resolvedOptions().timeZone

/** A moment on the calendar in the reader's own time zone; an em dash when it is not known. */
export function localTime(value: string | null | undefined) {
  // Some records come without an offset; IndoFlow stores those in UTC.
  const hasOffset = /(Z|[+-]\d\d:?\d\d)$/i.test(value ?? '')
  const date = value ? new Date(hasOffset ? value : `${value}Z`) : null
  return date && Number.isFinite(date.valueOf())
    ? date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
    : '—'
}
