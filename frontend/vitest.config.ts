import path from 'path';

import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';
import type { Plugin } from 'vite';

const frontendRoot = import.meta.dirname;
const testRoot = path.resolve(frontendRoot, '../tests/frontend/unit');
const frontendTestRoot = path.resolve(frontendRoot, '../tests/frontend');
const frontendProbeImporter = path.resolve(frontendRoot, 'src/main.tsx');
const forwardedExternalTestImports = new Set([
  'react',
  'react/jsx-dev-runtime',
  'react/jsx-runtime',
  'react-router-dom',
  '@azure/msal-browser',
  '@tanstack/react-query',
  '@testing-library/react',
  '@testing-library/user-event',
  '@playwright/test',
  'axe-core',
  'eslint',
  '@typescript-eslint/utils',
  'msw',
  'msw/node',
  'react-i18next',
]);

function externalTestPackageResolver(): Plugin {
  return {
    name: 'external-test-package-resolver',
    async resolveId(source: string, importer?: string) {
      if (!importer) {
        return null;
      }
      if (!importer.startsWith(frontendTestRoot)) {
        return null;
      }
      if (!forwardedExternalTestImports.has(source)) {
        return null;
      }

      const resolved = await this.resolve(source, frontendProbeImporter, { skipSelf: true });
      return resolved?.id ?? null;
    },
  };
}

// `.test.ts`/`.spec.ts` files that require jsdom, browser storage, RTL renderHook, or MSW.
// All other `.ts` unit tests run in the lightweight `node` project without jsdom/RTL/MSW.
const domTsTestFiles = [
  'src/components/risk-form/useRiskLookups.test.ts',
  'src/components/risk-form/useRiskOwnerSearch.test.ts',
  'src/components/tables/tableError/tableErrorContract.test.ts',
  'src/e2e/approvalsPage.readiness.test.ts',
  'src/e2e/computedColor.test.ts',
  'src/i18n/initialLocaleLoading.test.ts',
  'src/lib/cssTokens.test.ts',
  'src/lib/severity.test.ts',
  'src/pages/__tests__/AssetsPage.presentation.test.ts',
  'src/pages/__tests__/ProcessesPage.presentation.test.ts',
  'src/pages/__tests__/RisksPage.presentation.test.ts',
  'src/pages/__tests__/ThreatsPage.presentation.test.ts',
  'src/pages/__tests__/VendorContractsSection.presentation.test.ts',
  'src/pages/__tests__/VendorSubOutsourcingSection.presentation.test.ts',
  'src/pages/shared/collectionPageState.test.ts',
  'src/services/__tests__/accessTokenStore.test.ts',
  'src/services/__tests__/api.test.ts',
  'src/services/__tests__/apiClient.401-recovery.test.ts',
  'src/services/__tests__/apiClient.requestBuilder.test.ts',
  'src/services/__tests__/apiClient.sessionOwnership.test.ts',
  'src/services/__tests__/authApi.logout.test.ts',
  'src/services/__tests__/authTimeoutFlow.test.ts',
  'src/services/__tests__/entraAuth.test.ts',
  'src/services/__tests__/kriIssueRegisterExportApi.test.ts',
  'src/services/__tests__/notificationsApi.test.ts',
  'src/services/__tests__/reportApi.test.ts',
  'src/services/__tests__/riskControlRegisterExportApi.test.ts',
  'src/services/__tests__/vendorReportApi.test.ts',
  'src/services/session/__tests__/coordinator.singleFlight.test.ts',
  'src/services/session/__tests__/sessionStorage.merged.test.ts',
  'src/test/labelInName.test.ts',
  'src/test/matchers.test.ts',
  'src/utils/userSettingsStorage.intent.test.ts',
];

export default defineConfig({
  root: frontendRoot,
  plugins: [externalTestPackageResolver(), react()],
  test: {
    dir: testRoot,
    deps: {
      moduleDirectories: ['node_modules'],
    },
    globals: true,
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          pool: 'threads',
          setupFiles: [path.resolve(frontendRoot, 'vitest.setup.node.ts')],
          include: ['src/**/*.{test,spec}.ts'],
          exclude: domTsTestFiles,
        },
      },
      {
        extends: true,
        test: {
          name: 'dom',
          environment: 'jsdom',
          pool: 'vmThreads',
          setupFiles: [path.resolve(frontendRoot, 'vitest.setup.ts')],
          include: ['src/**/*.{test,spec}.tsx', ...domTsTestFiles],
        },
      },
    ],
    coverage: {
      // Count unimported executable source too. Declarations and test support
      // are not shipped behavior; runtime schemas and entrypoints remain in scope.
      include: ['src/**/*.{ts,tsx}'],
      reporter: ['text', 'json', 'json-summary', 'html'],
      exclude: ['src/**/*.d.ts', 'src/test/**', 'src/**/__tests__/**', 'src/**/*.{test,spec}.{ts,tsx}'],
      reportOnFailure: true,
      reportsDirectory: path.resolve(frontendRoot, '../tests/results/frontend/unit/coverage'),
      thresholds: {
        statements: 57,
        branches: 47,
        functions: 47,
        lines: 58,
      },
    },
  },
  resolve: {
    alias: {
      '@': path.resolve(frontendRoot, 'src'),
      '@test': path.resolve(frontendRoot, '../tests/frontend/unit/src/test'),
    },
  },
  server: {
    fs: {
      allow: [frontendRoot, testRoot],
    },
  },
});
