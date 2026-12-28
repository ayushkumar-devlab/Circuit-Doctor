import assert from 'node:assert/strict'
import test from 'node:test'

// Provide minimal import.meta.env shim for Node test runner
const originalFetch = globalThis.fetch

test('apiClient handles health and structured HTTP error responses', async () => {
  const { ApiError, apiClient } = await import('./api.ts')

  // 1. Health success
  globalThis.fetch = (async () =>
    new Response(
      JSON.stringify({ status: 'ok', service: 'Circuit Doc API', session_store: 'memory' }),
      { status: 200, headers: { 'content-type': 'application/json' } }
    )) as typeof fetch

  const health = await apiClient.getHealth()
  assert.equal(health.status, 'ok')
  assert.equal(health.session_store, 'memory')

  // 2. Expired session HTTP 410
  globalThis.fetch = (async () =>
    new Response(
      JSON.stringify({ error: 'HTTP_410', detail: 'Session has expired.' }),
      { status: 410, headers: { 'content-type': 'application/json' } }
    )) as typeof fetch

  await assert.rejects(
    () => apiClient.getSession('sess_expired'),
    (err: unknown) =>
      err instanceof ApiError && err.status === 410 && err.message === 'Session has expired.'
  )

  // 3. Oversized upload HTTP 413
  globalThis.fetch = (async () =>
    new Response(
      JSON.stringify({ error: 'HTTP_413', detail: 'Uploaded image exceeds maximum allowed size.' }),
      { status: 413, headers: { 'content-type': 'application/json' } }
    )) as typeof fetch

  const fakeFile = new File(['abc'], 'synthetic.png', { type: 'image/png' })
  await assert.rejects(
    () => apiClient.createSession({ image: fakeFile, problem: 'Test' }),
    (err: unknown) => err instanceof ApiError && err.status === 413
  )

  // 4. Initial perception 503 returns session_id, then retry-perception reuses same session_id
  let calledUrls: string[] = []
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input)
    calledUrls.push(url)
    if (url.endsWith('/api/sessions')) {
      return new Response(
        JSON.stringify({
          error: 'HTTP_503',
          detail: 'AI service temporarily unavailable.',
          session_id: 'sess_recover_1',
        }),
        { status: 503, headers: { 'content-type': 'application/json' } }
      )
    }
    if (url.endsWith('/api/sessions/sess_recover_1/retry-perception')) {
      return new Response(
        JSON.stringify({
          session_id: 'sess_recover_1',
          status: 'Investigating',
          workflow_step: 'OBSERVE',
          circuit_model: {
            topology: 'NE555 astable',
            variant: 'NE555',
            vcc_volts: 9.0,
            vcc_tolerance_pct: 5.0,
            components: [],
            connections: [],
            missing_info: [],
            confirmed_by_student: false,
          },
          missing_information: [],
          confirmation_required: true,
        }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      )
    }
    throw new Error(`Unexpected URL: ${url}`)
  }) as typeof fetch

  await assert.rejects(
    () => apiClient.createSession({ image: fakeFile, problem: 'LED off' }),
    (err: unknown) =>
      err instanceof ApiError &&
      err.status === 503 &&
      err.sessionId === 'sess_recover_1'
  )

  const retried = await apiClient.retryPerception('sess_recover_1', fakeFile)
  assert.equal(retried.session_id, 'sess_recover_1')
  assert.equal(retried.circuit_model.topology, 'NE555 astable')
  assert.equal(calledUrls.length, 2)

  // 5. Confirm 503 then retry confirm succeeds; observation preserves ai_followup_error + verdict
  let confirmCalls = 0
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/sessions/sess_recover_1/confirm')) {
      confirmCalls += 1
      if (confirmCalls === 1) {
        return new Response(
          JSON.stringify({ error: 'HTTP_503', detail: 'AI unavailable' }),
          { status: 503, headers: { 'content-type': 'application/json' } }
        )
      }
      return new Response(
        JSON.stringify({
          session_id: 'sess_recover_1',
          status: 'Investigating',
          workflow_step: 'TEST',
          circuit_model: retried.circuit_model,
          hypotheses: [],
          first_test: {
            test_id: 'T1',
            objective: 'Check VCC',
            instrument: 'Multimeter',
            test_point: 'Pin 8 to GND',
            procedure: ['Probe pin 8'],
            expected_result_text: '9.0 V',
            safety: 'Check polarity',
            investigates_hypothesis_ids: [],
            completed: false,
          },
        }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      )
    }
    if (url.endsWith('/api/sessions/sess_recover_1/observations')) {
      return new Response(
        JSON.stringify({
          session_id: 'sess_recover_1',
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
          hypotheses: [],
          next_test: null,
          ai_followup_error: 'Measurement and verdict were saved, but follow-up reasoning failed: 503',
        }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      )
    }
    throw new Error(`Unexpected URL: ${url}`)
  }) as typeof fetch

  await assert.rejects(
    () =>
      apiClient.confirmSession('sess_recover_1', {
        circuit_model: retried.circuit_model,
      }),
    (err: unknown) => err instanceof ApiError && err.status === 503
  )
  const confirmed = await apiClient.confirmSession('sess_recover_1', {
    circuit_model: retried.circuit_model,
  })
  assert.equal(confirmed.first_test.test_id, 'T1')

  const obs = await apiClient.submitObservation('sess_recover_1', {
    test_id: 'T1',
    measured_value: 9.0,
    unit: 'V',
    notes: '',
  })
  assert.equal(obs.verdict.verdict, 'MATCH')
  assert.ok(obs.ai_followup_error?.includes('Measurement and verdict were saved'))

  // 5b. Manual circuit entry & manual-only confirmation reuse same session_id
  let manualPayloadSeen: unknown = null
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/api/sessions/sess_recover_1/manual-circuit')) {
      manualPayloadSeen = JSON.parse(String(init?.body || '{}'))
      return new Response(
        JSON.stringify({
          session_id: 'sess_recover_1',
          status: 'Investigating',
          workflow_step: 'OBSERVE',
          circuit_model: {
            ...retried.circuit_model,
            components: [
              {
                name: 'U1',
                kind: 'IC',
                confidence: 1.0,
                tag: 'STUDENT_ENTERED',
              },
            ],
          },
          missing_information: [],
          confirmation_required: true,
        }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      )
    }
    if (url.endsWith('/api/sessions/sess_recover_1/confirm')) {
      const body = JSON.parse(String(init?.body || '{}'))
      assert.equal(body.manual_only, true)
      return new Response(
        JSON.stringify({
          session_id: 'sess_recover_1',
          status: 'Investigating',
          workflow_step: 'TEST',
          circuit_model: { ...retried.circuit_model, confirmed_by_student: true },
          hypotheses: [],
          first_test: {
            test_id: 'T1',
            objective: 'Measure Pin 4',
            instrument: 'Multimeter',
            test_point: 'Pin 4 to GND',
            procedure: ['Probe Pin 4'],
            expected_result_text: '9.0 V',
            safety: 'Polarity',
            investigates_hypothesis_ids: ['H1'],
            completed: false,
          },
        }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      )
    }
    throw new Error(`Unexpected URL: ${url}`)
  }) as typeof fetch

  const manualRes = await apiClient.submitManualCircuit('sess_recover_1', {
    circuit_model: retried.circuit_model,
  })
  assert.equal(manualRes.session_id, 'sess_recover_1')
  assert.equal(manualRes.circuit_model.components[0].tag, 'STUDENT_ENTERED')
  assert.ok(manualPayloadSeen)

  const manualConfirmed = await apiClient.confirmSession('sess_recover_1', {
    circuit_model: manualRes.circuit_model,
    manual_only: true,
  })
  assert.equal(manualConfirmed.session_id, 'sess_recover_1')

  // 6. Network error
  globalThis.fetch = (async () => {
    throw new TypeError('Failed to fetch')
  }) as typeof fetch

  await assert.rejects(
    () => apiClient.getHealth(),
    (err: unknown) => err instanceof ApiError && err.code === 'NETWORK_ERROR'
  )

  globalThis.fetch = originalFetch
})

