import { test, expect, Page, APIRequestContext } from '@playwright/test'

const SCREENSHOT_DIR = '/home/ansible/projects/catalyst/tests/e2e/screenshots/domain-modeling'
const BASE_URL = 'http://192.168.1.18:3000'
const API_URL = 'http://192.168.1.18:8000'

interface AuthTokens {
  access_token: string
  refresh_token: string
  expires_at: number
  user: {
    id: string
    email: string
  }
}

// Authenticate via API and return tokens
async function getAuthTokens(request: APIRequestContext): Promise<AuthTokens> {
  const response = await request.post(`${API_URL}/auth/login`, {
    data: {
      email: 'claude@splittingatom.com',
      password: 'catalyst123'
    }
  })

  if (!response.ok()) {
    throw new Error(`Auth failed: ${response.status()} ${await response.text()}`)
  }

  return await response.json()
}

// Inject auth state into page and navigate to domains
async function authenticateAndNavigate(page: Page, request: APIRequestContext): Promise<void> {
  // Get tokens from API
  const tokens = await getAuthTokens(request)

  // Navigate to a page first (needed to set localStorage)
  await page.goto(`${BASE_URL}/login`)
  await page.waitForLoadState('domcontentloaded')

  // Build Supabase session object
  const supabaseSession = {
    access_token: tokens.access_token,
    refresh_token: tokens.refresh_token,
    expires_at: tokens.expires_at || Math.floor(Date.now() / 1000) + 3600,
    expires_in: 3600,
    token_type: 'bearer',
    user: tokens.user || { id: 'test', email: 'claude@splittingatom.com' }
  }

  // Inject session into localStorage (try multiple key formats)
  await page.evaluate((session) => {
    // Various possible Supabase storage keys
    const keys = [
      'sb-192-168-1-18-auth-token',
      'sb-192-168-1-18-9999-auth-token',
      'supabase.auth.token',
      'sb-localhost-auth-token'
    ]

    const sessionData = JSON.stringify(session)
    keys.forEach(key => {
      localStorage.setItem(key, sessionData)
    })
  }, supabaseSession)

  // Navigate to domains
  await page.goto(`${BASE_URL}/domains`)
  await page.waitForLoadState('networkidle')

  // Wait for page to load - check for either authenticated or unauthenticated state
  const headerPromise = page.locator('h1:has-text("Domain Modeling")').waitFor({
    state: 'visible',
    timeout: 10000
  }).catch(() => null)

  const loginPromptPromise = page.locator('text=Please log in').waitFor({
    state: 'visible',
    timeout: 5000
  }).catch(() => null)

  const result = await Promise.race([
    headerPromise.then(() => 'authenticated'),
    loginPromptPromise.then(() => 'unauthenticated')
  ])

  // If we see login prompt, do UI login as fallback
  if (result === 'unauthenticated') {
    await page.goto(`${BASE_URL}/login`)
    await page.waitForLoadState('networkidle')

    const emailInput = page.locator('input[type="email"]')
    await emailInput.waitFor({ state: 'visible', timeout: 5000 })
    await emailInput.fill('claude@splittingatom.com')
    await page.locator('input[type="password"]').fill('catalyst123')
    await page.locator('button[type="submit"]').click()

    await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 10000 })
    await page.waitForLoadState('networkidle')

    // Navigate to domains after login
    await page.goto(`${BASE_URL}/domains`)
    await page.waitForLoadState('networkidle')
    await page.locator('h1:has-text("Domain Modeling")').waitFor({ state: 'visible', timeout: 15000 })
  }
}

function uniqueName(prefix: string): string {
  return `${prefix}_${Date.now()}`
}

// ============================================================================
// TESTS
// ============================================================================

