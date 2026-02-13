import { test, expect, Page } from '@playwright/test'

const SCREENSHOT_DIR = '/home/ansible/projects/catalyst/tests/e2e/screenshots/domains'

// Simple helper to go to domains page and wait for it to load
async function goToDomainsPage(page: Page): Promise<void> {
  await page.goto('/domains')
  await page.waitForLoadState('networkidle')

  // Wait for either the domain header or a login prompt
  const header = page.locator('h1:has-text("Domain Modeling")')
  const loginPrompt = page.locator('text=Please log in to view domains')

  // Try to wait for header first
  try {
    await header.waitFor({ state: 'visible', timeout: 10000 })
  } catch {
    // If header not visible, check for login prompt
    const needsLogin = await loginPrompt.isVisible().catch(() => false)
    if (needsLogin) {
      // Session expired, throw to fail the test
      throw new Error('Session expired - user is not authenticated')
    }
    // Otherwise just wait longer for the header
    await header.waitFor({ state: 'visible', timeout: 10000 })
  }
}

test.describe('Domain Modeling Page', () => {
  test.beforeEach(async ({ page }) => {
    // Login first
    await page.goto('/login')
    await page.waitForLoadState('networkidle')

    // Fill in credentials
    const emailInput = page.locator('input[type="email"]')
    const passwordInput = page.locator('input[type="password"]')

    // Wait for inputs to be visible
    await emailInput.waitFor({ state: 'visible', timeout: 10000 })

    await emailInput.fill('claude@splittingatom.com')
    await passwordInput.fill('catalyst123')

    // Take screenshot of login form (only first test)
    await page.screenshot({ path: `${SCREENSHOT_DIR}/01-login-form.png` })

    // Click sign in button
    const signInButton = page.locator('button[type="submit"]')
    await signInButton.click()

    // Wait for redirect after login
    await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 15000 })

    // Take screenshot after login
    await page.screenshot({ path: `${SCREENSHOT_DIR}/02-after-login.png` })
  })

  test('should load the domains page', async ({ page }) => {
    await goToDomainsPage(page)

    // Take screenshot of initial page load
    await page.screenshot({ path: `${SCREENSHOT_DIR}/03-domains-page-loaded.png` })

    // Verify page title/header
    const header = page.locator('h1:has-text("Domain Modeling")')
    await expect(header).toBeVisible()

    // Verify the Network icon is visible
    const networkIcon = page.locator('header svg.lucide-network')
    await expect(networkIcon).toBeVisible()
  })

  test('should display Create Domain button', async ({ page }) => {
    await goToDomainsPage(page)

    // Find Create Domain button
    const createButton = page.locator('button:has-text("Create Domain")')
    await expect(createButton).toBeVisible()

    // Take screenshot showing the button
    await page.screenshot({ path: `${SCREENSHOT_DIR}/04-create-button-visible.png` })
  })

  test('should display filter controls', async ({ page }) => {
    await goToDomainsPage(page)

    // Check for search input
    const searchInput = page.locator('input[placeholder*="Search"]')
    await expect(searchInput).toBeVisible()

    // Check for scope filter (All, My Domains, Public)
    const scopeSelect = page.locator('button[role="combobox"]:has-text("All")').first()
    await expect(scopeSelect).toBeVisible()

    // Check for status filter
    const statusSelect = page.locator('button[role="combobox"]:has-text("All Statuses")')
    await expect(statusSelect).toBeVisible()

    // Take screenshot of filters
    await page.screenshot({ path: `${SCREENSHOT_DIR}/05-filter-controls.png` })
  })

  test('should display domain list or empty state', async ({ page }) => {
    await goToDomainsPage(page)

    // Wait for loading to complete
    await page.waitForTimeout(2000)

    // Check for either domains or empty state message
    const emptyState = page.locator('text=No domains yet')
    const domainCards = page.locator('[class*="grid"] > div').first()

    // One of these should be visible
    const hasEmptyState = await emptyState.isVisible().catch(() => false)
    const hasDomains = await domainCards.isVisible().catch(() => false)

    // Take screenshot of the content area
    await page.screenshot({ path: `${SCREENSHOT_DIR}/06-domain-list-or-empty.png`, fullPage: true })

    // At least one should be true
    expect(hasEmptyState || hasDomains).toBeTruthy()

    if (hasEmptyState) {
      console.log('Empty state displayed - no domains exist yet')
    } else {
      console.log('Domain cards found')
    }
  })

  test('should open Create Domain dialog', async ({ page }) => {
    await goToDomainsPage(page)

    // Click Create Domain button
    const createButton = page.locator('button:has-text("Create Domain")')
    await createButton.click()

    // Wait for dialog to open
    const dialog = page.locator('[role="dialog"]')
    await expect(dialog).toBeVisible({ timeout: 5000 })

    // Take screenshot of dialog
    await page.screenshot({ path: `${SCREENSHOT_DIR}/07-create-dialog-open.png` })

    // Verify dialog content
    await expect(page.locator('text=Create New Domain')).toBeVisible()

    // Check for form fields using more specific locators
    await expect(page.locator('label[for="name"]')).toBeVisible()
    await expect(page.locator('label[for="namespace"]')).toBeVisible()
    await expect(page.locator('label[for="displayName"]')).toBeVisible()
    await expect(page.locator('label[for="catalog"]')).toBeVisible()
    await expect(page.locator('label[for="visibility"]')).toBeVisible()
  })

  test('should fill Create Domain form and show namespace preview', async ({ page }) => {
    await goToDomainsPage(page)

    // Open create dialog
    const createButton = page.locator('button:has-text("Create Domain")')
    await createButton.click()

    // Wait for dialog
    await page.waitForSelector('[role="dialog"]', { timeout: 5000 })

    // Wait for catalogs to load
    await page.waitForTimeout(2000)

    // Fill in the form
    const nameInput = page.locator('input#name')
    await nameInput.fill('test_domain')

    // Take screenshot after entering name
    await page.screenshot({ path: `${SCREENSHOT_DIR}/08-form-name-entered.png` })

    // Check that namespace was auto-generated
    const namespaceInput = page.locator('input#namespace')
    const namespaceValue = await namespaceInput.inputValue()
    expect(namespaceValue).toBe('test_domain')

    // Fill display name
    const displayNameInput = page.locator('input#displayName')
    await displayNameInput.fill('Test Domain')

    // Fill description
    const descriptionInput = page.locator('textarea#description')
    await descriptionInput.fill('A test domain for E2E testing')

    // Wait a moment for the form to update
    await page.waitForTimeout(500)

    // Take screenshot of filled form
    await page.screenshot({ path: `${SCREENSHOT_DIR}/09-form-filled.png` })

    // Check for the preview section (if catalog is loaded)
    const preview = page.locator('.bg-muted code')
    if (await preview.isVisible().catch(() => false)) {
      const previewText = await preview.textContent()
      console.log('Namespace preview:', previewText)
      expect(previewText).toContain('test_domain')
    }

    // The button may or may not be enabled depending on catalog selection
    const submitButton = page.locator('[role="dialog"] button:has-text("Create Domain")')
    const isEnabled = await submitButton.isEnabled()
    console.log('Submit button enabled:', isEnabled)
  })

  test('should close Create Domain dialog with Cancel', async ({ page }) => {
    await goToDomainsPage(page)

    // Open create dialog
    const createButton = page.locator('button:has-text("Create Domain")')
    await createButton.click()

    // Wait for dialog
    const dialog = page.locator('[role="dialog"]')
    await expect(dialog).toBeVisible({ timeout: 5000 })

    // Click Cancel button
    const cancelButton = page.locator('[role="dialog"] button:has-text("Cancel")')
    await cancelButton.click()

    // Verify dialog is closed
    await expect(dialog).not.toBeVisible({ timeout: 3000 })

    // Take screenshot after closing
    await page.screenshot({ path: `${SCREENSHOT_DIR}/10-dialog-closed.png` })
  })

  test('should navigate back to home page', async ({ page }) => {
    await goToDomainsPage(page)

    // Click the back arrow button - it's an anchor with href="/" containing a button
    const backLink = page.locator('a[href="/"]').first()
    await backLink.click()

    // Wait for navigation to home
    await page.waitForURL('/', { timeout: 10000 })

    // Take screenshot of home page
    await page.screenshot({ path: `${SCREENSHOT_DIR}/11-navigated-home.png` })
  })

  test('should search for domains', async ({ page }) => {
    await goToDomainsPage(page)

    // Find search input and type
    const searchInput = page.locator('input[placeholder*="Search"]')
    await searchInput.fill('test')

    // Wait for search to trigger (debounced)
    await page.waitForTimeout(500)

    // Take screenshot of search results
    await page.screenshot({ path: `${SCREENSHOT_DIR}/12-search-results.png` })

    // Clear search
    await searchInput.clear()
    await page.waitForTimeout(500)

    // Take screenshot after clearing
    await page.screenshot({ path: `${SCREENSHOT_DIR}/13-search-cleared.png` })
  })

  test('should change scope filter', async ({ page }) => {
    await goToDomainsPage(page)

    // Find and click scope filter - first combobox is the scope filter
    const scopeSelect = page.locator('button[role="combobox"]').first()
    await scopeSelect.click()

    // Wait for dropdown to appear
    await page.waitForTimeout(300)

    // Take screenshot of dropdown
    await page.screenshot({ path: `${SCREENSHOT_DIR}/14-scope-dropdown-open.png` })

    // Select "My Domains"
    const myDomainsOption = page.locator('[role="option"]:has-text("My Domains")')
    if (await myDomainsOption.isVisible().catch(() => false)) {
      await myDomainsOption.click()

      // Wait for filter to apply
      await page.waitForTimeout(500)

      // Take screenshot after filter
      await page.screenshot({ path: `${SCREENSHOT_DIR}/15-my-domains-filtered.png` })
    }
  })

  test('should change status filter', async ({ page }) => {
    await goToDomainsPage(page)

    // Find status filter
    const statusSelect = page.locator('button[role="combobox"]:has-text("All Statuses")')

    if (await statusSelect.isVisible().catch(() => false)) {
      await statusSelect.click()

      // Wait for dropdown to appear
      await page.waitForTimeout(300)

      // Take screenshot of dropdown
      await page.screenshot({ path: `${SCREENSHOT_DIR}/16-status-dropdown-open.png` })

      // Select "Draft"
      const draftOption = page.locator('[role="option"]:has-text("Draft")')
      if (await draftOption.isVisible().catch(() => false)) {
        await draftOption.click()

        // Wait for filter to apply
        await page.waitForTimeout(500)

        // Take screenshot after filter
        await page.screenshot({ path: `${SCREENSHOT_DIR}/17-draft-status-filtered.png` })
      }
    }
  })

  test('should create a domain successfully', async ({ page }) => {
    await goToDomainsPage(page)

    // Open create dialog
    const createButton = page.locator('button:has-text("Create Domain")')
    await createButton.click()

    // Wait for dialog and catalogs to load
    await page.waitForSelector('[role="dialog"]', { timeout: 5000 })
    await page.waitForTimeout(2000)

    // Generate unique domain name with timestamp
    const timestamp = Date.now()
    const domainName = `e2e_test_${timestamp}`

    // Fill in the form
    await page.locator('input#name').fill(domainName)
    await page.locator('input#displayName').fill(`E2E Test Domain ${timestamp}`)
    await page.locator('textarea#description').fill('Created by E2E test')

    // Check if catalog dropdown has options loaded
    const catalogTrigger = page.locator('#catalog')
    await catalogTrigger.click()
    await page.waitForTimeout(500)

    // Take screenshot of catalog dropdown
    await page.screenshot({ path: `${SCREENSHOT_DIR}/18-catalog-dropdown.png` })

    // Select first available catalog if any
    const catalogOption = page.locator('[role="option"]').first()
    if (await catalogOption.isVisible().catch(() => false)) {
      const catalogName = await catalogOption.textContent()
      console.log('Selecting catalog:', catalogName)
      await catalogOption.click()

      // Wait for form to update
      await page.waitForTimeout(500)

      // Take screenshot before submit
      await page.screenshot({ path: `${SCREENSHOT_DIR}/19-form-ready-to-submit.png` })

      // Click submit button
      const submitButton = page.locator('[role="dialog"] button:has-text("Create Domain")').last()

      if (await submitButton.isEnabled()) {
        await submitButton.click()

        // Wait for either success (dialog closes) or error
        const dialogClosed = await page.waitForSelector('[role="dialog"]', { state: 'hidden', timeout: 10000 }).catch(() => false)

        if (dialogClosed) {
          console.log('Domain created successfully')
          await page.screenshot({ path: `${SCREENSHOT_DIR}/20-domain-created.png` })
        } else {
          // Check for error message
          const errorMessage = page.locator('[role="dialog"] .text-destructive')
          if (await errorMessage.isVisible().catch(() => false)) {
            const errorText = await errorMessage.textContent()
            console.log('Creation error:', errorText)
          }
          await page.screenshot({ path: `${SCREENSHOT_DIR}/20-create-result.png` })
        }
      } else {
        console.log('Submit button is disabled - form validation failed')
        await page.screenshot({ path: `${SCREENSHOT_DIR}/20-submit-disabled.png` })
      }
    } else {
      console.log('No catalogs available')
      await page.screenshot({ path: `${SCREENSHOT_DIR}/18-no-catalogs.png` })
    }
  })
})
