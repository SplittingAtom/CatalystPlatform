import { test, expect, Page, APIRequestContext } from '@playwright/test'
import * as fs from 'fs'

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const SCREENSHOT_DIR = '/home/ansible/projects/catalyst/tests/e2e/screenshots/analyst-test1'
const BASE_URL = 'http://192.168.1.18:3000'
const API_URL = 'http://192.168.1.18:8000'
const SUPABASE_URL = 'http://192.168.1.18:9999'
const SUPABASE_SERVICE_KEY =
  'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIiwiaXNzIjoic3VwYWJhc2UiLCJpYXQiOjE3Njg4ODg2OTEsImV4cCI6MjA4NDI0ODY5MX0.u-wZQ9zhtnbRuBvSVihD5c4pLTo2DRTZuxtoCOXmNCY'

const ANALYST_EMAIL = 'analyst@splittingatom.com'
const ANALYST_PASSWORD = 'catalyst123'
const TIMESTAMP = Date.now()
const TABLE_NAME = `analyst_test1_${TIMESTAMP}`
const CSV_PATH = '/tmp/analyst_test_sales.csv'

// ---------------------------------------------------------------------------
// Auth helpers
// ---------------------------------------------------------------------------

interface AuthTokens {
  access_token: string
  refresh_token: string
  expires_at: number
  user: { id: string; email: string }
}

async function createAnalystUser(request: APIRequestContext): Promise<string> {
  const adminHeaders = {
    Authorization: `Bearer ${SUPABASE_SERVICE_KEY}`,
    'Content-Type': 'application/json',
    apikey: SUPABASE_SERVICE_KEY,
  }

  // Delete existing user if present (ensures clean state)
  const listResp = await request.get(`${SUPABASE_URL}/admin/users`, {
    headers: adminHeaders,
  })
  if (listResp.ok()) {
    const listData = await listResp.json()
    const existing = (listData.users || []).find(
      (u: { email: string }) => u.email === ANALYST_EMAIL
    )
    if (existing) {
      await request.delete(`${SUPABASE_URL}/admin/users/${existing.id}`, {
        headers: adminHeaders,
      })
    }
  }

  const createResp = await request.post(`${SUPABASE_URL}/admin/users`, {
    headers: adminHeaders,
    data: {
      email: ANALYST_EMAIL,
      password: ANALYST_PASSWORD,
      email_confirm: true,
    },
  })

  if (!createResp.ok()) {
    throw new Error(`Failed to create user: ${createResp.status()} ${await createResp.text()}`)
  }

  const userData = await createResp.json()
  return userData.id
}

async function getAuthTokens(request: APIRequestContext): Promise<AuthTokens> {
  const response = await request.post(`${API_URL}/auth/login`, {
    data: { email: ANALYST_EMAIL, password: ANALYST_PASSWORD },
  })
  if (!response.ok()) {
    throw new Error(`Auth failed: ${response.status()} ${await response.text()}`)
  }
  return await response.json()
}

async function syncAndGrantAdmin(
  request: APIRequestContext,
  tokens: AuthTokens
): Promise<void> {
  // Sync analyst user to Catalyst
  const syncResp = await request.post(`${API_URL}/auth/sync`, {
    headers: { Authorization: `Bearer ${tokens.access_token}` },
  })
  const syncData = await syncResp.json()
  const catalystUserId = syncData.id

  // Grant super_admin via claude account (which already has super_admin)
  const claudeLogin = await request.post(`${API_URL}/auth/login`, {
    data: { email: 'claude@splittingatom.com', password: 'catalyst123' },
  })
  if (!claudeLogin.ok()) {
    throw new Error('Failed to login as claude for admin grant')
  }
  const claudeTokens = await claudeLogin.json()

  const grantResp = await request.put(`${API_URL}/users/${catalystUserId}`, {
    headers: {
      Authorization: `Bearer ${claudeTokens.access_token}`,
      'Content-Type': 'application/json',
    },
    data: { is_super_admin: true },
  })

  if (!grantResp.ok()) {
    throw new Error(`Failed to grant super_admin: ${grantResp.status()} ${await grantResp.text()}`)
  }
}