test.describe('Domain Modeling E2E Tests', () => {
  // Use fresh context for each test
  test.use({ storageState: { cookies: [], origins: [] } })

  test('Complete User Journey - create domain, add entity', async ({ page, request }) => {
    await authenticateAndNavigate(page, request)
    await page.screenshot({ path: `${SCREENSHOT_DIR}/journey-01-list.png` })

    // Create domain
    const domainName = uniqueName('journey')
    await page.locator('button:has-text("Create Domain")').click()
    await page.locator('[role="dialog"]').waitFor({ state: 'visible', timeout: 5000 })

    await page.locator('input#name').fill(domainName)
    await page.locator('input#displayName').fill('Journey Test')

    // Select catalog
    await page.locator('#catalog').click()
    await page.waitForTimeout(500)
    const firstCatalog = page.locator('[role="option"]').first()
    if (await firstCatalog.isVisible()) {
      await firstCatalog.click()
    }
    await page.waitForTimeout(500)

    // Submit
    await page.locator('[role="dialog"] button:has-text("Create Domain")').last().click()
    await page.waitForTimeout(2000)

    // Navigate to canvas if needed
    const currentUrl = page.url()
    if (!currentUrl.includes('/domains/') || currentUrl.endsWith('/domains')) {
      const card = page.locator(`[data-slot="card"]:has-text("${domainName}")`).first()
      if (await card.isVisible({ timeout: 5000 })) {
        await card.click()
        await page.waitForURL(/\/domains\/[a-f0-9-]+/, { timeout: 10000 })
      }
    }

    // Verify canvas
    const canvas = page.locator('.react-flow')
    await expect(canvas).toBeVisible({ timeout: 10000 })
    await page.screenshot({ path: `${SCREENSHOT_DIR}/journey-02-canvas.png` })

    // Add entity
    await page.locator('button:has-text("Add Entity")').click()
    await page.locator('[role="dialog"]:has-text("Create Entity")').waitFor({ state: 'visible', timeout: 5000 })
    await page.locator('[role="dialog"] input#name').fill('customers')
    await page.locator('[role="dialog"] input#displayName').fill('Customers')
    await page.locator('[role="dialog"] button:has-text("Create")').click()
    await page.waitForTimeout(1000)

    // Verify entity
    await expect(canvas.locator('.react-flow__node').first()).toBeVisible({ timeout: 5000 })
    await page.screenshot({ path: `${SCREENSHOT_DIR}/journey-03-entity.png` })

    // Check publish button
    const publishEnabled = await page.locator('button:has-text("Publish")').isEnabled()
    console.log('Publish button enabled:', publishEnabled)
  })

  test('Domain List - display filter controls', async ({ page, request }) => {
    await authenticateAndNavigate(page, request)

    await expect(page.locator('input[placeholder*="Search"]')).toBeVisible()
    await expect(page.locator('button[role="combobox"]').first()).toBeVisible()
    await page.screenshot({ path: `${SCREENSHOT_DIR}/list-01-filters.png` })
  })

  test('Domain List - search domains', async ({ page, request }) => {
    await authenticateAndNavigate(page, request)

    const searchInput = page.locator('input[placeholder*="Search"]')
    await searchInput.fill('test')
    await page.waitForTimeout(500)
    await page.screenshot({ path: `${SCREENSHOT_DIR}/list-02-search.png` })

    await searchInput.clear()
    await page.waitForTimeout(500)
  })

  test('Domain List - filter by scope', async ({ page, request }) => {
    await authenticateAndNavigate(page, request)

    const scopeFilter = page.locator('button[role="combobox"]').first()
    await scopeFilter.click()
    await page.waitForTimeout(300)
    await page.locator('[role="option"]:has-text("My Domains")').click()
    await page.waitForTimeout(500)
    await page.screenshot({ path: `${SCREENSHOT_DIR}/list-03-my-domains.png` })
  })

  test('Domain List - create dialog validation', async ({ page, request }) => {
    await authenticateAndNavigate(page, request)

    await page.locator('button:has-text("Create Domain")').click()
    await page.locator('[role="dialog"]').waitFor({ state: 'visible', timeout: 5000 })

    // Check submit disabled without required fields
    const submitButton = page.locator('[role="dialog"] button:has-text("Create Domain")').last()
    const isDisabled = await submitButton.isDisabled()
    expect(isDisabled).toBeTruthy()

    // Cancel
    await page.locator('[role="dialog"] button:has-text("Cancel")').click()
    await expect(page.locator('[role="dialog"]')).not.toBeVisible({ timeout: 3000 })
    await page.screenshot({ path: `${SCREENSHOT_DIR}/list-04-dialog-closed.png` })
  })

  test('Error Handling - non-existent domain', async ({ page }) => {
    // This test doesn't need auth since we're testing error handling
    await page.goto(`${BASE_URL}/domains/00000000-0000-0000-0000-000000000000`)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(2000)
    await page.screenshot({ path: `${SCREENSHOT_DIR}/error-01-not-found.png` })
  })

  test('Error Handling - requires authentication', async ({ browser }) => {
    // Fresh context without any auth
    const context = await browser.newContext()
    const page = await context.newPage()

    try {
      await page.goto(`${BASE_URL}/domains`)
      await page.waitForLoadState('networkidle')
      await page.waitForTimeout(2000)

      const loginPrompt = page.locator('text=Please log in')
      const hasPrompt = await loginPrompt.isVisible().catch(() => false)
      await page.screenshot({ path: `${SCREENSHOT_DIR}/error-02-auth.png` })

      expect(hasPrompt || page.url().includes('/login')).toBeTruthy()
    } finally {
      await context.close()
    }
  })

  test('Responsive - desktop viewport', async ({ page, request }) => {
    await page.setViewportSize({ width: 1920, height: 1080 })
    await authenticateAndNavigate(page, request)

    await expect(page.locator('h1:has-text("Domain Modeling")')).toBeVisible()
    await expect(page.locator('button:has-text("Create Domain")')).toBeVisible()
    await page.screenshot({ path: `${SCREENSHOT_DIR}/responsive-01-desktop.png`, fullPage: true })
  })

  test('Responsive - tablet viewport', async ({ page, request }) => {
    await page.setViewportSize({ width: 768, height: 1024 })
    await authenticateAndNavigate(page, request)

    await expect(page.locator('h1:has-text("Domain Modeling")')).toBeVisible()
    await page.screenshot({ path: `${SCREENSHOT_DIR}/responsive-02-tablet.png`, fullPage: true })
  })
})
