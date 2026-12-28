import { expect, test, type Page } from '@playwright/test'

const apiUrl = 'http://127.0.0.1:18081'
const activeSessionKey = 'circuit_doc_active_session_id_v2'

const expectedConnections = [
  ['NE555.pin_8', 'VCC'],
  ['NE555.pin_4', 'VCC'],
  ['NE555.pin_1', 'GND'],
  ['R1.terminal_1', 'VCC'],
  ['R1.terminal_2', 'NE555.pin_7'],
  ['NE555.pin_2', 'NE555.pin_6'],
  ['R2.terminal_1', 'NE555.pin_7'],
  ['R2.terminal_2', 'NE555.pin_6'],
  ['C1.pos', 'NE555.pin_6'],
  ['C1.neg', 'GND'],
  ['NE555.pin_5', 'C2.terminal_1'],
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
  await expect(page.getByText('Circuit Doc', { exact: true })).toBeVisible()
  await expect(page.getByText('Circuit Trouble? Call Circuit Doc.')).toBeVisible()
  await seedPendingSession(page)
  await page.getByRole('button', { name: 'Enter circuit details instead' }).click()
  await expect(
    page.getByRole('heading', { name: 'Enter your circuit details' })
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
  await page.getByRole('button', { name: 'Load NE555 example' }).click()
  await expect(page.getByText('Example circuit loaded (editable):')).toBeVisible()

  await expect(page.getByLabel('Circuit type')).toHaveValue('NE555 astable')
  await expect(page.getByLabel('Main chip or part')).toHaveValue('NE555')
  await expect(page.getByLabel('Power supply voltage (V)')).toHaveValue('5')
  await expect(page.getByLabel('Power supply tolerance (how much it may vary, %)')).toHaveValue('5')

  const expectedComponents = [
    ['NE555', '', '', ''],
    ['R1', '10', 'kOhm', '5'],
    ['R2', '47', 'kOhm', '5'],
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

  await page.getByRole('button', { name: 'Review these circuit details' }).click()
  await expect(
    page.getByText('Check the circuit details you entered')
  ).toBeVisible()
  await page
    .getByRole('button', { name: 'Confirm details and start checks' })
    .click()
  await page.getByRole('dialog').getByRole('button', {
    name: 'Start checks',
  }).click()

  const currentTest = page.getByRole('heading', {
    name: 'YOUR NEXT CHECK',
  })
  await expect(currentTest).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'Check 1' })).toContainText(
    '5 V'
  )
  await page.locator('#obs-measured-value').fill('5')
  await page.getByRole('button', { name: 'Save reading' }).click()
  await expect(page.getByText('Matches reference', { exact: true })).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'Check 2' })).toBeVisible()

  await page.reload()
  await expect(currentTest).toBeVisible()
  await expect(page.locator('article').filter({ hasText: 'Check 1' })).toContainText(
    'Done'
  )
  await expect(page.getByText('Matches reference', { exact: true })).toBeVisible()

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
  await expect(
    page.getByText('The circuit diagnosis is resolved')
  ).toBeVisible()
  await expect(
    page.getByText('Diagnosis summary', { exact: true })
  ).toBeVisible()
  await expect(
    page.getByText('Recommended next action', { exact: true })
  ).toBeVisible()
  await expect(
    page.getByText('No further test is currently pending', { exact: true })
  ).toBeVisible()
  await expect(
    page.getByText('Technical details', { exact: true })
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
  await page.getByRole('button', { name: 'Load NE555 example' }).click()
  await expect(page.getByText('Example circuit loaded (editable):')).toBeVisible()
  await expect(
    page.locator('input[aria-label^="Manual connection "][aria-label$=" from"]')
  ).toHaveCount(12)

  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  )
  expect(hasHorizontalOverflow).toBe(false)
  expect(browserErrors).toEqual([])
})
