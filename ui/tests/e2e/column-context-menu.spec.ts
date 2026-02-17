import { test, expect } from '@playwright/test'

test.describe('Column Header Context Menu', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/')
    await page.waitForLoadState('networkidle')

    const queryTab = page.locator('button:has-text("Query"), a:has-text("Query")').first()
    await queryTab.click()
    await page.waitForTimeout(2000)
  })

  function interceptSqlRequests(page: import('@playwright/test').Page): string[] {
    const sqlRequests: string[] = []
    page.on('request', req => {
      if ((req.url().includes('/query/sql') || req.url().includes('/query')) && req.method() === 'POST') {
        try { sqlRequests.push(req.postDataJSON().sql) } catch {}
      }
    })
    return sqlRequests
  }

  async function typeAndExecute(page: import('@playwright/test').Page, sql: string) {
    const editor = page.locator('.cm-editor .cm-content')
    await editor.click()
    await page.waitForTimeout(200)

    // Select all and replace
    await page.keyboard.press('Control+a')
    await page.waitForTimeout(100)
    await page.keyboard.type(sql, { delay: 3 })
    await page.waitForTimeout(500)

    // Dismiss autocomplete
    await page.keyboard.press('Escape')
    await page.waitForTimeout(200)

    // Execute
    const executeBtn = page.locator('button:has-text("Execute")')
    await executeBtn.click()

    // Wait for results to appear
    await page.waitForSelector('table th', { timeout: 15000 })
    await page.waitForTimeout(1000)
  }

  test('context menu appears on right-click of column header', async ({ page }) => {
    await typeAndExecute(page, "SELECT * FROM baseball.mlb.batting LIMIT 5")

    // Right-click on first column header
    const firstHeader = page.locator('table th').first()
    await firstHeader.click({ button: 'right' })
    await page.waitForTimeout(500)

    // Context menu should appear with our 4 items
    const menuItems = page.locator('[role="menuitem"]')
    await expect(menuItems).toHaveCount(4)

    // Verify menu item labels
    await expect(menuItems.nth(0)).toContainText('Remove column')
    await expect(menuItems.nth(1)).toContainText('Add to GROUP BY')
    await expect(menuItems.nth(2)).toContainText('Add to WHERE')
    await expect(menuItems.nth(3)).toContainText('Add to ORDER BY')
  })

  test('remove column action modifies SQL and re-executes', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    await typeAndExecute(page, "SELECT player_id, year_id, hr FROM baseball.mlb.batting LIMIT 5")

    // Count initial columns
    const headers = page.locator('table th')
    const initialCount = await headers.count()
    expect(initialCount).toBe(3)

    // Right-click on "hr" column header
    const hrHeader = page.locator('table th', { hasText: 'hr' })
    await hrHeader.click({ button: 'right' })
    await page.waitForTimeout(500)

    // Click "Remove column"
    const removeItem = page.locator('[role="menuitem"]', { hasText: 'Remove column' })
    await removeItem.click()

    // Wait for re-execution
    await page.waitForTimeout(3000)

    // Should now have 2 columns
    const updatedHeaders = page.locator('table th')
    await expect(updatedHeaders).toHaveCount(2)

    // Verify the re-executed SQL removed "hr"
    const lastSql = sqlRequests[sqlRequests.length - 1]
    expect(lastSql).not.toContain('hr')
    expect(lastSql).toContain('player_id')
    expect(lastSql).toContain('year_id')
  })

  test('add to ORDER BY action modifies SQL and re-executes', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    await typeAndExecute(page, "SELECT player_id, hr FROM baseball.mlb.batting LIMIT 10")

    // Right-click on "hr" column header
    const hrHeader = page.locator('table th', { hasText: 'hr' })
    await hrHeader.click({ button: 'right' })
    await page.waitForTimeout(500)

    // Click "Add to ORDER BY"
    const orderByItem = page.locator('[role="menuitem"]', { hasText: 'Add to ORDER BY' })
    await orderByItem.click()

    // Wait for re-execution
    await page.waitForTimeout(3000)

    // Verify the SQL now contains ORDER BY
    const lastSql = sqlRequests[sqlRequests.length - 1]
    expect(lastSql.toLowerCase()).toContain('order by')
    expect(lastSql).toContain('hr')
  })

  test('add to WHERE action modifies SQL and re-executes', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    await typeAndExecute(page, "SELECT player_id, hr FROM baseball.mlb.batting LIMIT 10")

    // Right-click on "hr" column header
    const hrHeader = page.locator('table th', { hasText: 'hr' })
    await hrHeader.click({ button: 'right' })
    await page.waitForTimeout(500)

    // Click "Add to WHERE"
    const whereItem = page.locator('[role="menuitem"]', { hasText: 'Add to WHERE' })
    await whereItem.click()

    // Wait for re-execution
    await page.waitForTimeout(3000)

    // Verify the SQL now contains WHERE
    const lastSql = sqlRequests[sqlRequests.length - 1]
    expect(lastSql.toLowerCase()).toContain('where')
    expect(lastSql).toContain('hr')
  })

  test('JOIN query: columns are qualified with correct table alias', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    const joinSql = "SELECT b.player_id, b.hr, p.name_first, p.name_last FROM baseball.mlb.batting b JOIN baseball.mlb.people p ON b.player_id = p.player_id LIMIT 10"
    await typeAndExecute(page, joinSql)

    // Verify we have 4 column headers
    const headers = page.locator('table th')
    await expect(headers).toHaveCount(4)

    // Right-click on "name_first" header (belongs to people table, alias "p")
    const nameFirstHeader = page.locator('table th', { hasText: 'name_first' })
    await nameFirstHeader.click({ button: 'right' })
    await page.waitForTimeout(500)

    // Click "Add to ORDER BY"
    const orderByItem = page.locator('[role="menuitem"]', { hasText: 'Add to ORDER BY' })
    await orderByItem.click()

    // Wait for re-execution
    await page.waitForTimeout(3000)

    // Verify the SQL qualifies name_first with the "p" alias
    const lastSql = sqlRequests[sqlRequests.length - 1]
    expect(lastSql.toLowerCase()).toContain('order by')
    expect(lastSql).toContain('p.name_first')
  })

  test('JOIN query: remove column works with qualified names', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    const joinSql = "SELECT b.player_id, b.hr, p.name_first, p.name_last FROM baseball.mlb.batting b JOIN baseball.mlb.people p ON b.player_id = p.player_id LIMIT 10"
    await typeAndExecute(page, joinSql)

    // Right-click on "hr" header (belongs to batting table, alias "b")
    const hrHeader = page.locator('table th', { hasText: 'hr' })
    await hrHeader.click({ button: 'right' })
    await page.waitForTimeout(500)

    // Click "Remove column"
    const removeItem = page.locator('[role="menuitem"]', { hasText: 'Remove column' })
    await removeItem.click()

    // Wait for re-execution
    await page.waitForTimeout(3000)

    // Should have 3 columns now
    const updatedHeaders = page.locator('table th')
    await expect(updatedHeaders).toHaveCount(3)

    // Verify "hr" was removed from the SQL
    const lastSql = sqlRequests[sqlRequests.length - 1]
    expect(lastSql).not.toMatch(/\bhr\b/)
    expect(lastSql).toContain('p.name_first')
    expect(lastSql).toContain('p.name_last')
  })

  test('left-click sorting still works (no regression)', async ({ page }) => {
    await typeAndExecute(page, "SELECT player_id, hr FROM baseball.mlb.batting LIMIT 10")

    // Left-click a column header to sort
    const hrHeader = page.locator('table th', { hasText: 'hr' })
    await hrHeader.click()
    await page.waitForTimeout(500)

    // Sort indicator should appear (no context menu)
    const contextMenu = page.locator('[role="menuitem"]')
    await expect(contextMenu).toHaveCount(0)
  })
})
