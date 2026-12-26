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
      return `The daily or session limit has been reached: ${safeDetail}`
    }
    return 'The daily or session limit has been reached. Your session is saved — please wait before trying again.'
  }

  if (err.status === 503) {
    if (err.sessionId) {
      return `Image analysis is temporarily unavailable. Your session (${err.sessionId}) and entered details are saved — please retry when ready.`
    }
    return 'Image analysis is temporarily unavailable. Your session and entered details are saved — please retry when ready.'
  }

  if (err.status === 504) {
    return 'Image analysis took too long to finish. Your session is saved — please try again.'
  }

  if (err.status === 409) {
    return sanitizeErrorText(
      err.message,
      'This step has already been completed or updated. Refresh to see the latest state.'
    )
  }

  if (err.status === 410) {
    return 'This session has expired (HTTP 410). Please start a new diagnostic session.'
  }

  if (err.status === 413) {
    return 'The selected image is too large. Please choose a smaller image.'
  }

  if (err.status === 0) {
    return sanitizeErrorText(
      err.message,
      'Unable to reach Circuit Doc. Check your connection and try again.'
    )
  }

  return sanitizeErrorText(err.message, fallback)
}
