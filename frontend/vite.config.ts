import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'
import { mkdirSync, rmSync, writeFileSync } from 'node:fs'

const frontendRoot = import.meta.dirname
const devApiTarget = process.env.VITE_DEV_API_TARGET || 'http://localhost:8000'
const loginDependencyGraphPath = path.resolve(frontendRoot, '.cache/login-dependency-graph.json')

function loginDependencyGraph(): Plugin {
  return {
    name: 'riskhub-login-dependency-graph',
    buildStart() {
      rmSync(loginDependencyGraphPath, { force: true })
    },
    generateBundle(_options, bundle) {
      const chunks = Object.values(bundle)
        .filter((entry) => entry.type === 'chunk')
        .map((chunk) => ({
          fileName: chunk.fileName,
          facadeModuleId: chunk.facadeModuleId,
          isEntry: chunk.isEntry,
          imports: chunk.imports,
          dynamicImports: chunk.dynamicImports,
          modules: Object.keys(chunk.modules),
        }));

      mkdirSync(path.dirname(loginDependencyGraphPath), { recursive: true })
      writeFileSync(loginDependencyGraphPath, JSON.stringify({ version: 1, chunks }, null, 2))
    },
  };
}

const PUBLIC_SRC_MODULE_RE = new RegExp(
  '/src/(?:'
  + 'components/ErrorBoundary\\.tsx'
  + '|components/layout/(?:AuthFrame|BrandWordmark|Breadcrumbs|LanguageSwitch|PageHeader)\\.tsx'
  + '|components/ui/(?:BackButton|button|card|field|inline-message|input|label|native-select|segmented-control|state|toast)\\.tsx'
  + '|contexts/(?:AuthActionsContext|AuthContext|FeedbackContext|LanguageContext|PreferencesContext|SessionContext|ThemeContext)\\.tsx'
  + '|contexts/auth/[^/]+\\.ts'
  + '|hooks/(?:useLatestPreferenceSync|usePageTitle)\\.ts'
  + '|i18n/(?:errorMessageKey|formatters|hooks|index)\\.ts'
  + '|lib/(?:tones|utils)\\.ts'
  + '|pages/native/useNativeAction\\.ts'
  + '|services/(?:apiClient|authApi|authConfig|authRedirect|authRequest|capabilityFlags|logger|nativeAuthApi|preferencesApi)\\.ts'
  + '|services/api/(?!schemas/(?!auth\\.ts$|nativeAuth\\.ts$|entities/preferences\\.ts$)).+\\.ts'
  + '|services/session/[^/]+\\.ts'
  + '|utils/userSettingsStorage\\.ts'
  + ')$',
);

const PUBLIC_LUCIDE_ICON_RE = /node_modules\/lucide-react\/dist\/esm\/(?:createLucideIcon|defaultAttributes|Icon|context|shared\/|icons\/(?:alert-circle|alert-triangle|arrow-left|arrow-right|check-circle-2|chevron-down|chevron-right|circle-check|circle-check-big|circle-exclamation-point|clock-3|inbox|info|key-round|loader-2|loader-circle|lock|refresh-cw|search-x|shield-check|shield-question|shield-question-mark|shield-x|sparkles|triangle-exclamation-point|x)\.(?:js|mjs))/;

const ISOLATED_PROTECTED_LAZY_RE = /\/src\/(?:components\/(?:ui\/ChartFrame|dashboard\/|documentation\/|history\/|kris\/KRIDetailHistoryTab|settings\/DocumentationSettings|risks\/RiskDetail(?:KriHistory|Questionnaires)Tab)|hooks\/useChartTheme|pages\/(?:dashboard\/DashboardOverviewContent|users\/NativeUserLifecyclePanel)|services\/entraAuth)/;

