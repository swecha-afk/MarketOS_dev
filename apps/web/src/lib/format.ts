export function percent(value: number | null | undefined, digits = 1) {
  return value === null || value === undefined ? '–' : `${(value * 100).toFixed(digits)}%`
}

/** A difference between two rates, in percentage points. */
export function points(value: number) {
  return `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value * 100).toFixed(1)} pts`
}

export function number(value: number) {
  return value.toLocaleString('en-US')
}

export function pValue(value: number) {
  return value < 0.001 ? 'p < 0.001' : `p = ${value.toFixed(3)}`
}

export function day(value: string, options: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric' }) {
  return new Date(value).toLocaleDateString('en-US', { timeZone: 'UTC', ...options })
}

export function dateTime(value: string) {
  return new Date(value).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}

export function words(value: string) {
  return value.replaceAll('_', ' ')
}

export function sentence(value: string) {
  const text = words(value)
  // Leave names such as iOS and macOS as they are.
  if (/^[a-z]+[A-Z]/.test(text)) return text
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function message(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback
}
