# RiskHub Testing Guide

> **Version**: 1.15
> **Last Updated**: 2026-12-15
> **Audience**: Engineering, QA
> **Source of Truth**: `tests/backend/pytest/`, `backend/pytest.ini`, `frontend/package.json`, `frontend/playwright.config.ts`, `tests/frontend/contracts/dora-e2e-requirements.json`

This guide defines the current testing matrix for backend, frontend unit tests, frontend E2E, and docs-related verification.

## Testing Matrix

| Surface | Command | Purpose |
|---|---|---|
| Native identity MFA policies | `cd backend && pytest ../tests/backend/pytest/test_local_identity.py ../tests/backend/pytest/test_local_identity_postgres.py -q` | Required/optional login, admin-created accounts, password changes/reset, optional MFA enrollment and policy enforcement. Run with a disposable `TEST_DATABASE_URL` for authoritative reset/refresh concurrency coverage under both policies. |
| Backend RBAC/authz sweep | `cd . && PYTHONPATH=backend pytest tests/backend/pytest/test_activity_log.py tests/backend/pytest/test_orphaned_items_scan_and_stats.py tests/backend/pytest/test_executions.py tests/backend/pytest/api/v1/test_issues_rbac_api.py tests/backend/pytest/api/v1/test_dashboard_issue_metrics.py tests/backend/pytest/api/v1/test_reports_issues.py tests/backend/pytest/test_seed_rbac_parity.py -q` | Focused admin-boundary, RBAC, and seed-contract regression pack |
| Authorization capability contract | `cd . && python3 scripts/security/validate_authz_capability_contract.py` | Enforces `docs/security/authorization-capability-contract.md` + JSON shape and requires authz-sensitive diffs to update the contract |
| ICT Register DQ bounded-read contract | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_ict_register_dq.py ../tests/backend/pytest/test_rate_limit_components.py ../tests/backend/pytest/test_rate_limit_redis_resilience.py` | Global DQ counts with bounded viewer previews, paginated viewer-scoped detail, revision-aware single-flight evaluation, and the shared 30/min DQ endpoint-family bucket |
| Backend targeted | `cd backend && venv/bin/pytest ../tests/backend/pytest/test_admin_docs.py -q` | Docs endpoint behavior and locale fallback |
| Backend reliability targeted | `cd backend && pytest -q ../tests/backend/pytest/test_scheduler_runtime.py ../tests/backend/pytest/test_outbox_approval_flow.py ../tests/backend/pytest/test_aggregate_overviews.py ../tests/backend/pytest/test_orphaned_items_scan_and_stats.py` | Scheduler ownership, outbox fatal-vs-retry policy, SQLite single-worker guard, aggregate overview endpoints, and governance overview |
| Backend KRI history/value workflow | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_kris_history_listing_api.py ../tests/backend/pytest/test_kris_history_corrections_api.py ../tests/backend/pytest/test_kris_value_submission_api.py ../tests/backend/pytest/test_kris_submission_rbac_api.py ../tests/backend/pytest/test_kris_rbac.py ../tests/backend/pytest/test_approvals.py` | KRI read policy, value submission, duplicate-period protection, correction policy, and stale approval handling |
| Backend questionnaire workflow | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/api/v1/test_risk_questionnaires.py ../tests/backend/pytest/api/v1/test_risk_questionnaire_review_flow.py ../tests/backend/pytest/api/v1/test_risk_questionnaires_notifications.py ../tests/backend/pytest/api/v1/test_riskhub_questionnaires.py` | Questionnaire visibility, capabilities, batch send, one-open invariant, clarification, and reminder dedupe |
| Backend issue workflow/deadline | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/api/v1/test_issue_workflow.py ../tests/backend/pytest/api/v1/test_issues_crud_api.py ../tests/backend/pytest/api/v1/test_issues_rbac_api.py ../tests/backend/pytest/test_issue_deadline_service.py` | Remediation completion invariant, close validation, exception revoke/expiry, RBAC, CRUD surfaces, and link-backed source provenance |
| Backend deadline/notification scheduler | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_deadline_notifications.py ../tests/backend/pytest/test_kri_deadline_service.py ../tests/backend/pytest/test_issue_deadline_service.py ../tests/backend/pytest/api/v1/test_risk_questionnaires_notifications.py ../tests/backend/pytest/test_scheduler_runtime.py` | Shared deadline dedupe, KRI period/state-aware reminders, issue exception suppression, questionnaire reminder dedupe, and scheduler run semantics |
| Backend report export scope/as-of | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_reports_rbac.py ../tests/backend/pytest/api/v1/test_reports_audit.py ../tests/backend/pytest/api/v1/test_reports_export_pipeline.py ../tests/backend/pytest/api/v1/test_reports_issues.py ../tests/backend/pytest/test_vendor_reports.py` | Post-replay department filtering, strict explicit department filters, audit linked-risk visibility, vendor evidence exports, and legacy export behavior |
| Backend vendor governance/reports | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_vendors.py ../tests/backend/pytest/test_vendor_reports.py ../tests/backend/pytest/test_vendor_links.py` | Vendor visibility, owner exceptions, strict department report filters, lifecycle actions, and link behavior |
| Backend Vendor shared register | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_vendor_register_framework.py ../tests/backend/pytest/test_vendors.py ../tests/backend/pytest/test_ict_register_vendor_sub_outsourcing.py` | Complete server-side Vendor filter/search algebra, permission-scoped facets/lookups and By Risk multi-membership, record-owner redaction, active Sub-outsourcing semantics, and localized unpaged standard export |
| Backend CISO/Threat stewardship and shared register | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_ict_register_ciso_stewardship.py ../tests/backend/pytest/test_ict_register_threats.py ../tests/backend/pytest/test_threat_register_framework.py` | Exact CISO least privilege, active-CISO assignment, safe projection, orphan handling, canonical categories, shared filters/facets/lookups, active-CISO ordinary Steward discovery with selected historical-label recovery, readable-Risk multi-membership without scope leakage, localized unpaged export, lifecycle, and links |
| Backend Process ownership/import | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_ict_register_process_ownership.py ../tests/backend/pytest/test_process_schema_contract.py ../tests/backend/pytest/test_ict_register_process_import_and_seed.py ../tests/backend/pytest/migrations/test_process_ownership_migration.py` | Required active Process Owner/Owning Department relationships, cross-Department scope, safe projections, orphan preservation, canonical codes, exact importer resolution/findings, deterministic seed IDs, and ADR-010 migration behavior |
| Backend governed Process mutations | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_governed_mutation_models.py ../tests/backend/pytest/test_governed_mutation_audit.py ../tests/backend/pytest/test_governed_mutation_outbox.py ../tests/backend/pytest/test_notification_preferences.py ../tests/backend/pytest/test_notification_service.py` | ADR-016 immutable proposal/impact-lock contracts, safe audit adapters, typed transactional-outbox routing, and both default-on semantic notification preferences |
| Backend governed Process extended/relationship (SQLite) | `cd backend && ./venv/bin/pytest -q -m "not postgres" ../tests/backend/pytest/test_governed_process_extended.py ../tests/backend/pytest/test_governed_process_relationships.py` | Fast behavioral contract for protected create/archive/relationship intake and resolution, malformed-envelope expiry, queue/privacy projections, safe relationship audits, and lock release on the default SQLite harness |
| Backend governed Process extended/relationship (Postgres) | `cd backend && TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test ./venv/bin/pytest -q -m postgres ../tests/backend/pytest/test_governed_process_extended.py ../tests/backend/pytest/test_governed_process_relationships.py` | Authoritative row/advisory-lock ordering, concurrent create/link/authority-change serialization, atomic primary swaps, and reference-drift rollback against the dedicated Postgres test database |
| Backend Asset responsibility/import | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_ict_register_asset_ownership.py ../tests/backend/pytest/test_asset_schema_contract.py ../tests/backend/pytest/test_ict_register_asset_import_and_seed.py ../tests/backend/pytest/migrations/test_asset_ownership_migration.py` | Required active Business Owner/ICT Owner/Owning Department relationships, same-user and cross-Department assignment, record-specific read/update without archive, role-specific orphan preservation, atomic Governance reassignment, safe projections, and canonical codes/import mappings |
| Backend governed Asset mutations | `cd backend && ./venv/bin/pytest -q -m "not postgres" ../tests/backend/pytest/test_governed_asset_mutations.py ../tests/backend/pytest/test_governed_mutation_outbox.py ../tests/backend/pytest/test_notifications.py ../tests/backend/pytest/test_ict_register_asset_ownership.py` | Protected Asset create/edit/archive and relationship intake/resolution, immutable proposal identity, queue/privacy projections, notifications, pending locks, and approved-truth preservation on the default SQLite harness |
| Backend governed Asset migration rehearsal (Postgres) | `cd backend && TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test ./venv/bin/pytest -q -m postgres ../tests/backend/pytest/migrations/test_governed_asset_migration_rehearsal.py` | ADR-010 forward-upgrade, rollback, and replay rehearsal for governed Asset schema changes against the dedicated Postgres test database |
| Backend governed Vendor mutations | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_governed_vendor_mutations.py ../tests/backend/pytest/test_governed_vendor_cascade.py` | Protected Vendor/Contract/Sub-outsourcing/link intake and resolution, immutable approved truth, pending locks, safe projections, notifications, and Process/Asset-to-Vendor Composite impact |
| Backend governed Vendor migration rehearsal (Postgres) | `cd backend && TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test ./venv/bin/pytest -q -m postgres ../tests/backend/pytest/migrations/test_governed_vendor_migration_rehearsal.py` | ADR-010 forward upgrade, rollback, and replay rehearsal for Vendor approval resource/version/schema changes |
| Backend control execution/linking | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_executions.py ../tests/backend/pytest/test_controls.py ../tests/backend/pytest/test_cross_department_access.py` | Control execution creation, inactive/archived-control conflicts, deterministic execution ordering, linked-risk filtering, ownership exceptions, and control-risk linking |
| Backend access/Risk Hub config | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_access_management.py ../tests/backend/pytest/test_users.py ../tests/backend/pytest/test_riskhub_roles.py ../tests/backend/pytest/test_riskhub_departments.py ../tests/backend/pytest/test_riskhub_risk_types.py ../tests/backend/pytest/test_admin_sessions.py` | Access split policy, Risk Hub collection and row capability metadata, inactive config edit guards, admin session workflow, atomic role permission replacement, department manager validation, and delete blockers |
| Backend SSO/auth session boundary | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_admin_sessions.py ../tests/backend/pytest/test_sso_token_service.py ../tests/backend/pytest/test_sso_exchange.py ../tests/backend/pytest/test_auth_refresh.py ../tests/backend/pytest/test_auth_config_endpoint.py` | Admin session revocation, token-version invalidation, SSO challenge/exchange, verifier cache-key separation, outbound guard coverage, and refresh-token contracts |
| Backend orphan governance | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_admin_orphans.py ../tests/backend/pytest/test_orphaned_items_scan_and_stats.py ../tests/backend/pytest/test_user_deactivation_orphans.py` | Orphan scan/stats/read scope, capability metadata, stale resolution conflicts, and admin batch fix parity |
| Backend dashboard committee/quarterly | `cd backend && ./venv/bin/pytest -q ../tests/backend/pytest/test_dashboard.py ../tests/backend/pytest/test_dashboard_committee_vendor_metrics.py ../tests/backend/pytest/test_admin_snapshots.py` | Quarter validation, scoped snapshots, missing snapshot metadata, and admin snapshot capture |
| Backend install contract | `cd backend && pytest -q ../tests/backend/pytest/test_install_script_contracts.py ../tests/backend/pytest/test_startup_script_contracts.py` | Public `scripts/install.sh` and startup wrapper contract, including the Python-backed lifecycle control plane |
| Backend broad | `make -f scripts/Makefile test` | Full backend regression excluding the `benchmark` marker |
| Backend fast (SQLite) | `make -f scripts/Makefile test-fast` | Fast backend regression on the default SQLite harness |
| Backend PR CI (SQLite) | `cd backend && pytest -m "not postgres and not benchmark" -q` | Blocking PR lane for broad backend regression on the default fast harness |
| Backend lint (maintainer lane) | `make -f scripts/Makefile lint-backend` | Maintainer-focused Ruff plus suppression budget visibility; not part of the protected PR path in Phase 253 |
| Backend Postgres marker | `cd backend && TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test pytest -m postgres -v` | Postgres-sensitive behavior against a dedicated test database |
| RiskHub private plugin | `cd backend && python -m pytest -q --no-cov ../tests/backend/pytest/test_mcp*.py` | Run on SQLite and with the dedicated PostgreSQL `TEST_DATABASE_URL`. The blocking PostgreSQL marker job includes the independent refresh, revocation, redelivery, double submission and download races. See [managed-client evidence](security/mcp-parity.md) before release. |
| Backend PR CI (Postgres) | `TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_test@localhost:5432/riskhub_test make -f scripts/Makefile test-postgres-ci` | Blocking PR lane for Postgres marker coverage plus the broader DB-sensitive regression contract |
| Backend Redis integration marker | `cd backend && pytest -m redis_integration -q` | Redis fault-injection resilience checks (Docker-backed) |
| Frontend unit | `cd frontend && npm run test:run` | Component and integration tests; PR-blocking in CI |
| Frontend #179 creation access unit contract | `cd frontend && npm run test:run -- --maxWorkers=1 ../tests/frontend/unit/src/pages/__tests__/useCreateCapabilityGate.test.tsx ../tests/frontend/unit/src/pages/__tests__/RiskNewPage.access-check.test.tsx ../tests/frontend/unit/src/pages/__tests__/DirectFormCapabilityGates.test.tsx ../tests/frontend/unit/src/pages/__tests__/RiskForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/ControlForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/KRIForms.vendor-context.test.tsx ../tests/frontend/unit/src/services/__tests__/apiClient.401-recovery.test.ts` | All seven shared creation consumers, three linked-vendor paths, explicit capability admission, safe 401/403/404 behavior, network/500 failures, failed-only retry, overlap prevention, composed-state precedence, intended-route retention and obsolete-response suppression. Observed 65/65 passing. |
| Frontend #179 creation access browser contract | `cd frontend && npx playwright test -c playwright.access-check.config.ts --workers=1 --retries=0` | `tests/frontend/e2e/creation-access-check.spec.ts` mounts the real New Risk route with production API validation and intercepted responses; no backend is needed. Fourteen passing scenarios cover independent capability/vendor failure-to-success retries, pending admission locks, keyboard Retry, non-leaky denial, and EN/CS × Light/RiskHub/Dark × 1024/1440px contrast/accessibility. The spec also runs in the normal CI browser suite; this fixture-backed evidence does not certify all live routes. |
| Frontend #158 collection identity/detail unit contract | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/pages/shared/collectionPageState.test.ts ../tests/frontend/unit/src/pages/shared/eightRegisterCollectionIdentity.test.tsx ../tests/frontend/unit/src/pages/shared/eightRegisterUrlHistory.test.tsx ../tests/frontend/unit/src/pages/detail/useDetailQuery.test.tsx ../tests/frontend/unit/src/pages/detail/useDetailQueryMigration.test.tsx` | Query-keyed same-query stale retention, different-query masking/reset, A-to-B-to-A and late-response fencing across all eight registers, plus generic non-leaky detail 403/404 classification and cache clearing, protected no-retry behavior, and Back-only invalid-ID recovery |
| Frontend #158 truthful request-outcome unit contract | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/pages/__tests__/NotificationsPage.test.tsx ../tests/frontend/unit/src/components/notifications/__tests__/NotificationBell.test.tsx ../tests/frontend/unit/src/pages/__tests__/ApprovalsPage.questionnaire-outcomes.test.tsx ../tests/frontend/unit/src/pages/__tests__/ActivityLogPage.test.tsx ../tests/frontend/unit/src/pages/__tests__/AuditTrailPage.execution-status.test.tsx ../tests/frontend/unit/src/components/__tests__/ExecutionHistory.test.tsx ../tests/frontend/unit/src/components/vendors/VendorLinkedEntitiesTab.test.tsx` | Initial failure, same-query stale retry, cross-query non-reuse, protected 403 clearing, mutation/query races, and error recovery for the checkpoint-4 collection/request surfaces |
| Frontend #158 browser evidence (desktop PASS) | `cd frontend && npx playwright test -c playwright.config.ts --project=ci --workers=1 --retries=0 ../tests/frontend/e2e/ux158-truthful-outcomes.spec.ts && npx playwright test -c playwright.config.ts --project=ci --workers=1 --retries=0 ../tests/frontend/e2e/eight-register-parity.spec.ts ../tests/frontend/e2e/dialog-render-sites.spec.ts && npx playwright test -c playwright.config.ts --project=ci --workers=1 --retries=0 ../tests/frontend/e2e/accessibility-smoke.spec.ts ../tests/frontend/e2e/dora-ux-stateful-a11y.spec.ts ../tests/frontend/e2e/dialog-render-sites.spec.ts ../tests/frontend/e2e/theme-contrast-matrix.spec.ts && npm run e2e:a11y:results -- ../tests/results/frontend/playwright/test-results/results.json` | Observed with Node 24 on desktop: truthful outcomes 6/6 PASS (52.2s); expanded eight-register parity plus dialog render sites 72/72 PASS (2.9m); canonical four-spec accessibility gate 81/81 PASS (10.3m), followed by result-validator PASS. The parity spec now has 16 cases, including all eight register row-to-detail-to-visible-Back working-set restorations. This is bounded browser evidence, not ticket closure, release readiness, or broader strict-Axe sign-off |
| Frontend KRI restore outcomes | `cd frontend && npm run test:run -- KriRestoreOutcomes KriDetailRouteOwnership KriDetailHistoryOutcomes KRIDetailPage --maxWorkers=1` | One in-flight restore, authoritative response, definite/unknown outcomes, authorized read retry, capability denial, session changes, and delayed record results |
| Browser KRI restore feedback | `cd frontend && npx playwright test -c playwright.config.ts kri-restore-outcomes --project=ci --workers=1` | Real detail page and HTTP boundary; English/Czech pending/rejection/unknown/read-recovery/success in all three themes, rendered contrast and axe |
| Frontend KRI filter regression | `cd frontend && npm run test:run -- src/pages/__tests__/KRIsPage.monitoring-status.test.tsx` | Route-backed `/kris` monitoring/timeliness filters, rapid-click loading safety, and grouped-view parity |
| Frontend vendor grouped-view regression | `cd frontend && npm run test:run -- src/pages/__tests__/VendorsPage.grouped-views.test.tsx` | `/vendors` grouped tabs, `By Risk` permission gating, overlapping risk-group membership, and `Unlinked Risk` fallback |
| Frontend Vendor shared register | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/pages/vendors/__tests__/VendorRegisterFilterBar.test.tsx ../tests/frontend/unit/src/pages/vendors/__tests__/useVendorsPageState.sharedState.test.tsx ../tests/frontend/unit/src/pages/vendors/__tests__/vendorRegisterConfig.test.ts ../tests/frontend/unit/src/services/vendorApi.collection.test.ts` | Six views, URL-backed search/filter/group/sort state, complete filter controls, lifecycle, collection concurrency and denial clearing, safe lookups, capabilities, and standard-export query construction |
| Frontend vendor governance/report regressions | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/components/__tests__/VendorForm.test.tsx ../tests/frontend/unit/src/components/__tests__/VendorForm.payloads.test.ts ../tests/frontend/unit/src/pages/__tests__/VendorsPage.grouped-views.test.tsx ../tests/frontend/unit/src/pages/__tests__/VendorDetailPage.presentation.test.ts ../tests/frontend/unit/src/services/__tests__/vendorReportApi.test.ts` | Vendor form payloads, capability-driven detail/list actions, grouped views, and report department filter requests |
| Frontend control execution/detail regressions | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/components/__tests__/ExecutionHistory.test.tsx ../tests/frontend/unit/src/pages/__tests__/ControlDetailPage.execution-status.test.tsx ../tests/frontend/unit/src/pages/__tests__/ControlDetailPage.issue-entry.test.tsx ../tests/frontend/unit/src/pages/__tests__/ControlsPage.presentation.test.ts` | Execution history rendering, retryable load errors, execution-specific issue entry, control detail monitoring, and capability-aware action visibility |
| Frontend access/Risk Hub capability regressions | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/components/access/AccessEditModal.test.tsx ../tests/frontend/unit/src/pages/__tests__/UsersPage.sso-cta.test.tsx` | Access modal backend capability precedence and Users page SSO/access visibility |
| Frontend SSO/admin session UI | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/pages/__tests__/SsoCallbackPage.test.tsx ../tests/frontend/unit/src/pages/__tests__/UserNewPage.sso.test.tsx ../tests/frontend/unit/src/pages/__tests__/UsersPage.sso-cta.test.tsx ../tests/frontend/unit/src/pages/admin-console/__tests__/AdminConsoleOpsPanels.sessions.test.tsx` | SSO callback denied/unavailable handling, directory CTA visibility, admin session names/emails, and revoke-error refresh behavior |
| Dashboard Overview export ownership | `cd frontend && npm run test:run -- DashboardPage && npm run test:e2e -- dashboard-export-ownership.spec.ts --project=ci` | View/capability gating, cold/reloaded/warm/history navigation, captured normalized filters and delayed failure/retry; browser network fixtures exercise the real app/download path and EN/CS accessibility in all three themes at 1024/1440px |
| Frontend reliability targeted | `cd frontend && npm run test:run -- src/components/layout/__tests__/SidebarPolling.test.tsx src/components/notifications/__tests__/NotificationBell.test.tsx src/hooks/__tests__/useAdaptivePollingQuery.test.tsx src/pages/__tests__/DashboardPage.overview.test.tsx src/pages/__tests__/GovernancePage.overview.test.tsx src/pages/admin-console/__tests__/AdminConsoleOpsPanels.outbox.test.tsx src/services/__tests__/accessTokenStore.test.ts src/services/__tests__/sessionManager.test.ts src/services/__tests__/apiClient.401-recovery.test.ts src/services/__tests__/authTimeoutFlow.test.ts src/contexts/__tests__/AuthLogoutFlow.test.tsx src/contexts/__tests__/AuthBootstrapRouteGuard.test.tsx src/contexts/__tests__/AuthSessionAuthority.test.tsx` | Aggregate polling, admin outbox panel, and canonical auth/session regression pack under `frontend/src/services/session/**` |
| Frontend orphan governance | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/components/governance/OrphanedItemsTable.test.tsx ../tests/frontend/unit/src/pages/__tests__/GovernancePage.overview.test.tsx` | Governance overview loading and backend capability-driven orphan resolve action visibility |
| Frontend Asset responsibility | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/pages/assets ../tests/frontend/unit/src/pages/__tests__/AssetDetailPage.ownershipResolution.test.tsx ../tests/frontend/unit/src/components/governance/__tests__/ResolveOrphanModal.test.tsx` | Required searchable Business/ICT owner and Department pickers, same-user/cross-Department behavior, safe detail, edit cache, role-aware Governance lock and atomic resolution, stale lookup protection, and accessibility |
| Frontend notification routing | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/components/notifications/__tests__/NotificationBell.test.tsx ../tests/frontend/unit/src/services/__tests__/notificationsApi.test.ts` | Notification bell rendering, resource path mapping, and notifications API schema behavior |
| Frontend docs UI | `cd frontend && npm run test:run -- src/components/settings/__tests__/DocumentationSettings.test.tsx` | Docs cards/filter/audience behavior |
| Frontend workflow capability/schema tests | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/services/__tests__/responseSchema.nullability.test.ts ../tests/frontend/unit/src/pages/__tests__/KRIDetailPage.edit-approval.test.tsx ../tests/frontend/unit/src/components/risks/__tests__/riskQuestionnaireOpenFlow.test.tsx ../tests/frontend/unit/src/components/riskhub/__tests__/RiskQuestionnairesPanel.test.tsx ../tests/frontend/unit/src/components/dashboard/__tests__/QuarterlyComparisonWidget.test.tsx` | Runtime schema compatibility and capability-driven UI for KRI, questionnaires, Risk Hub, and committee snapshots |
| Frontend capability/display guardrails | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/lib/capabilities.test.ts ../tests/frontend/unit/src/quality/noRawIdDisplay.test.ts` | Shared backend-first capability resolver and protected no-raw-ID display surfaces |
| Frontend types | `cd frontend && npm run typecheck` | Type safety gate (`tsc -b --noEmit` over the project references) |
| Frontend Threat shared register | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/pages/__tests__/ThreatsPage.presentation.test.ts ../tests/frontend/unit/src/pages/threats/__tests__/ThreatRegisterFilterBar.test.tsx ../tests/frontend/unit/src/pages/threats/__tests__/threatRegisterConfig.test.ts ../tests/frontend/unit/src/pages/threats/__tests__/useThreatsPageState.sharedState.test.tsx ../tests/frontend/unit/src/services/threatApi.collection.test.ts` | Five views, URL-backed search/filter/group/sort state, collection concurrency and denial handling, scoped filter controls, export query construction, and localized presentation |
| Frontend Threat targeted browser | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/threat-register-framework.spec.ts` | Keyboard views, page reset, full filter controls, grouped URL history, readable linked-Risk multi-membership without hidden context, export, CISO capabilities, retry, and access denial |
| Frontend Vendor targeted browser | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/vendor-register-framework.spec.ts` | Six keyboard views, representative full filter algebra, grouped URL/history, two readable Risk memberships without hidden-Risk leakage, filtered export, record-only owner capabilities, retry/access denial, and a populated-state axe scan |
| Frontend quality chain | `cd frontend && npm run lint && npm run typecheck && npm run quality:debt -- --report-json && node scripts/quality/validate-debt-budget-report.mjs && npm run cleanup:deadcode && node scripts/cleanup/validate-unreachable-report.mjs && node scripts/quality/validate-no-inline-styles.mjs` | Frontend lint/type/debt/dead-code/inline-style gate mirrored by CI |
| Frontend jsx-a11y strict zero | `cd frontend && npm run lint:a11y` | Every enabled recommended rule is an error; zero findings, empty audit evidence, and zero suppressions required; no writable exception path |
| Frontend axe zero-tolerance smoke (DORA) | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/accessibility-smoke.spec.ts` | Enforce-only axe scan of 27 logical routes × 3 themes (81 empty cells) against `accessibility-axe-baseline.json`; any WCAG-tag violation fails (no capture path) |
| Frontend dialog inventory + unit matrix | `cd frontend && npm run lint:dialog-inventory && npm run test:run -- ../tests/frontend/unit/src/components/dialogInteractionMatrix.test.tsx` | Validates 27 implementation owners, 56 application render sites, 5 non-dialog surfaces, and 30 real owner/variant contract cases |
| Frontend dialog render-site browser matrix | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/dialog-render-sites.spec.ts` | Drives all 56 inventoried production render sites (24 source-owner harnesses + 32 real authenticated routes), plus one exact registry/manifest assertion, through open/name/focus/trap/Escape/restoration; owner-load console/page errors, failed requests, and HTTP error responses are fatal outside exact aborted-query handoffs |
| Frontend KRI history pagination (#177) | `cd frontend && npm run test:run -- KRIDetailPage.history-pagination --maxWorkers=1` and `npx playwright test -c playwright.kri-history.config.ts --workers=1 --retries=0` | Bounded 0/1/50/51/75-entry history, page and date disclosures, URL reload/Back/Forward, record/page races, retry/focus, older correction identity, date-only periods in America/Los_Angeles, distinct 403/404 outcomes, and EN/CS × three themes × 1024/1440 desktop strict-zero changed-state axe checks with intercepted APIs |
| Frontend E2E | `cd frontend && npm run e2e` | Browser-level regression |
| Frontend DORA E2E collection contract | `cd frontend && npm run e2e:dora:collect` | Dynamically collects the Playwright `ci` project and fail-closed validates the versioned DORA requirement/evidence manifest; no historical total is pinned |
| Frontend business-logic E2E | `cd frontend && npm run e2e:business-logic` | Focused role/scope/admin-boundary and workflow regression |
| Frontend governed Process create/relationship E2E | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/approval-workflows/governed-process-create.spec.ts ../tests/frontend/e2e/approval-workflows/governed-process-relationships.spec.ts` | Requester/CRO creation, cancellation, archive/restore, and Risk/Asset/Vendor relationship approval flows with approved-truth preservation and deterministic cleanup |
| Frontend governed Asset E2E | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/approval-workflows/governed-asset.spec.ts` | Protected Asset request, pending-change, approval, cancellation, approved-truth, and accessibility behavior through the production UI |
| Frontend governed Vendor unit | `cd frontend && npm run test:run -- ../tests/frontend/unit/src/services/vendorGovernedMutationApi.test.ts ../tests/frontend/unit/src/services/protectedVendorSchemas.test.ts ../tests/frontend/unit/src/pages/vendors/VendorPendingChangePanel.test.tsx ../tests/frontend/unit/src/components/riskhub/ProtectedVendorScenario.test.tsx ../tests/frontend/unit/src/components/__tests__/VendorForm.test.tsx ../tests/frontend/unit/src/pages/__tests__/VendorDetailPage.issue-entry.test.tsx ../tests/frontend/unit/src/pages/approvals/ApprovalList.governedMutation.test.tsx` | Typed direct/202 responses, reason submission, runtime safe/redacted projections, pending diff/cancel/edit lock, My Requests labels, and fixed settings policy |
| Frontend governed Vendor E2E | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/approval-workflows/governed-vendor.spec.ts` | Protected Vendor accountability rejection and independent approval, unchanged approved truth while pending, approval-gated archive, direct restore, and zero-tolerance pending-state accessibility through the production UI |
| Frontend accountability reassignment E2E (#88) | `cd frontend && npx playwright test -c playwright.config.ts --project=ci ../tests/frontend/e2e/approval-workflows/governed-process-edit.spec.ts ../tests/frontend/e2e/approval-workflows/governed-asset.spec.ts ../tests/frontend/e2e/approval-workflows/governed-vendor.spec.ts ../tests/frontend/e2e/threats.spec.ts ../tests/frontend/e2e/vendors.spec.ts ../tests/frontend/e2e/roles-access.spec.ts` | Bounded Process/Asset/Vendor/Threat matrix: required reason, one My Requests item, unchanged approved truth while pending, cancel/reject preservation, independent approval, fixed fourth scenario, and orphan persistence until approval |
| Frontend Department register drill-down E2E (#89) | `cd frontend && npx playwright test -c playwright.config.ts --project=ci --workers=1 --retries=0 ../tests/frontend/e2e/department-register-drilldown.spec.ts` | Exact ten-tab/no-Threat contract, eight-card Overview, immutable canonical Department scope through search/filter/Clear All/export, URL and browser-history restoration, and canonical row drill-down |
| OWASP ZAP DAST | [Local HTTPS stack and instructions](../scripts/security/zap/README.md) | `security.yml` checks fifteen paths, including the private integration boundaries, for passive ZAP alerts, expected statuses, unique response headers and CSRF cookie attributes. |
| Frontend container nginx responses | `.github/workflows/frontend-nginx-security.yml`; after building the production frontend image, `python3 scripts/security/verify_frontend_nginx.py --image riskhub-frontend:headers` | Pinned runtime nginx config validation and real HTML/SPA, JS/CSS, HEAD/304, missing-asset 404, health, and hidden-file 403 header checks; preserves cache and routing behavior and retains response evidence |
| Production-profile smoke | `.github/workflows/e2e.yml` job `production-profile-smoke` | PR-blocking backend startup/auth/header/docs-disabled smoke under production-safe config |
| Docs topology consistency | `cd . && make -f scripts/Makefile docs-topology-consistency` | Maintainer-facing docs governance lane for README coverage, docs tree audit scope, and declared Git-index inventory accuracy (including retained numeric claims) and topology dates |
| Repo artifact + script syntax contracts | `cd . && make -f scripts/Makefile quality-repo-contracts` | Runs in the required `Frontend + Repo Contracts` check: `bash -n` on the four startup scripts and `py_compile` on the migration/seed scripts; the authorization-capability contract and additive dated-evidence validators against `AUTHZ_CONTRACT_BASE_REF`; then `test_repo_hygiene_contracts.py` (tracked retired artifacts, tracked ignored paths), `test_additive_evidence_docs_validator.py`, `test_contributor_command_contract.py` (`docs/development/ci-gate-contract.json`, including the reviewed `release.yml` `git_blob_sha` and `content_sha256`), `test_dependabot_cooldown.py` (7-day cooldown on every `.github/dependabot.yml` entry), `test_workflow_pin_validator.py` (action and scanner pins, env-only untrusted workflow data, Grype lanes that log every match) and `test_frontend_container_security_contract.py` (frontend container gate, exact-text pins of both Grype steps). The `test_repo_hygiene_contracts.py` guard checks GNU make's database for the target, so these whole files keep running with failures reported. No database needed |
| Suppression budget only | `cd . && make -f scripts/Makefile quality-suppression-budget` | Enforce backend suppression allowlist max budget/no-expired entries |
| Docs contract | `cd . && python3 scripts/check_docs_contract.py` | Header/parity/link/audience/manual-section checks |
| Production contract docs parity | `cd . && python3 scripts/security/validate_production_contract_docs.py` | Ensures `.env.example`, deployment reference, and runtime production invariants stay synchronized |
| Release parity (fast, non-blocking lane) | `python3 scripts/security/run_release_parity_audit.py --run-id <utc-ts> --skip-prod-readiness` | Monitoring lane for startup/dependency/UI parity checks (main/nightly; not PR-blocking) |
| Release parity (full) | `python3 scripts/security/run_release_parity_audit.py --run-id <utc-ts>` | Final pre-release parity gate including prod-readiness execution/ingestion |

## Backend Testing Notes

- `backend/pytest.ini` defines discovery and default coverage settings.
- SQLite in-memory is used by the default fast path unless `TEST_DATABASE_URL` is set.
- Postgres-specific tests are marked with `@pytest.mark.postgres`.
- PR CI runs a broad SQLite lane, a blocking Postgres regression contract, a blocking frontend Vitest lane, frontend lint/type/build, and repo/security validators.
- Backend Ruff/mypy debt remains visible in maintainer workflows, but is not part of the protected PR path in this phase.
- Installer regression coverage is anchored to the public `./scripts/install.sh` contract even though the implementation now routes through `scripts/install_cli.py` and `scripts/install_lib/`.
- Schema-sensitive changes should keep the dedicated Postgres pytest lane green; do not rely on browser E2E as the only Postgres signal.
- When the Docker app stack is using the live `riskhub` database, point Postgres marker runs at a sibling `riskhub_test` database instead; Postgres-mode truncates tables between tests.
- The E2E reset CLI requires `RISKHUB_E2E_TEST_DATABASE=1`, a URL database ending in `_test`, and an exact `SELECT current_database()` match inside the destructive connection before terminating sessions or recreating the schema.
- Advisory-lock coverage is only valid in Postgres mode. Do not treat SQLite-only passes as sufficient for scheduler ownership enforcement.
- SQLite/non-Postgres outbox dispatch is intentionally single-worker only; if scheduler ownership is enabled with `API_WORKERS>1`, the runtime must fail fast instead of pretending it has Postgres claim semantics.
- Trusted proxy ranges that cover broad private networks now fail closed in production unless `ALLOW_BROAD_TRUSTED_PROXIES_IN_PRODUCTION=true` is set deliberately.
- The Postgres lane is the authority for migration-defined indexes and live schema typing checks, and now runs a named DB-sensitive regression contract instead of only `pytest -m postgres`.
- KRI history/value changes should cover duplicate-period rejection, deterministic latest-row correction, capability metadata, and stale approved value auto-rejection.
- Risk questionnaire changes should cover canonical risk visibility, backend capabilities, one-open-questionnaire protection, batch skip semantics, and per-questionnaire deadline reminder dedupe.
- Issue workflow changes should cover completion normalization, contradictory payload conflicts, progress downgrade from `ready_for_validation`, close prerequisites, and exception expiry/revoke behavior.
- Report export changes should cover post-replay final-row filtering, explicit department strictness, and unfiltered ownership/reporting-owner exceptions.
- Committee dashboard changes should cover selected-quarter validation, live-vs-stored snapshot source selection, scoped snapshots, and missing snapshot metric metadata.
- CI publishes maintainer-only backend quality visibility for suppression budget, full-tree Ruff, and full-tree mypy.
- Redis integration tests are marked with `@pytest.mark.redis_integration` and require Docker-backed test dependencies.
- For docs endpoint behavior, keep role-scoped fixtures (`client_platform_admin`, `client_cro`, `client_employee`) green.

## Development Startup

- Canonical startup guidance lives in [`docs/development/README.md`](./development/README.md).
- Use `./scripts/install.sh dev` for active local backend/frontend iteration.
- Use `./scripts/install.sh demo` for Docker onboarding/manual appliance-style runs.
- Use `./scripts/install.sh demo --reset test` for deterministic Docker-backed E2E fixture resets.
- `./scripts/install.sh` remains the public wrapper; do not bypass it in runbooks even though its lifecycle control plane now lives in Python under `scripts/install_cli.py` and `scripts/install_lib/`.
- Keep `./scripts/dev.sh` and `./scripts/compose.sh` as the underlying advanced/manual entrypoints.

## Local Startup Preflight

- `./scripts/dev.sh` now performs a schema-head preflight before it starts the local backend in `full` and `backend` modes.
- If the connected non-SQLite database revision does not match the app head, startup stops before the frontend is launched.
- The expected recovery path is:

```bash
cd backend
./venv/bin/alembic upgrade head
```

- After a local backend launch attempt, `scripts/dev.sh` also verifies backend readiness and prints the backend log tail immediately if startup failed during lifespan initialization.
- Docker onboarding/reset paths intentionally keep the app startup guards unchanged; migrations and base seeding happen in the `./scripts/compose.sh` bootstrap flow rather than by weakening app startup checks.

## Docker Live Verification

Preferred deterministic path:

```bash
./scripts/install.sh demo --reset test
```

Current behavior:

- `./scripts/install.sh demo --reset test` is the canonical deterministic Docker path for migrations, base seed, deterministic E2E seed, and app startup.
- The Docker bootstrap service now reuses the backend runtime image and runs migrations + seed commands inline.
- Docker Compose now inherits the backend image's Python healthcheck instead of overriding it with `curl`.
- The underlying advanced/manual reset command remains `./scripts/compose.sh reset --dataset test`.

Preflight:

```bash
curl -fsS http://localhost:8000/api/v1/readyz
curl -fsS http://localhost:8000/api/v1/health
curl -fsS http://localhost:8000/api/v1/auth/config
curl -I -fsS http://localhost/login
```

Notes:

- `GET /api/v1/readyz` is the machine-facing readiness probe and returns `200` or `503`.
- `GET /api/v1/health` is the diagnostic probe and returns readiness plus dependency detail for dashboards and smoke validation.
- Before a cookie-authenticated refresh, call `GET /api/v1/auth/csrf` with credentials included. Send its `X-CSRF-Token` response header on `POST /api/v1/auth/refresh` with the same cookie jar and an allowed Origin or Referer. The CSRF cookie is HttpOnly.

Docker-targeted verification commands:

```bash
cd backend
TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test pytest -m postgres -v

cd ../frontend
FRONTEND_URL=http://localhost npm run e2e:business-logic
FRONTEND_URL=http://localhost POLISH_AUDIT_DEEP=1 npx playwright test -c playwright.config.ts ../tests/frontend/e2e/polish-audit.spec.ts --project=chromium
```

Current browser-lane caveats:

- `polish-audit.spec.ts` automates `riskhub`, `light`, and `dark` themes.
- Docker-targeted Playwright runs should set `FRONTEND_URL=http://localhost`; the shared demo-login helper is now origin-aware for both the local Vite app and the Docker nginx surface.

## Frontend Testing Notes

- Unit/integration tests run with Vitest.
- Client auth/session truth now lives under `frontend/src/services/session/`; `session/store.ts` is canonical state, `session/manager.ts` is the transition layer, and `session/bootstrap.ts` owns restore behavior.
- Backend rate-limit policy/backend behavior is covered by `tests/backend/pytest/test_rate_limit_components.py`, `test_rate_limit_redis_resilience.py`, and `test_rate_limit_redis_integration.py`.
- Graph auth boundary/cache-key behavior is covered by `tests/backend/pytest/test_graph_directory_components.py` and `test_entra_confidential_credentials.py`.
- Docs UI behavior is covered in `DocumentationSettings.test.tsx`.
- In-app documentation changes should cover both settings-embedded docs and the full documentation page, including user-manual metadata hiding and admin runbook metadata visibility.
- `/kris` route regressions must include `src/pages/__tests__/KRIsPage.monitoring-status.test.tsx`.
- The KRI regression gate must cover URL-sourced monitoring/timeliness filters, mutual exclusion between those filters, rapid filter-click loading recovery, and grouped-view parity.
- `/vendors` grouped-view regressions must include `src/pages/__tests__/VendorsPage.grouped-views.test.tsx`.
- The vendor grouped-view regression gate must cover `All` vs grouped tabs, `By Risk` visibility only with readable risks, grouped fetch behavior under active filters, overlapping vendor membership across linked risks, the `Unlinked Risk` fallback bucket, and `By Flag` multi-membership with the `Insignificant vendors` fallback.
- Vendor detail parity regressions should run:
  - `cd frontend && npx vitest run -c vitest.config.ts ../tests/frontend/unit/src/pages/__tests__/VendorDetailPage.presentation.test.ts ../tests/frontend/unit/src/pages/__tests__/VendorDetailPage.issue-entry.test.tsx ../tests/frontend/unit/src/pages/__tests__/RiskForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/ControlForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/KRIForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/KRIDetailPage.edit-approval.test.tsx ../tests/frontend/unit/src/components/__tests__/KRIForm.vendor-context.test.tsx ../tests/frontend/unit/src/components/__tests__/KRIModal.vendor-selection.test.tsx`
  - `cd frontend && npx playwright test -c playwright.config.ts ../tests/frontend/e2e/vendors.spec.ts ../tests/frontend/e2e/issues-contextual-create.spec.ts`
- The vendor detail regression gate must cover risk-detail-style linked sections, split action bars (`Link existing` + `Add risk` / `Add control` / `Add KRI`), archived linked-item group rendering, vendor-linked KRIs, transactional vendor-context KRI create, and approval-aware KRI edit save behavior.
- Vendor-centric grouped-view regressions should run:
  - `cd frontend && npx vitest run -c vitest.config.ts ../tests/frontend/unit/src/pages/__tests__/RisksPage.presentation.test.ts ../tests/frontend/unit/src/pages/__tests__/ControlsPage.presentation.test.ts ../tests/frontend/unit/src/pages/__tests__/IssuesPage.grouped-views.test.tsx ../tests/frontend/unit/src/pages/__tests__/KRIsPage.monitoring-status.test.tsx ../tests/frontend/unit/src/pages/__tests__/VendorsPage.grouped-views.test.tsx`
  - `cd frontend && npx playwright test -c playwright.config.ts --project=chromium ../tests/frontend/e2e/risks.spec.ts ../tests/frontend/e2e/controls.spec.ts ../tests/frontend/e2e/kris.spec.ts ../tests/frontend/e2e/vendors.spec.ts ../tests/frontend/e2e/issues-workflow.spec.ts --grep "groups linked risks by vendor|groups linked controls by vendor|groups linked KRIs by vendor|groups vendors by flag|links an existing KRI|groups vendor-context issues by vendor"`
- Backend vendor-link regressions must cover linked KRI list/link/unlink behavior and vendor summaries on risk/control/issue/KRI list payloads:
  - `cd  && PYTHONPATH=backend pytest tests/backend/pytest/test_vendor_links.py -q`
- Playwright runs live browser flows from `tests/frontend/e2e`.
- CI E2E contract requires demo auth mode:
  - backend env includes `AUTH_MODE=hybrid_dev`, `DEBUG=true`, `MOCK_AUTH_ENABLED=true`
  - backend env also includes `ENABLE_SCHEDULER=true` together with `SCHEDULER_JOB_PROFILE=outbox_only` so transactional outbox delivery is exercised without enabling the unrelated periodic scheduler jobs in the single-process browser lane
  - deterministic seed commands run without tolerance (`python -m app.db.seed` and `python -m scripts.seed_e2e_all`)
  - the canonical base seed now reconciles and repairs the default system risk types expected by `/riskhub/public-risk-types` and risk-create validation
  - backend preflight must confirm `/api/v1/auth/config` reports `demo_login_enabled=true`
- CI also runs a separate production-profile smoke lane with `DEBUG=false`, `MOCK_AUTH_ENABLED=false`, `AUTH_MODE=microsoft_sso`, explicit `ALLOWED_HOSTS`, `DIRECTORY_PROVIDER=graph`, `ENTRA_JIT_PROVISIONING_ENABLED=false`, `AUTH_SSO_ALLOW_EMAIL_LINK=false`, and live Redis enabled.
- Normal pull-request gates checkout the exact `pull_request.head.sha`; the separate `PR Merge Result Build` job builds the `github.sha` synthetic merge result.
- Role-sensitive behavior must be verified for admin/non-admin views when docs contracts change.

## Frontend Accessibility Contract (DORA UX)

The DORA frontend-UX remediation added machine-checkable accessibility gates. The CI PR lane
enforces the strict-zero lint policy, collection guard, route/state axe scans, and dialog matrices;
the targeted local commands are `npm run lint` / `lint:a11y` and the `--project=ci` Playwright specs.

- **jsx-a11y direct strict zero.** `frontend/scripts/a11y/jsx-a11y-baseline.mjs` collects every enabled `jsx-a11y/*` finding and requires zero. Every enabled recommended plugin rule is configured as an error; rules the plugin intentionally disables stay `off`. `jsx-a11y-baseline.json` must be well-formed with `count: 0, entries: []`, and `eslint-suppressions.json` must be `{}`. Any finding, malformed/non-empty evidence, suppression, or unsupported write argument fails. There is no anchor, fingerprint, deviation, or update workflow; a future exception mechanism requires a separate policy change and tracked approval.
- **axe direct strict zero.** `tests/frontend/e2e/helpers/axeBaseline.ts` validates the committed JSON as the exact `ci` × three-theme × 27-logical-route matrix (81 cells) with every cell empty, then fails directly on every finding. The 25 CRO cells cover the 20 resting business routes plus Control, Risk, KRI, Department, and Vendor detail identities; the two admin cells cover `/admin` and `/admin/docs`. Detail IDs are resolved at runtime through authenticated list APIs, while evidence keeps the stable `/:id` logical key and records the resolved URL. The scans use a 1440×900 desktop viewport. `accessibility-smoke.spec.ts` pins `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, and `wcag22aa`, analyzes the full rendered page, applies no impact filter, and disables no rules.
- **Dialog source inventory + unit matrix.** `tests/frontend/contracts/dialog-surfaces.json` is the canonical two-level descriptor: 24 implementation owners, 58 concrete application render sites, and 5 non-dialog surfaces. `validate-dialog-inventory.mjs` parses source and fails on owner/render-site/case drift, on any `DialogShell` definition outside `components/ui/dialog.tsx`, and on the retired `legacyClassProps` field (the deprecated `DialogShell` class props were removed from the API in Phase 4, so TypeScript rejects them). `dialogInteractionMatrix.test.tsx` executes 29 unique real owner/variant cases, waits for deterministic loaded sentinels, uses exact MSW handlers, treats unexpected requests/errors/console/`act` output as failures, and runs axe after load. The loading case mounts production `ControlRiskLoadingOverlay`, not copied markup.
- **Every render site in a browser.** `dialog-render-sites.spec.ts` reads the same manifest and creates 58 render-site cases plus one exact registry/manifest assertion. Twenty-seven component-owned sites mount their production source parents through owner harnesses; 31 page-owned sites drive real authenticated application routes. No driver mounts a leaf dialog directly. Live monitoring starts after authentication and before owner navigation; it retains console/page errors through owner load/open/close and fails request failures or HTTP error responses. The only allowlisted failures are exact `net::ERR_ABORTED` handoffs for the login shell summary, dashboard overview route transitions, mocked governance overview refresh, and admin health/jobs/outbox queries cancelled during section changes. Each render-site case verifies the opener, role/name, initial focus, forward/reverse containment, Escape close, and focus restoration. `dora-ux-stateful-a11y.spec.ts` retains three-theme representative state scans and proves the layered real-dialog + portalled-`ThemedSelect` contract with two Escapes and zero axe exclusions.
- **CI project and fallback.** `npm run e2e:a11y:collect` fails unless all four accessibility specs (`accessibility-smoke`, `dora-ux-stateful-a11y`, `dialog-render-sites`, and `theme-contrast-matrix`) are collected by `ci`. The E2E workflow always executes `--project=ci`; if system Chrome is missing it unsets `PLAYWRIGHT_CHROMIUM_CHANNEL` and uses bundled Chromium rather than changing projects.

## Release Gate (Parity)

- For release candidates, parity artifacts are emitted under `tests/results/release-parity-audit-<run-id>/`.
- Evaluate `decision.json` at that path.
- Release candidate is blocked unless parity `decision` is `GO`.
- `decision.json` `identity_lanes` and `fingerprints/identity-lanes.json` record one status per ADR-019 identity deployment-method lane (`entra-docker`, `entra-linux`, `custom-docker-required`, `custom-docker-optional`, `custom-linux-required`, `custom-linux-optional`): exactly one of `PASS`, `FAIL`, `INFRA_BLOCKED` or `SKIPPED_BY_OWNER`. Skipped or blocked lanes are never `PASS`; the native Docker lanes are mandatory and need their negative-network result file. Details: `scripts/security/release_parity_audit/README.md`.
- Lane matrix only (no GO decision): `make -f scripts/Makefile release-parity-identity-lanes [PARITY_LANES="<lane> ..."]`.
- Fast parity audits are intentionally non-blocking and should run on `main` and/or nightly schedules for drift monitoring.
- Release parity contract and startup smoke are maintainer-triggered lanes, not PR-required status checks.

## Quality Gate Contract (Blocking)

- Frontend dead-code non-regression is enforced by `npm run cleanup:deadcode` in local maintainer and scheduled workflows.
- Frontend debt budget non-regression is enforced by `npm run quality:debt -- --report-json` in local maintainer and scheduled workflows.
- Frontend debt-budget JSON output is machine-checked by `node scripts/quality/validate-debt-budget-report.mjs`.
- Frontend dead-code report output is machine-checked by `node scripts/cleanup/validate-unreachable-report.mjs`.
- Frontend inline-style regressions are checked by `node scripts/quality/validate-no-inline-styles.mjs`.
- Backend suppression non-regression is enforced by `scripts/tools/suppression_budget.py` against:
  - `scripts/quality/backend-suppression-allowlist.json`
- Docs topology consistency is enforced by `make -f scripts/Makefile docs-topology-consistency` in the maintainer governance lane.
- Repo artifact and script syntax regressions are blocked by `make -f scripts/Makefile quality-repo-contracts`.
- Production contract doc parity is enforced by `python3 scripts/security/validate_production_contract_docs.py`.

## Docs Change Verification (Required)

When editing documentation libraries (`docs/admin*`, `docs/user*`) or docs endpoint behavior:

```bash
cd ""
python3 scripts/check_docs_contract.py
make -f scripts/Makefile docs-topology-consistency

cd backend
venv/bin/pytest ../tests/backend/pytest/test_admin_docs.py -q

cd ../frontend
npm run test:run -- src/components/settings/__tests__/DocumentationSettings.test.tsx src/pages/__tests__/DocumentationPage.test.tsx src/components/documentation
npm run typecheck
```

For RBAC/docs reconciliation sweeps that touch role boundaries or permission contracts, add:

```bash
cd ""
PYTHONPATH=backend pytest tests/backend/pytest/test_activity_log.py tests/backend/pytest/test_orphaned_items_scan_and_stats.py tests/backend/pytest/test_executions.py tests/backend/pytest/api/v1/test_issues_rbac_api.py tests/backend/pytest/api/v1/test_dashboard_issue_metrics.py tests/backend/pytest/api/v1/test_reports_issues.py tests/backend/pytest/test_seed_rbac_parity.py -q

cd frontend
npm run e2e:business-logic
```

For vendor grouped-view/detail documentation or permission-gating changes, also add:

```bash
cd ""
PYTHONPATH=backend pytest tests/backend/pytest/test_vendors.py tests/backend/pytest/test_vendor_links.py -q

cd frontend
npm run test:run -- src/pages/__tests__/VendorsPage.grouped-views.test.tsx
npx vitest run -c vitest.config.ts ../tests/frontend/unit/src/pages/__tests__/VendorDetailPage.presentation.test.ts ../tests/frontend/unit/src/pages/__tests__/VendorDetailPage.issue-entry.test.tsx
npx vitest run -c vitest.config.ts ../tests/frontend/unit/src/pages/__tests__/RiskForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/ControlForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/KRIForms.vendor-context.test.tsx ../tests/frontend/unit/src/pages/__tests__/KRIDetailPage.edit-approval.test.tsx ../tests/frontend/unit/src/components/__tests__/KRIForm.vendor-context.test.tsx ../tests/frontend/unit/src/components/__tests__/KRIModal.vendor-selection.test.tsx
npx playwright test -c playwright.config.ts ../tests/frontend/e2e/vendors.spec.ts ../tests/frontend/e2e/issues-contextual-create.spec.ts
```

For vendor-centric grouped views and vendor-linked KRI changes, also add:

```bash
cd ""
PYTHONPATH=backend pytest tests/backend/pytest/test_vendor_links.py -q

cd frontend
npx vitest run -c vitest.config.ts ../tests/frontend/unit/src/pages/__tests__/RisksPage.presentation.test.ts ../tests/frontend/unit/src/pages/__tests__/ControlsPage.presentation.test.ts ../tests/frontend/unit/src/pages/__tests__/IssuesPage.grouped-views.test.tsx ../tests/frontend/unit/src/pages/__tests__/KRIsPage.monitoring-status.test.tsx ../tests/frontend/unit/src/pages/__tests__/VendorsPage.grouped-views.test.tsx
npx playwright test -c playwright.config.ts --project=chromium ../tests/frontend/e2e/risks.spec.ts ../tests/frontend/e2e/controls.spec.ts ../tests/frontend/e2e/kris.spec.ts ../tests/frontend/e2e/vendors.spec.ts ../tests/frontend/e2e/issues-workflow.spec.ts --grep "groups linked risks by vendor|groups linked controls by vendor|groups linked KRIs by vendor|groups vendors by flag|links an existing KRI|groups vendor-context issues by vendor"
```

## Troubleshooting

- If docs endpoint tests fail after locale edits, verify per-file fallback logic and file parity.
- If docs UI tests fail, inspect expected tags/audience labels in mocked payloads.
- If type-check fails, ensure docs API interfaces still include `audience` and `tags`.


## Native recovery and key-maintenance regression

Use a disposable PostgreSQL database and Redis namespace; never point the suite at
an application database. The native fixture supplies component-only key material,
and CLI tests use non-debug maintenance configuration without opening native
production admission. Supply `TEST_DATABASE_URL` and `TEST_REDIS_URL` explicitly:

```bash
cd backend
TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_test@localhost:15432/riskhub_test \
TEST_REDIS_URL=redis://localhost:16379/15 \
pytest ../tests/backend/pytest/test_local_recovery.py \
  ../tests/backend/pytest/test_local_recovery_postgres.py -q --no-cov
```

The native identity workflow runs these alongside enrollment, credentials, TLS mail,
Redis and shared session regressions. Recovery tests cover API-sourced concurrency
versions, real Ed25519 operator approvals, affected-user lost-key recovery, protected
key restoration, interrupted rotation and independent PostgreSQL races. SQLite tests
cover functional denial behavior but prove no row-lock or concurrent-write safety;
PostgreSQL/Redis skips are missing acceptance evidence. Run architecture locks and the
authorization, generated-schema and deployment-packaging validators for this surface.
The [recovery runbook](security/identity-recovery.md) owns the operator commands.

Native directory isolation coverage lives in `tests/backend/pytest/test_identity_directory_isolation.py`. Run it with the provider, directory import/lookup, deprovision, SSO, scheduler, health, admin telemetry and access-capability suites; network-denial assertions concern component composition and runtime seams; the non-debug process/Docker lanes are `test_native_negative_network.py` (see "Native negative-network lanes" below).

Native bootstrap coverage lives in `tests/backend/pytest/test_local_bootstrap.py`:

```bash
cd backend
TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_test@localhost:15432/riskhub_test \
TEST_REDIS_URL=redis://localhost:16379/15 \
pytest ../tests/backend/pytest/test_local_bootstrap.py -q --no-cov
```

Use disposable PostgreSQL/Redis for the real CLI races and interrupted handoffs.
Run the existing enrollment, session, recovery, Entra bootstrap, canonical seed,
architecture and production packaging contracts as well. Verify the DB-task image
as UID 10001 and the Linux package contents. Native production admission is the
ADR-019 secure-profile check; component checks do not substitute for it. Operator commands and
exit/status contracts live in [native bootstrap](security/identity-bootstrap.md).

### Managed native installer and candidate compatibility

Run the renderer, public installer and target-adapter contracts without a live
database from `backend/`:

```bash
pytest ../tests/backend/pytest/test_native_deploy_contracts.py ../tests/backend/pytest/test_deploy_renderer_contracts.py ../tests/backend/pytest/test_deploy_cli_contracts.py ../tests/backend/pytest/test_install_script_contracts.py ../tests/backend/pytest/test_install_production_helpers.py -q --no-cov
```

`test_native_deploy_contracts.py` covers both targets/policies, profile preservation,
secret mounting, candidate refusal before replacement, interrupted-install retry,
non-destructive secret initialization and the secure-profile production admission (ADR-019).
The privileged-wrapper test uses the local image named by
`RISKHUB_PRIVILEGE_TEST_IMAGE` in a disposable Linux container; it never changes the host's service state or ownership.

`test_identity_preflight.py` requires a disposable PostgreSQL database and Redis.
Use the same isolated fixtures as native bootstrap and delivery tests; never point
these commands at an application database:

```bash
cd backend
export TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test
export TEST_REDIS_URL=redis://localhost:6379/15
pytest ../tests/backend/pytest/test_identity_preflight.py ../tests/backend/pytest/test_local_bootstrap.py ../tests/backend/pytest/test_local_identity_delivery.py -q --no-cov
```

The native CI PostgreSQL/Redis lane includes candidate preflight. Run
`make -f scripts/Makefile verify-prod-install-scripts` from the repository root to
check shell syntax, ShellCheck, the exact runtime/DB-task artifact inventories and
the privilege-wrapper regression with a pinned Debian Python test image.
Component tests and Docker bootstrap replays establish installer behavior. Release
evidence is the ADR-019 lane matrix (`make -f scripts/Makefile release-parity-identity-lanes`)
plus the native negative-network lanes and Docker operator audit below. Real Entra tenant and Linux runtime
journeys are skipped by owner decision ([ADR-019 §5](./adr/ADR-019-separate-identity-deployment-methods.md#5-release-parity-treats-the-methods-as-separate-lanes)) and recorded as
`SKIPPED_BY_OWNER`, never PASS.

### Native negative-network lanes

`tests/backend/pytest/test_native_negative_network.py` boots every native process in
non-debug mode with the complete secure profile, under each `LOCAL_MFA_POLICY`, and
runs the startup, onboarding, login, refresh, admin, status, recovery, doctor,
in-place upgrade and restore journeys (the upgrade re-runs migrations and preflight from the
candidate DB-task image over the populated installation and signs the same User in
again; no previous-release image is involved). The restore journey follows the planned
[identity-safe restore](security/identity-restore.md) with the DB-task image's
`scripts.identity_restore` (backup, `verify-backup` and `restore` each into a fresh
empty database, `verify-cutover`, `review-status`, preflight with the restore
contract) after a post-backup change; the restarted API signs the same administrator
in again with a fresh factor proof, rejects the pre-restore access token, refresh
token and recovery codes, and no longer lists the post-backup invitation. Release
parity requires every one of these journeys, `upgrade` and `restore` included.

Two layers keep and count the zero-egress result:

- **Enforcing (Docker lanes only):** `tests/backend/pytest/_native_network_boundary.py`
  puts every container on a dedicated bridge network (no host networking, no IPv6),
  points its embedded DNS at a sinkhole (`--dns 127.0.0.1`), and inserts one iptables
  chain, jumped to from `DOCKER-USER` and `INPUT` for that bridge, that rejects every
  packet except replies and the PostgreSQL/Redis relays on the bridge gateway. It is
  removed in teardown even when the lane fails: every teardown step (stopping the API,
  `docker rm -f` of each named lane container, the boundary re-probe, rules, relays,
  network, lane database) runs even when an earlier one fails, and each failure is
  reported. Before the journeys a probe container
  with no recorder must reach a relay but fail an external TCP connect, a Microsoft
  identity lookup, a raw DNS query to a public resolver and a host listener outside
  the relays, and the reject rule's packet counter must move. After the journeys the
  same probe runs again and must still pass, and each iptables jump must still be the
  first rule of its parent chain (a rule inserted above it would shadow it), as must
  Docker's own `-A FORWARD -j DOCKER-USER` in `FORWARD` (checked at install too, and
  recorded under `boundary.rules`; the release evaluator requires that record). The lane
  removes its previous result file before it starts. If iptables (root or
  passwordless `sudo -n`) or Docker is unavailable the lane writes `INFRA_BLOCKED`
  and fails; if the probe is not blocked it writes `FAIL`.
- **Counting:** each application process runs under
  `tests/backend/pytest/_native_egress_recorder.py`, a CPython audit hook on resolver
  lookups and Python socket connects that records and refuses Microsoft identity/Graph
  hosts and any non-internal destination (uvicorn runs with `--loop asyncio` so the
  hook sees its sockets). It does not see `ctypes`, child processes or spawned
  interpreters; the boundary blocks those.

The result `tests/results/identity-negative-network/<lane>.json` is written only after
every check ran: zero recorded attempts, recorded traffic to each internal dependency,
every journey, exit status 0 from every lane process and, for Docker, image IDs and a
proven boundary; otherwise it is `FAIL` with the reasons. The interface is documented
in [native credentials](security/identity-local-credentials.md#negative-network-evidence).

```bash
# Host interpreter (lane custom-process-<policy>, recorder only, never Docker evidence;
# part of the native CI regression):
cd backend
TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_test@localhost:5432/riskhub_test \
TEST_REDIS_URL=redis://localhost:6379/15 \
pytest ../tests/backend/pytest/test_native_negative_network.py -q --no-cov
# Built backend images inside the network boundary (lanes custom-docker-<policy>,
# consumed by release parity; needs Docker and root or passwordless `sudo -n iptables`):
TEST_DATABASE_URL=... TEST_REDIS_URL=... make -f scripts/Makefile identity-negative-network
```

PostgreSQL and Redis may listen on host loopback or behind another Docker network's
published port: the boundary relays to the `TEST_DATABASE_URL`/`TEST_REDIS_URL`
addresses from the bridge gateway. Without PostgreSQL/Redis the lane writes
`INFRA_BLOCKED` and skips. The recorder self-test injects Microsoft and external
connections and requires them to be refused; seeded-violation tests turn each broken
invariant (flagged attempt, vacuous recording, missing dependency traffic, missing
journey, non-zero exit, missing image ID, unblocked probe, removed rule) into a
written `FAIL`; and, with `NATIVE_NEGATIVE_NETWORK_RUNTIME_IMAGE` set, a live test
deletes the boundary's `INPUT` jump and requires its own probe to report the leak.
In hosted CI the Docker lanes run in `release.yml` (Release Parity Gate), the audit-only
readiness workflow and the dispatchable `release-parity-fast.yml`, whose
`native-negative-network` job feeds each `custom-docker-*` identity lane its own result
and both results to the fast full audit.

### Native Docker operator audit

The full production-readiness audit runs `native_operator_lifecycle` after the Entra
operator checks. On a disposable Docker host it initializes the required-MFA
template with `deploy.sh init --user-management custom`, resumes `secrets-init`,
populates synthetic inputs for a separate database, runs preflight and a dry run,
then deploys and upgrades the candidate. A final upgrade with all four original
image references exercises [compatible rollback](deployment/identity-native.md#7-upgrade-rollback-and-switching).
The API and frontend builds can have identical digests. A label on the Redis
upgrade image forces a distinct digest without changing the persistence format.
The probe verifies replacement and active images for API, scheduler, frontend
and Redis, then checks that an expiring Redis value survives both transitions.

After each transition the probe verifies a loopback TLS certificate and sends
requests through the shipped nginx and the rendered proxy policy. It checks the
effective client address against the API log, native identity configuration, Host
and Origin checks, Secure cookies and CSRF enforcement. Missing or failed evidence
blocks release under `MC-13`. Release parity checks the same three stage-specific
success lines when it reads copied evidence. The two independent negative-network lanes cover
both MFA policies. The operator audit uses local SMTP settings without sending mail.

Run the full audit only on an isolated Linux Docker host with a local Docker Engine
socket. The audit refuses pre-existing RiskHub service names, network and data volumes,
creates separate labelled storage for each method and gives a disposable
operator access to the socket. See the [audit implementation](../scripts/security/prod_readiness_audit/README.md)
for resource ownership and cleanup. For the offline regression tests run
`cd backend && python -m pytest -q --no-cov ../tests/backend/pytest/test_prod_readiness_native.py`.

### Native login and account-security browser coverage

`tests/frontend/unit/src/pages/__tests__/LoginPage.native.test.tsx` covers anonymous
202 challenges, completed password-only sessions, cancellation and late responses,
fragment removal, generic reset confirmation, lost responses, recent proof,
credential invalidation and display-once codes. Keep the existing session and
`tests/frontend/unit/src/contexts/PrincipalQueryBoundary.test.tsx` regressions green.
`tests/backend/pytest/test_local_account_security.py` verifies the current-user
projection and completed native capability parity with `/auth/me`; run it with the
native PostgreSQL regressions as well as the fast SQLite tests.

The real browser journey is `tests/frontend/e2e/native-account.spec.ts`. It uses
fresh installation-bound Admin/CRO invitations, real Argon2/TOTP/backup-code and
session endpoints, password change, factor enrollment/replacement and EN/CS
keyboard/axe checks at 1024×768 and 1440×900. It is intentionally skipped in the
demo-persona suite. Use Node 24.15 or a later 24.x (`engines.node` `^24.15.0`) and
the backend Python environment to run it against an isolated PostgreSQL/Redis
fixture. No existing app database may be reused.

```bash
# Supply a disposable loopback URL whose database name is riskhub_native_e2e_<unique_run>.
python tests/frontend/e2e/setup/native_fixture.py prepare \
  --root /private/tmp/riskhub-native-browser-required \
  --database-url "$NATIVE_TEST_DATABASE_URL" \
  --redis-url "$NATIVE_TEST_REDIS_URL" \
  --public-url http://localhost:15175 --mfa-policy required
python tests/frontend/e2e/setup/native_fixture.py serve \
  --root /private/tmp/riskhub-native-browser-required --port 18002
# In a second terminal:
cd frontend
VITE_DEV_API_TARGET=http://localhost:18002 npm run dev -- --host 127.0.0.1 --port 15175
# In a third terminal, from frontend:
FRONTEND_URL=http://localhost:15175 BACKEND_URL=http://localhost:18002 \
NATIVE_E2E_HANDOFF=/private/tmp/riskhub-native-browser-required/handoff/admin.json \
npm run test:e2e -- --config playwright.native.config.ts \
  ../tests/frontend/e2e/native-account.spec.ts --project=ci --workers=1 --retries=0
```

Repeat with a fresh database and directory plus `--mfa-policy optional` for the
password-only administrator and voluntary-MFA journey. The fixture refuses an
existing database or directory; retain failed fixtures for diagnosis and select a
new run name. On Linux, use a real absolute temporary directory such as `/tmp/...`;
on macOS `/private/tmp/...` avoids the `/tmp` symlink in protected handoff paths.
Set `PLAYWRIGHT_CHROMIUM_CHANNEL=chrome` only when using an installed Chrome instead
of Playwright Chromium. Stop the owned API/Vite processes after the run and remove
only the disposable databases and protected fixture directories you created.

#### Both MFA policies in one command

`tests/frontend/e2e/setup/native_acceptance.py` runs `native-account`, `native-admin`,
`native-sessions` and `native-policy-transition` for one policy: a fresh fixture per
spec, one Vite server proxied to the fixture API, and Playwright with
`playwright.native.config.ts` (which never starts the demo dev server). CI runs it
once per policy in `identity-local.yml` (`native-browser`).

```bash
python tests/frontend/e2e/setup/native_acceptance.py --mfa-policy required \
  --database-url postgresql+asyncpg://riskhub:riskhub_test@localhost:5432/postgres \
  --redis-url redis://localhost:6379/14 --work-root /tmp/riskhub-native-acceptance-required
# repeat with --mfa-policy optional and a new --work-root
```

`native-sessions.spec.ts` covers policy-dependent login and MFA enrollment/challenge
(a correct password alone is never a session under required policy), and revocation
of other sessions after a password change, a password reset (which keeps an enrolled
factor), an Admin Console session revocation and a suspension. Each revoked session's
old bearer must return 401 and a reload must return to sign-in.
`native-policy-transition.spec.ts` owns the API process: it restarts the fixture with
the other `LOCAL_MFA_POLICY` (`native_fixture.py serve --mfa-policy`). Optional to
required rejects the existing password-only access/refresh session and sends the next
login through factor enrollment; required to optional keeps the confirmed factor
mandatory. Every spec records browser requests; any non-loopback request, Microsoft
identity host or MSAL/Entra module load fails it, and the merged evidence is
`tests/results/identity-negative-network/native-browser-<policy>.json`. Passing runs
drop their `riskhub_native_e2e_*` databases and fixture directories; failing runs keep them.

Traces, videos and automatic failure screenshots are disabled for credential
journeys. Explicit screenshots are taken before entering secrets. Handoffs and
fixture configuration stay mode 0600 and must not be uploaded. This is component
verification with a debug server; native production admission is the ADR-019
secure-profile check, and the non-debug evidence is the negative-network and
release-parity lanes above.

### Native administration browser fixture

`tests/frontend/e2e/native-admin.spec.ts` runs real Admin invitation, resend/cancel,
recipient enrollment, access edit, suspension/resumption, reset request, ordinary
recovery and privileged offline escalation. It checks EN/CS desktop focus and axe at
1024x768 and 1440x900. Prepare a fresh fixture with `native_fixture.py` as above;
use `--public-url http://localhost:15176` and either MFA policy. Serve its backend on
18003, then run Vite with `VITE_DEV_API_TARGET=http://localhost:18003` on port 15176.

From `frontend`, with Node 24.15 or a later 24.x and the backend interpreter:

```bash
NATIVE_E2E_ROOT=/private/tmp/riskhub-native-admin-<unique-run> \
NATIVE_E2E_PYTHON=/path/to/backend/python \
FRONTEND_URL=http://localhost:15176 BACKEND_URL=http://localhost:18003 \
npm run test:e2e -- --config playwright.native.config.ts \
  ../tests/frontend/e2e/native-admin.spec.ts --project=ci --workers=1 --retries=0
```

The fixture mailbox helper decrypts only an active invitation from the owned,
loopback `riskhub_native_e2e_*` database into an exclusive 0600 handoff. It does not
send mail, change grants, print credentials or substitute fake auth. The recipient
redeems that invitation through the real API. SMTP delivery remains separately
covered by the backend TLS/outbox suite. `--kind reset` reads a password-reset link
the same way for `native-sessions.spec.ts`. Use a fresh database/root per complete run. Traces, video and automatic
screenshots are disabled; explicit screenshots precede credential entry.

### Private plugin browser rehearsal

Run this on an isolated Linux test machine as an unprivileged user. Use the backend
test interpreter, Node 24, the installed frontend dependencies and Playwright's
bundled Chromium. Provide OpenSSL and a local Docker Engine on the standard Unix
socket with trusted Nginx and Redis images already present. The runner resolves
the local IDs and never pulls images. It binds Nginx, the API and Redis on
127.0.0.1 ports 19455, 18359 and 16359. The two containers use host networking.
Do not run the rehearsal on a shared production host.

Use a trusted Linux archive built from the same commit as the checkout. Obtain its
SHA-256 through your trusted build channel. Set `TEST_DATABASE_URL` privately to a
disposable PostgreSQL server on 127.0.0.1 using the `postgresql+asyncpg` driver
and the maintenance database `/postgres`. The test account must be able to create
and drop disposable databases. From the repository root run

```sh
python tests/frontend/e2e/setup/native_plugin_trial.py \
  --bundle "$LINUX_BUNDLE" --sha256 "$LINUX_SHA256" \
  --nginx-image "$LOCAL_NGINX_IMAGE" --redis-image "$LOCAL_REDIS_IMAGE"
```

The runner validates the archive, manifest, file inventory and commit markers. It
installs the bundled wheels offline, serves the packaged UI through the Linux
Nginx template and starts the packaged API with debug and mock sign-in disabled.
Each MFA policy gets its own Redis process, random PostgreSQL database, synthetic
workspace, registration, keys and native user handoffs. The normal account and
workspace approvals still apply. The test respects the browser refresh quota when
switching accounts. Allow several minutes for both policies.

The browser checks cancellation and consent, code replay, a two-step change,
retry, a routine correction, permission limits, ordinary logout, renewal and
disconnect. It compares personal data and admin access using the web API and two
simulated client identities. It verifies a CRO cannot administer the integration
or read a blocked module and can still read risks. TLS trust for the self-signed
certificate applies only in this test. Browser routes reject other origins.
The test checks the setup, server, application and audit logs for the temporary
passwords, handoffs, cookies, keys, OAuth grants and interaction tokens it used.
Failures report source locations without the browser snapshot or log lines. The
runner discards logs, test credentials and databases on normal exit and assertion
failure. Browser recordings stay off.

The test signs synthetic interaction claims locally. It cannot certify real
ChatGPT, Codex, Entra or tunnel behavior. Follow the
[managed-client comparison procedure](security/mcp-parity.md) before release.

## Identity restore rehearsal (#207)

`test_identity_restore.py` checks version-collision rejection, signing replacement,
checkpoint freshness, factor cutover, artifact revocation, admission and Redis isolation.
`test_identity_restore_cli.py` uses actual custom-format PostgreSQL dumps, separate
validation/destination databases, protected key files, real CLI subprocesses and Redis.
It exercises planned/unplanned restore and failure after signing replacement, database
restore, committed security reconciliation and ready-marker publication. These tests
run in the native PostgreSQL/Redis CI lane with `TEST_DATABASE_URL` and `TEST_REDIS_URL`;
their destructive operations are confined to uniquely named disposable drill databases.
Real Entra tenant and Linux deployment/runtime journeys were explicitly skipped by
the owner on September 26, 2026. Record them as `SKIPPED_BY_OWNER`, never PASS.