const LAZY_I18N_NAMESPACES = [
  'admin',
  'dashboard',
  'risks',
  'controls',
  'kris',
  'approvals',
  'settings',
  'vendors',
  'processes',
  'assets',
  'threats',
  'ictRegisterDq',
  'ictRegisterCommittee',
  'issues',
  'evidence',
] as const;

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), loginDependencyGraph()],
  resolve: {
    alias: {
      "@": path.resolve(frontendRoot, "./src"),
    },
  },
  build: {
    manifest: true,
    rolldownOptions: {
      preserveEntrySignatures: 'allow-extension',
      input: {
        main: path.resolve(frontendRoot, 'index.html'),
        prodLoginPreview: path.resolve(frontendRoot, 'prod-login-preview.html'),
      },
      output: {
        strictExecutionOrder: true,
        codeSplitting: {
          includeDependenciesRecursively: false,
          groups: [
            // Isolated heavy lazy features (never bundled into /login or unrelated routes).
            {
              name: 'msal-entra',
              test: /node_modules\/@azure\/msal-(?:browser|common)\/|\/src\/services\/entraAuth\.ts$/,
              priority: 100,
            },
            {
              name: 'vendor-charts',
              test: /node_modules\/(?:recharts|d3-[^/]+|victory-vendor|decimal\.js-light|eventemitter3|react-smooth|internmap|recharts-scale|lodash|es-toolkit|@reduxjs\/toolkit|react-redux|redux|redux-thunk|immer|reselect|tiny-invariant|use-sync-external-store)\/|\/src\/components\/ui\/ChartFrame\.tsx$|\/src\/components\/dashboard\/chartTooltip\.ts$|\/src\/hooks\/useChartTheme\.ts$/,
              priority: 95,
            },
            {
              name: 'vendor-markdown',
              test: /node_modules\/(?:react-markdown|remark-[^/]+|rehype-[^/]+|unified|mdast-[^/]+|hast-[^/]+|micromark[^/]*|vfile[^/]*|unist-[^/]+|property-information|comma-separated-tokens|space-separated-tokens|decode-named-character-reference|character-entities[^/]*|bail|trough|is-plain-obj|devlop|ccount|markdown-table|longest-streak|escape-string-regexp|trim-lines|estree-[^/]+|html-url-attributes|zwitch|inline-style-parser|style-to-js|style-to-object|parse-entities|stringify-entities|is-alphabetical|is-alphanumerical|is-decimal|is-hexadecimal|@ungap\/structured-clone|extend)\//,
              priority: 95,
            },
            // Per-language locale chunks: tiny boot namespaces for /login, shell chunk for
            // ProtectedApplication, and per-domain namespace chunks loaded on demand per route.
            ...(['en', 'cs'] as const).flatMap((lang) => [
              {
                name: `i18n-${lang}-boot`,
                test: new RegExp(`/src/i18n/locales/${lang}/(?:common|auth|errorKeys)\\.json$`),
                priority: 90,
              },
              {
                name: `i18n-${lang}-shell`,
                test: new RegExp(`/src/i18n/locales/${lang}/(?:navigation|layout|notifications)\\.json$`),
                priority: 89,
              },
              ...LAZY_I18N_NAMESPACES.map((ns) => ({
                name: `i18n-${lang}-${ns}`,
                test: new RegExp(`/src/i18n/locales/${lang}/${ns}\\.json$`),
                priority: 88,
              })),
            ]),
            // Core runtime vendors shared with public routes.
            {
              name: 'vendor-react',
              test: /node_modules\/(?:react|react-dom|scheduler|react-router|react-router-dom|react-is)\//,
              priority: 80,
            },
            {
              name: 'vendor-i18n',
              test: /node_modules\/(?:i18next|react-i18next|i18next-browser-languagedetector)\//,
              priority: 79,
            },
            // Protected-only heavy vendors (strictly outside /login).
            {
              name: 'vendor-query',
              test: /node_modules\/@tanstack\//,
              priority: 75,
            },
            {
              name: 'vendor-motion',
              test: /node_modules\/(?:framer-motion|motion-dom|motion-utils)\//,
              priority: 75,
            },
            {
              name: 'vendor-zod',
              test: /node_modules\/zod\//,
              priority: 75,
            },
            // Radix UI: keep toast/label primitives used by public routes separate from Select/Popover.
            {
              name: 'vendor-radix-app',
              test: /node_modules\/(?:@radix-ui\/react-(?:select|popover|popper|focus-scope|focus-guards|roving-focus|arrow|direction|id|use-previous|use-rect|use-size)|@floating-ui|aria-hidden|react-remove-scroll(?:-bar)?|react-style-singleton|use-callback-ref|use-sidecar|get-nonce|detect-node-es|tslib)\//,
              priority: 72,
            },
            {
              name: 'vendor-ui-core',
              test: (id) => (
                /node_modules\/(?:@radix-ui|clsx|tailwind-merge|class-variance-authority)\//.test(id)
                || PUBLIC_LUCIDE_ICON_RE.test(id)
                || /node_modules\/lucide-react\/dist\/esm\/(?:shared|utils|build)\//.test(id)
              ),
              priority: 70,
            },
            // Consolidate all protected-only lucide icons into a single cacheable chunk.
            {
              name: 'vendor-icons',
              test: /node_modules\/lucide-react\//,
              priority: 65,
            },
            // Public/boot shared app modules (shared by /login and protected shell).
            {
              name: 'app-public',
              test: PUBLIC_SRC_MODULE_RE,
              priority: 60,
            },
            // Shared login/native-auth helpers (strictly public auth flows).
            {
              name: 'auth-shared',
              test: /\/src\/pages\/(?:login\/|native\/(?:NativeFactor|NativeFrame|NativeLoginView)\.tsx?$)/,
              minShareCount: 2,
              priority: 58,
            },
            // Business API schemas and their leaf runtime constants (strictly outside /login).
            {
              name: 'app-schemas',
              test: (id) => (
                !/\/node_modules\//.test(id)
                && (
                  /\/src\/services\/api\/schemas\/(?!auth\.ts$|nativeAuth\.ts$|entities\/preferences\.ts$)/.test(id)
                  || /\/src\/(?:lib\/vendorValues|types\/approval)\.ts$/.test(id)
                )
              ),
              priority: 55,
            },
            // Protected API services (strictly outside /login and entraAuth).
            {
              name: 'app-services',
              test: (id) => (
                !/\/node_modules\//.test(id)
                && /\/src\/services\//.test(id)
                && !PUBLIC_SRC_MODULE_RE.test(id)
                && !ISOLATED_PROTECTED_LAZY_RE.test(id)
              ),
              priority: 50,
            },
            // Shared protected hooks, lib, authz, constants, contexts, and shell-shared primitives.
            // Layered strictly below app-ui, app-forms, app-registers, and ProtectedApplication so
            // static imports form a strict DAG with zero circular chunk cycles.
            {
              name: 'app-shared',
              test: (id) => (
                !/\/node_modules\//.test(id)
                && !PUBLIC_SRC_MODULE_RE.test(id)
                && !ISOLATED_PROTECTED_LAZY_RE.test(id)
                && !/\/src\/(?:hooks\/useDirtyTaskGuard\.tsx|pages\/shared\/RegisterChoiceField\.tsx)$/.test(id)
                && (
                  /\/src\/(?:hooks|lib|authz|constants|config|types|utils|contexts|pages\/shared)\//.test(id)
                  || /\/src\/(?:i18n\/RouteNamespaces\.tsx|components\/ui\/dialog\.tsx|components\/access\/UserAvatar\.tsx|components\/layout\/useRecordReturnFocus\.ts|components\/notifications\/notificationPresentation\.tsx)$/.test(id)
                  || /\/src\/pages\/(?:approvals\/approval(?:Navigation|WorkbenchQuery)\.ts|controls\/controlsPagePresentation\.ts|processes\/processesPagePresentation\.ts|vendors\/vendorDetailPresentation\.ts|risks\/(?:riskRegisterConfig|useRiskTypeLabel)\.ts|departments\/useDepartmentRegisterScope\.ts)$/.test(id)
                )
              ),
              priority: 48,
            },
            // Shared protected core UI (primitives, tables, layout, confirm dialog, quick view).
            {
              name: 'app-ui',
              test: (id) => (
                !/\/node_modules\//.test(id)
                && /\/src\/components\/(?:ui|tables|layout|ConfirmDialog|confirmDialogCopy|RiskQuickViewModal)/.test(id)
                && !PUBLIC_SRC_MODULE_RE.test(id)
                && !ISOLATED_PROTECTED_LAZY_RE.test(id)
              ),
              minShareCount: 2,
              priority: 46,
            },
            // Shared protected entity forms, approvals, linking dialogs, and detail widgets (off Dashboard/Settings).
            {
              name: 'app-forms',
              test: (id) => (
                !/\/node_modules\//.test(id)
                && (
                  /\/src\/components\//.test(id)
                  || /\/src\/(?:hooks\/useDirtyTaskGuard\.tsx|pages\/shared\/RegisterChoiceField\.tsx)$/.test(id)
                )
                && !PUBLIC_SRC_MODULE_RE.test(id)
                && !ISOLATED_PROTECTED_LAZY_RE.test(id)
              ),
              minShareCount: 2,
              priority: 44,
            },
            // Shared domain register and detail helpers (off Dashboard/Settings).
            {
              name: 'app-registers',
              test: (id) => (
                !/\/node_modules\//.test(id)
                && /\/src\/pages\/(?!login\/|native\/|dashboard\/|ictRegisterCommittee\/|shared\/)[^/]+\//.test(id)
                && !PUBLIC_SRC_MODULE_RE.test(id)
                && !ISOLATED_PROTECTED_LAZY_RE.test(id)
              ),
              minShareCount: 2,
              priority: 38,
            },
          ],
        },
      },
    },
    // Diagnostic for any individual chunk; this is not a login-graph budget.
    chunkSizeWarningLimit: 900,
  },
  server: {
    proxy: {
      '/api': {
        target: devApiTarget,
        changeOrigin: true,
      },
    },
  },
})
