import { test, expect, Page } from '@playwright/test'
import path from 'path'
import fs from 'fs'

// Track all errors found during the test run
interface PageError {
  page: string
  type: 'console' | 'network' | 'react' | 'javascript'
  message: string
  details?: string
}

const errors: PageError[] = []
const screenshotDir = path.join(__dirname, '../../test-results/page-audit-screenshots')

// Ensure screenshot directory exists
if (!fs.existsSync(screenshotDir)) {
  fs.mkdirSync(screenshotDir, { recursive: true })
}

// Helper to set up error tracking on a page
function setupErrorTracking(page: Page, pageName: string) {
  // Track console errors
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text()
      // Skip some common benign errors
      if (text.includes('favicon') || text.includes('ResizeObserver')) {
        return
      }
      errors.push({
        page: pageName,
        type: text.includes('React') ? 'react' : 'console',
        message: text,
      })
    }
    if (msg.type() === 'warning' && msg.text().includes('React')) {
      errors.push({
        page: pageName,
        type: 'react',
        message: msg.text(),
      })
    }
  })

  // Track JavaScript errors
  page.on('pageerror', (error) => {
    errors.push({
      page: pageName,
      type: 'javascript',
      message: error.message,
      details: error.stack,
    })
  })

  // Track network errors (4xx, 5xx)
  page.on('response', (response) => {
    const status = response.status()
    if (status >= 400) {
      const url = response.url()
      // Skip favicon and other expected 404s
      if (url.includes('favicon') || url.includes('.ico')) {
        return
      }
      errors.push({
        page: pageName,
        type: 'network',
        message: `${status} ${response.statusText()}`,
        details: url,
      })
    }
  })
}

// Helper to wait for page to be stable
async function waitForPageStable(page: Page) {
  await page.waitForLoadState('networkidle', { timeout: 15000 }).catch(() => {})
  // Brief wait for React to settle
  await page.waitForTimeout(500)
}

// Helper to take a screenshot
async function takeScreenshot(page: Page, name: string) {
  const safeName = name.replace(/[^a-z0-9-]/gi, '-')
  await page.screenshot({
    path: path.join(screenshotDir, `${safeName}.png`),
    fullPage: true,
  })
}

// Helper to add delay between pages to avoid rate limiting
async function rateLimitDelay(page: Page) {
  // Wait 1.5 seconds between page loads to stay under 60 req/min
  await page.waitForTimeout(1500)
}

