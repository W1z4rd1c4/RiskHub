/**
 * Authentication fixtures for E2E tests
 * Provides pre-authenticated test contexts for different roles
 */
import type { Browser, Page } from '@playwright/test';
import { test as base } from '@playwright/test';
import { seedAuthenticatedPage } from '../helpers/auth-session';
import { DEMO_ACCOUNTS } from '../helpers/login';

async function withAuthenticatedRolePage(
    browser: Browser,
    accountName: string,
    baseURL: string | undefined,
    use: (page: Page) => Promise<void>,
): Promise<void> {
    const context = await browser.newContext();
    try {
        const page = await context.newPage();
        await seedAuthenticatedPage(page, accountName, { baseURL });
        await use(page);
    } finally {
        await context.close();
    }
}

// Extend the base test with authenticated fixtures
export const test = base.extend<{
    // Privileged role fixtures (GLOBAL scope)
    croPage: Page;
    riskManagerPage: Page;
    cisoPage: Page;
    compliancePage: Page;

    // Department role fixtures (DEPARTMENT scope)
    deptHeadPage: Page;
    employeePage: Page;

    // Admin fixture (Platform only)
    adminPage: Page;

    // Generic authenticated page
    authenticatedPage: Page;
}>({
    // CRO - Chief Risk Officer (GLOBAL scope, Risk Hub access)
    croPage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.CRO, baseURL, use);
    },

    // Risk Manager (GLOBAL scope)
    riskManagerPage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.RISK_MANAGER, baseURL, use);
    },

    // CISO (GLOBAL scope, least-privilege Threat stewardship)
    cisoPage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.CISO, baseURL, use);
    },

    // Compliance (GLOBAL scope) - Use Risk Manager as proxy since no dedicated Compliance user
    compliancePage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.RISK_MANAGER, baseURL, use);
    },

    // Department Head (DEPARTMENT scope - Operations)
    deptHeadPage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.DEPT_HEAD_OPERATIONS, baseURL, use);
    },

    // Employee (DEPARTMENT scope - Operations)
    employeePage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.EMPLOYEE_OPERATIONS, baseURL, use);
    },

    // System Admin (Platform only - no business data)
    adminPage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.ADMIN, baseURL, use);
    },

    // Generic authenticated page (defaults to Risk Manager)
    authenticatedPage: async ({ browser, baseURL }, use) => {
        await withAuthenticatedRolePage(browser, DEMO_ACCOUNTS.RISK_MANAGER, baseURL, use);
    },
});

export { expect } from '@playwright/test';

// Re-export demo accounts for convenience
export { DEMO_ACCOUNTS } from '../helpers/login';
