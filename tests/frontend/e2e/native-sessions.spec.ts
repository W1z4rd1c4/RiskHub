import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { resolve } from 'node:path';
import { test, expect, type Browser, type BrowserContext, type Page } from '@playwright/test';
import {
    NativeEgressLog,
    latestBearer,
    nativeAuthConfigSchema,
    nativeEnroll,
    nativeHandoffSchema,
    nativeLogin,
    throttleNativeLogin,
    writeNativeEgressEvidence,
} from './setup/native_browser_helpers';

// Native login, MFA as the policy requires, and old-session revocation after a
// password change, a password reset and administrator action (#208). Run once per
// LOCAL_MFA_POLICY against a fresh fixture; see docs/TESTING.md.
test.use({ trace: 'off', screenshot: 'off', video: 'off' });
test.describe.configure({ mode: 'serial' });
const root = process.env.NATIVE_E2E_ROOT;
const python = process.env.NATIVE_E2E_PYTHON;
test.skip(!root || !python, 'Requires a fresh loopback native fixture and backend Python interpreter');

const adminEmail = 'native-admin@example.com';
const userEmail = 'native-session-user@example.com';
const egress = new NativeEgressLog('native-sessions');
const state = {
    policy: 'required' as 'required' | 'optional',
    adminPassword: 'Session administrator passphrase 41!',
    adminCodes: [] as string[],
    userPassword: 'Session user original passphrase 27!',
    userCodes: [] as string[],
    completed: false,
};
let nextCode = 0;
/** The next unused backup code, or undefined for a password-only account. */
const backup = () => (state.userCodes.length ? state.userCodes[nextCode++] : undefined);

async function context(browser: Browser) {
    return egress.track(await browser.newContext({ baseURL: process.env.FRONTEND_URL }));
}
async function signedIn(browser: Browser, email: string, password: string, code?: string) {
    const session = await context(browser);
    const page = await session.newPage();
    const bearer = latestBearer(page);
    await nativeLogin(page, email, password, code);
    await page.goto('/settings');
    await expect(page.getByTestId('logout-button')).toBeVisible();
    expect(bearer()).not.toBeNull();
    return { session, page, bearer: bearer()! };
}
/** The old bearer is refused and opening a protected page (refresh cookie) returns to sign-in. */
async function expectSessionEnded(page: Page, bearer: string) {
    const me = await page.request.get('/api/v1/auth/me', { headers: { Authorization: bearer } });
    expect(me.status()).toBe(401);
    await page.goto('/settings');
    await expect(page).toHaveURL(/\/login/);
    await expect(page.getByLabel(/^password/i)).toBeVisible();
}
function mailLink(email: string, kind: 'invitation' | 'reset', output: string) {
    execFileSync(python!, [resolve(__dirname, 'setup/native_mail_handoff.py'), '--root', root!,
        '--email', email, '--output-name', output, '--kind', kind], { stdio: 'pipe' });
    return nativeHandoffSchema.parse(JSON.parse(readFileSync(resolve(root!, 'handoff', output), 'utf8'))).credential;
}
async function closeAll(...contexts: BrowserContext[]) {
    for (const item of contexts) await item.close();
}

test.afterAll(() => {
    writeNativeEgressEvidence(egress, state.policy, state.completed);
});