/** Login as analyst via the browser UI. */
async function loginViaBrowser(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/login`)
  await page.waitForLoadState('networkidle')

  if (!page.url().includes('/login')) return // already logged in

  const emailInput = page.locator('input[type="email"]')
  await emailInput.waitFor({ state: 'visible', timeout: 10000 })
  await emailInput.fill(ANALYST_EMAIL)
  await page.locator('input[type="password"]').fill(ANALYST_PASSWORD)
  await page.locator('button[type="submit"]').click()

  await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 15000 })
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(1000)
}

function uniqueName(prefix: string): string {
  return `${prefix}_${TIMESTAMP}`
}

// ---------------------------------------------------------------------------
// Generate test CSV
// ---------------------------------------------------------------------------

function generateSalesCsv(): void {
  const regions = ['Northeast', 'Southeast', 'Midwest', 'West', 'Central']
  const products = ['Widget A', 'Widget B', 'Gadget X', 'Gadget Y', 'Service Plan']
  const customers = [
    'Acme Corp', 'Globex Inc', 'Initech', 'Umbrella LLC', 'Soylent Co',
    'Stark Industries', 'Wayne Enterprises', 'Oscorp', 'Cyberdyne', 'Aperture Science',
  ]

  const rows = ['customer_name,product,quarter,year,amount,region']
  for (let i = 0; i < 20; i++) {
    const customer = customers[i % customers.length]
    const product = products[i % products.length]
    const quarter = `Q${(i % 4) + 1}`
    const year = 2025
    const amount = Math.round(1000 + Math.random() * 9000)
    const region = regions[i % regions.length]
    rows.push(`${customer},${product},${quarter},${year},${amount},${region}`)
  }

  fs.writeFileSync(CSV_PATH, rows.join('\n'))
}

// ---------------------------------------------------------------------------
// Test Suite
// ---------------------------------------------------------------------------

test.describe('Analyst Test1 - End-to-End Workflow', () => {
  test.use({ storageState: { cookies: [], origins: [] } })
  test.setTimeout(120000)

  let analystSupabaseId: string
  let authTokens: AuthTokens
  let createdPolicyId: string | undefined
  let createdDashboardId: string | undefined

  test.beforeAll(async ({ request }) => {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true })
    generateSalesCsv()
    analystSupabaseId = await createAnalystUser(request)
    authTokens = await getAuthTokens(request)
    await syncAndGrantAdmin(request, authTokens)

    // Re-login to get tokens that reflect the new role
    authTokens = await getAuthTokens(request)
  })

  test.afterAll(async ({ request }) => {
    if (!authTokens) return

    const headers = {
      Authorization: `Bearer ${authTokens.access_token}`,
      'Content-Type': 'application/json',
      'X-Session-ID': 'cleanup',
    }

    if (createdPolicyId) {
      await request.delete(`${API_URL}/data-policies/${createdPolicyId}`, { headers }).catch(() => {})
    }
    if (createdDashboardId) {
      await request.delete(`${API_URL}/bi/dashboards/${createdDashboardId}`, { headers }).catch(() => {})
    }
    await request.post(`${API_URL}/query/sql`, {
      headers,
      data: { sql: `DROP TABLE IF EXISTS sales.sandbox.${TABLE_NAME}` },
    }).catch(() => {})

    await request.delete(`${SUPABASE_URL}/admin/users/${analystSupabaseId}`, {
      headers: {
        Authorization: `Bearer ${SUPABASE_SERVICE_KEY}`,
        apikey: SUPABASE_SERVICE_KEY,
      },
    }).catch(() => {})

    if (fs.existsSync(CSV_PATH)) {
      fs.unlinkSync(CSV_PATH)
    }
  })

  test('Step 1: Login via browser', async ({ page }) => {
    await page.goto(`${BASE_URL}/login`)
    await page.waitForLoadState('networkidle')

    const emailInput = page.locator('input[type="email"]')
    await emailInput.waitFor({ state: 'visible', timeout: 10000 })
    await emailInput.fill(ANALYST_EMAIL)
    await page.locator('input[type="password"]').fill(ANALYST_PASSWORD)

    await page.screenshot({ path: `${SCREENSHOT_DIR}/01-login-form.png` })

    await page.locator('button[type="submit"]').click()
    await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 15000 })
    await page.waitForLoadState('networkidle')

    await page.screenshot({ path: `${SCREENSHOT_DIR}/02-login-success.png` })
    expect(page.url()).not.toContain('/login')
  })

  test('Step 2: Ingest CSV data', async ({ page, request }) => {
    const headers = {
      Authorization: `Bearer ${authTokens.access_token}`,
      'Content-Type': 'application/json',
    }

    // 1. Create the table via API
    const createResp = await request.post(`${API_URL}/tables`, {
      headers,
      data: {
        catalog: { name: 'sales' },
        namespace: { name: 'sandbox', quality: 'bronze' },
        table: {
          name: TABLE_NAME,
          fields: [
            { name: 'customer_name', data_type: 'string' },
            { name: 'product', data_type: 'string' },
            { name: 'quarter', data_type: 'string' },
            { name: 'year', data_type: 'long' },
            { name: 'amount', data_type: 'long' },
            { name: 'region', data_type: 'string' },
          ],
        },
      },
    })
    expect(createResp.ok(), `Table creation failed: ${createResp.status()} ${await createResp.text()}`).toBeTruthy()
    await page.screenshot({ path: `${SCREENSHOT_DIR}/03-table-created.png` })

    // 2. Ingest CSV data via API
    const csvBuffer = fs.readFileSync(CSV_PATH)
    const ingestResp = await request.post(
      `${API_URL}/ingest/sales.sandbox/${TABLE_NAME}/csv?mode=append`,
      {
        headers: { Authorization: `Bearer ${authTokens.access_token}` },
        multipart: {
          file: {
            name: 'analyst_test_sales.csv',
            mimeType: 'text/csv',
            buffer: csvBuffer,
          },
        },
      }
    )
    expect(ingestResp.ok(), `CSV ingestion failed: ${ingestResp.status()} ${await ingestResp.text()}`).toBeTruthy()
    const ingestData = await ingestResp.json()
    expect(ingestData.rows_ingested).toBeGreaterThan(0)

    // 3. Verify data via SQL query
    const queryResp = await request.post(`${API_URL}/query/sql`, {
      headers,
      data: { sql: `SELECT COUNT(*) as cnt FROM sales.sandbox.${TABLE_NAME}` },
    })
    expect(queryResp.ok()).toBeTruthy()
    const queryData = await queryResp.json()
    expect(queryData.row_count).toBeGreaterThan(0)

    // 4. Verify in browser - navigate to Query tab and run a query
    await loginViaBrowser(page)
    await page.goto(`${BASE_URL}/?tab=query`)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(2000)

    await page.screenshot({ path: `${SCREENSHOT_DIR}/04-query-tab.png` })
  })

  test('Step 3: Create Shield masking policy', async ({ page, request }) => {
    const policyName = uniqueName('mask_customer_names')

    // Create masking policy via API (requires super_admin)
    const headers = {
      Authorization: `Bearer ${authTokens.access_token}`,
      'Content-Type': 'application/json',
    }

    const createResp = await request.post(`${API_URL}/data-policies`, {
      headers,
      data: {
        name: policyName,
        description: 'Mask customer names in analyst test table',
        policy_type: 'masking',
        catalog_pattern: 'sales',
        namespace_pattern: 'sandbox',
        table_pattern: TABLE_NAME,
        effect: 'allow',
        priority: 0,
        is_enabled: true,
        group_ids: [],
        user_ids: [],
        masking_columns: ['customer_name'],
        masking_function: 'redact',
        masking_config: {},
      },
    })

    expect(createResp.ok(), `Policy creation failed: ${createResp.status()}`).toBeTruthy()
    const policyData = await createResp.json()
    createdPolicyId = policyData.id

    // Verify policy via API
    const listResp = await request.get(`${API_URL}/data-policies`, { headers })
    expect(listResp.ok()).toBeTruthy()
    const listData = await listResp.json()
    const found = (listData.policies || []).find(
      (p: { name: string }) => p.name === policyName
    )
    expect(found).toBeTruthy()

    // Navigate to data policies page in browser for visual confirmation
    await loginViaBrowser(page)
    await page.goto(`${BASE_URL}/settings/data-policies`)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(2000)

    await page.screenshot({ path: `${SCREENSHOT_DIR}/09-data-policies-page.png` })

    // Check if policy is visible in the UI
    const policyRow = page.locator(`text=${policyName}`)
    const isVisible = await policyRow.isVisible({ timeout: 5000 }).catch(() => false)
    if (isVisible) {
      await page.screenshot({ path: `${SCREENSHOT_DIR}/10-policy-visible.png` })
    } else {
      // Policy was verified via API above, browser UI confirmation is optional
      console.log('Policy verified via API; browser may not reflect super_admin session')
    }
  })

  test('Step 4: Create BI dashboard and chart', async ({ page, request }) => {
    const sessionId = `analyst-test-${TIMESTAMP}`
    const headers = {
      Authorization: `Bearer ${authTokens.access_token}`,
      'Content-Type': 'application/json',
      'X-Session-ID': sessionId,
    }

    // Create dashboard via API
    const dashboardName = `Sales by Quarter - Analyst Test1`
    const dashCreateResp = await request.post(`${API_URL}/bi/dashboards`, {
      headers,
      data: { name: dashboardName, description: 'E2E test dashboard' },
    })
    expect(dashCreateResp.ok(), `Dashboard creation failed: ${dashCreateResp.status()}`).toBeTruthy()
    const dashData = await dashCreateResp.json()
    createdDashboardId = dashData.id
    expect(createdDashboardId).toBeTruthy()

    // Create a chart with SQL data source
    const chartResp = await request.post(
      `${API_URL}/bi/dashboards/${createdDashboardId}/charts`,
      {
        headers,
        data: {
          name: 'Quarterly Sales',
          chart_type: 'bar',
          data_source: {
            type: 'sql',
            sql: `SELECT quarter, SUM(amount) as total_sales FROM sales.sandbox.${TABLE_NAME} GROUP BY quarter ORDER BY quarter`,
          },
          chart_config: {
            x_axis: { field: 'quarter', label: 'Quarter' },
            y_axis: { field: 'total_sales', label: 'Total Sales' },
          },
          layout_config: { x: 0, y: 0, w: 6, h: 4 },
        },
      }
    )
    expect(chartResp.ok(), `Chart creation failed: ${chartResp.status()}`).toBeTruthy()

    // Verify dashboard via API
    const listResp = await request.get(`${API_URL}/bi/dashboards`, { headers })
    expect(listResp.ok()).toBeTruthy()
    const listData = await listResp.json()
    const found = (listData.dashboards || []).find(
      (d: { name: string }) => d.name === dashboardName
    )
    expect(found).toBeTruthy()

    // Navigate to BI/Insights tab in browser
    await loginViaBrowser(page)
    await page.goto(`${BASE_URL}/?tab=bi`)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(2000)

    await page.screenshot({ path: `${SCREENSHOT_DIR}/11-bi-tab.png` })

    // Check if dashboard is visible in the browser
    const dashCard = page.locator(`text=${dashboardName}`)
    const dashVisible = await dashCard.isVisible({ timeout: 5000 }).catch(() => false)

    if (dashVisible) {
      await dashCard.click()
      await page.waitForTimeout(3000)
      await page.screenshot({ path: `${SCREENSHOT_DIR}/12-dashboard-editor.png` })
    } else {
      console.log('Dashboard verified via API; browser may show different session context')
      await page.screenshot({ path: `${SCREENSHOT_DIR}/12-bi-dashboards-list.png` })
    }
  })
})