test.describe('Page Error Audit', () => {
  // Increase timeout for this audit test
  test.setTimeout(180000) // 3 minutes

  test.beforeAll(() => {
    // Clear errors before test run
    errors.length = 0
  })

  test('audit all pages for errors', async ({ page }) => {
    // Set up global error tracking (stays active throughout the test)
    setupErrorTracking(page, 'global')

    // The test uses authenticated state from auth.setup.ts
    // Go to the main dashboard first
    console.log('\n--- Testing Main Dashboard (Home) ---')
    await page.goto('/')
    await waitForPageStable(page)

    // Check if we need to log in (session might have expired)
    if (page.url().includes('/login')) {
      console.log('Session expired, logging in...')
      const emailInput = page.locator('input[type="email"]')
      await emailInput.waitFor({ state: 'visible', timeout: 10000 })
      await emailInput.fill('claude@splittingatom.com')
      await page.locator('input[type="password"]').fill('catalyst123')
      await page.locator('button[type="submit"]').click()
      await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 15000 })
      console.log('Login successful')
      await waitForPageStable(page)
    }

    await takeScreenshot(page, '01-dashboard-home')
    console.log('Dashboard (Home) loaded')

    // Ingestion tab
    console.log('\n--- Testing Ingestion Tab ---')
    await rateLimitDelay(page)
    const ingestionTab = page.locator('button:has-text("Ingestion"), [role="tab"]:has-text("Ingestion")')
    if (await ingestionTab.isVisible().catch(() => false)) {
      await ingestionTab.click()
      await waitForPageStable(page)
      await takeScreenshot(page, '02-ingestion-tab')
      console.log('Ingestion tab loaded')
    } else {
      console.log('Ingestion tab not found - may already be on this tab or different layout')
      await takeScreenshot(page, '02-ingestion-tab')
    }

    // Wrangling tab
    console.log('\n--- Testing Wrangling Tab ---')
    await rateLimitDelay(page)
    const wranglingTab = page.locator('button:has-text("Wrangling"), [role="tab"]:has-text("Wrangling")')
    if (await wranglingTab.isVisible().catch(() => false)) {
      await wranglingTab.click()
      await waitForPageStable(page)
      await takeScreenshot(page, '03-wrangling-tab')
      console.log('Wrangling tab loaded')
    } else {
      console.log('Wrangling tab not found')
    }

    // Query tab
    console.log('\n--- Testing Query Tab ---')
    await rateLimitDelay(page)
    const queryTab = page.locator('button:has-text("Query"), [role="tab"]:has-text("Query")')
    if (await queryTab.isVisible().catch(() => false)) {
      await queryTab.click()
      await waitForPageStable(page)
      await takeScreenshot(page, '04-query-tab')
      console.log('Query tab loaded')
    } else {
      console.log('Query tab not found')
    }

    // Insights tab
    console.log('\n--- Testing Insights Tab ---')
    await rateLimitDelay(page)
    const insightsTab = page.locator('button:has-text("Insights"), [role="tab"]:has-text("Insights")')
    if (await insightsTab.isVisible().catch(() => false)) {
      await insightsTab.click()
      await waitForPageStable(page)
      await takeScreenshot(page, '05-insights-tab')
      console.log('Insights tab loaded')
    } else {
      console.log('Insights tab not found')
    }

    // Functions tab
    console.log('\n--- Testing Functions Tab ---')
    await rateLimitDelay(page)
    const functionsTab = page.locator('button:has-text("Functions"), [role="tab"]:has-text("Functions")')
    if (await functionsTab.isVisible().catch(() => false)) {
      await functionsTab.click()
      await waitForPageStable(page)
      await takeScreenshot(page, '06-functions-tab')
      console.log('Functions tab loaded')
    } else {
      console.log('Functions tab not found')
    }

    // Catalog (header button)
    console.log('\n--- Testing Catalog ---')
    await rateLimitDelay(page)
    const catalogBtn = page.locator('button:has-text("Catalog")')
    if (await catalogBtn.isVisible().catch(() => false)) {
      await catalogBtn.click()
      await waitForPageStable(page)
      await takeScreenshot(page, '07-catalog')
      console.log('Catalog loaded')
      // Close catalog if it's a popover
      await page.keyboard.press('Escape')
      await page.waitForTimeout(500)
    } else {
      console.log('Catalog button not found')
    }

    // Settings page
    console.log('\n--- Testing Settings Page ---')
    await rateLimitDelay(page)
    await page.goto('/settings')
    await waitForPageStable(page)
    await takeScreenshot(page, '08-settings')
    console.log('Settings page loaded')

    // Gists page (via user menu or direct URL)
    console.log('\n--- Testing Gists Page ---')
    await rateLimitDelay(page)
    await page.goto('/gists')
    await waitForPageStable(page)
    await takeScreenshot(page, '09-gists')
    console.log('Gists page loaded')

    // Configurations page (admin)
    console.log('\n--- Testing Configurations Page ---')
    await rateLimitDelay(page)
    await page.goto('/configurations')
    await waitForPageStable(page)
    await takeScreenshot(page, '10-configurations')
    console.log('Configurations page loaded')

    // User Management page (admin)
    console.log('\n--- Testing User Management Page ---')
    await rateLimitDelay(page)
    await page.goto('/user-management')
    await waitForPageStable(page)
    await takeScreenshot(page, '11-user-management')
    console.log('User Management page loaded')

    // Infrastructure page (admin)
    console.log('\n--- Testing Infrastructure Page ---')
    await rateLimitDelay(page)
    await page.goto('/infrastructure')
    await waitForPageStable(page)
    await takeScreenshot(page, '12-infrastructure')
    console.log('Infrastructure page loaded')

    // Domains page
    console.log('\n--- Testing Domains Page ---')
    await rateLimitDelay(page)
    await page.goto('/domains')
    await waitForPageStable(page)
    await takeScreenshot(page, '13-domains')
    console.log('Domains page loaded')

    // Scheduler page
    console.log('\n--- Testing Scheduler Page ---')
    await rateLimitDelay(page)
    await page.goto('/')
    await waitForPageStable(page)
    const schedulerBtn = page.locator('button:has-text("Scheduler")')
    if (await schedulerBtn.isVisible().catch(() => false)) {
      await schedulerBtn.click()
      await waitForPageStable(page)
      await takeScreenshot(page, '14-scheduler')
      console.log('Scheduler loaded')
      await page.keyboard.press('Escape')
      await page.waitForTimeout(500)
    } else {
      console.log('Scheduler button not found')
    }

    // Print error summary
    console.log('\n\n========================================')
    console.log('           ERROR SUMMARY')
    console.log('========================================\n')

    if (errors.length === 0) {
      console.log('No errors found!')
    } else {
      // Deduplicate errors
      const uniqueErrors = errors.filter((err, idx, arr) =>
        arr.findIndex(e => e.message === err.message && e.details === err.details) === idx
      )

      // Group errors by type
      const byType = uniqueErrors.reduce((acc, err) => {
        acc[err.type] = (acc[err.type] || 0) + 1
        return acc
      }, {} as Record<string, number>)

      console.log('Unique Errors by Type:')
      Object.entries(byType).forEach(([type, count]) => {
        console.log(`  ${type}: ${count}`)
      })
      console.log('')

      // Detail all unique errors
      console.log('All Unique Errors:')
      uniqueErrors.forEach((err, i) => {
        console.log(`\n${i + 1}. [${err.type.toUpperCase()}] ${err.message}`)
        if (err.details) {
          // Truncate long details
          const detail = err.details.length > 300 ? err.details.substring(0, 300) + '...' : err.details
          console.log(`   URL: ${detail}`)
        }
      })

      // Highlight critical issues
      const has429 = uniqueErrors.some(e => e.message.includes('429'))
      const hasReactWarnings = uniqueErrors.some(e => e.type === 'react')
      const hasJsErrors = uniqueErrors.some(e => e.type === 'javascript')
      const has500 = uniqueErrors.some(e => e.message.includes('500'))

      console.log('\n\n========================================')
      console.log('           CRITICAL ISSUES')
      console.log('========================================')
      if (has429) console.log('[!] 429 Too Many Requests errors detected')
      if (has500) console.log('[!] 500 Internal Server Error detected')
      if (hasReactWarnings) console.log('[!] React warnings detected')
      if (hasJsErrors) console.log('[!] JavaScript errors detected')
      if (!has429 && !has500 && !hasReactWarnings && !hasJsErrors) {
        console.log('No critical issues')
      }
    }

    console.log('\n========================================')
    console.log(`Total errors found: ${errors.length}`)
    console.log(`Screenshots saved to: ${screenshotDir}`)
    console.log('========================================\n')

    // The test passes regardless - this is an audit, not a gated test
    // If you want to fail on errors, uncomment:
    // expect(errors.length).toBe(0)
  })
})
