interface ApiErrorLike {
  name: string
  status: number
  code: string
  message: string
  sessionId?: string | null
}

function isApiErrorLike(err: unknown): err is ApiErrorLike {
  return (
    err instanceof Error &&
    err.name === 'ApiError' &&
    'status' in err &&
    typeof (err as { status: unknown }).status === 'number'
  )
}

const UNSAFE_DETAIL_PATTERNS = [
  /traceback/i,
  /file\s+"[^"]+"/i,
  /\bat\s+\w+\s*\(/i,
  /google\.genai/i,
  /groq\./i,
  /ai_?key|api_?key/i,
  /\{\s*"error"\s*:/i,
]

/**
 * Strip technical stack traces, provider internals, or overly verbose payloads
 * before displaying any error text to the student.
 */
export function sanitizeErrorText(raw: string, fallback: string): string {
  const trimmed = raw.trim()
  if (!trimmed) return fallback
  if (trimmed.length > 260) return fallback
  if (UNSAFE_DETAIL_PATTERNS.some((pattern) => pattern.test(trimmed))) {
    return fallback
  }
  return trimmed
}

/**
 * Convert an unknown thrown error into a clear, accessible, user-facing message
 * without exposing stack traces or raw provider payloads.
 */
export function formatApiErrorMessage(err: unknown, fallback: string): string {
  if (!isApiErrorLike(err)) {
    return fallback
  }

  if (err.status === 429) {
    const safeDetail = sanitizeErrorText(err.message, '')
    if (/daily|session|limit|quota/i.test(safeDetail)) {
      return `You have reached the current usage limit: ${safeDetail}`
    }
    return 'You have reached the current usage limit. Your work is saved — please wait before trying again.'
  }

  if (err.status === 503) {
    if (err.sessionId) {
      return 'Photo analysis is temporarily unavailable. Your work is saved — try again later or enter the circuit details yourself.'
    }
    return 'Photo analysis is temporarily unavailable. Please try again later.'
  }

  if (err.status === 504) {
    return 'Photo analysis took too long. Your work is saved — please try again.'
  }

  if (err.status === 409) {
    return sanitizeErrorText(
      err.message,
      'This information has already changed. Refresh the page to see the latest details.'
    )
  }

  if (err.status === 410) {
    return 'This saved session has expired. Please start a new one.'
  }

  if (err.status === 413) {
    return 'The selected image is too large. Please choose a smaller image.'
  }

  if (err.status === 0) {
    return sanitizeErrorText(
      err.message,
      'Unable to reach Circuit Doctor. Check your internet connection and try again.'
    )
  }

  return sanitizeErrorText(err.message, fallback)
}
