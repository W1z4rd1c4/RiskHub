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

export default defineConfig({
  root: frontendRoot,
  plugins: [externalTestPackageResolver(), react()],
  test: {
    dir: testRoot,
    deps: {
      moduleDirectories: ['node_modules'],
    },
    globals: true,
    environment: 'jsdom',
    setupFiles: [path.resolve(frontendRoot, 'vitest.setup.ts')],
    include: ['src/**/*.{test,spec}.{ts,tsx}'],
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
