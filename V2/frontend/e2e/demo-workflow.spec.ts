import { expect, test, type Page } from '@playwright/test'

const apiUrl = 'http://127.0.0.1:18081'
const activeSessionKey = 'circuit_doc_active_session_id_v2'

function monitorBrowserIssues(page: Page, expectedHttpStatuses = [404]): string[] {
  const issues: string[] = []
  page.on('console', (message) => {
    if (message.type() === 'error') {
      const text = message.text()
      const matchesExpectedStatus = expectedHttpStatuses.some((code) =>
        text.includes(`status of ${code}`)
      )
      if (!matchesExpectedStatus) {
        issues.push(`console: ${text}`)
      }
    }
  })
  page.on('requestfailed', (request) => {
    issues.push(`request failed: ${request.method()} ${request.url()}`)
  })
  page.on('response', (response) => {
    if (
      response.status() >= 400 &&
      !expectedHttpStatuses.includes(response.status())
    ) {
      issues.push(`HTTP ${response.status()}: ${response.url()}`)
    }
  })
  return issues
}

async function clickDemo(page: Page): Promise<void> {
  await page.goto('/')
  await expect(page.getByRole('banner')).toContainText('API: ONLINE')
  await page.getByRole('button', { name: 'Try NE555 Demo' }).click()
  await expect(
    page.getByRole('heading', { name: 'Prepared NE555 Demo — Review and Confirm' })
  ).toBeVisible()
}

test('student confirms, measures, recovers, and reports the NE555 demo', async ({
  page,
}) => {
  const issues = monitorBrowserIssues(page)
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )

  await clickDemo(page)
  const issuedCookies = await page.context().cookies(apiUrl)
  const guestCookie = issuedCookies.find((cookie) => cookie.httpOnly)
  expect(guestCookie).toBeDefined()

  await expect(page.getByLabel('Topology')).toHaveValue('NE555 astable')
  await expect(page.getByLabel('IC Variant')).toHaveValue('NE555')
  await expect(page.getByLabel('Supply VCC (V)')).toHaveValue('5')
  await expect(page.getByLabel('Component 2 value')).toHaveValue('10')
  await expect(page.getByLabel('Component 3 value')).toHaveValue('47')
  await expect(page.getByLabel('Component 4 value')).toHaveValue('10')
  await expect(page.getByLabel('Component 5 value')).toHaveValue('10')
  await expect(page.locator('input[aria-label^="Connection "][aria-label$=" from"]')).toHaveCount(12)
  await expect(page.getByText('Calculated — Not Hardware Measurements')).toBeVisible()
  await expect(page.getByText(/Frequency/i).first()).toBeVisible()

  const sessionId = await page.evaluate(
    (key) => localStorage.getItem(key),
    activeSessionKey
  )
  expect(sessionId).toBeTruthy()
  const cookieAfterCreate = (await page.context().cookies(apiUrl)).find(
    (cookie) => cookie.name === guestCookie?.name
  )
  expect(cookieAfterCreate?.value).toBe(guestCookie?.value)

  await page.getByRole('button', { name: 'Confirm Circuit & Start NE555 Demo' }).click()
  await page.getByRole('dialog').getByRole('button', {
    name: 'Confirm & Start Deterministic Demo',
  }).click()
  await expect(
    page.getByRole('heading', { name: 'CURRENT DIAGNOSTIC TEST' })
  ).toBeVisible()
  await expect(page.getByText('Prepared NE555 Demo:', { exact: false })).toBeVisible()

  await page.locator('#obs-measured-value').fill('5')
  await page.getByRole('button', { name: 'Submit Measurement' }).click()
  await expect(page.getByText('MATCH', { exact: true })).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'T2' })).toBeVisible()

  await page.reload()
  await expect(
    page.getByRole('heading', { name: 'CURRENT DIAGNOSTIC TEST' })
  ).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'T1' })).toContainText(
    'COMPLETED'
  )
  const restoredCookie = (await page.context().cookies(apiUrl)).find(
    (cookie) => cookie.name === guestCookie?.name
  )
  expect(restoredCookie?.value).toBe(guestCookie?.value)

  const t2Text = await page.locator('article').filter({ hasText: 'T2' }).innerText()
  const expectedFrequency = t2Text.match(/Expected result:\s*([\d.]+)\s*Hz/i)
  expect(expectedFrequency).not.toBeNull()
  await page.locator('#obs-measured-value').fill(expectedFrequency![1])
  await page.getByRole('button', { name: 'Submit Measurement' }).click()
  await expect(page.getByText('Resolved', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Report', exact: true }).click()
  await expect(
    page.getByRole('heading', { name: 'DIAGNOSTIC REPORT' })
  ).toBeVisible()
  await expect(page.getByText('Prepared NE555 Demo Example')).toBeVisible()
  await expect(page.getByText('Prepared demo report:', { exact: false })).toBeVisible()
  expect(issues).toEqual([])
})

test('demo circuit confirmation is usable on a narrow screen', async ({ page }) => {
  const issues = monitorBrowserIssues(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )

  await clickDemo(page)
  await expect(page.getByLabel('Supply VCC (V)')).toHaveValue('5')
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth
    )
  ).toBe(true)
  expect(issues).toEqual([])
})

test('another guest cannot open a demo session by its ID', async ({
  browser,
  page,
}) => {
  const issues = monitorBrowserIssues(page)
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )
  await clickDemo(page)
  const sessionId = await page.evaluate(
    (key) => localStorage.getItem(key),
    activeSessionKey
  )
  expect(sessionId).toBeTruthy()

  const secondContext = await browser.newContext({
    baseURL: 'http://127.0.0.1:15173',
  })
  const secondPage = await secondContext.newPage()
  const secondGuestIssues = monitorBrowserIssues(secondPage)
  await secondPage.goto('/')
  await expect(secondPage.getByRole('banner')).toContainText('API: ONLINE')
  await secondPage.getByLabel('Open Session by ID').fill(sessionId!)
  await secondPage.getByRole('button', { name: 'Open' }).click()
  await expect(secondPage.getByText('Session not found.', { exact: true })).toBeVisible()

  expect(issues).toEqual([])
  expect(secondGuestIssues).toEqual([])
  await secondContext.close()
})

test('unavailable image analysis preserves recovery and manual/demo options', async ({
  page,
}) => {
  const issues = monitorBrowserIssues(page, [404, 503])
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )
  await page.goto('/')
  await page.getByLabel('Observed Problem / Objective').fill('NE555 output does not blink')
  await page.locator('input[type="file"]').setInputFiles(
    '../backend/tests/fixtures/synthetic_circuit.png'
  )
  await page.getByRole('button', { name: 'Analyse Circuit' }).click()
  await expect(
    page.getByText(/AI service is temporarily unavailable/i)
  ).toBeVisible()
  await expect(page.getByRole('button', { name: 'Enter Circuit Manually' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Try NE555 Demo' })).toBeVisible()
  expect(issues).toEqual([])
})
