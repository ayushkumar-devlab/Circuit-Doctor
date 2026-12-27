import type {
  AgentAskRequest,
  AgentAskResponse,
  ApiErrorPayload,
  ConfirmSessionRequest,
  ConfirmSessionResponse,
  CreateSessionResponse,
  HealthResponse,
  ManualCircuitRequest,
  ObservationRequest,
  ObservationResponse,
  SessionDetailResponse,
  SessionReportResponse,
} from '../types/api'

const DEV_API_BASE_URL = 'http://127.0.0.1:8000'

const metaEnv = (
  import.meta as { env?: { VITE_API_BASE_URL?: string; PROD?: boolean } }
).env

const envBaseUrl =
  metaEnv?.VITE_API_BASE_URL !== undefined && metaEnv.VITE_API_BASE_URL !== ''
    ? metaEnv.VITE_API_BASE_URL
    : metaEnv?.PROD
    ? ''
    : DEV_API_BASE_URL

export const API_BASE_URL: string = envBaseUrl.replace(/\/+$/, '')

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly sessionId: string | null

  constructor(
    status: number,
    code: string,
    message: string,
    sessionId: string | null = null
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.sessionId = sessionId
  }
}

async function parseResponse<T>(res: Response): Promise<T> {
  const contentType = res.headers.get('content-type') || ''
  let body: unknown = null

  if (contentType.includes('application/json')) {
    try {
      body = await res.json()
    } catch {
      body = null
    }
  } else {
    const text = await res.text().catch(() => '')
    body = text || null
  }

  if (!res.ok) {
    if (body && typeof body === 'object' && 'detail' in body) {
      const err = body as Partial<ApiErrorPayload>
      const sessionId =
        typeof err.session_id === 'string' && err.session_id.trim()
          ? err.session_id.trim()
          : null
      throw new ApiError(
        res.status,
        String(err.error || `HTTP_${res.status}`),
        String(err.detail || `Request failed with status ${res.status}.`),
        sessionId
      )
    }
    throw new ApiError(
      res.status,
      `HTTP_${res.status}`,
      typeof body === 'string' && body.trim()
        ? body
        : `Request failed with HTTP ${res.status}.`
    )
  }

  return body as T
}

const DEFAULT_REQUEST_TIMEOUT_MS = 45_000
const AI_REQUEST_TIMEOUT_MS = 65_000

async function requestJson<T>(
  path: string,
  init?: RequestInit,
  timeoutMs: number = DEFAULT_REQUEST_TIMEOUT_MS
): Promise<T> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      credentials: 'include',
      signal: init?.signal ?? controller.signal,
    })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError(
        504,
        'TIMEOUT',
        'The request took too long to finish. If the server was waking up, please try again.'
      )
    }
    throw new ApiError(
      0,
      'NETWORK_ERROR',
      'Unable to reach Circuit Doc. Check your connection and try again.'
    )
  } finally {
    clearTimeout(timer)
  }
  return parseResponse<T>(response)
}

export const apiClient = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>('/health')
  },

  createSession(params: {
    image: File
    problem: string
    specsJson?: string
  }): Promise<CreateSessionResponse> {
    const form = new FormData()
    form.append('image', params.image)
    form.append('problem', params.problem)
    if (params.specsJson && params.specsJson.trim()) {
      form.append('specs', params.specsJson.trim())
    }
    return requestJson<CreateSessionResponse>(
      '/api/sessions',
      {
        method: 'POST',
        body: form,
      },
      AI_REQUEST_TIMEOUT_MS
    )
  },

  createDemoSession(): Promise<SessionDetailResponse> {
    return requestJson<SessionDetailResponse>('/api/sessions/demo', {
      method: 'POST',
    })
  },

  retryPerception(
    sessionId: string,
    image: File
  ): Promise<CreateSessionResponse> {
    const form = new FormData()
    form.append('image', image)
    return requestJson<CreateSessionResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/retry-perception`,
      {
        method: 'POST',
        body: form,
      },
      AI_REQUEST_TIMEOUT_MS
    )
  },

  confirmSession(
    sessionId: string,
    payload: ConfirmSessionRequest
  ): Promise<ConfirmSessionResponse> {
    return requestJson<ConfirmSessionResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/confirm`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      AI_REQUEST_TIMEOUT_MS
    )
  },

  submitManualCircuit(
    sessionId: string,
    payload: ManualCircuitRequest
  ): Promise<CreateSessionResponse> {
    return requestJson<CreateSessionResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/manual-circuit`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    )
  },

  submitObservation(
    sessionId: string,
    payload: ObservationRequest
  ): Promise<ObservationResponse> {
    return requestJson<ObservationResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/observations`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    )
  },

  getSession(sessionId: string): Promise<SessionDetailResponse> {
    return requestJson<SessionDetailResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}`
    )
  },

  getReport(sessionId: string): Promise<SessionReportResponse> {
    return requestJson<SessionReportResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/report`
    )
  },

  askAgent(sessionId: string, question: string): Promise<AgentAskResponse> {
    const payload: AgentAskRequest = { question }
    return requestJson<AgentAskResponse>(
      `/api/v2/sessions/${encodeURIComponent(sessionId)}/agent/ask`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      AI_REQUEST_TIMEOUT_MS
    )
  },
}
