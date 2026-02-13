import { test, expect } from '@playwright/test'

test.describe('Multi-query SQL Editor', () => {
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
      if (req.url().includes('/query/sql') && req.method() === 'POST') {
        try { sqlRequests.push(req.postDataJSON().sql) } catch {}
      }
    })
    return sqlRequests
  }

  test('cursor position determines which statement is executed', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    const editor = page.locator('.cm-editor .cm-content')
    await editor.click()
    await page.waitForTimeout(200)

    // Type two queries
    await page.keyboard.type("SELECT 'alpha' AS t;", { delay: 5 })
    await page.keyboard.press('Enter')
    await page.keyboard.type("SELECT 'beta' AS t", { delay: 5 })
    await page.waitForTimeout(500)

    // Click on line 1 to move cursor there
    const line1 = page.locator('.cm-line').first()
    await line1.click({ position: { x: 30, y: 5 } })
    await page.waitForTimeout(300)

    // Click Execute
    const executeBtn = page.locator('button:has-text("Execute")')
    await executeBtn.click()
    await page.waitForTimeout(3000)

    // Should have sent only the first query (alpha)
    expect(sqlRequests.length).toBeGreaterThanOrEqual(1)
    const sentSql = sqlRequests[sqlRequests.length - 1]
    expect(sentSql).toContain('alpha')
    expect(sentSql).not.toContain('beta')
  })

  test('cursor on second statement executes second query', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    const editor = page.locator('.cm-editor .cm-content')
    await editor.click()
    await page.waitForTimeout(200)

    // Type two queries
    await page.keyboard.type("SELECT 'alpha' AS t;", { delay: 5 })
    await page.keyboard.press('Enter')
    await page.keyboard.type("SELECT 'beta' AS t", { delay: 5 })
    await page.waitForTimeout(500)

    // Dismiss autocomplete and keep cursor on line 2
    await page.keyboard.press('Escape')
    await page.waitForTimeout(200)

    // Click Execute - cursor is on line 2 (second query)
    const executeBtn = page.locator('button:has-text("Execute")')
    await executeBtn.click()
    await page.waitForTimeout(3000)

    // Should have sent the second query (beta)
    expect(sqlRequests.length).toBeGreaterThanOrEqual(1)
    const sentSql = sqlRequests[sqlRequests.length - 1]
    expect(sentSql).toContain('beta')
    expect(sentSql).not.toContain('alpha')
  })

  test('selected text is executed instead of cursor-based statement', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    const editor = page.locator('.cm-editor .cm-content')
    await editor.click()
    await page.waitForTimeout(200)

    // Type two queries
    await page.keyboard.type("SELECT 'first' AS t;", { delay: 5 })
    await page.keyboard.press('Enter')
    await page.keyboard.type("SELECT 'second' AS t", { delay: 5 })
    await page.waitForTimeout(500)

    // Dismiss autocomplete, then select line 2 text
    await page.keyboard.press('Escape')
    await page.waitForTimeout(200)
    await page.keyboard.press('Home')
    await page.keyboard.press('Shift+End')
    await page.waitForTimeout(300)

    // Click Execute
    const executeBtn = page.locator('button:has-text("Execute")')
    await executeBtn.click()
    await page.waitForTimeout(3000)

    // Should have sent the selected second query
    expect(sqlRequests.length).toBeGreaterThanOrEqual(1)
    const sentSql = sqlRequests[sqlRequests.length - 1]
    expect(sentSql).toContain('second')
    expect(sentSql).not.toContain('first')
  })

  test('keyboard shortcut (F5) executes query at cursor position', async ({ page }) => {
    // Note: Ctrl+Enter is also bound but can't be reliably tested via Playwright
    // as contenteditable elements intercept Ctrl+Enter at the browser level.
    // F5 uses the same handler, so we test it instead.
    const sqlRequests = interceptSqlRequests(page)

    const editor = page.locator('.cm-editor .cm-content')
    await editor.click()
    await page.waitForTimeout(200)

    // Type two queries
    await page.keyboard.type("SELECT 'one' AS t;", { delay: 5 })
    await page.keyboard.press('Enter')
    await page.keyboard.type("SELECT 'two' AS t", { delay: 5 })
    await page.waitForTimeout(500)

    // Click on line 1 to move cursor there
    const line1 = page.locator('.cm-line').first()
    await line1.click({ position: { x: 30, y: 5 } })
    await page.waitForTimeout(300)

    // Press F5 (keyboard shortcut for execute)
    await page.keyboard.press('F5')
    await page.waitForTimeout(3000)

    // Should have sent only the first query
    expect(sqlRequests.length).toBeGreaterThanOrEqual(1)
    const sentSql = sqlRequests[sqlRequests.length - 1]
    expect(sentSql).toContain('one')
    expect(sentSql).not.toContain('two')
  })

  test('single query executes normally without semicolons', async ({ page }) => {
    const sqlRequests = interceptSqlRequests(page)

    const editor = page.locator('.cm-editor .cm-content')
    await editor.click()
    await page.waitForTimeout(200)

    await page.keyboard.type("SELECT 1 AS num", { delay: 5 })
    await page.waitForTimeout(500)

    // Dismiss autocomplete
    await page.keyboard.press('Escape')
    await page.waitForTimeout(200)

    // Click Execute
    const executeBtn = page.locator('button:has-text("Execute")')
    await executeBtn.click()
    await page.waitForTimeout(3000)

    expect(sqlRequests.length).toBeGreaterThanOrEqual(1)
    const sentSql = sqlRequests[sqlRequests.length - 1]
    expect(sentSql).toContain('SELECT 1 AS num')
  })
})