test('apiClient includes guest credentials and creates an authenticated demo session', async () => {
  const { apiClient } = await import('./api.ts')
  let requestUrl = ''
  let requestInit: RequestInit | undefined
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    requestUrl = String(input)
    requestInit = init
    return new Response(
      JSON.stringify({
        session_id: 'sess_demo_test',
        circuit_source: 'demo_example',
      }),
      { status: 201, headers: { 'content-type': 'application/json' } }
    )
  }) as typeof fetch

  const session = await apiClient.createDemoSession()
  assert.equal(session.session_id, 'sess_demo_test')
  assert.equal(session.circuit_source, 'demo_example')
  assert.ok(requestUrl.endsWith('/api/sessions/demo'))
  assert.equal(requestInit?.method, 'POST')
  assert.equal(requestInit?.credentials, 'include')

  globalThis.fetch = originalFetch
})

test('apiClient maps aborted/timed-out requests to HTTP 504 TIMEOUT ApiError', async () => {
  const { ApiError, apiClient } = await import('./api.ts')
  globalThis.fetch = (async () => {
    throw new DOMException('The operation was aborted.', 'AbortError')
  }) as typeof fetch

  await assert.rejects(
    () => apiClient.getSession('sess_slow'),
    (err: unknown) =>
      err instanceof ApiError && err.status === 504 && err.code === 'TIMEOUT'
  )

  globalThis.fetch = originalFetch
})

