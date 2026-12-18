import { defineConfig } from '@playwright/test';
import native from './playwright.native.config';

// Only the isolated Linux bundle runner provisions this fixture. Never include it
// in the demo suite, serve it through Vite or retain recordings of credentials.
export default defineConfig({
    ...native,
    testMatch: '**/native-plugin.trial.ts',
    reporter: 'line',
    timeout: 150_000,
    use: {
        ...native.use,
        baseURL: 'https://127.0.0.1:19455',
        ignoreHTTPSErrors: true,
        serviceWorkers: 'block',
        locale: 'en-US',
    },
});
