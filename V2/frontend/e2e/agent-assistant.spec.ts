import { expect, test, type Page } from '@playwright/test'

async function openDemoWorkspace(page: Page): Promise<string> {
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )
  await page.goto('/')
  await page.getByRole('button', { name: 'Try the 555 timer example' }).click()
  await expect(
    page.getByRole('heading', { name: 'Review the NE555 example circuit' })
  ).toBeVisible()

  await page.getByRole('button', { name: 'Confirm example and start checks' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Start example checks' }).click()
  await expect(page.getByRole('heading', { name: 'YOUR NEXT CHECK' })).toBeVisible()

  const sessionId = await page.evaluate(() =>
    localStorage.getItem('circuit_doc_active_session_id_v2')
  )
  expect(sessionId).toBeTruthy()
  return sessionId as string
}

test('Ask Circuit Doc handles suggested questions, citations, clarification, fallback, errors, and responsive layouts', async ({
  page,
}) => {
  const sessionId = await openDemoWorkspace(page)

  // 1. Assistant renders below primary workflow
  await expect(page.getByRole('heading', { name: 'ASK CIRCUIT DOC' })).toBeVisible()
  await expect(
    page.getByText(
      'Your intelligent companion for understanding, diagnosing and solving technical problems.'
    ).first()
  ).toBeVisible()

  // 2. Suggested question populates textarea
  await page.getByRole('button', { name: 'Why is Pin 4 connected to VCC?' }).click()
  const input = page.locator('#agent-question-input')
  await expect(input).toHaveValue('Why is Pin 4 connected to VCC?')

  // 3 & 4 & 6 & 7. Mocked success response with loading state, PDF + structured citations, and friendly tool labels
  let resolveSlowResponse!: () => void
  const slowGate = new Promise<void>((resolve) => {
    resolveSlowResponse = resolve
  })

  await page.route(`**/api/v2/sessions/${sessionId}/agent/ask`, async (route) => {
    const body = route.request().postDataJSON() as { question?: string }
    if (body.question === 'Why is Pin 4 connected to VCC?') {
      await slowGate
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          session_id: sessionId,
          answer: 'Pin 4 (RESET) is tied to VCC so the timer stays active.\n\nExpected Pin 4 voltage is 5.0 V.',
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
            {
              source_type: 'pdf',
              doc_id: 'ti_slfs022k_pdf',
              title: 'NE555 Datasheet PDF',
              manufacturer: 'Texas Instruments',
              document_number: 'SLFS022K',
              revision: 'K',
              page_number: 12,
              section: 'Astable Operation',
              label: 'TI SLFS022K p. 12',
            },
          ],
          tool_calls: [
            {
              tool_name: 'check_pin_connections',
              arguments: { session_id: sessionId },
              succeeded: true,
              error: null,
            },
          ],
          round_trips: 2,
          needs_clarification: false,
          fallback_used: false,
          unavailable_reason: null,
        }),
      })
      return
    }

    if (body.question === 'Clarify question') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          session_id: sessionId,
          answer: 'Please provide the supply voltage VCC first.',
          citations: [],
          tool_calls: [],
          round_trips: 1,
          needs_clarification: true,
          fallback_used: false,
          unavailable_reason: null,
        }),
      })
      return
    }

    if (body.question === 'Fallback question') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          session_id: sessionId,
          answer: 'Deterministic check: NE555 astable pin connections are valid.',
          citations: [],
          tool_calls: [
            {
              tool_name: 'check_pin_connections',
              arguments: { session_id: sessionId },
              succeeded: true,
              error: null,
            },
          ],
          round_trips: 0,
          needs_clarification: false,
          fallback_used: true,
          unavailable_reason: 'Daily AI request limit reached.',
        }),
      })
      return
    }

    await route.fulfill({
      status: 429,
      contentType: 'application/json',
      body: JSON.stringify({
        error: 'HTTP_429',
        detail: 'Too many requests. Please wait a moment.',
      }),
    })
  })

  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByText('Checking your circuit and reference notes...')).toBeVisible()
  resolveSlowResponse()

  await expect(
    page.getByText('Pin 4 (RESET) is tied to VCC so the timer stays active.')
  ).toBeVisible()
  await page.getByText('Sources (2)').click()
  await expect(page.getByText('Structured Reference')).toBeVisible()
  await expect(page.getByText('Page 12')).toBeVisible()
  await expect(page.getByText(/page null/i)).toHaveCount(0)

  await page.getByText('Checks performed (1)').click()
  await expect(
    page.getByText('Checked NE555 pin connections and expected voltages')
  ).toBeVisible()
  await expect(page.getByText('check_pin_connections')).toHaveCount(0)

  // 8. Clarification response
  await input.fill('Clarify question')
  await input.press('Enter')
  await expect(page.getByText('More circuit information is needed')).toBeVisible()

  // 9. Fallback response
  await input.fill('Fallback question')
  await input.press('Enter')
  await expect(
    page.getByText('AI explanation is currently unavailable. Showing deterministic circuit checks instead.')
  ).toBeVisible()

  // 5. API error handling
  await input.fill('Rate limit question')
  await input.press('Enter')
  await expect(page.getByRole('alert')).toBeVisible()

  // 12. Desktop (1280x800) and Mobile (390x844) overflow checks
  await page.setViewportSize({ width: 1280, height: 800 })
  const desktopOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  )
  expect(desktopOverflow).toBe(false)

  await page.setViewportSize({ width: 390, height: 844 })
  const mobileOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  )
  expect(mobileOverflow).toBe(false)

  // 10. Switching to a new session clears stale assistant answers and errors
  await page.getByRole('button', { name: 'Dashboard' }).click()
  await page.getByRole('button', { name: 'Try the 555 timer example' }).click()
  await expect(
    page.getByRole('heading', { name: 'Review the NE555 example circuit' })
  ).toBeVisible()
  await page.getByRole('button', { name: 'Confirm example and start checks' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Start example checks' }).click()
  await expect(page.getByRole('heading', { name: 'ASK CIRCUIT DOC' })).toBeVisible()
  await expect(
    page.getByText('Deterministic check: NE555 astable pin connections are valid.')
  ).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
})
