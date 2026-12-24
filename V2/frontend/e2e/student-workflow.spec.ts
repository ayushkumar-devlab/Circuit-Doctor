import { expect, test, type Page } from '@playwright/test'

const apiUrl = 'http://127.0.0.1:18081'
const activeSessionKey = 'circuit_doc_active_session_id_v2'

const expectedConnections = [
  ['U1.pin_8', 'VCC'],
  ['U1.pin_4', 'VCC'],
  ['U1.pin_1', 'GND'],
  ['RA.terminal_1', 'VCC'],
  ['RA.terminal_2', 'U1.pin_7'],
  ['U1.pin_2', 'U1.pin_6'],
  ['RB.terminal_1', 'U1.pin_7'],
  ['RB.terminal_2', 'U1.pin_6'],
  ['C1.pos', 'U1.pin_6'],
  ['C1.neg', 'GND'],
  ['U1.pin_5', 'C2.terminal_1'],
  ['C2.terminal_2', 'GND'],
]

async function seedPendingSession(page: Page): Promise<void> {
  const response = await page.request.post(`${apiUrl}/__e2e__/pending-session`)
  expect(response.ok()).toBeTruthy()
  const { session_id: sessionId } = (await response.json()) as {
    session_id: string
  }
  await page.evaluate(
    ({ key, id }) => localStorage.setItem(key, id),
    { key: activeSessionKey, id: sessionId }
  )
  await page.reload()
}

async function openManualCircuit(page: Page): Promise<void> {
  await page.goto('/')
  await expect(page.getByText('Circuit Doc Bench')).toBeVisible()
  await expect(page.getByRole('banner')).toContainText('API: ONLINE')
  await seedPendingSession(page)
  await page.getByRole('button', { name: 'Enter Circuit Manually' }).click()
  await expect(
    page.getByRole('heading', { name: 'Manual Circuit Entry (No AI Required)' })
  ).toBeVisible()
}

function monitorBrowserErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(`console: ${message.text()}`)
  })
  page.on('requestfailed', (request) => {
    errors.push(`request failed: ${request.method()} ${request.url()}`)
  })
  page.on('response', (response) => {
    if (response.status() >= 400) {
      errors.push(`HTTP ${response.status()}: ${response.url()}`)
    }
  })
  return errors
}

test('student completes manual NE555 diagnosis, recovers after refresh, and opens report', async ({
  page,
}) => {
  const browserErrors = monitorBrowserErrors(page)
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )

  await openManualCircuit(page)
  await page.getByRole('button', { name: 'Load Example Circuit' }).click()
  await expect(page.getByText('Example Circuit Loaded (Student-Editable):')).toBeVisible()

  await expect(page.getByLabel('Topology')).toHaveValue('NE555 astable')
  await expect(page.getByLabel('IC / Variant')).toHaveValue('NE555')
  await expect(page.getByLabel('Supply VCC (V)')).toHaveValue('5')
  await expect(page.getByLabel('Supply Tol (±%)')).toHaveValue('5')

  const expectedComponents = [
    ['U1', '', '', ''],
    ['RA', '10', 'kOhm', '5'],
    ['RB', '47', 'kOhm', '5'],
    ['C1', '10', 'uF', '10'],
    ['C2', '10', 'nF', '10'],
  ]
  for (const [index, [name, value, unit, tolerance]] of expectedComponents.entries()) {
    const componentNumber = index + 1
    await expect(
      page.getByLabel(`Manual component ${componentNumber} name`)
    ).toHaveValue(name)
    await expect(
      page.getByLabel(`Manual component ${componentNumber} value`)
    ).toHaveValue(value)
    await expect(
      page.getByLabel(`Manual component ${componentNumber} unit`)
    ).toHaveValue(unit)
    await expect(
      page.getByLabel(`Manual component ${componentNumber} tolerance`)
    ).toHaveValue(tolerance)
  }

  const connectionRows = page.locator(
    'input[aria-label^="Manual connection "][aria-label$=" from"]'
  )
  await expect(connectionRows).toHaveCount(12)
  const renderedConnections: string[][] = []
  for (let index = 1; index <= 12; index += 1) {
    renderedConnections.push([
      await page.getByLabel(`Manual connection ${index} from`).inputValue(),
      await page.getByLabel(`Manual connection ${index} to`).inputValue(),
    ])
  }
  expect(renderedConnections).toEqual(expectedConnections)

  await page.getByRole('button', { name: 'Save Manual Circuit & Review' }).click()
  await expect(
    page.getByText('Student-Entered Circuit — Confirmation Required')
  ).toBeVisible()
  await page
    .getByRole('button', { name: 'Confirm Circuit & Start Manual Diagnosis' })
    .click()
  await page.getByRole('dialog').getByRole('button', {
    name: 'Confirm & Start Manual Mode',
  }).click()

  const currentTest = page.getByRole('heading', {
    name: 'CURRENT DIAGNOSTIC TEST',
  })
  await expect(currentTest).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'T1' })).toContainText(
    '5 V'
  )
  await page.locator('#obs-measured-value').fill('5')
  await page.getByRole('button', { name: 'Submit Measurement' }).click()
  await expect(page.getByText('MATCH', { exact: true })).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'T2' })).toBeVisible()

  await page.reload()
  await expect(currentTest).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'T1' })).toContainText(
    'COMPLETED'
  )
  await expect(page.getByText('MATCH', { exact: true })).toBeVisible()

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
  await expect(
    page.getByText('Circuit Verified (Resolved via Deterministic Match)')
  ).toBeVisible()
  expect(browserErrors).toEqual([])
})

test('manual circuit example remains usable on a narrow screen', async ({ page }) => {
  const browserErrors = monitorBrowserErrors(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('https://fonts.googleapis.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/css', body: '' })
  )

  await openManualCircuit(page)
  await page.getByRole('button', { name: 'Load Example Circuit' }).click()
  await expect(page.getByText('Example Circuit Loaded (Student-Editable):')).toBeVisible()
  await expect(
    page.locator('input[aria-label^="Manual connection "][aria-label$=" from"]')
  ).toHaveCount(12)

  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  )
  expect(hasHorizontalOverflow).toBe(false)
  expect(browserErrors).toEqual([])
})
