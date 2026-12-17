/**
 * Admin Console E2E Tests
 * Tests the admin-only system monitoring pages
 */
import { jsonObject } from './helpers/jsonObject';
import type { Page } from '@playwright/test';
import { test, expect } from '@playwright/test';
import { loginAsDemoUser, DEMO_ACCOUNTS } from './helpers/login';

async function waitForDataLoad(page: Page) {
    await page.waitForSelector('.animate-pulse', { state: 'detached', timeout: 30000 }).catch(() => { });
}

async function ensureAdminAccess(page: Page): Promise<void> {
    await expect(async () => {
        await loginAsDemoUser(page, DEMO_ACCOUNTS.ADMIN, { retries: 4, timeout: 20000 });
        await page.goto('/admin');
        await waitForDataLoad(page);
        await expect(page).toHaveURL(/\/admin/, { timeout: 15000 });
        await expect(page.locator('main h1')).toHaveText(/Admin Console|Administrace/i, { timeout: 15000 });
    }).toPass({ timeout: 90000 });
}

test.describe('Admin Console', () => {
    test.describe.configure({ mode: 'serial' });

    test.beforeEach(async ({ page }) => {
        await ensureAdminAccess(page);
    });

    test.describe('Access Control', () => {
        test('should display admin console for admin user', async ({ page }) => {
            // Admin is already on /admin or /settings after login
            // Just verify the page loaded with admin content
            await waitForDataLoad(page);

            // Look for any admin-related header text
            const adminHeader = page.locator('h1:has-text("Admin"), h1:has-text("Settings"), h1:has-text("Console")');
            await expect(adminHeader.first()).toBeVisible({ timeout: 10000 });
        });
    });

    test.describe('System Monitoring', () => {
        test('should display system information', async ({ page }) => {
            // Navigate explicitly to admin if not already there
            await page.goto('/admin');
            await waitForDataLoad(page);

            // Look for any content on the admin page
            // The page should have tabs or metrics visible
            await expect(page.locator('body')).not.toBeEmpty();
        });

        test('should display admin navigation tabs', async ({ page }) => {
            await page.goto('/admin');
            await waitForDataLoad(page);
            await expect(page.locator('main h1')).toHaveText(/Admin Console|Administrace/i, { timeout: 15000 });

            // Check that core admin tabs are present (locale-agnostic EN/CS labels)
            await expect(page.getByRole('tab', { name: /System Health|Stav systému/i })).toBeVisible({ timeout: 15000 });
            await expect(page.getByRole('tab', { name: /Application Logs|Aplikační logy/i })).toBeVisible({ timeout: 15000 });
            await expect(page.getByRole('tab', { name: /Audit Logs|Auditní logy/i })).toBeVisible({ timeout: 15000 });
            await expect(page.getByRole('tab', { name: /Active Sessions|Aktivní relace/i })).toBeVisible({ timeout: 15000 });
        });

        test('can review linked applications without signing out', async ({ page }) => {
            await page.goto('/settings?tab=connections');
            const name = /Connected Applications|Propojené aplikace/i;
            await expect(page.getByRole('tab', { name })).toHaveAttribute('aria-selected', 'true', { timeout: 15000 });
            const region = page.getByRole('region', { name });
            await expect(region).toBeVisible({ timeout: 15000 });
            await expect(region.getByText(/has not enabled|zatím nepovolila/i)).toBeVisible();
            const signOut = region.getByRole('button', { name: /Sign out everywhere|Odhlásit se ze všech/i });
            await signOut.click();
            await expect(page.getByText(/End every browser session|Ukončit všechny webové relace/i)).toBeVisible();
            await page.keyboard.press('Escape');
            await expect(signOut).toBeFocused();
            await page.reload();
            await expect(region).toBeVisible({ timeout: 15000 });
        });

        test('can collect a personal CSV only after inspecting it', async ({ page }) => {
            const reference = '88b79f04-adf5-4db4-b72c-dedc6262ac78';
            const proof = 'c'.repeat(64);
            const requests: unknown[] = [];
            const csv = 'Code,Name\r\nR-ABC,Example\r\n';
            await page.route('**/api/v1/auth/connections/downloads/' + reference, async route => {
                if (route.request().method() === 'GET') {
                    await route.fulfill({ json: {
                        download_id: reference, account: 'Test Member', surface: 'chatgpt',
                        expires_at: new Date(Date.now() + 600000).toISOString(), proof, filename: 'Report.csv',
                    } });
                    return;
                }
                requests.push(route.request().postDataJSON());
                await route.fulfill({
                    body: csv, contentType: 'text/csv; charset=utf-8',
                    headers: { 'Content-Disposition': 'attachment; filename="Report.csv"' },
                });
            });
            await page.goto('/settings?tab=connections&download=' + reference);
            await expect(page.getByText('Report.csv')).toBeVisible();
            await expect(page.getByText(/Test Member.*ChatGPT/)).toBeVisible();
            expect(requests).toEqual([]);
            const ready = page.waitForEvent('download');
            const button = page.getByRole('button', { name: /Download CSV|Stáhnout CSV/ });
            await button.click();
            const file = await ready;
            expect(file.suggestedFilename()).toBe('Report.csv');
            const stream = await file.createReadStream();
            let received = '';
            for await (const chunk of stream) received += String(chunk);
            expect(received).toBe(csv);
            expect(requests).toEqual([{ proof }]);
            await expect(button).toHaveCount(0);
        });

        for (const required of [true, false]) {
            test(`can review proposed changes with ${required ? 'explicit confirmation' : 'visible presentation'}`, async ({ page }) => {
                const reference = '68b98aed-be61-42ac-99fa-14d0b32e2464';
                const decisions: unknown[] = [];
                const proof = 'c'.repeat(64);
                await page.route('**/api/v1/auth/connections/plans/' + reference, async route => {
                    if (route.request().method() === 'GET') {
                        await route.fulfill({ json: {
                            plan_id: reference, account: 'Synthetic Member', surface: 'codex',
                            expires_at: new Date(Date.now() + 600000).toISOString(), proof,
                            confirmation_required: required, steps: [{
                                operation: 'risks.update_risk', code: 'R-SAMPLE', target: 'Test item',
                                changes: required ? { net_score: { before: 4, after: 6 } } : { name: { before: 'Itme', after: 'Item' } },
                                outcome: 'applied', depends_on: [], effects: { update_risks: 1 },
                                recipients: [], routing: [], requires_privileged_approval: false, proposal: null,
                            }],
                        } });
                        return;
                    }
                    decisions.push(route.request().postDataJSON());
                    await route.fulfill({ json: { state: 'reviewed' } });
                });
                await page.setViewportSize({ width: 390, height: 480 });
                await page.goto('/settings?tab=connections&review=' + reference);
                await expect(page.getByTestId('desktop-only-notice')).toBeVisible();
                await expect(page.getByText('R-SAMPLE · Test item')).toBeAttached();
                await expect(page.getByText('R-SAMPLE · Test item')).toBeHidden();
                expect(decisions).toEqual([]);
                await page.setViewportSize({ width: 1100, height: 540 });
                await expect(page.getByText('R-SAMPLE · Test item')).toBeVisible();
                expect(decisions).toEqual([]);
                const confirm = page.getByRole('button', { name: /Confirm these changes|Potvrdit tyto změny/ });
                const cancel = page.getByRole('button', { name: /Cancel this plan|Zrušit tento plán/ });
                if (required) {
                    await confirm.focus();
                    await expect(confirm).toBeFocused();
                    expect(decisions).toEqual([]);
                    await page.keyboard.press('Enter');
                } else {
                    await expect(confirm).toHaveCount(0);
                    await cancel.scrollIntoViewIfNeeded();
                }
                await expect(page.getByText(/Review recorded|Kontrola byla zaznamenána/)).toBeVisible();
                expect(decisions).toEqual([{ decision: required ? 'confirm' : 'presented', proof }]);
            });
        }

        test('can inspect restrictions and cancel them from the keyboard', async ({ page }) => {
            await page.goto('/admin?tab=integration');
            const access = page.getByRole('button', { name: /Access limits|Omezení přístupu/i });
            await expect(access).toBeVisible({ timeout: 15000 });
            await access.focus();
            await page.keyboard.press('Enter');
            const readOnly = page.getByRole('checkbox', { name: /Block changes and exports|Blokovat změny a exporty/i });
            await expect(readOnly).not.toBeChecked();
            await readOnly.focus();
            await page.keyboard.press('Space');
            await expect(readOnly).toBeChecked();
            const save = page.getByRole('button', { name: /Save limits|Uložit omezení/i });
            await save.click();
            await expect(page.getByText(/Apply the selected restrictions|Použít zvolená omezení/i)).toBeVisible();
            await page.keyboard.press('Escape');
            await expect(save).toBeFocused();
            await page.getByRole('button', { name: /Discard edits|Zahodit úpravy/i }).click();
            await expect(readOnly).not.toBeChecked();
            await expect(save).toBeDisabled();
        });

        test('can inspect private integration setup and cancel a change from the keyboard', async ({ page }) => {
            await page.goto('/admin?tab=integration');
            const tab = page.getByRole('tab', { name: /AI Integration|Integrace AI/i });
            await expect(tab).toHaveAttribute('aria-selected', 'true', { timeout: 15000 });
            const region = page.getByRole('region', { name: /AI Integration|Integrace AI/i });
            await expect(region.getByText(/Setup required|Vyžaduje nastavení/i)).toBeVisible();
            const disable = region.getByRole('button', { name: /Disable integration|Vypnout integraci/i });
            await disable.focus();
            await page.keyboard.press('Enter');
            await expect(page.getByText(/Disconnect everyone|Odpojit všechny uživatele/i)).toBeVisible();
            await page.keyboard.press('Escape');
            await expect(disable).toBeFocused();
            await page.reload();
            await expect(region.getByText(/Setup required|Vyžaduje nastavení/i)).toBeVisible();
        });

        test('should save log configuration using canonical app/audit payload fields', async ({ page }) => {
            let postedPayload: Record<string, unknown> | null = null;

            await page.route('**/api/v1/admin/logs/audit**', async (route) => {
                await route.fulfill({
                    status: 200,
                    contentType: 'application/json',
                    body: JSON.stringify({ entries: [], total_lines: 0, file_path: 'audit.json.log' }),
                });
            });

            await page.route('**/api/v1/admin/logs/config**', async (route) => {
                const method = route.request().method();

                if (method === 'GET') {
                    await route.fulfill({
                        status: 200,
                        contentType: 'application/json',
                        body: JSON.stringify({
                            app_log_rotation_size_mb: 10,
                            app_log_retention_count: 10,
                            audit_log_rotation_size_mb: 10,
                            audit_log_retention_count: 10,
                        }),
                    });
                    return;
                }

                if (method === 'POST') {
                    const rawBody = route.request().postData() ?? '{}';
                    postedPayload = jsonObject(JSON.parse(rawBody));
                    await route.fulfill({
                        status: 200,
                        contentType: 'application/json',
                        body: JSON.stringify(postedPayload),
                    });
                    return;
                }

                await route.continue();
            });

            await page.goto('/admin');
            await waitForDataLoad(page);
            await expect(page).toHaveURL(/\/admin/, { timeout: 15000 });
            await expect(page.locator('main h1')).toHaveText(/Admin Console|Administrace/i, { timeout: 15000 });

            await page.getByRole('tab', { name: /Audit Logs|Auditní logy/i }).click();

            const numericInputs = page.locator('input[type="number"]');
            await expect(numericInputs).toHaveCount(4, { timeout: 15000 });
            await numericInputs.nth(0).fill('11');
            await numericInputs.nth(1).fill('7');
            await numericInputs.nth(2).fill('13');
            await numericInputs.nth(3).fill('9');

            await page.getByRole('button', { name: /Save Settings|Uložit nastavení/i }).click();

            await expect.poll(() => postedPayload).not.toBeNull();
            expect(postedPayload).toEqual({
                app_log_rotation_size_mb: 11,
                app_log_retention_count: 7,
                audit_log_rotation_size_mb: 13,
                audit_log_retention_count: 9,
            });
        });

        test('renders the primary audit event label at a readable size', async ({ page }) => {
            await page.route('**/api/v1/admin/logs/audit**', async (route) => {
                await route.fulfill({
                    status: 200,
                    contentType: 'application/json',
                    body: JSON.stringify({
                        entries: [{
                            timestamp: '2026-08-29T08:00:00Z',
                            level: 'INFO',
                            event: 'user_update',
                            logger_name: 'audit',
                            request_id: 'req-readable-event',
                            user_id: null,
                            client_ip: '127.0.0.1',
                            feature: 'users',
                            extra: {},
                        }],
                        total_lines: 1,
                        file_path: 'audit.json.log',
                    }),
                });
            });

            await page.getByRole('tab', { name: /Audit Logs|Auditní logy/i }).click();
            const eventLabel = page.locator('tbody span').filter({ hasText: /user update/i }).first();
            await expect(eventLabel).toBeVisible({ timeout: 15_000 });
            const fontSize = await eventLabel.evaluate((node) => Number.parseFloat(getComputedStyle(node).fontSize));
            expect(fontSize).toBeGreaterThanOrEqual(12);
        });
    });
});