test('login and MFA enrolment follow the deployment policy', async ({ browser, request }) => {
    test.setTimeout(150_000);
    const config = nativeAuthConfigSchema.parse(await (await request.get('/api/v1/auth/config')).json());
    expect(config.identity?.mode).toBe('native');
    state.policy = config.local_mfa_policy ?? 'required';
    const required = state.policy === 'required';
    const admin = await context(browser);
    const page = await admin.newPage();
    const handoff = nativeHandoffSchema.parse(JSON.parse(readFileSync(resolve(root!, 'handoff/admin.json'), 'utf8')));
    state.adminCodes = await nativeEnroll(page, handoff.credential, state.adminPassword, required);
    expect(state.adminCodes).toHaveLength(required ? 10 : 0);

    // A correct password alone is a partial challenge under required policy, never a session.
    await throttleNativeLogin();
    await page.goto('/login');
    await page.getByLabel(/^email/i).fill(adminEmail);
    await page.getByLabel(/^password/i).fill(state.adminPassword);
    await page.getByRole('button', { name: /^sign in$/i }).click();
    if (required) {
        await expect(page.getByLabel(/verification method/i)).toBeVisible();
        expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401);
        await page.getByLabel(/verification method/i).selectOption('recovery_code');
        await page.getByLabel(/^backup code/i).fill(state.adminCodes[0]);
        await page.getByRole('button', { name: /^verify$/i }).click();
    } else {
        await expect(page.getByLabel(/verification method/i)).toHaveCount(0);
    }
    await expect(page.getByTestId('logout-button')).toBeVisible();

    // Administration: invite the session user and redeem the invitation as the recipient.
    await page.goto('/users');
    await page.getByRole('button', { name: /add user/i }).click();
    await page.getByLabel(/full name/i).fill('Native session user');
    await page.getByLabel(/^email/i).fill(userEmail);
    await page.getByRole('button', { name: /create account/i }).click();
    await expect(page.getByText(/Account created/)).toBeVisible();
    const recipient = await context(browser);
    state.userCodes = await nativeEnroll(await recipient.newPage(), mailLink(userEmail, 'invitation', 'session-user.json'),
        state.userPassword, required);
    const user = await signedIn(browser, userEmail, state.userPassword, backup());
    // Under optional policy the recipient signed in without any factor prompt.
    expect(state.userCodes.length > 0).toBe(required);
    await closeAll(admin, recipient, user.session);
});

test('a password change ends every other session of the account', async ({ browser }) => {
    test.setTimeout(150_000);
    const other = await signedIn(browser, userEmail, state.userPassword, backup());
    const changer = await signedIn(browser, userEmail, state.userPassword, backup());
    const nextPassword = 'Session user changed passphrase 64!';
    await changer.page.goto('/settings');
    await changer.page.getByRole('link', { name: /account security/i }).click();
    await changer.page.getByLabel(/new password/i).fill(nextPassword);
    await changer.page.getByLabel(/^password/i).fill(state.userPassword);
    const code = backup();
    if (code) {
        await changer.page.getByLabel(/verification method/i).selectOption('recovery_code');
        await changer.page.getByLabel(/^backup code/i).fill(code);
    }
    await changer.page.getByRole('button', { name: /confirm change/i }).click();
    await expect(changer.page.getByText(/Your security change is complete/)).toBeVisible();
    state.userPassword = nextPassword;
    await expectSessionEnded(other.page, other.bearer);
    await expectSessionEnded(changer.page, changer.bearer);
    // The next test signs in with the changed password; factor checks are limited
    // to ten per account per 15 minutes, so this journey spends no extra code here.
    await closeAll(other.session, changer.session);
});

