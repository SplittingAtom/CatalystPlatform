import { test, expect } from '@playwright/test'

test.describe('Query results table scrollbars', () => {
  test('shows horizontal and vertical scrollbars with many columns and rows', async ({ page }) => {
    await page.goto('/')
    await page.getByRole('tab', { name: /query/i }).click()
    await page.waitForTimeout(1000)

    // Query with all 22 columns + 200 rows to force both overflows
    const editor = page.locator('.cm-content')
    await editor.click()
    await editor.fill('SELECT * FROM baseball.mlb.batting LIMIT 200')

    await page.getByRole('button', { name: /execute|run/i }).click()
    await page.waitForTimeout(3000)

    // Ensure table view is active
    const tableBtn = page.locator('button[aria-label="Table view"]')
    if (await tableBtn.isVisible()) {
      await tableBtn.click()
      await page.waitForTimeout(300)
    }

    // Find the scrollable table wrapper
    const tableWrapper = page.locator('div.overflow-auto:has(table)').first()
    await expect(tableWrapper).toBeVisible({ timeout: 5000 })

    // Get dimensions
    const scrollWidth = await tableWrapper.evaluate(el => el.scrollWidth)
    const scrollHeight = await tableWrapper.evaluate(el => el.scrollHeight)
    const clientWidth = await tableWrapper.evaluate(el => el.clientWidth)
    const clientHeight = await tableWrapper.evaluate(el => el.clientHeight)

    // Verify horizontal overflow (22 columns should overflow)
    expect(scrollWidth).toBeGreaterThan(clientWidth)

    // Verify vertical overflow (100 rows per page should overflow)
    expect(scrollHeight).toBeGreaterThan(clientHeight)

    // Verify table wrapper has usable height (not squeezed out by flex layout)
    expect(clientHeight).toBeGreaterThan(100)

    // Test horizontal scroll
    await tableWrapper.evaluate(el => el.scrollLeft = 200)
    const scrollLeft = await tableWrapper.evaluate(el => el.scrollLeft)
    expect(scrollLeft).toBeGreaterThan(0)

    // Test vertical scroll
    await tableWrapper.evaluate(el => el.scrollTop = 200)
    const scrollTop = await tableWrapper.evaluate(el => el.scrollTop)
    expect(scrollTop).toBeGreaterThan(0)
  })
})
