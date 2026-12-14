import { defineConfig } from '@playwright/test';
import base from './playwright.config';

// The native harness starts its own Vite server proxied to the fixture API
// (tests/frontend/e2e/setup/native_acceptance.py), so the base demo webServer is
// dropped rather than merged: defineConfig concatenates webServer entries.
const { webServer: _demoWebServer, ...shared } = base;

/** Isolated native fixture: never substitutes demo identities or records credentials. */
export default defineConfig({
    ...shared,
    globalSetup: undefined,
    testMatch: [
        '**/native-account.spec.ts',
        '**/native-admin.spec.ts',
        '**/native-sessions.spec.ts',
        '**/native-policy-transition.spec.ts',
        '**/ux162-principal-session.spec.ts',
        '**/issue161-recoverable-actions.spec.ts',
    ],
    fullyParallel: false,
    retries: 0,
    use: { ...base.use, trace: 'off', video: 'off', screenshot: 'off' },
});