test('a password reset ends old sessions and keeps the enrolled factor', async ({ browser }) => {
    test.setTimeout(150_000);
    const existing = await signedIn(browser, userEmail, state.userPassword, backup());
    const anonymous = await context(browser);
    const page = await anonymous.newPage();
    await page.goto('/login');
    await expect(page.getByRole('link', { name: /forgot password/i })).toHaveAttribute('href', '/auth/local/reset-password');
    // The form ignores submission until its runtime identity config has loaded.
    const configLoaded = page.waitForResponse((response) => response.url().endsWith('/api/v1/auth/config') && response.ok());
    await page.goto('/auth/local/reset-password');
    await configLoaded;
    await expect(page.getByRole('heading', { name: /reset your password/i })).toBeVisible();
    await page.getByLabel(/^email/i).fill(userEmail);
    await expect(page.getByLabel(/^email/i)).toHaveValue(userEmail);
    await page.getByRole('button', { name: /send reset email/i }).click();
    await expect(page.getByText(/If this address is eligible/)).toBeVisible();
    // The session survives the request itself: only completion revokes it.
    expect((await existing.page.request.get('/api/v1/auth/me', { headers: { Authorization: existing.bearer } })).status()).toBe(200);
    // Open the emailed link as a fresh document: the fragment is captured on load only.
    const link = await anonymous.newPage();
    const linkConfig = link.waitForResponse((response) => response.url().endsWith('/api/v1/auth/config') && response.ok());
    await link.goto(`/auth/local/reset-password#${mailLink(userEmail, 'reset', 'session-reset.json')}`);
    await linkConfig;
    const resetPassword = 'Session user reset passphrase 19!';
    await link.getByLabel(/new password/i).fill(resetPassword);
    await link.getByRole('button', { name: /^continue$/i }).click();
    await expect(link.getByText(/Your password is set/)).toBeVisible();
    state.userPassword = resetPassword;
    await expectSessionEnded(existing.page, existing.bearer);
    // Reset is not factor recovery: an enrolled account is still challenged.
    await throttleNativeLogin();
    await existing.page.getByLabel(/^email/i).fill(userEmail);
    await existing.page.getByLabel(/^password/i).fill(state.userPassword);
    await existing.page.getByRole('button', { name: /^sign in$/i }).click();
    if (state.policy === 'required') {
        await existing.page.getByLabel(/verification method/i).selectOption('recovery_code');
        await existing.page.getByLabel(/^backup code/i).fill(backup()!);
        await existing.page.getByRole('button', { name: /^verify$/i }).click();
    } else {
        await expect(existing.page.getByLabel(/verification method/i)).toHaveCount(0);
    }
    await expect(existing.page.getByTestId('logout-button')).toBeVisible();
    await closeAll(existing.session, anonymous);
});

test('administrator revocation and suspension end the user sessions', async ({ browser }) => {
    test.setTimeout(180_000);
    const user = await signedIn(browser, userEmail, state.userPassword, backup());
    const admin = await signedIn(browser, adminEmail, state.adminPassword, state.adminCodes[1]);
    await admin.page.goto('/admin?tab=sessions');
    const row = admin.page.getByRole('row').filter({ hasText: userEmail });
    await row.getByRole('button', { name: /^revoke$/i }).click();
    const confirm = admin.page.getByRole('alertdialog');
    const revoked = admin.page.waitForResponse((response) => /\/api\/v1\/admin\/sessions\/\d+\/revoke$/.test(response.url()));
    await confirm.getByRole('button', { name: /^revoke$/i }).click();
    expect((await revoked).status()).toBe(200);
    await expect(confirm).toHaveCount(0);
    await expectSessionEnded(user.page, user.bearer);

    const again = await signedIn(browser, userEmail, state.userPassword, backup());
    await admin.page.goto('/users');
    await admin.page.getByRole('row').filter({ hasText: userEmail }).getByRole('button', { name: /account lifecycle/i }).click();
    const dialog = admin.page.getByRole('dialog');
    await expect(dialog.getByRole('button', { name: /refresh account status/i })).toBeEnabled();
    for (const [name, outcome] of [[/suspend account/i, /Account suspended; sessions revoked/], [/resume account/i, /Local suspension removed/]] as const) {
        await dialog.getByRole('button', { name }).click();
        await dialog.getByLabel(/^reason/i).fill('INC-208: verified operator request');
        await dialog.getByRole('button', { name: /confirm account action/i }).click();
        await expect(dialog.getByText(outcome)).toBeVisible();
        if (outcome.source.startsWith('Account suspended')) await expectSessionEnded(again.page, again.bearer);
    }
    await expect(dialog.getByText(/Local suspension removed/)).toBeVisible();
    await closeAll(user.session, admin.session, again.session);
});

test('no browser context contacted Microsoft identity hosts or loaded MSAL', () => {
    expect(egress.requests).toBeGreaterThan(0);
    expect(egress.attempts).toEqual([]);
    state.completed = true;
});