test('apiClient.askAgent posts question with credentials and parses citations/fallback', async () => {
  const { ApiError, apiClient } = await import('./api.ts')
  let requestUrl = ''
  let requestInit: RequestInit | undefined

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    requestUrl = String(input)
    requestInit = init
    return new Response(
      JSON.stringify({
        session_id: 'sess_agent_1',
        answer: 'Pin 4 is tied to VCC so RESET stays inactive.',
        citations: [
          {
            source_type: 'structured_reference',
            doc_id: 'ne555_slfs022k_ref',
            title: 'NE555 Precision Timers Datasheet',
            manufacturer: 'Texas Instruments',
            document_number: 'SLFS022K',
            revision: 'SLFS022K',
            page_number: null,
            section: 'Pin 4 (RESET)',
            label: 'TI SLFS022K — Pin 4 (RESET)',
          },
        ],
        tool_calls: [
          {
            tool_name: 'check_pin_connections',
            arguments: { session_id: 'sess_agent_1' },
            succeeded: true,
            error: null,
          },
        ],
        round_trips: 2,
        needs_clarification: false,
        fallback_used: false,
        unavailable_reason: null,
      }),
      { status: 200, headers: { 'content-type': 'application/json' } }
    )
  }) as typeof fetch

  const res = await apiClient.askAgent('sess_agent_1', 'Why is Pin 4 connected to VCC?')
  assert.ok(requestUrl.endsWith('/api/v2/sessions/sess_agent_1/agent/ask'))
  assert.equal(requestInit?.method, 'POST')
  assert.equal(requestInit?.credentials, 'include')
  assert.equal(requestInit?.body, JSON.stringify({ question: 'Why is Pin 4 connected to VCC?' }))
  assert.equal(res.session_id, 'sess_agent_1')
  assert.equal(res.citations.length, 1)
  assert.equal(res.citations[0].page_number, null)
  assert.equal(res.fallback_used, false)

  // Rate limit HTTP 429
  globalThis.fetch = (async () =>
    new Response(
      JSON.stringify({ error: 'HTTP_429', detail: 'Too many requests.' }),
      { status: 429, headers: { 'content-type': 'application/json' } }
    )) as typeof fetch

  await assert.rejects(
    () => apiClient.askAgent('sess_agent_1', 'Another question'),
    (err: unknown) => err instanceof ApiError && err.status === 429
  )

  globalThis.fetch = originalFetch
})

test('API_BASE_URL defaults to empty string so local dev uses relative /api proxy paths', async () => {
  const { API_BASE_URL, apiClient } = await import('./api.ts')
  assert.equal(API_BASE_URL, '')

  let requestedUrl = ''
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    requestedUrl = String(input)
    return new Response(
      JSON.stringify({ status: 'ok', service: 'Circuit Doc API', session_store: 'sqlite' }),
      { status: 200, headers: { 'content-type': 'application/json' } }
    )
  }) as typeof fetch

  await apiClient.getHealth()
  assert.equal(requestedUrl, '/health')
  globalThis.fetch = originalFetch
})
