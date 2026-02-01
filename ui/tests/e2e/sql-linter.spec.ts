import { test, expect } from '@playwright/test';

test.describe('SQL Linter', () => {
  test('shows error indicator for invalid SQL', async ({ page }) => {
    // Navigate to Catalyst UI
    await page.goto('http://192.168.1.18:3000');
    await page.waitForLoadState('networkidle');

    // Click on Query tab
    await page.click('text=Query');
    await page.waitForTimeout(1000);

    // Find the CodeMirror editor and type invalid SQL
    const editor = page.locator('.cm-content');
    await editor.click();
    await editor.fill('SELEKT * FROM users');

    // Wait for debounce (300ms) + processing
    await page.waitForTimeout(800);

    // Take screenshot
    await page.screenshot({
      path: 'test-results/sql-lint-error.png',
      fullPage: false
    });

    // Check for lint markers
    const lintRange = await page.locator('.cm-lintRange-error').count();
    console.log(`Lint range errors found: ${lintRange}`);

    expect(lintRange).toBeGreaterThan(0);
  });

  test('clears error when SQL is fixed', async ({ page }) => {
    await page.goto('http://192.168.1.18:3000');
    await page.waitForLoadState('networkidle');

    await page.click('text=Query');
    await page.waitForTimeout(1000);

    const editor = page.locator('.cm-content');
    await editor.click();

    // First type invalid SQL
    await editor.fill('SELEKT * FROM users');
    await page.waitForTimeout(800);

    // Verify error appears
    let lintRange = await page.locator('.cm-lintRange-error').count();
    expect(lintRange).toBeGreaterThan(0);

    // Now fix the SQL
    await editor.fill('SELECT * FROM users');
    await page.waitForTimeout(800);

    // Take screenshot
    await page.screenshot({
      path: 'test-results/sql-lint-fixed.png',
      fullPage: false
    });

    // Verify error is cleared
    lintRange = await page.locator('.cm-lintRange-error').count();
    expect(lintRange).toBe(0);
  });

  test('shows tooltip on hover over error', async ({ page }) => {
    await page.goto('http://192.168.1.18:3000');
    await page.waitForLoadState('networkidle');

    await page.click('text=Query');
    await page.waitForTimeout(1000);

    const editor = page.locator('.cm-content');
    await editor.click();
    await editor.fill('SELEKT * FROM users');
    await page.waitForTimeout(800);

    // Hover over the error
    const errorRange = page.locator('.cm-lintRange-error').first();
    await errorRange.hover();
    await page.waitForTimeout(500);

    // Take screenshot with tooltip
    await page.screenshot({
      path: 'test-results/sql-lint-tooltip.png',
      fullPage: false
    });

    // Check for tooltip (it may be .cm-tooltip-lint or .cm-tooltip)
    const tooltip = page.locator('.cm-tooltip');
    await expect(tooltip).toBeVisible({ timeout: 2000 });
  });
});
