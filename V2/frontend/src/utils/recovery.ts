import type {
  CreateSessionResponse,
  ObservationResponse,
  SessionDetailResponse,
} from '../types/api'

/**
 * True when a session was created on the backend (session_id + problem saved)
 * but initial circuit perception has not completed yet (e.g. HTTP 503).
 */
export function isPendingPerceptionSession(
  session: SessionDetailResponse
): boolean {
  return (
    session.confirmed_circuit == null &&
    session.detected_circuit.topology === 'Pending perception' &&
    session.detected_circuit.components.length === 0 &&
    session.tests.length === 0
  )
}

/**
 * True when the student's confirmed circuit is already saved on the backend
 * but initial AI hypothesis/test generation has not completed yet (e.g. HTTP 503).
 */
export function isPendingInitialDiagnosisSession(
  session: SessionDetailResponse
): boolean {
  return (
    Boolean(session.confirmed_circuit) &&
    session.hypotheses.length === 0 &&
    session.tests.length === 0 &&
    session.status !== 'Resolved'
  )
}

/**
 * True when the session has an active or completed diagnostic lab
 * (confirmed circuit + initial hypotheses/tests or resolved state).
 */
export function hasActiveDiagnosticLab(
  session: SessionDetailResponse | null
): boolean {
  if (!session?.confirmed_circuit?.confirmed_by_student) return false
  return !isPendingInitialDiagnosisSession(session)
}

/**
 * Determine which view to restore after GET /api/sessions/{session_id}
 * (including across browser refreshes).
 */
export function resolveViewForSession(
  session: SessionDetailResponse
): 'dashboard' | 'confirm' | 'lab' {
  if (isPendingPerceptionSession(session)) {
    return 'dashboard'
  }
  if (isPendingInitialDiagnosisSession(session)) {
    return 'confirm'
  }
  if (session.confirmed_circuit) {
    return 'lab'
  }
  return 'confirm'
}

/**
 * Build an updated SessionDetailResponse after retry-perception or create-session succeeds.
 */
export function applyPerceptionResultToSession(
  existing: SessionDetailResponse | null,
  res: CreateSessionResponse,
  problemFallback: string,
  options?: { manualMode?: boolean }
): SessionDetailResponse {
  const now = new Date().toISOString()
  const isManual = Boolean(options?.manualMode)
  return {
    session_id: res.session_id,
    problem_description: existing?.problem_description || problemFallback,
    status: res.status,
    workflow_step: res.workflow_step,
    detected_circuit: res.circuit_model,
    confirmed_circuit: null,
    hypotheses: [],
    tests: [],
    observations: existing?.observations || [],
    evidence_log: existing?.evidence_log || [],
    missing_information: res.missing_information,
    diagnostic_mode: isManual ? 'manual_only' : existing?.diagnostic_mode || 'ai',
    circuit_source: isManual
      ? 'student_manual'
      : existing?.circuit_source || 'ai_perceived',
    created_at: existing?.created_at || now,
    updated_at: now,
  }
}

/**
 * Build a minimal SessionDetailResponse when initial perception fails with a
 * recoverable session_id so the session can be persisted and resumed across refresh.
 */
export function createPendingPerceptionDetail(
  sessionId: string,
  problemDescription: string
): SessionDetailResponse {
  const now = new Date().toISOString()
  return {
    session_id: sessionId,
    problem_description: problemDescription,
    status: 'Investigating',
    workflow_step: 'OBSERVE',
    detected_circuit: {
      topology: 'Pending perception',
      variant: 'Unknown',
      vcc_volts: null,
      vcc_tolerance_pct: null,
      components: [],
      connections: [],
      missing_info: [],
      confirmed_by_student: false,
    },
    confirmed_circuit: null,
    hypotheses: [],
    tests: [],
    observations: [],
    evidence_log: [],
    missing_information: [],
    created_at: now,
    updated_at: now,
  }
}

/**
 * Apply an ObservationResponse directly onto the current session snapshot
 * so the measurement and deterministic verdict remain visible even if a
 * follow-up GET /api/sessions/{id} sync fails.
 */
export function mergeObservationResponse(
  session: SessionDetailResponse,
  res: ObservationResponse
): SessionDetailResponse {
  const updatedTests = session.tests.map((t) =>
    t.test_id === res.observation.measurement.test_id
      ? { ...t, completed: true }
      : t
  )
  const hasNextTest =
    res.next_test &&
    !updatedTests.some((t) => t.test_id === res.next_test?.test_id)
  const tests =
    res.next_test && hasNextTest ? [...updatedTests, res.next_test] : updatedTests

  return {
    ...session,
    status: res.status,
    workflow_step: res.workflow_step,
    observations: [...session.observations, res.observation],
    hypotheses: res.hypotheses,
    tests,
    updated_at: new Date().toISOString(),
  }
}
