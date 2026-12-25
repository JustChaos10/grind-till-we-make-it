/** "QUALITY_HOLD" as "Quality hold": for status words the API may extend. */
export function inWords(code: string) {
  const words = code.replaceAll('_', ' ').toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

// Built once: it keeps the language and time zone the browser had when the page loaded.
const localDateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'short',
})

/** The time zone localTime writes in, by name, for the sentence that explains local times. */
export const timeZoneName = () => localDateTime.resolvedOptions().timeZone

/** A moment on the calendar in the reader's own time zone; an em dash when it is not known. */
export function localTime(value: string | null | undefined) {
  // Some records come without an offset; IndoFlow stores those in UTC.
  const hasOffset = /(Z|[+-]\d\d:?\d\d)$/i.test(value ?? '')
  const date = value ? new Date(hasOffset ? value : `${value}Z`) : null
  return date && Number.isFinite(date.valueOf()) ? localDateTime.format(date) : '—'
}
