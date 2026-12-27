import assert from 'node:assert/strict'
import test from 'node:test'
import { ApiError } from '../services/api.ts'
import type { SessionDetailResponse } from '../types/api.ts'
import { formatApiErrorMessage, sanitizeErrorText } from './errors.ts'
import {
  applyPerceptionResultToSession,
  createPendingPerceptionDetail,
  hasActiveDiagnosticLab,
  isPendingInitialDiagnosisSession,
  isPendingPerceptionSession,
  mergeObservationResponse,
  resolveViewForSession,
} from './recovery.ts'
import {
  getActiveSessionId,
  loadRecentSessions,
  saveRecentSession,
  setActiveSessionId,
} from './sessionStorage.ts'

function baseCircuit(topology = 'NE555 astable') {
  return {
    topology,
    variant: 'NE555',
    vcc_volts: 9.0,
    vcc_tolerance_pct: 5.0,
    components: [
      {
        name: 'U1',
        kind: 'IC',
        value: null,
        unit: null,
        tolerance_pct: null,
        confidence: 0.9,
        tag: 'OBSERVED' as const,
      },
    ],
    connections: [],
    missing_info: [],
    confirmed_by_student: false,
  }
}

test('browser refresh recovery via localStorage + GET session resolves correct view for all states', () => {
  const storageMap = new Map<string, string>()
  ;(globalThis as unknown as { localStorage: Storage }).localStorage = {
    get length() {
      return storageMap.size
    },
    clear() {
      storageMap.clear()
    },
    getItem(key: string) {
      return storageMap.get(key) ?? null
    },
    key(index: number) {
      return Array.from(storageMap.keys())[index] ?? null
    },
    removeItem(key: string) {
      storageMap.delete(key)
    },
    setItem(key: string, value: string) {
      storageMap.set(key, value)
    },
  }

  // 1. Initial perception 503 saved session_id -> browser refresh restores dashboard recovery
  const pendingPerc = createPendingPerceptionDetail(
    'sess_perc_503',
    'Output LED stays off'
  )
  setActiveSessionId(pendingPerc.session_id)
  saveRecentSession({
    session_id: pendingPerc.session_id,
    problem_description: pendingPerc.problem_description,
    topology: pendingPerc.detected_circuit.topology,
    status: pendingPerc.status,
    updated_at: pendingPerc.updated_at,
  })
  assert.equal(getActiveSessionId(), 'sess_perc_503')
  assert.equal(loadRecentSessions().length, 1)
  assert.equal(isPendingPerceptionSession(pendingPerc), true)
  assert.equal(resolveViewForSession(pendingPerc), 'dashboard')

  // Retry perception updates the same session without duplicating
  const afterRetry = applyPerceptionResultToSession(
    pendingPerc,
    {
      session_id: 'sess_perc_503',
      status: 'Investigating',
      workflow_step: 'OBSERVE',
      circuit_model: baseCircuit('NE555 astable'),
      missing_information: [],
      confirmation_required: true,
    },
    'fallback'
  )
  assert.equal(afterRetry.session_id, 'sess_perc_503')
  assert.equal(afterRetry.problem_description, 'Output LED stays off')
  assert.equal(isPendingPerceptionSession(afterRetry), false)
  assert.equal(resolveViewForSession(afterRetry), 'confirm')

  // 1b. Manual circuit entry preserves manual_only mode and student_manual source across refresh
  const afterManual = applyPerceptionResultToSession(
    pendingPerc,
    {
      session_id: 'sess_perc_503',
      status: 'Investigating',
      workflow_step: 'OBSERVE',
      circuit_model: baseCircuit('NE555 astable'),
      missing_information: [],
      confirmation_required: true,
    },
    'fallback',
    { manualMode: true }
  )
  assert.equal(afterManual.session_id, 'sess_perc_503')
  assert.equal(afterManual.diagnostic_mode, 'manual_only')
  assert.equal(afterManual.circuit_source, 'student_manual')
  assert.equal(resolveViewForSession(afterManual), 'confirm')

  // 2. Initial diagnosis 503 persisted confirmed_circuit -> browser refresh routes to confirm retry
  const pendingDiag: SessionDetailResponse = {
    ...afterRetry,
    confirmed_circuit: {
      ...baseCircuit('NE555 astable'),
      confirmed_by_student: true,
    },
    hypotheses: [],
    tests: [],
  }
  assert.equal(isPendingInitialDiagnosisSession(pendingDiag), true)
  assert.equal(hasActiveDiagnosticLab(pendingDiag), false)
  assert.equal(resolveViewForSession(pendingDiag), 'confirm')

  // 3. Once initial diagnosis completes (hypotheses + tests populated) -> lab view
  const activeLab: SessionDetailResponse = {
    ...pendingDiag,
    workflow_step: 'TEST',
    hypotheses: [
      {
        id: 'H1',
        title: 'Pin 4 reset held low',
        evidence_summary: 'Output stuck off',
        tag: 'ASSUMED',
        status: 'open',
        rationale: 'Pin 4 must be high',
      },
    ],
    tests: [
      {
        test_id: 'T1',
        objective: 'Measure Pin 4 voltage',
        instrument: 'Multimeter',
        test_point: 'Pin 4 to GND',
        procedure: ['Measure DC voltage'],
        expected_result_text: '9.0 V',
        safety: 'Verify probe polarity',
        investigates_hypothesis_ids: ['H1'],
        completed: false,
      },
    ],
  }
  assert.equal(isPendingInitialDiagnosisSession(activeLab), false)
  assert.equal(hasActiveDiagnosticLab(activeLab), true)
  assert.equal(resolveViewForSession(activeLab), 'lab')

  // 4. Observation with follow-up AI failure still merges measurement + deterministic verdict
  const merged = mergeObservationResponse(activeLab, {
    session_id: 'sess_perc_503',
    status: 'Partially verified',
    workflow_step: 'ANALYSE',
    observation: {
      measurement: {
        test_id: 'T1',
        target_quantity: 'voltage',
        value: 9.0,
        unit: 'V',
        notes: '',
      },
      verdict: {
        verdict_id: 'V1',
        verdict: 'MATCH',
        expected_value: 9.0,
        expected_unit: 'V',
        measured_value: 9.0,
        measured_unit: 'V',
        within_tolerance: true,
        reasoning: 'Within tolerance.',
      },
      recorded_at: new Date().toISOString(),
    },
    verdict: {
      verdict_id: 'V1',
      verdict: 'MATCH',
      expected_value: 9.0,
      expected_unit: 'V',
      measured_value: 9.0,
      measured_unit: 'V',
      within_tolerance: true,
      reasoning: 'Within tolerance.',
    },
    hypotheses: activeLab.hypotheses,
    next_test: null,
    ai_followup_error: 'Follow-up AI unavailable (503).',
  })
  assert.equal(merged.observations.length, 1)
  assert.equal(merged.tests[0].completed, true)
  assert.equal(merged.status, 'Partially verified')
})

test('error formatting produces clear 429/503/general messages and strips stack traces', () => {
  const err429 = new ApiError(429, 'HTTP_429', 'Daily AI request limit (30) reached.')
  assert.ok(formatApiErrorMessage(err429, 'fallback').includes('current usage limit'))

  const err503 = new ApiError(503, 'HTTP_503', 'Service unavailable', 'sess_abc')
  const msg503 = formatApiErrorMessage(err503, 'fallback')
  assert.ok(msg503.includes('Photo analysis is temporarily unavailable'))
  assert.ok(msg503.includes('Your work is saved'))

  const leaked = sanitizeErrorText(
    'Traceback (most recent call last): File "app.py", line 12, google.genai.errors.ServerError',
    'Safe fallback message.'
  )
  assert.equal(leaked, 'Safe fallback message.')
})
