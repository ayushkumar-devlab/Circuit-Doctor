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
      return `AI request limit reached (HTTP 429): ${safeDetail}`
    }
    return 'AI request limit or rate limit reached (HTTP 429). Your session is saved — please wait before trying again.'
  }

  if (err.status === 503) {
    if (err.sessionId) {
      return `AI service is temporarily unavailable (HTTP 503). Your session (${err.sessionId}) and entered details are saved — please retry image analysis when ready.`
    }
    return 'AI service is temporarily unavailable (HTTP 503). Your session and entered details are saved — please retry when ready.'
  }

  if (err.status === 504) {
    return 'AI service timed out (HTTP 504). Your session is saved — please try again.'
  }

  if (err.status === 409) {
    return sanitizeErrorText(
      err.message,
      'This session step has already been completed or updated (HTTP 409). Sync or refresh to see the latest state.'
    )
  }

  if (err.status === 410) {
    return 'This session has expired (HTTP 410). Please start a new diagnostic session.'
  }

  if (err.status === 413) {
    return 'The selected image exceeds the maximum allowed upload size (HTTP 413). Please choose a smaller image.'
  }

  if (err.status === 0) {
    return sanitizeErrorText(
      err.message,
      'Unable to reach the Circuit Doc backend. Verify the server is running.'
    )
  }

  return sanitizeErrorText(err.message, fallback)
}
