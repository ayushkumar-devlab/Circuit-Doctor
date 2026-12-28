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
  await page.getByRole('button', { name: 'Try the NE555 example' }).click()
  await expect(
    page.getByRole('heading', { name: 'Review the NE555 example circuit' })
  ).toBeVisible()
}

test('student confirms, measures, recovers, and reports the NE555 demo', async ({
  page,
}) => {
  const issues = monitorBrowserIssues(page)
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )

  await page.goto('/')
  const headerText = await page.getByRole('banner').innerText()
  expect(headerText).toContain('Circuit Doc')
  expect(headerText).not.toContain('Circuit DocV2')
  await expect(page.getByText('No circuit handy?')).toBeVisible()
  await expect(page.getByText('Prepared values, not physical measurements.')).toBeVisible()
  expect(await page.locator('body').innerText()).not.toContain('&#x50;')

  await page.getByRole('button', { name: 'Try the NE555 example' }).click()
  await expect(
    page.getByRole('heading', { name: 'Review the NE555 example circuit' })
  ).toBeVisible()
  const issuedCookies = await page.context().cookies(apiUrl)
  const guestCookie = issuedCookies.find((cookie) => cookie.httpOnly)
  expect(guestCookie).toBeDefined()

  await expect(page.getByLabel('Circuit type')).toHaveValue('NE555 astable')
  await expect(page.getByLabel('Main chip or part')).toHaveValue('NE555')
  await expect(page.getByLabel('Power supply voltage (V)')).toHaveValue('5')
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

  await page.getByRole('button', { name: 'Confirm example and start checks' }).click()
  await page.getByRole('dialog').getByRole('button', {
    name: 'Start example checks',
  }).click()
  await expect(
    page.getByRole('heading', { name: 'YOUR NEXT CHECK' })
  ).toBeVisible()
  await expect(page.getByText('Prepared NE555 Demo:', { exact: false })).toBeVisible()

  await page.locator('#obs-measured-value').fill('5')
  await page.getByRole('button', { name: 'Save reading' }).click()
  await expect(page.getByText('Matches reference', { exact: true })).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'Check 2' })).toBeVisible()

  await page.reload()
  await expect(
    page.getByRole('heading', { name: 'YOUR NEXT CHECK' })
  ).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'Check 1' })).toContainText(
    'Done'
  )
  const restoredCookie = (await page.context().cookies(apiUrl)).find(
    (cookie) => cookie.name === guestCookie?.name
  )
  expect(restoredCookie?.value).toBe(guestCookie?.value)

  const t2Text = await page.locator('article').filter({ hasText: 'Check 2' }).innerText()
  const expectedFrequency = t2Text.match(/Expected value:\s*([\d.]+)\s*Hz/i)
  expect(expectedFrequency).not.toBeNull()
  await page.locator('#obs-measured-value').fill(expectedFrequency![1])
  await page.getByRole('button', { name: 'Save reading' }).click()
  await expect(page.getByText('Resolved', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Report', exact: true }).click()
  await expect(
    page.getByRole('heading', { name: 'NE555 repeating timer diagnosis' })
  ).toBeVisible()
  await expect(page.getByText('Calculated, not measured').first()).toBeVisible()
  await page.getByText('Technical details', { exact: true }).click()
  await expect(page.getByText('Prepared demo', { exact: true })).toBeVisible()
  expect(issues).toEqual([])
})

test('demo circuit confirmation is usable on a narrow screen', async ({ page }) => {
  const issues = monitorBrowserIssues(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )

  await clickDemo(page)
  await expect(page.getByLabel('Power supply voltage (V)')).toHaveValue('5')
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
  await secondPage.getByLabel('Open saved work with its code').fill(sessionId!)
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
  await page.getByLabel('What is happening with the circuit?').fill('NE555 output does not blink')
  await page.locator('input[type="file"]').setInputFiles(
    '../backend/tests/fixtures/synthetic_circuit.png'
  )
  await page.getByRole('button', { name: 'Analyze circuit photo' }).click()
  await expect(
    page.getByText(/Photo analysis is temporarily unavailable/i)
  ).toBeVisible()
  await expect(page.getByRole('button', { name: 'Enter circuit details instead' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Try the NE555 example' })).toBeVisible()
  expect(issues).toEqual([])
})
