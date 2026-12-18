# Authorization Capability Contract

On 2026-12-18 (PR #404 Round 2 integration polish), follow-up hardening closed final review items with zero authorization semantics weakened: `scripts/security/authz_contract_manifest.py` allows `AuthContext.tsx`'s `useMemo` dependency line (`session.hasPermission,`) without expanding local frontend authorization gates; `authApi.logoutAll()` captures session ownership (`getSessionOwnershipSnapshot()`) and clears dead local sessions on terminal `401` only when ownership remains current while preserving sessions on transient `5xx`/timeout errors or stale ownership; `toApiClientError` preserves `AuthRequestError` status and error-code mappings; and backend MCP `reads`/`browser_decide`/`collect` paths enforce commit-time `verify_actor_for_commit` authority checks while `log_config.py` applies alphabetical lock ordering aligned with Wave 4A lock hierarchies.

On 2026-12-18 (PR #404 Round 1 integration remediation), cross-branch hardening reconciled Waves 1–6 with private ChatGPT/MCP integration (#355) without changing permission rules, row visibility, attenuation, or capability field shapes: isolated MCP savepoints (`isolated_config`) now defer `GlobalConfig`, `SHELL_SUMMARY_CACHE`, and `ORPHAN_OVERVIEW_CACHE` invalidations so rolled-back previews never bust live caches and committed steps invalidate strictly post-commit; MCP execution avoids holding `User(actor.id) FOR UPDATE` ahead of Wave 4A's canonical advisory/row lock hierarchy, sorts batch orphan resolutions deterministically, and re-verifies actor/connection authority via `FOR SHARE NOWAIT` at commit; MCP `admin.update_log_config` overlays persisted prior rotation state and publishes multi-worker rotation config plus awaited config-cache invalidation post-commit; `route_console_logs_to_stderr()` redirects async queue console handlers for operator CLIs; and the frontend enables silent 401 refresh with per-attempt `X-CSRF-Token` resolution on `/api/v1/auth/connections*` and single-retry silent refresh on `/api/v1/auth/logout-all` while preserving Origin, CSRF, and session ownership enforcement.

On 2026-12-17 (Deep Review Round 2), final adversarial verification closed all remaining capability-projection, concurrency, caching, and CI edge cases: `prepare_kri_update` now rejects `PATCH`/`PUT /api/v1/kris/{id}` with `409 Conflict` when the parent Risk is archived (after department authz), and `kri_capabilities` gates mutation/value/link flags on `is_effectively_archived` while keeping `can_restore` on `kri.is_archived`; `can_create_issue` across `risk_capabilities`, `control_capabilities`, `kri_capabilities`, and `vendor_capabilities` aligns exactly with `create_contextual_issue_detail` (requiring a non-null resolved department and writable scope, excluding cross-department KRI reporting owners and cross-department Vendor outsourcing owners); `restore_asset_detail` acquires a `FOR UPDATE` row lock via `load_asset_for_update` before checking `assert_no_pending_asset_mutation`; `_is_direct_loopback_probe` rejects `Forwarded` and `X-Real-IP` in addition to `X-Forwarded-For`; `_config/lookup.py` clears local caches on `configure_config_cache_redis` and prior to advancing `_observed_redis_epoch`; SQL-grouped Vendor drilldowns guard empty `CASE` sort expressions; and `RiskCommitteeSection` / `IctCommitteeSection` clear cached committee queries and immediately render `<ReadAccessDeniedState />` on background-refetch HTTP `403`/`404` while `useRiskDetailState` resets sidecar collections on `loadOutcome === 'unavailable'`.

On 2026-12-17 (Deep Review Round 1), security, authorization, caching, and runtime hardening fixes resolved every audit review finding: `RISKHUB_FAST_TEST_KDF` now requires an active pytest process and fails closed in `validate_settings_for_runtime` whenever non-debug runtime is started; `record_kri_value_intake` enforces `_assert_kri_submit_access` before archive-state conflict checks to eliminate cross-department archive-status enumeration; `risk_capabilities` aligns `can_create_issue` with writable risk scope (`create_contextual_issue_detail` `include_kri_reporting_owner=False`) so read-only cross-department KRI reporting owners receive `can_create_issue=false`; `/api/v1/livez` and `/api/v1/readyz` rate-limit exemptions are restricted to direct loopback probes without `X-Forwarded-For`; global config cache lookups guard against concurrent invalidation write-backs, use a `_MISSING` sentinel instead of caching caller defaults, await Redis epoch invalidation, wire `app.state.redis` in `bootstrap_runtime_services`, and stop caching uncommitted `total_assets_value` rows; ICT Register DQ and committee revision keys include `ActivityEntityType.APPROVAL`, `(MAX(id), COUNT(id))`, and a parameter-value digest; `quarterly_metric_snapshots.department_id` uses `ondelete="CASCADE"` with orphaned department rows deleted during migration; `PostgresAdvisoryLockProvider` invalidates connections on unlock/ownership/cancellation failure; and `IctCommitteeSection`/`RiskCommitteeSection` fail immediately on `403`/`404` without retry while preserving stale cards on background refetch failures.

On 2026-12-17 (Wave 3), database, middleware, backend query, and frontend bundle optimizations reduced per-request SQL/Redis round-trips and cold bundle sizes without changing authorization policy, row visibility, or capability field shapes: `backend/app/api/deps.py` uses `joinedload` for role/department and reuses request-scoped JWT decoding from pure-ASGI middleware while keeping `AccessScope.MANAGER` hydration and live native session/factor validation (`validate_installation_binding_and_factor`); dashboard, department detail (now permission-gating withheld metric queries before execution), ICT committee (revision-keyed 15s cache), approval queue, unread notifications, orphaned items, ICT workbook parameters, and register listings consolidate queries and batch lookups under unchanged visibility predicates; and frontend auth/preferences schemas use zero-`zod` strict runtime validators preserving exact `capability-catalog.json` parity while moving `PrincipalQueryBoundary` into `ProtectedApplication` and migrating committee tabs to React Query.

On 2026-12-17 (Wave 2), test-harness and CI speed optimizations added test-mode-only hooks (`RISKHUB_FAST_TEST_KDF` in `backend/app/core/security.py` with production Argon2id preserved whenever unset and in all KDF policy tests; `import.meta.env.MODE === 'test'` reset hooks in `frontend/src/services/authConfig.ts` and `frontend/src/services/session/store.ts`), routed `useKriDetailState` archived history-correction checks strictly through `resolveCapabilityFlag`, and moved `list_control_risk_links` monitoring-context lookup ahead of in-memory link redaction in `backend/app/services/_control_execution/link_governance.py`. Production authorization, capability shapes, session policy, and password hashing parameters are unchanged.

On 2026-12-17, Wave 1 security and business-logic remediation aligned runtime enforcement and capability projections with the documented contracts: ICT Register DQ previews and violation drill-downs now enforce canonical Process and Asset row visibility (`process_visibility_clause` / `asset_visibility_clause`) in addition to Vendor and Risk row visibility; `GET /api/v1/processes/{id}/risk-links` and `GET /api/v1/risks/{id}/process-links` now enforce canonical Process row readability and anti-enumerating `404` responses; Asset archive evaluates `protected_vendor_edit` independently of `protected_asset_edit`, Asset edit validates name/owners/department before queuing governed proposals, and Asset delete/restore enforces `can_read_asset_record`; Vendor/Contract/Sub-outsourcing and Asset restores enforce pending governance locks; Threat combined `PATCH` preserves and atomically applies all modified fields under governed steward reassignment; KRI creation, value submission, and history correction reject archived KRIs and archived parent Risks (`409`), legacy pending `EDIT` approvals auto-reject when the target or parent Risk is archived, KRI delete approval intake sets `requires_privileged_approval` from parent Risk priority/score, and KRI history correction auto-closure targets `Issue.source_id == entry.kri_id` on the latest period only; disabling `risk_edit_priority` no longer bypasses sensitive-field approval on Priority Risks; Issue scope includes direct cross-department `Risk.owner_id`, keeps KRI reporting-owner access via `IssueLink.risk_id` read-only, and enforces writable scope on `POST /api/v1/issues/contextual`; owning Department Heads can respond to Risk Questionnaire clarifications (`can_act_on_questionnaire`); batch orphan repair commits atomically; and frontend detail/approval/governance caches invalidate cleanly while `useKriDetailState` fails closed on archived KRIs.

The Platform Admin role controls the private ChatGPT and Codex installation through
`GET` and `POST /api/v1/admin/ai-integration`. Each change requires the current
revision. Approval also binds the exact operator-verified registration to the installation.
A CRO cannot administer the installation. The enabled default has no authority until
setup succeeds and a person links their own account. Disabling rotates the installation
epoch, invalidating all earlier connections. Re-enabling an unchanged installation
allows people to create new links. A changed registration requires fresh approval.

The signed registration includes the Codex package format. Changing the format
requires a new decision and workspace approval. Localized labels in the editor
and review screen refer to the same restriction keys and policy revision.

Both due-soon and overdue KRI lists apply the existing Risk read and row
visibility checks. The reporting owner takes precedence over the fallback Risk
owner. Loading that fallback with the visible Risk keeps browser and linked
results consistent. Each link points to the KRI in the visible row. Opening it
still requires the ordinary detail permission and scope checks.

A plugin call is bounded by the signed-in grant, current authority and installation
limits. Web role and account changes reduce active grants in the same transaction.
The plugin checks the intersection again on use and renewal. Department, manager,
ownership, archive and field rules run through the same endpoint dependencies and
response models as the browser. The Platform Admin can review connection and
request metadata without receiving business evidence from another account.

Connected Applications shows only the authenticated person's grants.
Approval requires a recent native or Entra sign-in bound to the installation,
a valid browser session, a one-time request, the trusted Origin and CSRF proof.
The MCP resource accepts a separate, short-lived, audience-bound token and
a signed interactive request. Web tokens and plugin tokens cannot be exchanged
for one another. Disconnect, token replay, account recovery and global sign-out
take effect before another step can run. Ordinary logout ends web access only.

The personal review routes at `/api/v1/auth/connections/plans/{plan_id}` require
the current authenticated web user, the matching live grant and the unchanged
encrypted preview. The POST requires trusted Origin, CSRF and a proof derived from
the exact browser session and review version. A reviewed plan cannot be confirmed
twice. The agent can pass a plan ID only. At execution the signed client context,
current policy, version, effects and permissions are checked again. The business
change, receipt and audit or outbox rows share a transaction. Retries recheck
visibility before returning a result. Read, review and resolution remain distinct.

Linked business actions use the same permission, ownership and workflow checks
as the web operation. Link changes require separate reads of both endpoints.
An approval also respects installation limits on the action it would apply.
A KRI correction requires access to the exact history row. Opening a questionnaire
is a separate change from reading its history. A batch that skips any recipient
cannot execute. Each committee view and each component of a briefing has its own
authorization check. A missing component cannot contribute a zero to a total.

A release signature binds the private registration, both managed client versions
and the exact installed commit. An invalid, expired or missing decision disables
integration approval and access. A separately enabled synthetic installation
can accept a one-day rehearsal decision with pending operator checks. It still
requires admin approval, OAuth, signed interactive requests and normal policy.
Development builds and unqualified upgrades remain usable as web applications.

Both the web and linked direct-report views apply the Admin visibility rule
to the requested manager and to each returned report. This preserves the
personal view of inactive and cross-department reports. Apply the same
boundary to manager names and IDs on access rows and to selection in
a combined access edit. A missing manager and a hidden manager produce
the same validation response. General directory
search and assignment pickers retain their own policies.

Linked account administration uses the current roster projection and
the service that owns each field. Reject mixed unauthorized fields before
saving anything. A role edit binds the affected membership and effective
permissions. A delegated change cannot give the caller a new role, include
the caller as a new approver through fallback normalization, remove required
approval, or widen installation access. Direct web administration retains
its ordinary controls. Both account update paths obey an installation
block on either operation.

Only a Platform Admin can preview a stricter set of installation limits,
disable the integration, or revoke another active connection. Changing
installation policy requires a standalone confirmed plan. Changing the
revision invalidates the plan and all older pending reviews. After commit,
return only a completion receipt. Reinstatement, new registration approval
and any widening of limits require the web console.

Linked native invitations, resends, cancellations and reset requests use
the existing installation, delivery queue and rate limits. A proposal
cannot consume a delivery attempt. Personal credentials, MFA challenges,
recovery, independent proofs and emergency re-enablement stay on trusted
screens. Entra import and status checks require the installed provider.
A provider failure cannot partially save a bulk check.

The platform operations view omits free-form log content and diagnostic
payloads. Log changes and quarterly capture require confirmation.
Governed orphan reassignment uses the authorized detail and candidate
views. Platform mapping repair omits underlying business labels and cannot
replace the independent accountability process.

Linked ICT actions use eligible owner and department pickers and verify both
ends of each relationship. A record-only Vendor owner gains no authority over
contracts or other Vendors. ICT quality answers count only the rows available
to the caller. Bulk inbox changes must update the precise reviewed set.

A native export uses the corresponding web route at preparation and again
at collection. Both aliases for a report honor the same plugin restrictions.
Only the original user with an active link may inspect a download through
`GET /api/v1/auth/connections/downloads/{download_id}`. Collection uses POST
at the same address with browser authentication, trusted origin, CSRF check
and a proof bound to that browser session. The reference expires after ten
minutes or one successful collection. No file or reusable access token lives
in the URL. No third-party transmission is available.

Asset, Process and Vendor detail pages link a related record when the
relationship includes a resolved name and the user has read access to
that register. An unresolved link stays descriptive and never exposes a
raw identifier as a substitute for a name. The destination still checks
access to the record. Returning to the source restores the user's place
without changing access or approval state.

Directory, owner, department, approval and Go to searches match Czech
and Slovak names with or without accents. Matching applies within the
existing visibility and capability predicates. Results retain the original
names and identifiers. A match never authorizes a record update or an
approval decision.

Dashboard totals, committee links and data quality results refer to records
visible to the signed-in user. Committee process totals include archived
processes. Changing a filter, opening a result or returning to a saved
position never grants access. The destination checks its own permissions.

Register actions and pending change badges use the capabilities on each
returned row. A pending archive can coexist with an active record. Clearing
an access filter restores the caller's visible directory. Changing a link
search requires a fresh selection before confirmation. None of these display
or navigation changes alter role permissions or approval decisions.

On 2026-12-16, `GET /api/v1/auth/csrf` began returning the double-submit
proof in `X-CSRF-Token` on its uncached 204 response. The matching cookie is
HttpOnly. The browser sends the two values together for the protected write.
The server still checks the origin and compares both values before proceeding.
The proof grants no session, role or resource access.

The offline ICT importer reads organization and supplier details from verified
private inputs. The map contains source identities and synthetic assignments.
The separate approver, protected scenarios, digest validation, transaction
boundary and runtime permissions remain unchanged.

On 2026-12-15, 19 service packages switched to fixed import targets for
their lazy exports. All 459 exported names still resolve to the same
objects. The user seed script now counts users in the database after
commit and no longer loads every user record for its summary. The changes
preserve role assignments, ownership checks, approval decisions and API
capabilities.

On 2026-12-15, session, approval and register checks began enforcing their
required inputs even when Python runs with optimization. An ownership bridge
must resolve both foreign keys before use. Unknown or invalid password hashes
still incur the current verification cost and always fail authentication.
The process approval query uses SQLAlchemy expressions for JSON membership
on SQLite and PostgreSQL. Exact proposal matching, ownership and archive
filters, role grants and capability responses remain unchanged.

The refresh-token migration grace path checks the HS256 signature, expiry
and token type before considering legacy claims. Tokens carrying either
issuer or audience must satisfy the complete modern contract. Production
continues to require migration grace to be disabled.

On 2026-12-15, the sidebar began reserving space for its scroll hint while the
authorized links overflow. Reaching the bottom hides the hint without moving
the link under the pointer. The list still comes from `getGroupedSidebarNav`.
Route permissions, badge visibility and server authorization are unchanged.
See the first-click and keyboard checks in `desktop-boundary-overflow.spec.ts`.

2026-12-14: #223 lint-plugin upgrades are not authorization changes. frontend/src/pages/detail/useProtectedDetailShell.tsx keeps its per-owner-epoch archive/cancellation double-submit locks in a ref instead of a mutated useMemo object, with the same reset rule; frontend/src/pages/shared/collectionPageState.ts tracks which query its snapshot belongs to in state as well as in the ref, so forQuery is render-pure (TCapabilities typing unchanged); frontend/src/components/approvals/PendingChangePanel.tsx moves its pending_change.* key list (including cancel) to pendingChangePanelKeys.ts. can_cancel/can_archive/can_restore checks, capability fallbacks, route gates and backend authority are unchanged.

2026-12-14: UI-consistency (#184/#185/#186/#187/#188/#189/#190/#191) changes are presentation-only. frontend/src/components/LinkManagementDialog.tsx takes the closed DialogShell wide purpose width; frontend/src/components/issues/remediation/AssignmentSection.tsx changes the assign button variant inside the unchanged canWrite condition; frontend/src/components/layout/Sidebar.tsx drops the decorative gradient behind the more-destinations hint; frontend/src/components/vendor-form/VendorFormContainer.tsx changes the cancel button variant and keeps the dirty-leave guard; frontend/src/pages/SettingsPage.tsx moves the tab panels onto the content-tab recipe and the Card primitive while the profile tab still receives can_manage_own_credentials from user.me_capabilities.identity. #188 renders linked records through the shared RelatedRecordSummary and the Card primitive: frontend/src/components/kri/KRIGaugeCard.tsx, frontend/src/pages/controls/ControlDetailOverviewTab.tsx, frontend/src/components/risks/detail-overview/RiskLinkedVendorsSection.tsx and frontend/src/components/kris/KRIDetailOverviewTab.tsx pass their existing navigation or quick-view handler as the summary's one click action (the action prop is a click target, not an authorization action) and render the same records, while frontend/src/components/dashboard/IctCommitteeSection.tsx and frontend/src/components/layout/Sidebar.tsx swap the retired glass-card class for the Card surface. #191 renders the frontend/src/pages/dashboard/DashboardRiskSections.tsx and frontend/src/pages/vendors/VendorOverviewTab.tsx sections in place without Framer entrance wrappers, so the canReadDepartments and canUseDepartmentFilter props and the canViewLinkedRisks, canViewLinkedControls, canViewLinkedKris and canViewAnyLinkedExposure conditions only move with the re-indented markup. The canWrite and can_manage_own_credentials gates, route gates, capability fallbacks and backend authority are unchanged.

2026-12-14: UI-consistency #186/#187 changes are presentation-only. frontend/src/pages/detail/DetailEditButton.tsx renders the ordinary Edit action for Risk, Control, KRI, Asset, Process, Threat and Vendor detail headers (frontend/src/pages/vendors/VendorDetailHeader.tsx included) inside each page's unchanged canEdit/canUpdate* condition; frontend/src/components/activity-log/ActivityLogFilterBar.tsx changes label visibility and the view-mode selector presentation while canViewEntityFilters and canFilterByDepartment still come from backend capabilities. Route gates, capability fallbacks, edit/approval behaviour and backend authority are unchanged.

2026-11-12: Synchronous CSV reports enforce 1,000 root rows, 10,000 related or replay rows, and 8 MiB output, rejecting oversized work with HTTP 413. Correlated ownership predicates preserve department scoping, active KRI reporting-owner and Control-owner exceptions, direct Issue ownership, and linked-context redaction. Final historical scope is rechecked after replay. Report endpoints share a five-per-minute principal-plus-client allowance. Existing read permissions, capability shapes and mutation authority remain unchanged.

2026-10-23: SSO discovery and JWKS requests reject cross-origin redirects and malformed redirect targets before issuing a session. Outbound policy rejections retain the existing provider-unavailable error contract. Issuer, audience, algorithm, claim validation, role/scope authority and capability shapes remain unchanged. Regression coverage uses the real guarded transport through `test_sso_token_service.py` and `test_outbound_egress_guards.py`.

Protected-detail cancellation reads backend `can_cancel` through `resolveCapabilityFlag`, matching the pending-change panel's strict true-only predicate. Canonical authenticated session ownership remains required before submission; backend mutation authority and capability shapes are unchanged.

Restore maintenance preserves the installed signing authority and cutover marker owner/group permissions, including managed root:service 0440 files. Backup evidence remains owner-only; unsafe links, writable ancestry and broader secret access fail closed.

Back to tree: [`docs/DOCUMENTATION_TREE.md`](../DOCUMENTATION_TREE.md)

> Version: 1.0
> Last reviewed: 2026-10-02
> Owner: RiskHub Maintainer
> Machine-readable mirror: [`authorization-capability-contract.json`](./authorization-capability-contract.json)
> Capability field catalog: [`capability-catalog.json`](./capability-catalog.json)

2026-12-14: #98 aligns direct Process and Asset orphan repair with the Vendor and Threat rule: the repair advances governance_version only when an owner or the owning Department actually changes, and a same-owner, same-Department repair still completes the orphan. Ordinary edits and approved replay keep advancing once; the impact-lock rejection is unchanged (409 before any write). Authorization, identity/reference locks, stale validation, audit attribution, outbox and commit boundaries and capability shapes are unchanged.

2026-10-14: Asset edit/archive cascade envelopes retain every captured downstream Vendor tier snapshot, version and lock independently of whether the Vendor approval policy triggers. The strict composite parser validates those impacts while snapshot visibility and resolver authority continue to use only actual triggering policies. Asset-enabled/Vendor-disabled requests can therefore resolve atomically; incomplete legacy envelopes remain malformed and expire without business mutation. Capability shapes, independent approval, current authority checks and S1 risk-scoring policy are unchanged.

2026-10-14: #271 and #272 give the remaining governed Vendor, Asset, Threat and Process operations shared domain application owners for operational writes, version advancement and validated orphan completion. Authorization, identity/reference locks, stale and derivation validation, audit attribution, proposal terminal transitions, outbox and named transaction boundaries remain caller-owned. Existing no-op exceptions, raw KRI reconciliation without Vendor increments and direct/approved cascade differences are preserved, including approved Process edits advancing downstream Vendors while direct edits do not. HTTP regressions reproduced and corrected pre-application autoflush omissions in Process and Asset accountability audit deltas while retaining audit redaction. Business rules, capability shapes and S1 risk-scoring approval policy are unchanged.

2026-10-14: #270 gives Vendor edit fields, version advancement and already-validated orphan completion one Vendor-domain apply owner used by direct mutation, approved replay and orphan repair. Existing authorization, identity/role locks, stale validation, audit attribution, terminal transitions, outbox and named commit boundaries remain caller-owned. Accepted edits retain one version advance; direct no-op edits and same-owner orphan repair retain their existing exceptions. Business policy, capability shapes and S1 risk-scoring approval rules are unchanged.

2026-10-14: #294 B4 gives notification proposal filtering and governed Process identity one domain-free canonical UUID4 SQL predicate. SQLite now rejects malformed hyphen positions and embedded NUL text; PostgreSQL retains strict lowercase UUID4 validation. SQL NULL propagation, caller-owned domain envelopes, requester/resolver visibility, mutation authority and capability shapes are preserved. Business policy is unchanged, including the existing risk-scoring approval rules; no production authorization bypass is established by this finding.

2026-10-12: The bounded #254/#255 read-model tranche routes Dashboard, monitoring-row and quarterly callers through fixed declared roots. Existing endpoint policy-ownership prohibitions, canonical range and visibility owners, live-by-default/explicit archive behavior, current versus stored/evaluation-time monitoring and replayed quarterly facts remain enforced. Binding-only migration does not change authority, population, transaction or historical reconstruction semantics; remaining classified boundaries are still separate.

Native identity actions use `MeCapabilities.identity` and access-row invitation/reset/recovery/directory capabilities from `backend/app/services/identity_capabilities.py` and `backend/app/schemas/identity.py`. External-directory capability is distinct from local user-directory visibility. Native mode rejects external direct/HTTP work before effects, keeps ordinary jobs/outbox, and labels external health `not_applicable`. Privileged recovery remains offline-required; pending recovery cannot be resumed. Both user-profile and access-profile PATCH adapters reject resumption with `RECOVERY_PENDING` before changing account state or revoking recovery authority. See [directory isolation](identity-directory-isolation.md).

Native bootstrap (#203) seeds only canonical references and distinct pending Admin/CRO Users under the identity lock. Restricted grants use the existing enrollment service; completion permanently closes bootstrap reissue. Reruns preserve role/scope, suspension and credentials. Operator abort revokes unused grants before verified artifact cleanup. See [bootstrap](identity-bootstrap.md).

2026-10-12: #260/#261 share protected detail read/cache/restore state and the Threat/Vendor/Asset/Process shell. Captured archive and cancellation targets are scoped to the committed route, record and principal; duplicate submits are blocked before rendering. Backend can_cancel/can_view_diff and existing reason requirements remain authoritative. Threat archive still accepts no reason. Entity forms, ownership guidance, Vendor issue/link state and useApprovalQueued are preserved.

## Governed resolver visibility — 2026-10-11

2026-10-11: #258 gives pending resolver snapshot-role membership one shared read-policy owner. Asset and Vendor visibility selects actual validated triggering policies, so unrelated disabled protected-edit configuration does not hide accountability-only work. Process retains snapshot-based scope and stale-policy cleanup visibility; Asset/Vendor/Threat retain their family-specific live-policy gates. Requester access, terminal history, locked decisions, bounded malformed expiry and permission/capability shapes are unchanged.

2026-10-12: #259 consolidates protected single-record read failures in
`isSingleRecordUnavailableError`: 403 and 404 clear protected detail data and
present the same unavailable outcome. Register lists retain their forbidden-only
rule; KRI restore rejection and create-capability classification remain separate.
Asset, Process, Threat, Vendor detail and Risk/Control edit loaders forward the
request owner's AbortSignal through the API client. Rendered route tests observe
the MSW request abort on navigation away. No permission or capability changes.

#262/#263 move all eight register URL working sets and layout-phase identity
commits into the shared module. Current-view exports use the committed list
snapshot with pagination removed. Domain scope, legacy filters, capability-driven
view reset, pending creations, historical exports and backend authority are
unchanged; rendered MSW coverage verifies export debounce and URL history.

## SQLAlchemy 2.1 typing migration — 2026-12-14

The SQLAlchemy 2.1 migration (#224, #330) retypes authz-adjacent queries without changing permission conditions, row visibility, 403/404 ordering or capability values: user, access-workflow, approval-queue and questionnaire visibility queries are annotated `Select[Model]` instead of `Select[tuple[Model]]`; label and department snapshot lookups in the approval-queue projection, register listings and governed-mutation lock plans drop the deprecated `Result.tuples()` (it returned the same result object at runtime); the governed Process relationship authorization snapshot keeps one precisely typed row per related resource type; the issue-link department resolver is typed `int | None`, and a department-less risk, control, execution or KRI is still rejected with 400 'Linked entity department must match issue department'; the department net-score map omits the None department key that no caller read. The single behaviour change: `POST /issues/contextual` for a readable risk, control, execution or KRI without a department returns 409 instead of an IntegrityError 500; unreadable sources still return 404 first. Regression: `test_contextual_create_fails_when_source_department_unresolved`.

## Architecture exception review

2026-12-15: Vendor, Process, Asset and Threat forms focus validation failures within the submitting form once its controls are enabled. Orphan resolution waits for the reason control to mount. A backend rejection still requires a reason even if the earlier capability snapshot did not. No authorization, lookup scope, payload or approval policy changed.

2026-12-15: Removed unused permission aliases, uncalled directory and questionnaire helpers, and obsolete KRI, register and approval paths. Notification list and count continue to apply the shared visibility predicate in SQL. Strict validation receives only the caller's linked approval IDs. The permission checks, 403 responses, capability values and visible rows are unchanged. The notification HTTP regressions check candidate IDs and query counts with different inbox sizes.

2026-12-14: The #254/#255 family B tranche declares the directory-identity, identity-access, auth-session and orphaned-items caller names; only orphan repair, the access roster and the login helper get narrow roles. Import-only: permissions, 403 details, capability values and row visibility are unchanged.

2026-12-15: #254 retires both pinned endpoint exceptions. Among HTTP adapters, only `controls.crud.detail` may import `control_capabilities` from `_control_execution` and only `dashboard.quarterly` may import `build_quarterly_comparison` from `_quarterly_comparison`. The declarations cover the existing objects reached through the public service modules. Runtime permission checks, capability values, row visibility and response schemas are unchanged.

2026-12-14: The #254/#255 family C tranche declares caller names for the Risk Hub configuration, Issue workflow, Issue register, Vendor governance, Vendor link, deadline execution, notification inbox, activity log query and admin telemetry packages and points every production caller at those package roots (import lines only). Two endpoint roles keep low-level names away from new HTTP adapters: `config_adapter` for the Risk Hub entity routes and `link_adapter` for Issue links. Four cross-package underscore helpers are renamed to public names without behavior change. Route guards, permission conditions, row visibility, capability values, transaction ownership and mutation behavior are unchanged; new HTTP tests pin that an Issue workflow transition and its outbox event, and an Issue update and its audit entry, commit together.

2026-12-14: Architecture exception review retires the two #254 capability-projection leaf imports: Risk and Control capability builders now use the declared Questionnaire and Control-execution package names. The unused `can_view_loaded_vendor` and `can_view_vendor_link` exports are deleted; the remaining 25 private capability exports form a durable ADR-001 declaration in which every name needs a production caller. The orphaned-items Governance gate and the Vendor-report role gate move unchanged into shared endpoint dependencies (reports:read is still checked before the Vendor-report role), so a denied caller's 403 is now raised during dependency resolution, before path, query and body-schema validation (422) and export-format handling (410). For a reports:read caller without a Vendor-report role, both Vendor-report download routes now return 403 instead of 422 for an unsupported format such as `pdf` or a non-integer `department_id` (and, on the annual report, a missing or out-of-range year), and 403 instead of 410 `excel_export_removed` for `format=xlsx`. On the six orphaned-items routes, a caller denied the Governance gate gets 403 instead of 422 for an invalid path, query or body field. Malformed JSON request bodies are decoded before dependencies run and still return 422 to every caller, unchanged. Regressions: `test_vendor_report_role_gate_denies_before_export_format_resolution` and `test_governance_gate_denies_before_request_validation`. The access-management and directory-admin helpers remain an exact, non-increasing ADR-011 registry. Permission conditions, 403 details, capability values and row visibility are unchanged.

2026-10-11: The #254 two-package pilot declares existing Questionnaire and Control-execution service exports and narrower HTTP caller classes in their owning packages. Static import/member checks preserve lifecycle and governed adapter boundaries; two existing service-only leaf dependencies remain explicit, expiring exceptions. Public compatibility exports, runtime permissions, capability values, transaction ownership and mutation behavior are unchanged. This pilot does not complete the remaining classified architecture migration.

2026-09-06: Architecture exception review routes RiskHub configuration and Vendor archive/restore commits through the shared rollback boundary. Mutation plus audit remain atomic; authorization guards, row visibility, capability exports, and permission semantics are unchanged. The existing four-module auth baseline and 27 public capability exports were reviewed and renewed through 2026-12-05.

## UI-consistency remediation (presentation only) — 2026-10-01

Wave W8 (roadmap 3a–3d, 2026-10-02) migrates Risk Hub admin, Risk/Control/KRI/Issue,
Settings/Users/Access/Admin console and Asset/Process/Threat onto the `components/ui`
primitives with the same gates: Risk Hub rows keep `can_update`/`can_delete`/`can_restore`
(a blocked edit or archive stays visible but inert with its reason), Issue remediation
keeps `canWrite`/`canApprove`, Access rows keep `actionModel.canEdit`,
`canChangeActiveStatus` and `onManageIdentity`, native lifecycle actions keep
`allowed(operation)`, and admin sessions keep `canRevokeSessions`. The shared
`frontend/src/components/approvals/PendingChangePanel.tsx` replaces the Asset, Process
and Threat pending panels: reason, requester and diff only with
`pending_change.capabilities.can_view_diff`, cancel only with `can_cancel` (Process now
hides reason/requester without `can_view_diff`, as Asset/Threat did). Ownership banners
keep the `authz.canViewGovernance` gate; register pending badges only display the
existing `has_pending_*` row flags; risk net-band links carry band codes mapped to the
stored value before the request. The create-page gate
(`frontend/src/pages/shared/FormCapabilityGateState.tsx`) announces a denial again
(`role="alert"`, as before W7) with the same loading/denied/error outcomes. Backend
authority is unchanged.

Wave W9 (roadmap 3e–3i, 2026-10-02) migrates questionnaires, Governance/Activity log/Audit
trail/Notifications/Departments/Docs, the dashboard and ICT committee, the Vendor module and
the login/public surfaces with the same gates. The Vendor pending panel is folded into the
shared `frontend/src/components/approvals/PendingChangePanel.tsx` (reason, requester and diff
only with `pending_change.capabilities.can_view_diff`; cancel only when the page passes it on
`can_cancel`); Vendor link removal blocked by a pending Process change stays visible but
inert with its reason; Vendor contracts, sub-outsourcing and register links keep their
capability flags and send the stored closed-list codes unchanged (only labels are
translated). Report downloads keep `can_download_annual_report` /
`can_download_dora_register`; Vendor ownership banners keep `authz.canViewGovernance`; the
Sidebar logout, login SSO / sign-out recovery and dashboard export buttons keep their busy
guard through the `Button` loading state. Login (SSO, demo, native, loading and error
views) moves onto `AuthFrame`; the production SSO copy follows the active i18n language
only, with no change to the auth flow. Backend authority is unchanged.

Wave W10 (roadmap Phase 4 cleanup, 2026-10-02) changes presentation and one read-only list
sort; no capability flag, route gate, mutation or payload changes.
`frontend/src/pages/GovernancePage.tsx` drops its duplicate in-page
`authz.canViewGovernance` check (NAV-05): access stays owned by the route-level
`GovernanceRouteGuard` in `frontend/src/routing/business.tsx` (asserted by the routing manifest
test), and the backend still authorises every orphan call.
`backend/app/services/_register_listings/issues.py` lets `GET /issues` sort by `department_name`
and `owner_user_name` (PG-42) through aliased Department and User outer joins with nulls last; the
scope clause, filters and returned fields are unchanged and the names were already part of
`IssueSummary`, so no new data is exposed. `ExecutionLogModal`, `KRIValueModal` and
`KRIHistoryEditModal` gain the `useDirtyTaskGuard` close confirmation only (same submit calls);
issue history is paged (`skip`/`limit` 25) behind the same `can_view_activity_history` gate;
error text renders through `translateUiMessage`. `frontend/src/components/layout/Sidebar.tsx` only
moves its active and badge styling from `sidebar.css` onto theme tokens, with unchanged
navigation projection and visibility predicates. `ConfirmDialog` drops its deprecated `variant`
and `showInput` props: `UsersPage` (deactivate/reactivate), `SessionsPanel` (revoke),
`ApprovalsPage` (cancel), `PendingChangeCancellationDialog` and the dirty-task guard pick an
`intent` instead, with the same open conditions, handlers and `isLoading` guards. Backend
authority is unchanged.

Wave W7 (roadmap 2.4–2.13) adds confirmations and shared page patterns only.
Archive, unlink, pending-creation cancel and batch-send actions open a
`ConfirmDialog` that calls the same API with the same arguments; the archive reason
is required only where the backend routes the archive through approval, and the
backend still enforces it. Approval-queued outcomes stay on the entity page
(`useApprovalQueued`). Detail headers (`EntityDetailHeader`/`PageHeader`) and tabs
(`TabList`) keep the same `canUpdate*`/`canArchive*`/`canRestore`/`canCreateIssue`/
`canRecordValue`, `business_edit_blocked` and `pending_change.capabilities.can_cancel`
gates; `IssueNewPage` uses the shared create-capability gate (never renders the form
without `can_create`). Dashboard view tabs keep the committee capability projection,
and the ActivityLog/AuditTrail/IctRegisterDq gate lines are re-indented only.
Navigation projection, route gates, capability fallbacks and backend authority are
unchanged.

Wave W6 (roadmap 2.1–2.3) moves the 27 `DialogShell` owners onto the v2
header/body/footer API and swaps colour classes for design tokens elsewhere. Every
action keeps its gate: `isEditable && canSaveDraft` / `canSubmitQuestionnaire` in
`RiskQuestionnaireActions.tsx`, `authz.canViewGovernance` on the asset detail page,
the break-glass reason/hours checks, and the role/department save and delete guards.
The busy state still disables submit and every close path. Navigation projection,
route gates, capability fallbacks and backend authority are unchanged.

Wave W5 of the 2026-09-30 frontend UI audit (§4.14, §4.20) changes markup only:
`frontend/src/components/layout/Sidebar.tsx` renders the shared `BrandWordmark`;
`frontend/src/pages/detail/EntityDetailHeader.tsx` and
`frontend/src/pages/departments/DepartmentDetailHeader.tsx` add labelled back and
breadcrumb navigation plus the per-route document title; the Threat
`business_edit_blocked` edit view renders through `EditBlockedState` with the same
`resolveCapabilityFlag` gates (including `pending_change.capabilities.can_cancel`).
Navigation projection, route gates, capability fallbacks and backend authority are
unchanged.

## Completed session capability projection — 2026-09-27

Every completed shared session response, including Entra/development login and
refresh, carries current `MeCapabilities` and identity action metadata. Native
partial challenges still carry no ordinary session. Directory controls consume
the same backend projection as `/auth/me`; role, permission and provider authority
remain unchanged.

## Identity foundations — 2026-09-07

Group 1 (#193–#196) adds independent local suspension and a serialized last-effective-
platform-admin guard. A CRO cannot substitute for platform identity administration.
Actual password, role/scope/department/manager, local suspension, and manual recovery-
address changes revoke refresh authority and advance the User version transactionally.
Production bearer/refresh version authority excludes absent and boolean values.
`can_resume` and explanatory status/field-ownership metadata are backend projections;
they never replace mutation checks. Entra identity fields remain upstream-owned,
while RiskHub department and business access remain local. Binding admission and
migration/rollback limits are specified in [ADR-018](../adr/ADR-018-identity-foundations.md)
and [identity foundations](./identity-foundations.md). Native production remains
unavailable until #208; this is not a second authentication or authorization system.

## Native recovery — 2026-09-12

2026-10-12 (#200): Credential completion preserves all existing authority, factor,
purpose, browser and target checks. Its audit reports newly revoked grant rows as
`artifact_revoke_count`, independently of refresh-row `revoke_count`; the legacy
session invalidation return contract remains the refresh count. Privileged-target
web recovery and recent-auth denial now emit an enumerated, nonsecret audit event
before any proof/factor consumption, without changing the offline-only boundary.
No role, capability, permission, session admission or production-admission change
is introduced. See [native credential contracts](identity-local-credentials.md).

Factor replacement and recovery-code regeneration require single-use recent proofs.
Ordinary assisted recovery requires an active platform admin and a proof bound to
the target, expected authority version, operation and proposed address. Admin/CRO
and global access/recovery-management targets require two independent signed offline
approvals under maintenance. The sole last-admin exception issues a restricted grant
for the existing User, without changing role, scope or business ownership.

`local_recovery_pending` denies login, refresh and bearer authority under both MFA
policies. Recovery cannot clear local suspension. Completion verifies current locked
authority, the approved password/address changes and a new factor, then revokes all
old sessions and artifacts atomically. Browser proof binding covers `/api/v1` so the
admin recovery adapter can verify the same protected cookie. Native production
admission remains closed until #208. See [the operator contract](identity-recovery.md).

## Native credentials — 2026-09-12

Group 2 (#197–#200) implements native password/none identity as a component-tested,
not-yet-released profile. `LOCAL_MFA_POLICY=required` (default) requires MFA enrollment;
`optional` permits verified password-only users and platform admins. Confirmed factors
remain required under either policy. Login returns restricted challenges until the
account's policy is satisfied, then issues the existing session. Authentication method,
confirmed factor generation when applicable, installation identity,
full-authentication age, active role, and User version are validated by the common
bearer/refresh boundary. Native sessions retain the original eight-hour authentication
limit through rotation. Entra/hybrid development response semantics remain unchanged.

Native invitations, resend/cancel, delivery status, and admin reset-link requests are
platform-Admin-only; CRO business-access authority does not include credential lifecycle.
Generic user creation and password/recovery-email PATCH cannot bypass invitation or
verified recovery. Self-service credential/email mutations require single-use recent
password proof plus a factor when enabled or required, bound to the exact operation and target; password reset does
not remove MFA. All completed changes invalidate old sessions and outstanding grants
transactionally through the existing auth workflow. No new business role, permission,
or frontend action gate is introduced. Group 3 capability publication and assisted
recovery use the dedicated [recovery contract](identity-recovery.md); native production admission stays closed until #208.

See [native credential implementation](./identity-local-credentials.md), the generated
[wire contract](./identity-local-auth.openapi.json), and public regression tests in
`test_local_identity.py`, `test_local_identity_postgres.py`, and
`test_local_identity_delivery.py` for enforcement and failure outcomes.

## Native production admission — 2026-12-14 (#208, ADR-019)

#208 replaces the unconditional native production denial recorded in the
2026-09-07 and 2026-09-12 sections above with the complete secure-profile check of
[ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md):
`enforce_identity_release_admission` admits Entra unchanged and admits
`password`/`none` only when `native_secure_profile_violations` is empty. Entra and
native are separate, explicitly selected deployment methods; neither falls back to
the other. Earlier statements that native production is unavailable or closed until
#208 are historical. Business roles, permissions, capability values and shapes,
session admission and recovery dual control are unchanged.

## Purpose

RiskHub authorization is a business-policy contract, not only a set of route
guards. This document maps each major protected action to the backend guard,
service policy, response capability metadata, frontend gate, tests, and known
gaps that must stay aligned.

This is an audit and maintenance artifact. It does not introduce SQL RLS, route
changes, schema changes, or auth/session wire changes.

On 2026-10-10, issues #256/#257 centralize governed Process, Process-extended,
Asset, Vendor and Threat resolution guards. Reject requires a non-blank reason;
cancel and authorized resolution expire malformed envelopes, including tampered
privileged-pending status, without business mutation. Expiry releases impact
locks exactly once through the shared terminal module. Locked live actor checks,
family resolver authority, requester-only cancellation, and ordered locks remain
mandatory. This changes no route, visibility, capability field, or approve replay.

On 2026-09-10, issue #161 made consequential frontend actions recoverable
without changing authority. Questionnaire Save, Submit, clarification creation,
and clarification response apply their backend-authoritative mutation responses
directly; a protected 403 or anti-enumeration 404 from an independent outer
reconciliation leaves that committed result visible as stale, while a protected
initial or explicit authoritative read clears questionnaire content and actions.
Approval resolution repeats only the actor-safe readable governed or legacy
change projection and remains gated by per-row capabilities plus backend
revalidation. Asset, Process, Vendor, and Threat pending cancellation is visible
only when the pending projection exposes `can_cancel` and submits to the existing
ADR-016 cancellation authority after target confirmation. Reason-taking archive
and link owners preserve input and local error state until the backend accepts a
direct or queued outcome; this recovery behavior grants no action. Route guards,
visibility, mutation, decision, and cancellation authority, response schemas,
capability fields, and permission semantics are unchanged.

On 2026-09-02, issue #163 aligned Risk form suggestions with the existing
`AUTHZ-RISKS-READ` contract: `/lookups/risk-filters` now derives its distinct
process, subprocess, and category vocabulary only from live Risks admitted by
the canonical `risk_visibility_clause`. Risk and Control register pending
badges now consume their row-projected pending capabilities without a separate
approval-queue read, and optional Risk/KRI detail collections clear retained
data after a protected 403. These changes enforce existing row visibility and
capability authority; permission requirements and capability field shapes are
unchanged.

On 2026-09-01, issue #162 made frontend session work principal-owned. Auth
configuration and session bootstrap now start concurrently, while the protected
application remains unmounted until configuration succeeds; an unavailable
configuration fails closed. Session bootstrap, refresh, authenticated API
responses, and protected query data are fenced to the principal that started
them, so a late result cannot repopulate or replay work for a different or
anonymous principal. Same-principal token refresh retains its query cache.
These are frontend runtime ownership and ordering safeguards only. Backend
authorization and session authority, route guards, row visibility, mutation
authority, response schemas, capability fields, and permission semantics are
unchanged.

On 2026-08-30, issue #158 checkpoints 1-4 moved URL-owned register/task state,
dirty-task navigation blocking, and truthful collection/request outcome
presentation behind bounded frontend workflow helpers across Issue
quick-create, Vendor form, Activity Log, register/detail/create/edit pages, and
shared register query state. Shared collections now tag successes with the
normalized query identity, mask data owned by a different query during render,
retain safe stale data only for the same query, fence late responses, and clear
protected collection data on a confirmed 403. Shared detail presentation maps
protected 403 and 404 responses to the same non-leaky unavailable outcome. The
new `vendorForm.mappers.ts` helper only resolves the existing
`protected_change_requires_approval` capability for Vendor form presentation.
These are frontend architecture and truthful-state presentation changes only.
Backend authorization remains authoritative; route guards, row visibility,
mutation authority, response schemas, capability fields, fallback precedence,
and frontend gate semantics are unchanged.

On 2026-08-26, issue #145 moved ICT Committee display ordering, drill-down
destinations, semantic tones, matrix cells, narratives, and RoI presentation
behind the pure `buildIctCommitteePresentation` model. `IctCommitteeSection`
retains the existing data-fetch, refresh, and backend-403 boundary. Route and
session authorization, backend enforcement, row visibility, response schemas,
capability fields, and frontend gate semantics are unchanged.

On 2026-08-18, issue #125 serialized the three CRO-managed risk-threshold rows
with one deterministic PostgreSQL lock order before tuple validation and atomic
value-plus-audit commit. Missing peers continue to use canonical defaults
without implicit creation, and non-threshold configuration retains its
single-row path. CRO-only mutation authority, route guards, row visibility,
response schemas, capability fields, and frontend gates are unchanged.

On 2026-08-17, issue #127 required every Risk-Control POST and DELETE
orientation to authorize the managing entity first, then require canonical
read permission and row scope for the opposite target before its load, existing
target write guard, or link lookup. Unreadable targets are concealed as the
same 404 as missing targets; authorized custom roles retain link authority.
Capability fields, frontend gates, response schemas, and transaction boundaries
are unchanged.

On 2026-08-17, issue #123 deepened confirmed refresh-token replay containment
under a per-user transaction lock: the confirming transaction revokes every
active refresh session, advances `token_version` once, and records one complete
containment audit through the named auth-session workflow boundary. Repeated or
concurrent stale-token presentations are idempotent. Permissions, scope,
capability shapes, business-action authority, token format, wire responses, and
frontend gates are unchanged.

On 2026-08-23, issue #110 moved access-roster and access-update policy failures in `backend/app/services/_access_workflow/policy.py` from FastAPI `HTTPException` to the existing ADR-003 domain taxonomy. `ValidationError`, `AuthorizationError`, and `NotFoundError` retain the existing 400, 403, and 404 projections through the application domain-error handler. Direct policy tests cover the migrated failures, and the access-workflow architecture test keeps that context transport-neutral. Detail strings, actor authority, row visibility, capability fields, frontend gates, and transaction behavior are unchanged.

## Architecture Principles

- Backend enforcement is authoritative for protected data and mutations.
- Frontend gates mirror backend policy and must prefer backend `capabilities`
  metadata when available.
- Local frontend permission checks are compatibility fallbacks only. They must
  not become the sole authority for protected backend mutations.
- Protected business views default to least privilege and server-side scoping.
- Policy changes must update this file, the JSON mirror, business logic docs
  when user policy changes, and the testing guide when verification changes.
- Architecture-only refactors of authz-sensitive files must update this file and the JSON mirror, even when public policy is intentionally unchanged.
- Backend/frontend capability field-shape drift is validated by the compact
  [`capability-catalog.json`](./capability-catalog.json); it does not replace
  this contract matrix as the source of action semantics.

External references used for this contract:

- [OWASP Access Control](https://owasp.org/www-community/Access_Control)
- [OWASP Application Security Verification Standard](https://owasp.org/www-project-application-security-verification-standard/)
- [OWASP access-control checklist](https://devguide.owasp.org/en/04-design/02-web-app-checklist/07-access-controls/)
- [NIST SP 800-162 ABAC](https://csrc.nist.gov/pubs/sp/800/162/upd2/final)

## Vocabulary

| Term | Meaning in RiskHub |
|---|---|
| Actor | The authenticated user and their role, permissions, scope, department, and ownership relationships. |
| Resource | The protected object or collection: risk, control, KRI, vendor, approval, report, dashboard metric, user, role, department, issue, or orphan. |
| Action | The operation being attempted: read, write, execute, approve, export, archive, restore, link, submit, resolve, or administer. |
| Backend guard | FastAPI dependency or endpoint-level authorization check, usually `require_permission`, `require_business_permission`, or a resource helper. |
| Service policy | Shared business authorization logic under `backend/app/core/_permissions/` or `backend/app/services/_*/`. |
| Privilege tier | Resolved per-approval boolean fivefold (`is_privileged`, `is_primary_approver`, `is_requester`, `scenario_match`, `privileged_scenario_match`) returned by `approval_scenario_policy.resolve_approval_privilege_tier`. |
| Privilege context | Per-request privilege bundle resolved by `backend/app/services/_approval_execution/privilege_context.py` and injected via `Depends(get_privilege_context)` on approval endpoints. |
| Response capability | Backend-computed action metadata returned to the UI, for example `can_update`, `can_archive`, or `can_request_correction`. |
| Frontend gate | UI visibility or route guard. It is a convenience layer and never replaces backend authorization. |
| Test evidence | Backend, frontend, or E2E tests that prove a contract row remains true. |

## Maintenance Rule

Update this contract and its JSON mirror whenever a diff changes any of these:

- endpoint guards or dependencies;
- service-level authorization policy;
- role, permission, scope, ownership, or approval authority behavior;
- response `capabilities` shape or semantics;
- frontend route gates, action gates, or capability fallbacks;
- report, export, dashboard, department, or vendor-linked visibility;
- tests that define the expected authorization behavior.

For architecture-only refactors, record the moved internal module and state whether user-visible policy changed.

If the business policy itself changes, update [`../BUSINESS_LOGIC.md`](../BUSINESS_LOGIC.md).
If the verification path changes, update [`../TESTING.md`](../TESTING.md).

Latest architecture-only note: Risk Hub config capability builders and
service-level permission checks were reconciled on 2026-05-06 by moving
role/department/risk-type/approval-scenario capability construction and
service perimeter checks into `backend/app/services/_authorization_capabilities/`.
On 2026-05-07, the global authorization projection was registered as the
Capabilities Module: `Capabilities.can(action, resource)` covers route/global
resource permissions, `MeCapabilities` carries session capabilities plus the typed identity-action projection,
and per-row deny/restore/update metadata remains on the existing
`{Risk,Control,Vendor,Issue,KRI}Read.capabilities` schemas. Reserved endpoint
and permission surfaces are tracked in
`backend/app/api/v1/endpoints/_reserved_modules.toml`. User-visible
authorization policy and capability semantics are unchanged.
On 2026-05-09, KRI deadline reporting grace-window defaults moved to the
KRI period-algebra SSOT without changing notification visibility, manual
trigger authorization, or capability semantics.
On 2026-05-09, the frontend auth session provider was split into
`SessionContext.tsx`, `PreferencesContext.tsx`, and `AuthActionsContext.tsx`
behind the existing `AuthContext.tsx` compatibility shim. User-visible
authorization policy and capability semantics are unchanged.
On 2026-05-09, ownership-based visibility helpers moved behind
`backend/app/core/_permissions/_ownership_factory.py`, preserving the KRI
archived-record asymmetry: direct KRI owner checks include archived KRIs while
risk-scoped KRI owner checks filter archived KRIs out. Approval endpoints now
declare `Depends(get_privilege_context)` from
`backend/app/services/_approval_execution/privilege_context.py`; approval
authority semantics remain the existing `ApprovalPrivilegeTier` policy.
On 2026-05-09, the vendor status column was removed from backend schemas,
listing filters, report rows, and frontend vendor types after the forward-only
Postgres migration. Vendor archive visibility and report filtering now use
`is_archived`; authorization policy and capability semantics are unchanged.
On 2026-05-17, architecture-only deepening moved approved KRI value/history
execution, KRI vendor assignment reconciliation, archive side effects, register
listing planning, report export definitions, monitoring export-row projection,
dashboard issue metrics, access-user row projections, approval pending-change
presentation, and issue remediation capability projection behind their owning
Modules. User-visible authorization policy and capability semantics are
unchanged.
On 2026-05-26, dashboard department metrics were tightened so mixed
`risks:read` dashboard surfaces still return risk and KRI aggregates, but
department control aggregate fields are zero unless the actor also has
`controls:read`. Route guards, response schemas, and capability field shapes are
unchanged.
On 2026-05-26, risk, control, and KRI delete approval intake began storing a
versioned delete context snapshot. Approval execution compares that snapshot
against current governance context and auto-rejects stale or existing-target
legacy delete approvals before archive side effects. Approval route guards and
response capability field shapes are unchanged.
On 2026-05-26, issue assignment began suppressing duplicate no-op assignment
outbox events and deriving assignment event idempotency from persisted activity
identity. `issues:write`, issue scope, assignable-owner checks, REST shape, and
capability semantics are unchanged.
On 2026-07-31, Asset pending-impact projection and link-request presentation
were aligned so Process, Vendor, and Asset changes keep actor-safe labels and
the existing protected-Asset approval reason remains required in the UI.
Route guards, row visibility, mutation authority, and capability field shapes
and semantics are unchanged.
On 2026-07-31, final reconciliation routed Process-originated Asset
pending-change resolver evaluation through the canonical
`governed_process_response_policy` seam. Route guards, row visibility,
mutation authority, and capability field shapes and semantics are unchanged.
Final reconciliation on 2026-07-31 also routed fixed Asset and Asset-notification
resolver privilege checks through the canonical `approval_privilege_tier` seam.
Route guards, row visibility, mutation authority, and capability field shapes
and semantics are unchanged.
On 2026-07-02, the business-logic audit tightened issue-exception governance:
requesters can no longer approve their own exception requests (403), exception
requests and approvals are denied on closed issues (409), expired exceptions can
no longer be revoked (409), and `can_approve_exception` excludes the requester
and closed issues. Vendor link creation now rejects archived risk/control/KRI
targets (409) while unlink remains available for cleanup. KRI history
corrections emit their value-change activity record inside
`apply_history_correction`, so the privileged direct path is audited like the
approval path. Live register listings, snapshot metrics, and summary exports
exclude archived rows (including KRIs of archived parent risks per the ADR-005
amendment), and risks/vendors listings reject unknown `sort_by` values (400).
Capability field shapes are unchanged.
On 2026-07-02 (architecture batch), the `_issue_register`/`_issue_workflow`
pair migrated `raise HTTPException` to the ADR-003 domain taxonomy with detail
strings and status codes preserved verbatim, locked by a per-pair AST ban.
Frontend strict-capability mode gained a deny-all fail-safe (missing
`me_capabilities` under strict mode denies capability-gated surfaces instead of
reverting to the permissive legacy adapter) and a legacy-vs-strict parity test
pins rule equivalence ahead of the rollout flip. Password hashing moved from
unmaintained passlib[bcrypt] to pwdlib (bcrypt hashes verify unchanged). The
scheduler compat facade and four service re-export shims were collapsed into
their runtime/package homes with registry-driven tombstones; authorization
policy and capability field shapes are otherwise unchanged.
On 2026-12-14 (#224), password hashing moved to pwdlib 0.4.2 with bcrypt
5.1.0 and TOTP to PyOTP 2.12.5. pwdlib now raises `HashVerificationError` when
its backend rejects a stored hash; `verify_password` treats that as a failed
verification, so a corrupt but bounded stored hash still yields the generic 401,
never a 500. Legacy bcrypt inputs over 72 bytes are still rejected before
bcrypt 5 is called. Existing hashes and 160-bit TOTP seeds verify unchanged;
guards, capability values and field shapes are unchanged.

Strict capabilities rollout note: `STRICT_CAPABILITIES` is a frontend runtime
configuration flag and remains off by default until operational telemetry
qualifies the cutover. The `/auth/me` and `/auth/me/capabilities` handlers emit
structured `me_capabilities.parsed` and `me_capabilities.parse_error` log
counters. The flag may be enabled only after at least 99% successful
`me_capabilities.parsed` reads over a rolling seven-day window.

Latest behavior note: On 2026-05-07, explicit risk-list department filters were
made strict for department-scoped actors: ownership and linked-entity exceptions
still expand broad risk visibility when no explicit department is requested, but
`department_id=<id>` returns only risks in that department when the actor can
request it, and an empty list for out-of-scope departments. Sensitive Risk edits,
KRI edits, and KRI value submissions now share the privileged-approval rule:
privileged approval is required when the parent risk is priority or its net score
meets the configured high-risk threshold.

## Contract Matrix

| ID | Surface | Action | Actor scope | Backend authority | Service policy | Response capability | Frontend gate | Status | Findings | Tests |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AUTHZ-ACCESS-LIST | Access management | List access users, scoped department users, and direct-subordinate organization rosters | Global-scope privileged users also require users:read and may explicitly target a Department even when unassigned; department heads may list only active users in their own Department. Non-Admin rosters exclude platform Admin users, while platform Admin rosters include them. Direct-subordinate lookup requires self-lookup or global scope plus users:write; its returned rows share the Admin exclusion without adding department or active-user restrictions. Permissioned generic directory discovery retains its separate scope-only policy | backend/app/api/v1/endpoints/access.py uses the access workflow policy and returns AccessUserRead with backend capabilities; backend/app/api/v1/endpoints/users/org.py returns visible direct reports as UserRead | backend/app/services/_access_workflow/policy.py owns Department-roster eligibility, target resolution, and the active/non-Admin visibility query shared with Department Overview; replacement parity evidence is in test_unassigned_global_cro_explicit_department_roster_matches_overview_count and test_department_overview_user_count_matches_department_head_access_roster; build_access_users_query owns the Admin-row boundary shared by global Access, Department, and subordinate rosters | backend/app/schemas/access.py AccessUserCapabilities on each AccessUserRead | frontend/src/pages/UsersPage.tsx, frontend/src/components/access/UsersTable.tsx, frontend/src/components/access/AccessUserRow.tsx, frontend/src/components/access/usersTablePresentation.ts; frontend/src/components/access/useAccessUsersWorkflow.ts owns safe row action and presentation models while preserving backend capability precedence | authoritative | None | tests/backend/pytest/test_access_management.py<br>tests/backend/pytest/test_user_subordinates.py<br>tests/backend/pytest/test_departments.py<br>tests/frontend/unit/src/components/access/UsersTable.test.tsx<br>tests/frontend/unit/src/pages/__tests__/UsersPage.modes.test.tsx<br>tests/frontend/unit/src/pages/__tests__/UsersPage.sso-cta.test.tsx<br>tests/backend/pytest/test_access_workflow_policy.py<br>tests/backend/pytest/architecture/test_w4_bc_b_identity_access_boundaries_red.py |
| AUTHZ-ACCESS-UPDATE | Access management | Update identity, role, business access, active status, and break-glass state | Platform admin owns identity/Admin-role fields; CRO owns business access fields; backend capabilities narrow per target user | backend/app/api/v1/endpoints/access.py PATCH /users/{user_id}; backend/app/api/v1/endpoints/users/detail.py PATCH /users/{user_id} remains platform-Admin-only and shares field-level authorization | backend/app/services/_access_workflow/policy.py::authorize_access_update_fields is called by both access_scope.update_access_profile and profile_updates.update_user_profile before mutation; identity, Admin-role, business-access, lifecycle, SSO/native and last-Admin safeguards remain authoritative; core/identity_field_ownership.py is the single account/deployment field-owner answer consumed by write enforcement and capability projection. Directory and credential-workflow fields remain protected independently of reader authority; early credential denial precedence and unchanged-field semantics are preserved | backend/app/schemas/access.py AccessUserCapabilities | frontend/src/components/access/AccessEditModal.tsx resolves backend AccessUserCapabilities without permission fallback; frontend/src/components/access/useAccessUsersWorkflow.ts owns shared access-user action facts used by production rows | authoritative | None | tests/backend/pytest/test_access_management.py<br>tests/backend/pytest/test_user_access_boundary.py<br>tests/frontend/unit/src/components/access/AccessEditModal.test.tsx<br>tests/backend/pytest/test_access_workflow_policy.py<br>tests/backend/pytest/architecture/test_w4_bc_b_identity_access_boundaries_red.py |
| AUTHZ-ACCESS-USER | Access management | Read backend-authoritative access-user action capabilities on access user rows | Same access-list visibility; backend computes per-target identity, business-access, role, lifecycle, break-glass, and session actions | backend/app/api/v1/endpoints/access.py returns AccessUserRead.capabilities for access user list/update responses | backend/app/services/_access_workflow/policy.py::access_user_capabilities; backend/app/services/identity_capabilities.py derives native invitation/reset/recovery and external directory eligibility from profile and the native enforcement policy; directory_owned_fields and verified_identity_fields derive from the shared account/deployment ownership answer independently of the visible reader role, while existing per-target edit authorization remains unchanged. Access edit dialogs retain English/Czech reasons and omit owned fields from updates | backend/app/schemas/access.py AccessUserCapabilities; docs/security/capability-catalog.json access_user surface validates backend and frontend field parity; backend/app/schemas/identity.py CurrentIdentityCapabilities is nested under MeCapabilities.identity; access rows add invitation/reset/recovery/directory booleans and verified_identity_fields | frontend/src/services/api/schemas/entities/identity.ts requires accessUserCapabilitiesSchema on each AccessUserRead; frontend/src/components/access/useAccessUsersWorkflow.ts and frontend/src/components/access/usersTablePresentation.ts consume backend capabilities without optional fallback | authoritative | None | tests/backend/pytest/test_access_management.py<br>tests/backend/pytest/architecture/test_capability_catalog_includes_access_user_red.py<br>tests/frontend/unit/src/authz/useAuthz.invariant.test.ts<br>tests/backend/pytest/test_identity_directory_isolation.py |
| AUTHZ-USERS-DIRECTORY | User directory | List paginated user directory mode entries and role facets | Requires users:read; visible user universe is scoped by backend user visibility policy | backend/app/api/v1/endpoints/users/ for /api/v1/users/directory | backend/app/core/permissions.py, backend/app/core/permission_cache.py, backend/app/api/v1/endpoints/users/_visibility.py, backend/app/api/v1/endpoints/users/_lifecycle.py; backend/app/api/v1/endpoints/users/summary.py consumes backend/app/services/authorization_capabilities.py::build_me_capabilities for /me/shell-summary can_view_governance | backend/app/schemas/user.py UserDirectoryCapabilities plus backend-provided available_roles facets | frontend/src/authz/BusinessRouteGuards.ts, frontend/src/pages/UsersPage.tsx, frontend/src/pages/UserNewPage.tsx, frontend/src/pages/users/useUsersPageData.ts, and frontend/src/pages/users/useUserNewPageAccess.ts | authoritative | None | tests/backend/pytest/test_users.py<br>tests/backend/pytest/test_aggregate_overviews.py<br>tests/frontend/unit/src/pages/__tests__/UserNewPage.sso.test.tsx<br>tests/frontend/unit/src/pages/__tests__/UsersPage.modes.test.tsx<br>tests/frontend/unit/src/pages/__tests__/UsersPage.sso-cta.test.tsx |
| AUTHZ-DIRECTORY-ADMIN-LIFECYCLE | Directory admin lifecycle | Search directory users, read directory profile details, import directory users, and administer directory deprovision/break-glass lifecycle | Admin-only for directory search/import and admin directory lifecycle; CRO/Risk Manager users with users:read cannot import directory users | backend/app/api/v1/endpoints/directory.py with _require_directory_admin and backend/app/api/v1/endpoints/admin/ | backend/app/services/_directory_identity/, backend/app/services/ad_deprovision_service.py, backend/app/services/directory_provider_service.py, and backend/app/services/_graph_directory/; backend/app/services/_identity_access_lifecycle/ owns directory import, SSO field-lock, break-glass, access profile mutation, and last-privileged-user decisions behind the public facades; Directory checks preserve suspended and inactive local projections even when the upstream account is enabled; single-result client schemas accept both states, and check-all reports distinct suspended/inactive counts without relabeling them active or deprovisioned | backend/app/schemas/access.py AccessUserCapabilities.can_break_glass_enable for access review surfaces; directory import responses expose lifecycle result fields, not action capability objects | frontend/src/pages/UserNewPage.tsx, frontend/src/pages/users/UserNewDirectoryImportSection.tsx, frontend/src/components/access/AccessEditModal.tsx, and frontend/src/components/access/ | authoritative | None | tests/backend/pytest/test_directory_lookup.py<br>tests/backend/pytest/test_directory_import.py<br>tests/backend/pytest/test_admin_directory_sync.py<br>tests/backend/pytest/test_ad_deprovision_service.py<br>tests/backend/pytest/test_access_management.py<br>tests/frontend/unit/src/pages/__tests__/UserNewPage.sso.test.tsx<br>tests/frontend/unit/src/pages/__tests__/UsersPage.sso-cta.test.tsx<br>tests/backend/pytest/test_identity_status_audit_contracts.py |
| AUTHZ-RISKS-READ | Risks | Read risk lists, detail, lookups, linked controls, and linked vendors | Requires risks:read plus department, owner, or linked-entity visibility helpers; explicit `department_id` list filters are strict and do not leak ownership/linked-entity exceptions from other departments | backend/app/api/v1/endpoints/risks/ and backend/app/core/_permissions/entity_access.py, backend/app/api/v1/endpoints/lookups.py | backend/app/core/_permissions/scoping.py, backend/app/core/_permissions/visible_ids.py, backend/app/core/_permissions/entity_scope_clauses.py, and backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; risk scalar and vendor grouped summaries/drilldowns use SQL-backed counts, bounded page serialization, visible vendor-link contexts, and fail-closed invalid drilldown filters; backend/app/services/_register_listings/ owns shared register listing plans while preserving risk scoping, strict explicit department filtering, and capability projection; backend/app/services/_collection_contracts.py owns the service-local collection listing contract used by register capability pages | backend/app/schemas/risk.py and backend/app/schemas/__init__.py RiskCapabilities on RiskRead, RiskSummary, and RiskListResponse collection capabilities | frontend/src/routing/business.tsx uses a risks:read navigation projection; frontend/src/pages/RisksPage.tsx, frontend/src/pages/RiskDetailPage.tsx, frontend/src/pages/risks/, frontend/src/pages/shared/collectionPageState.ts, frontend/src/components/risks/RiskDetailOverviewTab.tsx, and frontend/src/components/risks/detail-overview/ use backend capabilities and render denied/clear stale rows and capabilities on backend 403 | authoritative | None | tests/backend/pytest/test_risks.py<br>tests/backend/pytest/test_cross_department_access.py<br>tests/backend/pytest/test_visibility_helpers.py<br>tests/backend/pytest/api/v1/test_collection_grouping_api.py<br>tests/frontend/unit/src/pages/shared/collectionPageState.test.ts<br>tests/frontend/unit/src/pages/detail/ContextualIssueAction.test.tsx<br>tests/frontend/unit/src/pages/__tests__/RiskDetailPage.issue-entry.test.tsx<br>tests/frontend/unit/src/pages/__tests__/rbac_gating.test.tsx |
| AUTHZ-RISKS-WRITE | Risks | Create and update risks, including approval-required sensitive changes, and link or unlink Controls from the Risk detail | Create requires risks:write; ordinary update also permits the assigned Risk owner without risks:write. Risk-Control mutation still requires risks:write, managing-Risk row authority plus canonical controls:read and target-Control scope; an unreadable Control returns the same 404 as a missing Control. Nonprivileged sensitive-field changes and priority-Risk edits queue approval under the existing scenario policy. High score determines privileged escalation after an approval trigger; score alone does not trigger Risk-edit approval. Nonpriority owner score/status/acceptance-metadata edits remain direct. Risk status accepts only active/emerging; acceptance metadata does not enact an accepted-status transition | backend/app/api/v1/endpoints/risks/crud/create.py, backend/app/api/v1/endpoints/risks/crud/update.py, and backend/app/api/v1/endpoints/risks/control_links.py | backend/app/core/_permissions/sensitive.py, backend/app/core/approval_helpers.py, backend/app/services/_approval_execution/, backend/app/services/_control_execution/link_governance.py, and backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; Risk-Control mutations authorize the managing Risk before canonical Control readability/scope and existing target write guards, and authorize both entities before link lookup; backend/app/services/_entity_mutation_lifecycle/lifecycle.py remains the route-facing Interface while backend/app/services/_entity_mutation_lifecycle/approval_plans.py, backend/app/services/_entity_mutation_lifecycle/policy.py, backend/app/services/_entity_mutation_lifecycle/direct_apply.py, backend/app/services/_entity_mutation_lifecycle/archive_plans.py, and backend/app/services/_entity_mutation_lifecycle/projection.py own approval-vs-direct mutation planning without changing policy | backend/app/schemas/risk.py RiskCapabilities.can_update, can_update_sensitive_fields, can_request_update_approval, can_create_kri, can_create_linked_control, can_link_controls, can_unlink_controls, and can_create_issue | frontend/src/pages/RisksPage.tsx, frontend/src/pages/RiskNewPage.tsx, frontend/src/pages/RiskEditPage.tsx, frontend/src/pages/RiskDetailPage.tsx, frontend/src/pages/risks/, frontend/src/components/risks/RiskDetailOverviewTab.tsx, frontend/src/components/risks/detail-overview/, and frontend/src/pages/shared/useCreateCapabilityGate.ts use backend capabilities; direct create/edit routes load collection/detail capability metadata before rendering forms | authoritative | None | tests/backend/pytest/test_approval_workflow.py<br>tests/backend/pytest/test_risk_edit_policy.py<br>tests/backend/pytest/test_risks.py<br>tests/backend/pytest/test_cross_department_access.py<br>tests/backend/pytest/architecture/test_post_risks_controls_bilateral_access_red.py<br>tests/backend/pytest/test_w1_privileged_escalation_red.py<br>tests/frontend/unit/src/pages/__tests__/DirectFormCapabilityGates.test.tsx<br>tests/frontend/unit/src/pages/__tests__/RiskForms.vendor-context.test.tsx<br>tests/frontend/unit/src/pages/__tests__/rbac_gating.test.tsx |
| AUTHZ-RISKS-LIFECYCLE | Risks | Archive, restore, and delete-approval request | Delete permission plus delete authorization helper; privileged approvers may execute immediately | backend/app/api/v1/endpoints/risks/crud/archive.py and backend/app/api/v1/endpoints/risks/crud/restore.py | backend/app/api/v1/endpoints/approvals/_delete_authorization.py and backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; backend/app/services/_approval_queue/delete_context.py captures and compares delete approval context before archive side effects; backend/app/services/_entity_mutation_lifecycle/lifecycle.py remains the route-facing Interface while backend/app/services/_entity_mutation_lifecycle/archive_plans.py, backend/app/services/_entity_mutation_lifecycle/policy.py, and backend/app/services/_entity_mutation_lifecycle/direct_apply.py own archive approval and direct archive outcomes | backend/app/schemas/risk.py RiskCapabilities.can_archive_immediately, can_request_archive_approval, can_restore, has_pending_delete_approval, and requires_privileged_delete_approval | frontend/src/pages/RiskDetailPage.tsx, frontend/src/pages/risks/riskColumns.tsx, frontend/src/pages/RisksPage.tsx, frontend/src/components/LinkManagementDialog.tsx, and frontend/src/components/linking/LinkSearchResultItem.tsx use backend capabilities; frontend/src/components/linking/linkManagementPresentation.ts only projects backend restore capabilities for link-search rows | authoritative | None | tests/backend/pytest/test_approval_workflow.py<br>tests/backend/pytest/test_approvals.py<br>tests/backend/pytest/test_risks.py<br>tests/frontend/unit/src/pages/__tests__/rbac_gating.test.tsx |
| AUTHZ-CONTROLS-READ | Controls | Read control lists, detail, linked risks, and monitoring context | Requires controls:read plus department/linked-risk visibility helpers | backend/app/api/v1/endpoints/controls/ | backend/app/services/_control_execution/__init__.py, backend/app/services/_control_execution/link_governance.py, backend/app/services/_control_execution/access.py, backend/app/services/_control_execution/projection.py, backend/app/services/_control_execution/link_policy.py, backend/app/core/_permissions/entity_access.py, backend/app/core/_permissions/visible_ids.py, and backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; control list, linked-risk responses, and grouped linked-risk/vendor contexts use set-based visible linked-resource redaction with fail-closed invalid drilldown filters; backend/app/services/_monitoring_response.py owns shared monitoring response projection without adding policy | backend/app/schemas/control.py ControlCapabilities on detail/list serialization and ControlListResponse collection capabilities | frontend/src/routing/business.tsx uses a controls:read navigation projection; frontend/src/pages/ControlDetailPage.tsx and controls components, frontend/src/pages/ControlsPage.tsx, frontend/src/pages/controls/, and frontend/src/pages/shared/collectionPageState.ts use backend read authority and render denied/clear stale rows and capabilities on backend 403 | authoritative | None | tests/backend/pytest/test_controls.py<br>tests/backend/pytest/test_cross_department_access.py<br>tests/backend/pytest/test_visibility_helpers.py<br>tests/frontend/unit/src/pages/shared/collectionPageState.test.ts<br>tests/frontend/unit/src/pages/__tests__/ControlDetailPage.execution-status.test.tsx<br>tests/frontend/unit/src/pages/__tests__/ControlDetailPage.issue-entry.test.tsx<br>tests/frontend/unit/src/pages/__tests__/rbac_gating.test.tsx |
| AUTHZ-CONTROLS-WRITE | Controls | Create, update, link risks, unlink risks, archive, and restore controls | Requires controls:write or controls:delete depending on action; Risk-Control mutation additionally requires managing-Control row authority plus canonical risks:read and target-Risk scope. An unreadable Risk returns the same 404 as a missing Risk before target or link lookup; sensitive updates can queue approvals | backend/app/api/v1/endpoints/controls/crud/ and backend/app/api/v1/endpoints/controls/linking.py | backend/app/core/_permissions/sensitive.py, backend/app/api/v1/endpoints/approvals/_delete_authorization.py, backend/app/services/_control_execution/link_governance.py, and backend/app/services/authorization_capabilities.py facade with backend/app/services/_authorization_capabilities/ implementations; Risk-Control mutations authorize the managing Control before canonical Risk readability/scope and existing target write guards, and authorize both entities before link lookup; backend/app/services/_approval_queue/delete_context.py captures and compares delete approval context before control archive side effects; backend/app/services/_entity_mutation_lifecycle/lifecycle.py remains the route-facing Interface while backend/app/services/_entity_mutation_lifecycle/approval_plans.py, backend/app/services/_entity_mutation_lifecycle/policy.py, backend/app/services/_entity_mutation_lifecycle/direct_apply.py, backend/app/services/_entity_mutation_lifecycle/archive_plans.py, and backend/app/services/_entity_mutation_lifecycle/projection.py own approval-vs-direct mutation planning without changing policy | backend/app/schemas/control.py ControlCapabilities.can_update, can_update_sensitive_fields, can_request_update_approval, can_link_risk, can_unlink_risk, can_archive_immediately, can_request_archive_approval, can_restore, and can_create_issue | frontend/src/pages/ControlNewPage.tsx, frontend/src/pages/ControlEditPage.tsx, frontend/src/pages/ControlDetailPage.tsx, frontend/src/pages/ControlsPage.tsx, frontend/src/pages/controls/, frontend/src/components/LinkManagementDialog.tsx, frontend/src/components/linking/LinkSearchResultItem.tsx, and frontend/src/pages/shared/useCreateCapabilityGate.ts use backend capabilities; direct create/edit routes load collection/detail capability metadata before rendering forms; frontend/src/components/linking/linkManagementPresentation.ts only projects backend restore capabilities for link-search rows | authoritative | None | tests/backend/pytest/test_approval_workflow.py<br>tests/backend/pytest/test_authorization_capabilities_facade.py<br>tests/backend/pytest/test_controls.py<br>tests/backend/pytest/test_cross_department_access.py<br>tests/backend/pytest/architecture/test_post_risks_controls_bilateral_access_red.py<br>tests/frontend/unit/src/pages/__tests__/ControlForms.vendor-context.test.tsx<br>tests/frontend/unit/src/pages/__tests__/ControlsPage.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/DirectFormCapabilityGates.test.tsx |
| AUTHZ-CONTROLS-EXECUTE | Controls | Log and read control executions | Requires controls:execute for writes, controls:read for reads, and active or draft parent controls; detail view exposes can_log_execution and the execution-history list response exposes can_read | backend/app/api/v1/endpoints/controls/executions.py and backend/app/api/v1/endpoints/executions.py | backend/app/services/_control_execution/__init__.py, backend/app/services/_control_execution/link_governance.py, backend/app/services/_control_execution/access.py, backend/app/services/_control_execution/projection.py, backend/app/services/_control_execution/link_policy.py, and backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; execution list linked-risk labels use set-based visible_risk_ids redaction; backend/app/services/_monitoring_response.py owns shared monitoring response projection without adding policy | backend/app/schemas/control.py ControlCapabilities.can_log_execution, can_view_executions, is_archived, and is_executable; backend/app/schemas/execution.py ControlExecutionListResponse capabilities.can_read | frontend/src/pages/ControlDetailPage.tsx, frontend/src/pages/EvidencePage.tsx, and frontend/src/components/executions/ | authoritative | None | tests/backend/pytest/test_executions.py<br>tests/frontend/unit/src/components/__tests__/ExecutionHistory.test.tsx<br>tests/frontend/unit/src/pages/__tests__/ControlDetailPage.execution-status.test.tsx<br>tests/frontend/unit/src/pages/__tests__/ControlDetailPage.issue-entry.test.tsx |
| AUTHZ-KRIS-READ | KRIs | Read KRI lists, detail, breaches, due-soon/overdue, and linked vendors | Requires risks:read plus canonical KRI visibility by department, direct risk ownership, KRI reporting ownership, or linked-control ownership | backend/app/api/v1/endpoints/kris/crud/ and backend/app/api/v1/endpoints/kris/access.py | backend/app/core/_permissions/entity_access.py, backend/app/core/_permissions/ownership.py, backend/app/core/_permissions/visible_ids.py, backend/app/api/v1/endpoints/kris/access.py, and backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; KRI linked-vendor serialization and vendor grouped summaries/drilldowns apply vendor visibility before labels/counts and fail-closed invalid drilldown filters; ARCH-12 #244/#245 backend/app/services/kri_populations.py owns live, breaching, overdue and due-soon membership; widgets share register visibility followed by explicit department intersection, retaining cross-department ownership authority while excluding archived parents | backend/app/schemas/kri.py KRICapabilities on KRIResponse and KRIListResponse collection capabilities including can_create | frontend/src/routing/business.tsx uses a risks:read navigation projection for KRIs; frontend/src/pages/KRIsPage.tsx, frontend/src/pages/KRIDetailPage.tsx, frontend/src/pages/kris/kriColumns.tsx, frontend/src/pages/shared/collectionPageState.ts, and frontend/src/pages/detail/useKriDetailState.ts use backend capabilities and render denied/clear stale rows and capabilities on backend 403 | authoritative | None | tests/backend/pytest/test_kris_rbac.py<br>tests/backend/pytest/test_kris_history_listing_api.py<br>tests/backend/pytest/test_visibility_helpers.py<br>tests/frontend/unit/src/pages/shared/collectionPageState.test.ts<br>tests/frontend/unit/src/pages/__tests__/KRIsPage.monitoring-status.test.tsx<br>tests/frontend/unit/src/pages/__tests__/KRIDetailPage.issue-entry.test.tsx<br>tests/backend/pytest/test_kri_due_population_http.py<br>tests/backend/pytest/test_kri_populations.py |
| AUTHZ-KRIS-WRITE | KRIs | Create, update, archive, restore, and link vendor-backed KRIs | Requires risks:write or risks:delete depending on action; create requires at least one non-archived parent risk in department scope; department/vendor visibility checked on linked entities; KRI edits require privileged approval when the parent risk is priority or meets the configured high-risk threshold | backend/app/api/v1/endpoints/kris/crud/ and backend/app/api/v1/endpoints/kris/access.py | backend/app/core/_permissions/scoping.py, backend/app/core/approval_helpers.py, backend/app/api/v1/endpoints/kris/access.py, backend/app/api/v1/endpoints/approvals/_delete_authorization.py, and backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/, backend/app/services/_kri_history/intake.py, backend/app/services/_kri_history/loading.py, backend/app/services/_kri_history/approval_intake.py, and backend/app/services/_kri_history/direct_application.py for value intake orchestration; backend/app/services/_approval_queue/delete_context.py captures and compares delete approval context before KRI archive side effects; backend/app/services/_entity_mutation_lifecycle/lifecycle.py remains the route-facing Interface while backend/app/services/_entity_mutation_lifecycle/approval_plans.py, backend/app/services/_entity_mutation_lifecycle/policy.py, backend/app/services/_entity_mutation_lifecycle/direct_apply.py, backend/app/services/_entity_mutation_lifecycle/archive_plans.py, and backend/app/services/_entity_mutation_lifecycle/projection.py own approval-vs-direct mutation planning without changing policy | backend/app/schemas/kri.py KRICapabilities.can_update, can_update_sensitive_fields, can_request_update_approval, can_archive_immediately, can_request_archive_approval, can_restore, can_link_vendors, can_unlink_vendors, can_create_issue, and KRIListResponse collection can_create | frontend/src/pages/KRINewPage.tsx, frontend/src/pages/KRIDetailPage.tsx, frontend/src/pages/KRIsPage.tsx, frontend/src/pages/kris/kriColumns.tsx, frontend/src/components/linking/LinkSearchResultItem.tsx, frontend/src/pages/shared/useCreateCapabilityGate.ts, and KRI form/list components use backend capabilities; direct create routes load collection capability metadata before rendering forms; frontend/src/components/linking/linkManagementPresentation.ts only projects backend restore capabilities for link-search rows; frontend/src/pages/detail/useKriRestore.ts requires backend can_restore and an active session, applies restored response capabilities, and requires authorized read reconciliation after unknown outcomes or denial | authoritative | None | tests/backend/pytest/test_approval_workflow.py<br>tests/backend/pytest/test_kris_rbac.py<br>tests/backend/pytest/test_w1_privileged_escalation_red.py<br>tests/frontend/unit/src/pages/__tests__/DirectFormCapabilityGates.test.tsx<br>tests/frontend/unit/src/pages/__tests__/KRIDetailPage.edit-approval.test.tsx<br>tests/frontend/unit/src/pages/__tests__/KRIForms.vendor-context.test.tsx<br>tests/frontend/unit/src/pages/__tests__/KRIsPage.monitoring-status.test.tsx<br>tests/backend/pytest/test_kri_history_intake_workflow.py<br>tests/frontend/unit/src/pages/detail/KriRestoreOutcomes.test.tsx<br>tests/frontend/e2e/kri-restore-outcomes.spec.ts |
| AUTHZ-KRIS-HISTORY | KRI history | Submit values, read history, and request corrections | Submit uses ensure_can_submit_value; KRI value submissions require privileged approval when the parent risk is priority or meets the configured high-risk threshold; correction requires risks:write and readable KRI unless privileged approver executes immediately | backend/app/api/v1/endpoints/kris/history.py | backend/app/services/_kri_history/workflow.py, backend/app/services/_kri_history/recording.py, backend/app/services/_kri_history/queries.py, backend/app/services/_kri_history/loading.py, backend/app/services/_kri_history/approval_intake.py, backend/app/services/_kri_history/direct_application.py, backend/app/services/_kri_history/projection.py, backend/app/services/_approval_execution/kri_value_submission.py, backend/app/core/approval_helpers.py, backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; backend/app/services/_kri_history/governance.py centralizes value and correction governance without changing capabilities | backend/app/schemas/kri.py KRICapabilities and KRIHistoryCapabilitiesRead.can_request_correction | frontend/src/pages/KRIDetailPage.tsx, frontend/src/components/kri/KRIValueModal.tsx, frontend/src/components/kris/, and frontend/src/pages/detail/useKriDetailState.ts use backend capabilities | authoritative | None | tests/backend/pytest/test_approvals.py<br>tests/backend/pytest/test_kri_history.py<br>tests/backend/pytest/test_kris_history_listing_api.py<br>tests/backend/pytest/test_kris_history_corrections_api.py<br>tests/backend/pytest/test_kris_value_submission_api.py<br>tests/backend/pytest/test_kris_submission_rbac_api.py<br>tests/backend/pytest/test_outbox_approval_flow.py<br>tests/backend/pytest/test_w1_privileged_escalation_red.py<br>tests/frontend/unit/src/components/kris/KRIDetailVisuals.test.tsx |
| AUTHZ-APPROVALS | Approvals | Request, list, read, approve, reject, cancel, and inspect approval side effects | Queue reads have no standalone approvals:read permission: they are identity-scoped to the immutable requester, primary approver, matching scenario approver, or an approvals:write resolver. Every authenticated non-platform-admin business actor receives `MeCapabilities.can_view_approvals` so requester-capable actors, including a CISO, can reach the read surface; queue/detail rows remain identity-scoped and this shell capability grants no approve/reject authority. Protected Process create/edit/link/archive proposals are visible only to the requester and independent configured Risk Manager/CRO resolvers; a pending create has no operational resource ID. Other requests use resource-specific delete/update helpers; legacy approvals without scenario snapshots preserve can_resolve_approvals fallback, while existing-target delete approvals without delete context snapshots fail closed. | backend/app/api/v1/endpoints/approvals/ | backend/app/core/approval_helpers.py supplies routing policy; backend/app/services/approval_intake.py and backend/app/services/approval_execution_service.py own intake and resolution; backend/app/services/approval_scenario_policy.py and backend/app/services/_approval_queue/ own proposal-backed queue authorization and safe projection | backend/app/schemas/user.py `MeCapabilities.can_view_approvals` authorizes only Approvals shell discoverability; backend/app/schemas/approval_request.py ApprovalRequestCapabilities, nullable read-side resource_id for exact Process creation, governed_mutation snapshots, and preserved can_approve/can_reject booleans remain the per-row authority; raw proposal reference IDs are never projected as labels | frontend/src/authz/policy.ts consumes `MeCapabilities.can_view_approvals` for the Approvals route/navigation shell; frontend/src/pages/approvals/ uses ApprovalRequestCapabilities, safe governed or legacy change projections, mandatory reason dialogs, and proposal identity navigation for create approvals. ApprovalResolutionDialog exposes approve/reject only from the row action selected under can_approve/can_reject, repeats only the readable projection, and leaves final authorization to backend revalidation. AssetDetailPage, ProcessDetailPage, VendorDetailPage, and ThreatDetailPage expose pending cancellation only from pending_change.capabilities.can_cancel; the target confirmation and recoverable pending/error UI add no cancellation authority before the existing ADR-016 backend endpoint accepts the request; the four governed forms consume lib/governedMutationOutcome.ts for applied/pending/rejected presentation and services/api/governedReason.ts for proposal reason serialization, without granting authority or changing legacy archive query contracts; relation link/unlink continuations use the same outcome classifier with submitted owner generations, discarding superseded success/error/pending effects and retaining current rejection drafts | authoritative | None | tests/frontend/unit/src/lib/governedMutationOutcome.test.tsx<br>tests/frontend/unit/src/lib/governedLinkOutcomeOwnership.test.ts<br>tests/frontend/unit/src/pages/__tests__/GovernedLinkOwnership.test.tsx<br>tests/backend/pytest/test_governed_resolver_visibility.py<br>tests/backend/pytest/test_ict_register_ciso_stewardship.py<br>tests/backend/pytest/test_governed_process_extended.py<br>tests/backend/pytest/test_governed_process_relationships.py<br>tests/backend/pytest/test_approvals.py<br>tests/backend/pytest/test_outbox_approval_flow.py<br>tests/frontend/unit/src/authz/useAuthz.invariant.test.ts<br>tests/frontend/unit/src/pages/approvals/ApprovalList.governedMutation.test.tsx<br>tests/frontend/unit/src/pages/approvals/ApprovalsPage.workbench.test.tsx<br>tests/frontend/unit/src/components/approvals/GovernedMutationDiff.test.tsx<br>tests/frontend/unit/src/components/__tests__/PendingChangeCancellationDialog.test.tsx<br>tests/frontend/e2e/issue161-recoverable-actions.spec.ts<br>tests/frontend/e2e/approval-workflows/governed-process-create.spec.ts |
| AUTHZ-NOTIFICATIONS | Notifications | List, count, mark read/unread, and configure current-user notifications plus manual KRI deadline check trigger | Notification reads and counts are current-user scoped and linked-resource filtered; mark-read and mark-unread mutations require current-user ownership and linked-resource visibility; manual KRI deadline trigger requires approval-resolution authority | backend/app/api/v1/endpoints/notifications.py | backend/app/services/notification_visibility.py applies risk, control, KRI, vendor, approval, and questionnaire visibility helpers; issue-linked notifications require issues:read plus issue visibility scope; creation-time notification recipient loaders use user_selectinload_options(include_permissions=True) before can_read_* checks so manager-derived department scope is available; backend/app/services/kri_deadline_service.py and backend/app/services/questionnaire_deadline_service.py use creation-time visibility gates where available; approval_privilege_tier preserves can_resolve_approvals authority for the manual KRI deadline trigger; backend/app/services/_deadline_execution/ owns shared deadline notification execution, dedupe, visibility gates, and result aggregation while issue/KRI domain policies remain local | None; notification payloads are scoped server-side | frontend/src/components/notifications/ and frontend/src/services/notificationsApi.ts | authoritative | None | tests/backend/pytest/test_notifications.py<br>tests/backend/pytest/test_aggregate_overviews.py<br>tests/backend/pytest/test_deadline_notifications.py<br>tests/backend/pytest/test_notification_preferences.py<br>tests/backend/pytest/test_kri_deadline_service.py<br>tests/backend/pytest/api/v1/test_risk_questionnaires_notifications.py<br>tests/frontend/unit/src/services/__tests__/notificationsApi.test.ts<br>tests/frontend/unit/src/components/notifications/__tests__/NotificationBell.test.tsx<br>tests/frontend/unit/src/pages/__tests__/NotificationsPage.test.tsx |
| AUTHZ-VENDORS-READ | Vendors | Read Vendor register lists, details, six shared views, facets, filter lookups, and independently readable linked context | Authenticated `vendors:read` holders use canonical ownership/Department visibility. The assigned Outsourcing Owner may list and read only that Vendor without `vendors:read`; this record-specific exception grants no create, archive/restore, standard export, accountability directory, derived graph, Contract, Sub-outsourcing, or linked-register authority. Department, owner, Process, Asset, Risk, Control, and KRI lookups, filters, facets, group labels, and counts are permission-scoped. By Risk is capability-gated and one Vendor may appear in every independently readable Risk group; hidden relationships never affect matches or aggregates | backend/app/api/v1/endpoints/vendors/ GET list, /lookups/{kind}, detail, and /export routes; backend/app/api/v1/endpoints/users/lookup.py and departments/lookups.py purpose-scoped Vendor assignment routes | backend/app/services/_vendor_workflow/policy.py owns canonical and record-owner SQL scope; backend/app/services/_register_listings/vendors.py owns the shared search/filter/facet/multi-membership grouping/safe-lookup/export plan and independently scopes derived, Contract, Sub-outsourcing, Process, Asset, Risk, Control, and KRI context; backend/app/services/_vendor_governance/policy.py and backend/app/services/_vendor_governance/projection.py own record-only admission and safe row projection | backend/app/schemas/vendor.py VendorCapabilities on VendorRead, including protected_change_requires_approval, can_request_change, can_cancel_pending_change, has_pending_change, and business_edit_blocked; VendorPendingChangeCapabilities exposes only can_view_diff and can_cancel on an authorized safe pending projection; VendorListCapabilities.can_create/can_export/can_view_risk_contexts remains on VendorListResponse; docs/security/capability-catalog.json pins server and client field parity | frontend/src/routing/business.tsx uses a vendors:read navigation projection; frontend/src/pages/VendorsPage.tsx and frontend/src/pages/vendors/ use the shared shell, URL-backed controls, backend collection/row capabilities, and clear stale rows/capabilities on backend 403; frontend/src/pages/detail/useProtectedDetailShell.tsx presents backend-authorized pending changes and captured archive/cancellation outcomes, while frontend/src/pages/detail/useProtectedDetailState.ts shares existing read/restore capability projection; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_vendors.py<br>tests/backend/pytest/test_vendor_links.py<br>tests/backend/pytest/test_visibility_helpers.py<br>tests/backend/pytest/api/v1/test_collection_grouping_api.py<br>tests/backend/pytest/test_ict_register_vendor_accountability.py<br>tests/backend/pytest/test_vendor_link_workflow_module.py<br>tests/backend/pytest/test_vendor_register_framework.py<br>tests/frontend/unit/src/pages/shared/collectionPageState.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorDetailPage.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorsPage.grouped-views.test.tsx<br>tests/frontend/unit/src/pages/__tests__/VendorDetailPage.issue-entry.test.tsx<br>tests/frontend/unit/src/pages/vendors/__tests__/VendorRegisterFilterBar.test.tsx<br>tests/frontend/unit/src/pages/vendors/__tests__/useVendorsPageState.sharedState.test.tsx<br>tests/frontend/unit/src/pages/vendors/__tests__/vendorRegisterConfig.test.ts<br>tests/frontend/unit/src/services/vendorApi.collection.test.ts<br>tests/frontend/e2e/vendor-register-framework.spec.ts |
| AUTHZ-VENDORS-WRITE | Vendors | Create, update, archive, restore, and mutate vendor links | Broad Vendor create/accountability updates require vendors:write plus canonical Vendor visibility; archive/restore require vendors:read plus vendors:delete. The assigned active Outsourcing Owner may ordinarily update only that Vendor without vendors:read, but cannot change accountability, archive/restore, export, or read/mutate linked and child registers. With the fixed scenario enabled, critical/significant Vendor create, edit, child-register, relationship, and archive mutations require a reason and independent configured Risk Manager/CRO approval; restore remains direct | backend/app/api/v1/endpoints/vendors/ and backend/app/api/v1/endpoints/vendor_links.py | backend/app/services/_vendor_workflow/policy.py and backend/app/services/_vendor_links/ own shared link/unlink workflow; backend/app/services/_vendor_governance/links.py owns Vendor link authorization and mutation helpers; backend/app/services/_vendor_governance/lifecycle.py, contract_lifecycle.py, sub_outsourcing_lifecycle.py, policy.py, and projection.py preserve ordinary authority before routing protected mutations through backend/app/services/_governed_mutations/fixed_vendor_policy.py, vendor_mutations.py, vendor_resolution.py, vendor_identity.py, and vendor_impact.py; approval_execution_service.py owns terminal workflow dispatch | backend/app/schemas/vendor.py VendorCapabilities ordinary action flags plus protected_change_requires_approval, can_request_change, can_cancel_pending_change, has_pending_change, and business_edit_blocked; VendorPendingChangeCapabilities exposes can_view_diff and can_cancel. Protected request schemas require request_reason and may return the typed HTTP 202 approval-queued response without broadening authority | frontend/src/components/vendor-form/VendorFormContainer.tsx and frontend/src/components/vendor-form/vendorForm.mappers.ts, frontend/src/pages/vendors/, frontend/src/pages/VendorsPage.tsx, frontend/src/pages/VendorDetailPage.tsx, frontend/src/pages/shared/useCreateCapabilityGate.ts, and vendor detail tabs use backend capabilities; VendorRegisterLinksSection prefers backend register-link view/manage flags and uses local permission checks only when capability metadata is absent; frontend/src/pages/detail/useProtectedDetailShell.tsx presents backend-authorized pending changes and captured archive/cancellation outcomes, while frontend/src/pages/detail/useProtectedDetailState.ts shares existing read/restore capability projection; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_vendor_links.py<br>tests/backend/pytest/test_vendors.py<br>tests/backend/pytest/test_ict_register_vendor_accountability.py<br>tests/frontend/unit/src/pages/__tests__/DirectFormCapabilityGates.test.tsx<br>tests/frontend/unit/src/pages/__tests__/VendorDetailPage.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorRegisterLinks.capabilities.test.tsx<br>tests/backend/pytest/test_vendor_link_workflow_module.py<br>tests/backend/pytest/test_governed_vendor_mutations.py<br>tests/frontend/unit/src/pages/vendors/VendorPendingChangePanel.test.tsx<br>tests/frontend/unit/src/services/vendorGovernedMutationApi.test.ts<br>tests/frontend/e2e/approval-workflows/governed-vendor.spec.ts |
| AUTHZ-PROCESSES-READ | ICT Register | Read Process register listings and details | Process Owner receives record-specific read even without general Process access; processes:read holders are restricted by canonical Department scope unless globally scoped; Owning Department Heads read their Department's Processes; platform admins hold no business permissions and are denied | backend/app/api/v1/endpoints/processes/ GET routes under /api/v1/processes | backend/app/services/_ict_register_lifecycle/policy.py owns the owner/Department visibility clause and anti-enumerating detail read; backend/app/services/_register_listings/processes.py owns the permission-scoped filter, facet, grouping, lookup, and standard-export plan; backend/app/services/_ict_register_lifecycle/projection.py with backend/app/services/_authorization_capabilities/processes.py owns row capability projection | backend/app/schemas/process.py ProcessCapabilities on ProcessRead and ProcessListCapabilities.can_create/can_export on ProcessListResponse; safe owner/Department projections never use raw IDs as labels | frontend/src/routing/business.tsx uses a processes:read navigation projection; frontend/src/pages/ProcessesPage.tsx and frontend/src/pages/ProcessDetailPage.tsx render backend row capabilities and deny/clear on backend 403; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_ict_register_process_ownership.py<br>tests/backend/pytest/test_ict_register_processes.py<br>tests/backend/pytest/test_process_register_framework.py<br>tests/frontend/unit/src/authz/useAuthz.invariant.test.ts<br>tests/frontend/unit/src/pages/__tests__/ProcessesPage.presentation.test.ts |
| AUTHZ-PROCESSES-WRITE | ICT Register | Create, update, mutate relationships, archive, and restore Processes | Create requires processes:write plus an active Process Owner and active Owning Department; active rows use canonical Process and counterpart-row authority. With the fixed scenario enabled, CIF-protected create/edit/archive and any relationship change impacting a CIF Process require a reason and independent configured Risk Manager/CRO approval. Pending creation has no row, F-code, governance version, or impact lock; its immutable rowless identity serializes duplicates. Pending link/archive never changes operational truth. Restore remains direct and requires processes:delete. Multi-Process links lock every impacted Process; hidden secondary identities remain redacted. | backend/app/api/v1/endpoints/processes/ plus Process relationship routes under assets, risks, and vendors | backend/app/services/_ict_register_lifecycle/lifecycle.py owns direct and protected Process routing; backend/app/services/_ict_register_lifecycle/policy.py owns row authorization; backend/app/services/_ict_register_lifecycle/__init__.py exposes the stable lifecycle interface; backend/app/services/_governed_mutations/process_mutations.py and process_relationships.py own immutable identities, protection checks, requester-authority revalidation, impact locks, application, and resolver-attributed domain audit; approval_execution_service.py owns terminal workflow dispatch | backend/app/schemas/process.py ProcessCapabilities, ProcessListResponse.pending_creations actor-scoped capabilities, and relationship-row process_business_edit_blocked flags; relationship request schemas require request_reason when protection applies and may return the typed HTTP 202 approval-queued response. Counterpart row capabilities authorize an attempted mutation; they never promise direct application or bypass backend governance | frontend/src/pages/ProcessesPage.tsx, ProcessDetailPage.tsx, and frontend/src/pages/processes/ consume backend capabilities, render requester/approver-only pending creation cards, and collect a mandatory reason before protected create/link/archive requests; the shared frontend/src/components/approvals/PendingChangePanel.tsx renders the pending change only with can_view_diff and its cancel action only with can_cancel; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_governed_process_extended.py<br>tests/backend/pytest/test_governed_process_relationships.py<br>tests/backend/pytest/test_ict_register_processes.py<br>tests/frontend/unit/src/services/protectedProcessSchemas.test.ts<br>tests/frontend/unit/src/pages/processes/ProcessPendingCreationsPanel.test.tsx<br>tests/frontend/e2e/approval-workflows/governed-process-create.spec.ts |
| AUTHZ-ASSETS-READ | ICT Register | Read Asset register listings, details, and Link relations from both ends | Canonical `assets:read` scope applies, while either assigned Business Owner or ICT Owner receives record-specific read access and the manager of the active Owning Department receives Department-scoped read access. These exceptions do not grant general Asset-register or linked-record visibility. Platform admins hold no broad business permissions, but an explicit Asset owner assignment grants the same record-specific Asset access as any other active User. Reading Process<->Asset links still composes the counterpart permission | backend/app/api/v1/endpoints/assets/ GET routes under /api/v1/assets and backend/app/api/v1/endpoints/processes/links.py GET /api/v1/processes/{id}/asset-links | backend/app/services/_ict_register_lifecycle/asset_policy.py owns canonical visibility; backend/app/services/_register_listings/assets.py owns the permission-scoped filter, facet, grouping, lookup, and standard-export plan; backend/app/services/_ict_register_lifecycle/asset_links.py composes both ends; backend/app/services/_ict_register_lifecycle/asset_projection.py projects safe Business Owner, ICT Owner, Owning Department, orphan flags, ownership status, and capabilities without using raw IDs as labels | backend/app/schemas/asset.py AssetCapabilities on AssetRead, including advisory protected_change_requires_approval for enabled current canonical protection, and AssetListCapabilities.can_create/can_export on AssetListResponse | frontend/src/routing/business.tsx uses the assets route projection; frontend/src/pages/AssetsPage.tsx and frontend/src/pages/assets/ use the shared register shell and backend collection/row capabilities; frontend/src/pages/AssetDetailPage.tsx renders safe owner/Department metadata without owner emails or numeric-ID fallbacks; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_ict_register_asset_ownership.py<br>tests/backend/pytest/test_ict_register_assets.py<br>tests/backend/pytest/test_asset_register_framework.py<br>tests/frontend/unit/src/authz/useAuthz.invariant.test.ts<br>tests/frontend/unit/src/pages/__tests__/AssetDetailPage.ownershipResolution.test.tsx<br>tests/frontend/unit/src/pages/__tests__/AssetsPage.presentation.test.ts |
| AUTHZ-ASSETS-WRITE | ICT Register | Create, update, archive, and restore Assets and manage their Link relations including the primary-Process designation | Create requires assets:write plus active Business Owner, ICT Owner, and Owning Department; the same User and cross-Department assignments are allowed. Canonical assets:write, either assigned Asset Owner, or the Owning Department Head may update that active record. Owner/Department exceptions never grant archive/restore, which require assets:delete. A pending orphan for either responsibility role locks ordinary edits and Asset link mutations until role-aware Governance atomically assigns an active replacement and active Department. With the fixed Asset scenario enabled, current/proposed CIF Yes or resulting criticality Critical protects create/edit/link/archive: a reason and independent configured Risk Manager/CRO are mandatory, approved truth remains effective, and every affected Asset is version-locked. Process-Asset mutations queue one Composite proposal when either the Process or Asset consequence is protected and apply all graph effects atomically. Derived fields are rejected, controlled fields accept only canonical codes, archived Assets reject mutations, and primary-Process uniqueness remains enforced | backend/app/api/v1/endpoints/assets/ POST, PATCH, DELETE, restore, and link routes under /api/v1/assets; GET /api/v1/users/lookup/asset-owners and /api/v1/departments/lookup/asset-owners provide assignment-only active options | backend/app/services/_ict_register_lifecycle/asset_lifecycle.py, asset_policy.py, asset_links.py, and vendor_links.py own managing-end authorization, identity locking, orphan locks, direct transactions, and audit facts; backend/app/services/_governed_mutations/asset_mutations.py owns protected Asset proposal intake, Asset locks, stale rederivation, and atomic application; process_mutations.py and resolution_extensions.py own Composite Process-Asset intake and resolution; backend/app/services/_orphaned_items/ owns role-aware atomic resolution; canonical code enforcement comes from backend/app/services/_ict_register_reference/asset_values.py through backend/app/schemas/asset.py | backend/app/schemas/asset.py AssetCapabilities.can_update, can_archive, can_restore and AssetListCapabilities.can_create authorize the Asset-side attempt; ProcessAssetLinkRead.process_business_edit_blocked reflects the authoritative Process impact lock. Protected link requests return the typed HTTP 202 approval-queued response and Asset capabilities never imply direct application; backend/app/schemas/orphaned_item.py exposes responsibility_role and resolution requirements | frontend/src/pages/assets/AssetForm.tsx uses purpose-scoped active owner/Department pickers; frontend/src/pages/assets/useAssetDetailState.ts, frontend/src/pages/AssetDetailPage.tsx and the shared frontend/src/components/approvals/PendingChangePanel.tsx consume backend capabilities and block pending ordinary edit; frontend/src/pages/assets/assetVendorLinksPresentation.ts gates Asset-Vendor actions; Governance routes ?type=asset, requires owner plus Department, and submits both atomically; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_governed_asset_mutations.py<br>tests/backend/pytest/test_governed_process_relationships.py<br>tests/backend/pytest/test_ict_register_asset_ownership.py<br>tests/backend/pytest/test_asset_schema_contract.py<br>tests/backend/pytest/test_ict_register_asset_import_and_seed.py<br>tests/backend/pytest/migrations/test_asset_ownership_migration.py<br>tests/frontend/unit/src/pages/assets/__tests__/AssetForm.a11y-validation.test.tsx<br>tests/frontend/unit/src/pages/__tests__/AssetDetailPage.ownershipResolution.test.tsx<br>tests/frontend/unit/src/components/governance/__tests__/ResolveOrphanModal.test.tsx<br>tests/frontend/e2e/assets.spec.ts |
| AUTHZ-VENDOR-CONTRACTS-READ | ICT Register | Read a Vendor's Contracts inside the Vendor detail | Requires both `vendor_contracts:read` and `vendors:read`, plus canonical visibility of the parent Vendor. Outsourcing ownership alone without `vendors:read` is insufficient; Contracts carry no per-row ownership of their own; platform admins hold no business permissions and are denied | backend/app/api/v1/endpoints/vendor_contracts.py GET /api/v1/vendors/{vendor_id}/contracts | backend/app/services/_vendor_governance/contract_policy.py asserts `vendors:read` and canonical parent-Vendor visibility; backend/app/services/_vendor_governance/contract_lifecycle.py owns the collection read; backend/app/services/_vendor_governance/contract_projection.py with backend/app/services/_authorization_capabilities/vendor_contracts.py owns capability projection | backend/app/schemas/vendor_contract.py VendorContractCapabilities on VendorContractRead; backend/app/schemas/vendor.py VendorCapabilities.can_view_contracts gates the Vendor-detail section | frontend/src/pages/vendors/VendorContractsSection.tsx renders inside frontend/src/pages/VendorDetailPage.tsx behind the vendor capability projection and denies on backend 403 | authoritative | None | tests/backend/pytest/test_ict_register_vendor_contracts.py<br>tests/frontend/unit/src/pages/__tests__/VendorContractsSection.presentation.test.ts |
| AUTHZ-VENDOR-CONTRACTS-WRITE | ICT Register | Create, update, archive, and restore a Vendor's Contracts | Requires vendor_contracts:write for create/update and for archive/restore (the surface ships read/write only); the RBAC seed grants maintenance to risk_manager with the CRO wildcard applying; derived workbook columns are rejected on write; the main-contract flag is stored as entered (exactly-one per Vendor is a DQ finding, never a write block); archived Contracts and contracts of an archived Vendor reject every mutation until restored | backend/app/api/v1/endpoints/vendor_contracts.py POST, PATCH, DELETE, and restore routes under /api/v1/vendors/{vendor_id}/contracts | backend/app/services/_vendor_governance/contract_lifecycle.py owns service transaction boundaries and audit facts; backend/app/services/_vendor_governance/contract_policy.py asserts write, archive, restore, and archived-vendor conflicts; closed-list enforcement comes from backend/app/services/_ict_register_reference/ through backend/app/schemas/vendor_contract.py and backend/app/schemas/vendor.py (the Vendor register extension and its Substituce-constrained substitutability input included) | backend/app/schemas/vendor_contract.py VendorContractCapabilities.can_update, can_archive, can_restore and backend/app/schemas/vendor.py VendorCapabilities.can_manage_contracts | frontend/src/pages/vendors/VendorContractsSection.tsx gates add, edit, archive, and restore actions on backend per-row capabilities | authoritative | None | tests/backend/pytest/test_ict_register_vendor_contracts.py<br>tests/frontend/unit/src/pages/__tests__/VendorContractsSection.presentation.test.ts |
| AUTHZ-VENDOR-SUB-OUTSOURCING-READ | ICT Register | Read a Vendor's Sub-outsourcing chain inside the Vendor detail | Requires both `vendor_contracts:read` and `vendors:read`, plus canonical visibility of the parent Vendor. Outsourcing ownership alone without `vendors:read` is insufficient; Sub-outsourcing reuses the `vendor_contracts` resource because it is the same governed fourth-party contract-chain surface; entries carry no per-row ownership of their own; platform admins hold no business permissions and are denied | backend/app/api/v1/endpoints/vendor_sub_outsourcing.py GET /api/v1/vendors/{vendor_id}/sub-outsourcing | backend/app/services/_vendor_governance/sub_outsourcing_policy.py asserts `vendors:read` and canonical parent-Vendor visibility; backend/app/services/_vendor_governance/sub_outsourcing_lifecycle.py owns the collection read; backend/app/services/_vendor_governance/sub_outsourcing_projection.py with backend/app/services/_authorization_capabilities/vendor_sub_outsourcing.py owns capability projection; the derived 09_Subdodávky block excludes archived chain rows, so an archived predecessor surfaces as a #49 CHYBA ŘETĚZCE chain break rather than a resolvable rank | backend/app/schemas/vendor_sub_outsourcing.py VendorSubOutsourcingCapabilities on VendorSubOutsourcingRead; backend/app/schemas/vendor.py VendorCapabilities.can_view_sub_outsourcing gates the Vendor-detail section | frontend/src/pages/vendors/VendorSubOutsourcingSection.tsx renders inside frontend/src/pages/vendors/VendorOverviewTab.tsx (the Vendor-detail core surface of frontend/src/pages/VendorDetailPage.tsx) behind the vendor capability projection and denies on backend 403 | authoritative | None | tests/backend/pytest/test_ict_register_vendor_sub_outsourcing.py<br>tests/frontend/unit/src/pages/__tests__/VendorSubOutsourcingSection.presentation.test.ts |
| AUTHZ-VENDOR-SUB-OUTSOURCING-WRITE | ICT Register | Create, update, archive, and restore a Vendor's Sub-outsourcing entries | Requires vendor_contracts:write for create/update and for archive/restore (the reused surface ships read/write only); the RBAC seed grants maintenance to risk_manager with the CRO wildcard applying; derived workbook columns including Rank are rejected on write; write-time chain integrity holds — the Contract must belong to the Vendor, the predecessor must belong to the same Vendor and Contract, and self-references and cycles are rejected — while an archived predecessor may exist (chain-break flagging is the derivation engine's job); archived entries and entries of an archived Vendor reject every mutation until restored | backend/app/api/v1/endpoints/vendor_sub_outsourcing.py POST, PATCH, DELETE, and restore routes under /api/v1/vendors/{vendor_id}/sub-outsourcing | backend/app/services/_vendor_governance/sub_outsourcing_lifecycle.py owns service transaction boundaries and audit facts; backend/app/services/_vendor_governance/sub_outsourcing_policy.py asserts write, archive, restore, archived-vendor conflicts, and the chain-integrity rules; closed-list and S-code enforcement comes from backend/app/services/_ict_register_reference/ through backend/app/schemas/vendor_sub_outsourcing.py | backend/app/schemas/vendor_sub_outsourcing.py VendorSubOutsourcingCapabilities.can_update, can_archive, can_restore and backend/app/schemas/vendor.py VendorCapabilities.can_manage_sub_outsourcing | frontend/src/pages/vendors/VendorSubOutsourcingSection.tsx gates add, edit, archive, and restore actions on backend per-row capabilities | authoritative | None | tests/backend/pytest/test_ict_register_vendor_sub_outsourcing.py<br>tests/frontend/unit/src/pages/__tests__/VendorSubOutsourcingSection.presentation.test.ts |
| AUTHZ-REGISTER-VENDOR-LINKS-READ | ICT Register | Read the Asset-Vendor and Process-Vendor Link relations from all three ends (Asset, Process, and Vendor detail) | Asset-end collections require a canonically readable parent Asset plus vendors:read and filter each Vendor counterpart independently; Vendor-end collections require a visible parent Vendor plus vendors:read and filter each Asset row through canonical visibility (permission-scoped read, either assigned Asset Owner, or the active Owning Department Head). Process-Vendor reads apply the canonical Process row policy instead of requiring processes:read categorically: the assigned Process Owner has record-specific access; processes:read holders see Processes in canonical Owning Department scope, including Owning Department Heads, while globally scoped holders see all Process rows. Vendor authority remains independent: the caller also needs vendors:read and each Vendor counterpart must pass canonical Vendor row visibility (Department scope or outsourcing ownership). Process-end collections filter unreadable Vendors without leaking names; Vendor-end collections first require a visible parent Vendor and then filter Process rows through canonical Process visibility. Link rows carry no ownership of their own; platform admins hold no business permissions and are denied | backend/app/api/v1/endpoints/assets/links.py GET /api/v1/assets/{asset_id}/vendor-links, backend/app/api/v1/endpoints/processes/links.py GET /api/v1/processes/{process_id}/vendor-links, and backend/app/api/v1/endpoints/vendors/links.py GET /api/v1/vendors/{vendor_id}/asset-links and process-links | backend/app/services/_ict_register_lifecycle/vendor_links.py composes canonical Asset and Process row policy from backend/app/services/_ict_register_lifecycle/asset_policy.py and policy.py with independent Vendor visibility from backend/app/core/permissions.py and owns the collection reads; backend/app/services/_authorization_capabilities/register_vendor_links.py owns per-row capability projection | backend/app/schemas/asset.py AssetVendorLinkCapabilities.can_delete and backend/app/schemas/process.py ProcessVendorLinkCapabilities.can_delete ride every link row; VendorCapabilities.can_view_asset_links governs Vendor-end Asset-link collection loading, while can_manage_asset_links and can_manage_process_links govern Vendor-end add controls | frontend/src/pages/assets/AssetLinkSections.tsx, frontend/src/pages/processes/ProcessVendorLinksSection.tsx, and frontend/src/pages/vendors/VendorRegisterLinksSection.tsx render the link sections behind backend read authority | authoritative | None | tests/backend/pytest/test_ict_register_vendor_links.py<br>tests/backend/pytest/test_ict_register_process_ownership.py<br>tests/frontend/unit/src/pages/__tests__/AssetVendorLinks.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/ProcessVendorLinks.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorRegisterLinks.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorRegisterLinks.capabilities.test.tsx |
| AUTHZ-REGISTER-VENDOR-LINKS-WRITE | ICT Register | Create and remove Asset-Vendor links (each typed by an S01-S19 ICT service S-code) and the manual Process-Vendor links | Asset-Vendor mutations require a readable active Asset and canonical row update authority: assets:write within readable scope, either assigned Asset Owner, or the active Owning Department Head; a pending Asset responsibility orphan locks create and remove. Process-Vendor mutations require a readable active Process and canonical row update authority: processes:write, the assigned Process Owner, or the Owning Department Head for that Process; globally scoped permitted actors retain their permission-based authority. Vendor authority remains independent: vendors:read and canonical Vendor row visibility are required for the counterpart, and link creation requires an active Vendor. When the Process is CIF-protected, the backend requires a request reason and queues an independent governed Process proposal; approved link state remains effective until resolution. A pending Process ownership orphan or governed impact lock blocks conflicting mutation. Per-row unlink capability requires the managing register end to remain active and authorized; an archived visible Vendor remains removable as a cleanup target. Each identity tuple remains unique and archived register ends reject mutations | backend/app/api/v1/endpoints/assets/links.py POST and DELETE /api/v1/assets/{asset_id}/vendor-links routes and backend/app/api/v1/endpoints/processes/links.py POST and DELETE /api/v1/processes/{process_id}/vendor-links routes | backend/app/services/_ict_register_lifecycle/vendor_links.py composes canonical Asset and Process managing-end authority, ordinary-mutation/orphan checks, independent Vendor visibility, tuple uniqueness, and archived-end conflicts; backend/app/services/_governed_mutations/process_mutations.py and process_relationships.py own protected Process-Vendor proposal intake, requester-authority revalidation, impact locking, atomic application, and safe resolver-attributed audit; backend/app/services/_authorization_capabilities/register_vendor_links.py projects row-policy-aware delete flags; closed-list and S-code enforcement comes from backend/app/services/_ict_register_reference/ through backend/app/schemas/asset.py and backend/app/schemas/process.py | backend/app/schemas/asset.py AssetVendorLinkCapabilities.can_delete, backend/app/schemas/process.py ProcessVendorLinkCapabilities.can_delete and process_business_edit_blocked, and backend/app/schemas/vendor.py VendorCapabilities.can_view_asset_links, can_manage_asset_links, and can_manage_process_links authorize an attempted action. Protected Process-Vendor requests may return the typed HTTP 202 approval-queued response; no capability bypasses backend governance | frontend/src/pages/assets/AssetLinkSections.tsx, frontend/src/pages/processes/ProcessVendorLinksSection.tsx, and frontend/src/pages/vendors/VendorRegisterLinksSection.tsx gate add and remove actions on backend capabilities; VendorRegisterLinksSection uses can_view_asset_links for Asset collection loading and resolveCapabilityFlag with local authorization only as a compatibility fallback when metadata is absent | authoritative | None | tests/backend/pytest/test_governed_process_relationships.py<br>tests/backend/pytest/test_ict_register_vendor_links.py<br>tests/backend/pytest/test_ict_register_process_ownership.py<br>tests/frontend/unit/src/pages/__tests__/AssetVendorLinks.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/ProcessVendorLinks.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorRegisterLinks.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorRegisterLinks.capabilities.test.tsx |
| AUTHZ-THREATS-READ | ICT Register | Read Threat register listings, details, and Threat<->Risk Link relations | Requires threats:read — the standard business-entity read granted to business roles and the CISO Threat Steward; Threats are a global catalog with no Department scope. List facets, lookups, groups, counts, item summaries, and export cells include only linked Risks independently readable by the caller; hidden Risk identifiers and labels are omitted. Reading the explicit Threat<->Risk Link relation additionally requires risks:read and Risk row visibility with 404 anti-enumeration. Platform admins hold no business permissions and are denied | backend/app/api/v1/endpoints/threats/ GET routes under /api/v1/threats, including /threats/lookups/{stewards,risks,risk-departments} | backend/app/services/_ict_register_lifecycle/threat_policy.py asserts read authorization; backend/app/services/_register_listings/threats.py owns permission-scoped filtering, facets, multi-membership grouping, lookups, pagination, and independently readable linked-Risk context; backend/app/services/_ict_register_lifecycle/threat_links.py owns dual-permission Link relation reads; backend/app/services/_ict_register_lifecycle/threat_projection.py with backend/app/services/_authorization_capabilities/threats.py owns capability projection | backend/app/schemas/threat.py ThreatCapabilities on ThreatRead includes has_pending_change, business_edit_blocked, and can_cancel_pending_change; ThreatPendingChangeCapabilities exposes only can_view_diff and can_cancel on an actor-safe accountability_reassignment projection. ThreatListItem.visible_linked_risk_count plus groups/facets and ThreatListCapabilities.can_create/can_export remain on ThreatListResponse; lookup and pending-change labels never fall back to raw IDs | frontend/src/routing/business.tsx uses a threats:read navigation projection; frontend/src/pages/ThreatsPage.tsx and frontend/src/pages/threats/ consume the shared register shell and backend collection/row capabilities; frontend/src/pages/ThreatDetailPage.tsx renders backend detail authority, blocks business edits while a proposal is pending, and shows only capability-authorized safe Steward labels; a backend 403 clears the collection and denies access; frontend/src/pages/detail/useProtectedDetailShell.tsx presents backend-authorized pending changes and captured archive/cancellation outcomes, while frontend/src/pages/detail/useProtectedDetailState.ts shares existing read/restore capability projection; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_ict_register_threats.py<br>tests/backend/pytest/test_threat_register_framework.py<br>tests/frontend/unit/src/authz/useAuthz.invariant.test.ts<br>tests/frontend/unit/src/pages/__tests__/ThreatsPage.presentation.test.ts<br>tests/frontend/unit/src/pages/threats/__tests__/useThreatsPageState.sharedState.test.tsx<br>tests/frontend/unit/src/pages/__tests__/ThreatDetailPage.orphanResolution.test.tsx<br>tests/frontend/unit/src/services/threatApprovalSchemas.test.ts |
| AUTHZ-THREATS-WRITE | ICT Register | Create, update, archive, and restore Threats and manage their Risk links from the Threat page | Requires threats:write for create/update, the purpose-scoped active-CISO Threat Steward lookup, and link add/remove from the Threat end; threats:delete is required for archive/restore. The generic User lookup separately requires users:read, so changing or omitting its optional role filter cannot enumerate users. The RBAC seed grants Threat maintenance to CISO and risk_manager with the CRO wildcard applying; CISO is a protected canonical role whose permissions cannot be edited or deleted at runtime. Every new Threat requires an active CISO Threat Steward and ineligible reassignment is rejected. With the fixed Accountability scenario enabled, an actual Threat Steward reassignment requires a reason and independent configured Risk Manager/CRO approval; a same-Steward or unrelated edit remains direct. Approved truth remains effective while pending, conflicting edit/archive/link actions are blocked, and the requester may cancel the pending request. Category storage uses locale-independent canonical codes mapped from workbook terminology; archived Threats reject edits and link mutations until restored; linking TO an archived Risk conflicts while unlinking an archived Risk target stays possible | backend/app/api/v1/endpoints/threats/ POST, PATCH, DELETE, restore, and risk-link routes under /api/v1/threats; backend/app/api/v1/endpoints/users/lookup.py exposes the fixed-purpose GET /api/v1/users/lookup/threat-stewards query | backend/app/services/_ict_register_lifecycle/threat_lifecycle.py and backend/app/services/_ict_register_lifecycle/threat_links.py own ordinary service transaction boundaries and audit facts; backend/app/services/_ict_register_lifecycle/threat_policy.py asserts write and archive authorization; backend/app/services/_governed_mutations/fixed_accountability_policy.py, threat_mutations.py, threat_identity.py, and threat_resolution.py own immutable protected reassignment intake, exact identity, impact locking, cancellation, and resolution; backend/app/services/_ict_register_lifecycle/threat_projection.py owns the actor-safe pending overlay; canonical category enforcement and workbook mapping come from backend/app/services/_ict_register_reference/ through backend/app/schemas/threat.py | backend/app/schemas/threat.py ThreatCapabilities.can_update, can_archive, can_restore, has_pending_change, business_edit_blocked, and can_cancel_pending_change plus ThreatPendingChangeCapabilities.can_view_diff/can_cancel authorize the Threat-side attempt and pending actions; ThreatListCapabilities.can_create and ThreatRiskLinkCapabilities.can_delete retain collection/link authority. ThreatUpdate accepts request_reason and protected reassignment may return the typed HTTP 202 approval-queued response; backend/app/schemas/user.py ThreatStewardLookup limits picker disclosure to id, name, and email | frontend/src/pages/ThreatsPage.tsx, frontend/src/pages/ThreatDetailPage.tsx, frontend/src/pages/threats/, and the shared frontend/src/components/approvals/PendingChangePanel.tsx gate create, edit, archive, restore, pending-request cancellation, and link-management actions on backend capabilities; ThreatForm requires a localized reason only for an actual Steward delta and routes a typed queued result to My Requests; frontend/src/pages/detail/useProtectedDetailShell.tsx presents backend-authorized pending changes and captured archive/cancellation outcomes, while frontend/src/pages/detail/useProtectedDetailState.ts shares existing read/restore capability projection; frontend/src/pages/detail/useProtectedDetailShell.tsx and frontend/src/pages/detail/useProtectedDetailState.ts now serve all four protected adapters; frontend/src/hooks/useMutationOwner.ts scopes continuations to canonical session and route generations, preserving silent refresh and backend authority | authoritative | None | tests/backend/pytest/test_ict_register_threats.py<br>tests/backend/pytest/test_ict_register_ciso_stewardship.py<br>tests/frontend/unit/src/pages/__tests__/ThreatsPage.presentation.test.ts<br>tests/frontend/unit/src/pages/threats/__tests__/ThreatForm.a11y-validation.test.tsx<br>tests/backend/pytest/test_threat_accountability_reassignment.py<br>tests/frontend/unit/src/pages/__tests__/ThreatDetailPage.orphanResolution.test.tsx<br>tests/frontend/unit/src/services/threatApprovalSchemas.test.ts |
| AUTHZ-RISK-REGISTER-LINKS-READ | ICT Register | Read the Threat-Risk, Risk-Process, and Risk-Asset Link relations from both ends (the Risk detail plus the Threat, Process, and Asset ends) | Requires BOTH ends' read permissions per link type — risks:read plus threats:read for Threat-Risk rows, risks:read plus processes:read for Risk-Process rows, and risks:read plus assets:read for Risk-Asset rows; the Risk-end reads additionally follow Risk row visibility (department scope or ownership) with 404 anti-enumeration; link rows carry no per-row ownership of their own; platform admins hold no business permissions and are denied | backend/app/api/v1/endpoints/risks/register_links.py GET routes under /api/v1/risks/{risk_id}, backend/app/api/v1/endpoints/threats/links.py GET /api/v1/threats/{threat_id}/risk-links, backend/app/api/v1/endpoints/processes/links.py GET /api/v1/processes/{process_id}/risk-links, and backend/app/api/v1/endpoints/assets/links.py GET /api/v1/assets/{asset_id}/risk-links | backend/app/services/_ict_register_lifecycle/threat_links.py and backend/app/services/_ict_register_lifecycle/risk_links.py assert the dual-permission reads and Risk row visibility and own the collection reads; backend/app/services/_authorization_capabilities/threats.py owns per-row capability projection | backend/app/schemas/threat.py ThreatRiskLinkCapabilities.can_delete and backend/app/schemas/risk.py RiskProcessLinkCapabilities.can_delete and RiskAssetLinkCapabilities.can_delete ride every link row | frontend/src/pages/threats/ThreatRiskLinksSection.tsx and frontend/src/components/risks/detail-overview/RiskRegisterLinksSection.tsx render the link sections behind the read permissions; on the Risk detail, Threat, Process, and Asset links are independent sidecars: a protected 403 or anti-enumeration 404 clears cached rows and actions and is not automatically retried, a cancelled initial no-data read is replaced once for the current Risk while loading, and a sidecar outcome never hides the core Risk or successful sibling sidecars | authoritative | None | tests/backend/pytest/test_ict_register_threats.py<br>tests/frontend/unit/src/pages/__tests__/RiskRegisterLinks.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/RiskRegisterLinks.pending-lock.test.tsx |
| AUTHZ-RISK-REGISTER-LINKS-WRITE | ICT Register | Create and remove Threat-Risk links from either end and Risk-Process and Risk-Asset links from the Risk detail | Mutations require the MANAGING end's write permission on top of both ends' read permissions — threats:write on the Threat page and risks:write on the Risk detail (Threat-Risk is manageable from both ends; Risk-Process and Risk-Asset only from the Risk end); the RBAC seed grants maintenance to risk_manager with the CRO wildcard applying. A Risk-Process mutation that impacts a CIF-protected Process requires a reason and queues independent Process approval after revalidating the original Risk-side authority; approved link state remains effective until resolution and a Process impact lock blocks conflicts. Each pair is unique; creating a link whose Threat, Risk, Process, or Asset end is archived conflicts until restored, while unlinking an archived target from an active managing end stays possible | backend/app/api/v1/endpoints/threats/links.py POST and DELETE /api/v1/threats/{threat_id}/risk-links routes and backend/app/api/v1/endpoints/risks/register_links.py POST and DELETE routes under /api/v1/risks/{risk_id} | backend/app/services/_ict_register_lifecycle/threat_links.py and backend/app/services/_ict_register_lifecycle/risk_links.py own managing-end authority, direct service transactions, pair uniqueness, and archived-end conflicts; backend/app/services/_governed_mutations/process_mutations.py and process_relationships.py own protected Risk-Process proposal intake, Risk-side requester-authority revalidation, Process impact locking, atomic application, and safe resolver-attributed audit. The Threat-end add and remove both enforce Risk row visibility via can_read_risk_id before mutating, returning a 404 byte-identical to the not-found response (anti-enumeration) so a department-scoped threat maintainer can neither create nor delete a link to a Risk outside their visibility scope | backend/app/schemas/threat.py ThreatRiskLinkCapabilities.can_delete (computed per managing end) and backend/app/schemas/risk.py RiskProcessLinkCapabilities.can_delete, process_business_edit_blocked, and RiskAssetLinkCapabilities.can_delete authorize an attempted action. Protected Risk-Process requests may return the typed HTTP 202 approval-queued response; no capability bypasses backend governance | frontend/src/pages/threats/ThreatRiskLinksSection.tsx and frontend/src/components/risks/detail-overview/RiskRegisterLinksSection.tsx gate add and remove actions on backend per-row capabilities | authoritative | None | tests/backend/pytest/test_governed_process_relationships.py<br>tests/backend/pytest/test_ict_register_threats.py<br>tests/frontend/unit/src/pages/__tests__/RiskRegisterLinks.presentation.test.ts |
| AUTHZ-REPORTS-EXPORTS | Reports and exports | Export risks, controls, KRIs, vendors, issues, Processes, Assets, Threats, audit trail, summary, and vendor reports | Requires reports:read plus each domain's canonical read authority and actor-visible rows. Risk, Control, KRI, Issue, Process, Asset, Threat, and Vendor standard exports compose their permission-scoped list plans, honor current search/filters/sort/selected group, and ignore pagination; Issue list and evaluation-date exports additionally batch-resolve linked-resource visibility and fail closed for hidden Risk, Control, execution, KRI, and Vendor identifiers and labels. The Vendor record-owner exception never grants standard export without canonical vendors:read; Threat export additionally limits linked-Risk cells and counts to independently readable Risks. Controls as-of CSV exports independently authorize linked Risks before projection and search, choose the first readable linked Risk, and count only readable links; controls with no readable links retain blank Risk cells and a zero count. KRI report exports classify live, archived, overdue and due-soon populations centrally after replay; the parent selected by replayed risk_id must be currently readable and reconstructable, otherwise the row is omitted. Replayed parent context is rebound before search or output and cannot restore forbidden Risk labels. Missing or redacted lifecycle/period facts are unavailable, not a fallback to current historical truth. Strict explicit department and as-of filters still apply where supported; vendor annual/DORA reports require vendor-report role policy and active actor-visible vendors | backend/app/api/v1/endpoints/reports/, backend/app/api/v1/endpoints/risks/crud/list.py GET /risks/export, backend/app/api/v1/endpoints/controls/crud/list.py GET /controls/export, backend/app/api/v1/endpoints/kris/crud/list.py GET /kris/export, backend/app/api/v1/endpoints/issues/crud/list.py GET /issues/export, backend/app/api/v1/endpoints/processes/crud.py GET /processes/export, backend/app/api/v1/endpoints/assets/crud.py GET /assets/export, backend/app/api/v1/endpoints/threats/crud.py GET /threats/export, backend/app/api/v1/endpoints/vendors/crud.py GET /vendors/export, and backend/app/api/v1/endpoints/vendor_reports.py | backend/app/core/_permissions/entity_scope_clauses.py, backend/app/core/_permissions/visible_ids.py, backend/app/api/v1/endpoints/reports/unified_exports/, backend/app/services/_register_listings/risks.py, backend/app/services/_register_listings/controls.py, backend/app/services/_register_listings/kris.py, backend/app/services/_register_listings/issues.py, backend/app/services/_register_listings/processes.py, backend/app/services/_register_listings/assets.py, backend/app/services/_register_listings/threats.py, backend/app/services/_register_listings/vendors.py, backend/app/services/_reporting/risk_control_register_export.py, backend/app/services/_reporting/kri_issue_register_export.py, backend/app/services/_vendor_governance/policy.py, backend/app/services/vendor_report_policy.py, backend/app/services/_vendor_workflow/policy.py, and report helpers including issue provenance export fields; controls as-of CSV, audit-trail, Threat linked-Risk, and Issue linked-resource redaction use set-based visibility; backend/app/services/_reporting/exports/ owns unified export definitions while endpoint modules remain compatibility adapters | RiskListResponse, ControlListResponse, KRIListResponse, VendorListResponse, ProcessListResponse, AssetListResponse, ThreatListResponse, and backend/app/schemas/issue.py IssueListResponse collection capabilities expose can_export; backend/app/schemas/execution.py ControlExecutionListResponse exposes capabilities.can_export_csv; GET /api/v1/vendor-reports/capabilities exposes vendor-report download and department-filter booleans; exported rows are filtered server-side | frontend/src/pages/RisksPage.tsx, frontend/src/pages/ControlsPage.tsx, frontend/src/pages/KRIsPage.tsx, frontend/src/pages/VendorsPage.tsx, frontend/src/pages/ProcessesPage.tsx, frontend/src/pages/AssetsPage.tsx, frontend/src/pages/ThreatsPage.tsx, frontend/src/pages/IssuesPage.tsx, frontend/src/pages/AuditTrailPage.tsx, frontend/src/pages/EvidencePage.tsx, frontend/src/services/reportApi.ts, frontend/src/services/vendorReportApi.ts, export dialogs, and frontend/src/pages/VendorReportsPage.tsx use backend capability metadata for export visibility; frontend/src/components/ict-register/RegisterExportLink.tsx gates the DORA register export discoverability CTA on the separate can_download_dora_register capability and fails closed | authoritative | None | tests/backend/pytest/test_reports_rbac.py<br>tests/backend/pytest/test_controls_export_visibility.py<br>tests/backend/pytest/test_risk_control_register_framework.py<br>tests/backend/pytest/test_kri_issue_register_framework.py<br>tests/backend/pytest/test_kri_issue_register_export_renderer.py<br>tests/backend/pytest/test_process_register_framework.py<br>tests/backend/pytest/test_asset_register_framework.py<br>tests/backend/pytest/test_threat_register_framework.py<br>tests/backend/pytest/test_vendor_register_framework.py<br>tests/backend/pytest/api/v1/test_reports_audit.py<br>tests/backend/pytest/api/v1/test_reports_export_pipeline.py<br>tests/backend/pytest/api/v1/test_reports_issues.py<br>tests/backend/pytest/api/v1/test_issues_crud_api.py<br>tests/backend/pytest/test_executions.py<br>tests/backend/pytest/test_vendor_reports.py<br>tests/backend/pytest/test_visibility_helpers.py<br>tests/frontend/unit/src/pages/__tests__/AuditTrailPage.execution-status.test.tsx<br>tests/frontend/unit/src/pages/__tests__/IssuesPage.layout-parity.test.tsx<br>tests/frontend/unit/src/pages/__tests__/KRIsPage.monitoring-status.test.tsx<br>tests/frontend/unit/src/pages/__tests__/VendorsPage.grouped-views.test.tsx<br>tests/frontend/unit/src/pages/__tests__/ThreatsPage.presentation.test.ts<br>tests/frontend/unit/src/pages/__tests__/rbac_gating.test.tsx<br>tests/frontend/unit/src/services/__tests__/responseSchema.nullability.test.ts<br>tests/frontend/unit/src/services/threatApi.collection.test.ts<br>tests/frontend/unit/src/services/__tests__/vendorReportApi.test.ts<br>tests/frontend/unit/src/pages/__tests__/VendorReportsPage.test.tsx<br>tests/frontend/e2e/risk-control-register-framework.spec.ts<br>tests/frontend/e2e/kri-issue-register-framework.spec.ts |
| AUTHZ-DASHBOARDS | Dashboards | Read overview, risk, control, KRI, issue, committee, and quarterly dashboard metrics | Requires risks:read, issues:read, vendors:read, or committee access depending on endpoint; unfiltered aggregates use actor-visible backend query helpers, including vendor ownership visibility for vendor metrics; department control aggregates require controls:read while risk/KRI department aggregates remain visible on risks:read dashboard surfaces. Risk Committee Vendor rows and totals require vendors:read plus Vendor row scope; denied callers receive no count | backend/app/api/v1/endpoints/dashboard/ | backend/app/core/_permissions/entity_scope_clauses.py, backend/app/core/permission_cache.py, backend/app/services/_dashboard_metrics/committee_projection.py, and dashboard modules including backend/app/services/_dashboard_metrics/departments.py controls:read gating for department control aggregates; public per-panel adapters retain endpoint authority and forward the same applicable existing loader criteria as Overview: Department metrics accept control_status/control_form/risk_level, Control trends accept control_form, and Risk trends accept risk_level; irrelevant filters and archive applicability remain loader-defined | backend/app/schemas/dashboard.py DashboardOverviewCapabilities on DashboardOverviewResponse; committee responses expose can_view_vendors and nullable critical_vendors_total so restricted populations have no numeric count; DashboardFilterScope is fixed descriptive applicability metadata and carries no population counts; payloads remain scoped server-side | frontend/src/authz/policy.ts for route/session projection, frontend/src/services/dashboardApi.ts, frontend/src/pages/DashboardPage.tsx, frontend/src/pages/dashboard/DashboardHeader.tsx, and frontend/src/pages/dashboard/useDashboardOverviewState.ts consume backend capability metadata without local issue-permission query-key discriminators; Dashboard consumers render denied populations as restricted rather than zero; Overview summary CSV export and its captured-filter Retry are available only on Overview with can_export_or_report=true, independent of cached Overview data on committee tabs; existing-contract Issues, KRI status and Vendor destinations are derived in dashboardStats.ts from applicable department scope, while independent Committee links use configured critical Risk and canonical Vendor score criteria without adding authority; configured Overview Risk range and all-live status destinations use shared listing/current-view export predicates, while unsupported configured criteria explicitly refuse dated snapshot export in both global and Department views; Control form/status links preserve selected department through the canonical Control read clause, and form-filtered dated exports likewise refuse unsupported criteria; the Department tile focuses the same-response filtered DepartmentTable with URL state retained; breach footer links describe distinct parent Risks with all-live status and require confirmed selected-department filter capability, with each completed fetch owned by its department generation; dated Risk exports refuse either explicit has_breach value before network activity; every selected Department-shell Risk/Control tile, KRI footer and table route action also requires authoritative canReadDepartments, independently of global filter capability; dashboardApi retains only its five consumed fetchers (Overview, matrix cell, quarterly comparison, available periods and Committee), while public per-panel HTTP routes remain supported | authoritative | None | tests/backend/pytest/test_dashboard.py<br>tests/backend/pytest/test_dashboard_drillthrough_existing_contracts.py<br>tests/backend/pytest/test_dashboard_risk_range_destinations.py<br>tests/backend/pytest/test_dashboard_control_form_destinations.py<br>tests/frontend/unit/src/pages/controls/controlFormDestination.test.ts<br>tests/frontend/unit/src/pages/controls/controlSnapshotEligibility.test.tsx<br>tests/frontend/unit/src/pages/risks/riskConfiguredRange.test.ts<br>tests/frontend/unit/src/pages/risks/riskSnapshotEligibility.test.tsx<br>tests/frontend/unit/src/pages/dashboard/dashboardStats.test.ts<br>tests/backend/pytest/test_aggregate_overviews.py<br>tests/backend/pytest/test_dashboard_committee_vendor_metrics.py<br>tests/frontend/unit/src/pages/__tests__/DashboardPage.overview.test.tsx<br>tests/frontend/unit/src/pages/__tests__/DashboardPage.committeeViews.test.tsx<br>tests/frontend/e2e/dashboard-export-ownership.spec.ts<br>tests/frontend/unit/src/components/dashboard/__tests__/RiskCommitteeSection.test.tsx<br>tests/frontend/unit/src/components/dashboard/__tests__/QuarterlyComparisonWidget.test.tsx<br>tests/frontend/e2e/access-scope.spec.ts<br>tests/backend/pytest/test_dashboard_exact_destination_populations.py<br>tests/frontend/unit/src/pages/dashboard/dashboardExactDestinations.test.tsx<br>tests/frontend/unit/src/components/dashboard/__tests__/KRIBreachWidget.test.tsx<br>tests/frontend/unit/src/components/dashboard/__tests__/DepartmentTable.test.tsx<br>tests/frontend/unit/src/pages/dashboard/departmentDestinationShell.test.tsx<br>tests/backend/pytest/test_dashboard_panel_parity.py<br>tests/backend/pytest/architecture/test_dashboard_metric_adapters_red.py<br>tests/frontend/unit/src/services/__tests__/dashboardApi.committee.test.ts |
| AUTHZ-RISKHUB-CONFIG | Risk Hub configuration | Manage roles, permissions, departments, risk types, questionnaire templates, and approval scenarios | Authenticated users may read approval scenarios; approval-scenario PATCH and all other business configuration mutations remain CRO-only. `ApprovalScenarioCapabilities.can_update` is true only for a CRO viewer and false for every other authenticated viewer; platform admin is not a business-data authority. Inactive records expose false update capabilities and reject edits until restored; the canonical CISO role is immutable and cannot be edited or deleted because Threat Steward eligibility depends on its exact least-privilege grant set | backend/app/api/v1/endpoints/riskhub/ | backend/app/services/_riskhub_config/ and backend/app/services/approval_scenario_policy.py; backend/app/services/_riskhub_config/global_config.py owns global config listing/update validation, deterministic risk-threshold tuple locking, audit facts, and commit/reload order behind HTTP adapters | backend/app/schemas/riskhub.py RiskHubCapabilitiesRead, RoleHubCapabilities, DepartmentHubCapabilities, RiskTypeCapabilities, and viewer-specific `ApprovalScenarioCapabilities.can_update`, which mirrors the CRO-only PATCH authority | frontend/src/components/riskhub/, frontend/src/components/riskhub/useRiskHubCapabilities.ts, frontend/src/services/riskHubApi.ts, and frontend/src/pages/RiskHubPage.tsx | authoritative | None | tests/backend/pytest/test_riskhub_roles.py<br>tests/backend/pytest/test_ict_register_ciso_stewardship.py<br>tests/backend/pytest/test_riskhub_departments.py<br>tests/backend/pytest/test_riskhub_risk_types.py<br>tests/backend/pytest/test_accountability_reassignment.py<br>tests/backend/pytest/test_activity_log.py<br>tests/backend/pytest/test_global_config_usage.py<br>tests/frontend/unit/src/components/riskhub/__tests__/RiskHubConfigPanels.test.tsx<br>tests/frontend/unit/src/components/riskhub/__tests__/RiskHubConfigResource.test.tsx<br>tests/frontend/unit/src/components/riskhub/__tests__/RiskQuestionnairesPanel.test.tsx<br>tests/frontend/unit/src/components/riskhub/__tests__/RolesPanel.test.tsx |
| AUTHZ-DEPARTMENTS | Departments | Read Department list/detail and the exact Overview, Risks, Controls, KRIs, Issues, Processes, Assets, Vendors, Users, and Activity workspace; Threat is excluded | Requires departments:read for the shell. Each related register retains its canonical read permission and row scope: risks:read for Risks/KRIs, controls:read, issues:read, processes:read, assets:read, vendors:read, and activity_log:read. For Users, a Department Head may view only their own Department without users:read; a privileged caller requires users:read and may explicitly target a Department even when unassigned. Missing domain authority is unavailable, never represented as factual zero. Department Users and its Overview count use AUTHZ-ACCESS-LIST target and roster semantics | backend/app/api/v1/endpoints/departments/ plus the canonical collection endpoints reused by each tab | backend/app/core/_permissions/scoping.py and each register's canonical visibility policy; Department Overview totals/health, facets, groups, exports, linked summaries, Process pending creations, and Activity actor options are computed from the same permission-scoped and Department-scoped universe as their top-level registers. Department user_count reuses backend/app/services/_access_workflow/policy.py so it matches the Department Users roster, including explicit targets for unassigned privileged callers and Department Head own-only scope; non-platform callers conceal RoleType.ADMIN users, while true platform Admin callers include them. Replacement parity evidence is in test_unassigned_global_cro_explicit_department_roster_matches_overview_count and test_department_overview_user_count_matches_department_head_access_roster. Owning Department fields define membership; an accountable User's home Department does not. URL state, Clear All, paging, and export cannot remove the locked scope; ARCH-12 #244 DepartmentSummary KRI counts are null without risks:read, with unavailable rendering instead of zero; live/breaching counts share backend/app/services/kri_populations.py; DepartmentSummary list aggregates also enforce domain authority before computation: risk_count/high_risk_count/total_net_score require risks:read, control_count requires controls:read, and user_count reuses canonical roster eligibility, target resolution, and Admin concealment. Unavailable counts are null; authorized empty populations remain zero Audit #294 B6: backend/app/api/v1/endpoints/departments/_register_counts.py selects live, caller-visible Process/Asset rows in the requested Owning Department before canonical workbook derivation. Overview criticality/CIF/legacy counts retain viewer-filtered linked inputs, including readable archived or other-Department sources, and current operational values during pending edits/creations; missing domain read remains null. Full register DTO, governance metadata and facet construction are unnecessary for these metrics | backend/app/schemas/department.py uses nullable unavailable domain metrics; canonical collection schemas retain their existing row and collection capabilities | frontend/src/routing/business.tsx gates the departments shell; frontend/src/pages/DepartmentDetailPage.tsx and frontend/src/pages/departments/ always expose exactly ten tabs with no Threat tab, reuse the canonical top-level register pages under immutable Department scope, and render backend denial/unavailable state without manufacturing zero. Obsolete bespoke mini-table tests are replaced by canonical register/shared-shell, operational-tab, scope, pagination, snapshot-export, Activity, and E2E coverage | authoritative | None | tests/backend/pytest/test_departments.py<br>tests/backend/pytest/test_department_register_counts.py<br>tests/backend/pytest/test_risks.py<br>tests/backend/pytest/test_activity_log.py<br>tests/backend/pytest/test_process_register_framework.py<br>tests/backend/pytest/test_riskhub_departments.py<br>tests/frontend/unit/src/pages/__tests__/DepartmentDetailPage.operational-tabs.test.tsx<br>tests/frontend/unit/src/pages/departments/DepartmentRegisterScope.test.tsx<br>tests/frontend/unit/src/pages/shared/eightRegisterCollectionIdentity.test.tsx<br>tests/frontend/unit/src/pages/shared/registerListQuery.test.ts<br>tests/frontend/unit/src/pages/processes/__tests__/useProcessesPageState.sharedState.test.tsx<br>tests/frontend/unit/src/pages/departments/departmentSnapshotExportScope.contract.test.ts<br>tests/frontend/unit/src/hooks/__tests__/useActivityLogPageState.test.tsx<br>tests/frontend/e2e/department-register-drilldown.spec.ts<br>tests/backend/pytest/test_department_kri_permission_parity.py<br>tests/backend/pytest/test_kri_population_http.py<br>tests/backend/pytest/test_department_aggregate_authority_followup.py<br>tests/frontend/unit/src/pages/departments/DepartmentsPage.authority.test.tsx |
| AUTHZ-QUESTIONNAIRES | Risk questionnaires | Send, open, draft, submit, compare, request clarification, and respond | Canonical risk visibility for reads, narrower questionnaire action policy for inbox/open/draft/submit/respond, and RM/CRO send/clarification policy | backend/app/api/v1/endpoints/risk_questionnaires/ | backend/app/services/_risk_questionnaires/policy.py and backend/app/services/_risk_questionnaires/repository.py; backend/app/services/_risk_questionnaires/lifecycle.py centralizes questionnaire lifecycle outcomes without changing policy | backend/app/schemas/risk_questionnaire.py RiskQuestionnaireCapabilities and backend/app/schemas/risk.py RiskCapabilities.can_send_questionnaire | frontend/src/components/risks/risk-questionnaire-detail/, frontend/src/components/risks/RiskDetailQuestionnairesTab.tsx, and frontend/src/components/risks/risk-questionnaire-detail/questionnaireWorkflowState.ts centralize open-flow and action decisions from backend capabilities/state. Save, Submit, clarification creation, and clarification response apply the authorized mutation response directly; a protected 403 or anti-enumeration 404 from an independent outer reconciliation leaves that committed content visible as stale, while a protected initial or explicit authoritative read clears questionnaire content and actions | authoritative | None | tests/backend/pytest/api/v1/test_risk_questionnaires.py<br>tests/backend/pytest/api/v1/test_risk_questionnaire_review_flow.py<br>tests/frontend/unit/src/components/risks/__tests__/riskQuestionnaireOpenFlow.test.tsx<br>tests/frontend/unit/src/components/risks/__tests__/RiskDetailQuestionnairesTab.test.tsx<br>tests/frontend/unit/src/components/risks/questionnaireWorkflowState.test.ts |
| AUTHZ-ISSUES-REMEDIATION | Issues and remediation | Create, read, update, link, assign, progress, close, approve exceptions, and view issue activity history | Requires issues:read/write/approve plus issue scope, owner assignment, linked-entity visibility helpers, read-only KRI reporting-owner scope for directly KRI-linked issues, activity history requires activity_log:read and business-view eligibility, active vendor checks for vendor context/link mutations, validated link-backed issue source provenance, protected current source links, set-based linked-resource redaction, duplicate active-exception request denial, exception self-approval denial (requesters cannot approve their own requests), closed-issue generic update/link/unlink denial, closed-issue exception request/approval denial, expired-exception revocation denial, and derived context filters | backend/app/api/v1/endpoints/issues/ | backend/app/core/_permissions/issues.py, backend/app/services/_issue_register/source_mutation.py, backend/app/services/_issue_workflow/assignment.py, backend/app/services/_issue_workflow/serialization.py, backend/app/core/_permissions/visible_ids.py, backend/app/services/authorization_capabilities.py, backend/app/services/_authorization_capabilities/; app.services._issue_workflow.transitions owns the canonical terminal-state guard; app.services._issue_workflow.update_plans applies it before generic update field validation, and the Issues link adapter applies it before target resolution or link lookup; backend/app/api/v1/endpoints/issues/crud/list.py remains the HTTP Adapter for issue list criteria; issue list/detail linked risk/control/KRI/vendor labels, risk/vendor contexts, and grouped context labels/counts are redacted through precomputed visible ID/context sets with fail-closed invalid drilldown filters, backend/app/services/_issue_register/ owns list grouping/context query helpers, and backend/app/services/_register_listings/issues.py owns issue register listing planning used by HTTP adapters | backend/app/schemas/issue.py IssueCapabilities including can_view_activity_history, source_display, source_link, and IssueLink.is_source_link metadata on IssueSummary, IssueRead, and IssueListResponse collection capabilities | frontend/src/pages/issues/, frontend/src/components/issues/, frontend/src/pages/IssuesPage.tsx, frontend/src/pages/IssueDetailPage.tsx, frontend/src/pages/IssueNewPage.tsx, frontend/src/pages/shared/collectionPageState.ts, frontend/src/pages/detail/ContextualIssueAction.tsx, and frontend/src/components/executions/ use backend capabilities and render denied/clear stale rows and capabilities on backend 403 | authoritative | None | tests/backend/pytest/api/v1/test_issue_workflow.py<br>tests/backend/pytest/api/v1/test_issues_crud_api.py<br>tests/backend/pytest/api/v1/test_issues_rbac_api.py<br>tests/backend/pytest/api/v1/test_dashboard_issue_metrics.py<br>tests/frontend/unit/src/pages/shared/collectionPageState.test.ts<br>tests/frontend/unit/src/components/__tests__/ExecutionHistory.test.tsx<br>tests/frontend/unit/src/components/issues/__tests__/RemediationPlanCard.workflow-visibility.test.tsx<br>tests/frontend/unit/src/pages/__tests__/IssueDetailPage.tabs.test.tsx<br>tests/frontend/unit/src/pages/__tests__/IssuesPage.table-navigation.test.tsx<br>tests/frontend/unit/src/pages/detail/ContextualIssueAction.test.tsx<br>tests/backend/pytest/api/v1/test_issue_register_module.py |
| AUTHZ-ORPHANS | Governance orphan handling | Scan, read, quick-view, stats, load purpose-scoped reassignment candidates, and resolve orphaned ownership/dependency items | Governance operator access requires non-platform-admin global/privileged business scope with users:write; that authority extends only to the Process, Asset, Vendor, and Threat Steward owner lookups plus the Process and Asset Owning Department lookups required by the resolution modal, preserves each lookup's active-user, role, and active-Department eligibility filters, and grants neither target-resource reads nor generic User/Department directory access; Vendor Department, Risk Owner, and Control Owner lookups remain outside this authority; backend emits per-orphan resolution requirements without requiring target-resource read authority | backend/app/services/_orphaned_items/, backend/app/api/v1/endpoints/orphaned_items.py, backend/app/api/v1/endpoints/admin/orphans.py, backend/app/api/v1/endpoints/users/lookup.py purpose-scoped Process/Asset/Vendor/Threat owner routes, and backend/app/api/v1/endpoints/departments/lookups.py purpose-scoped Process/Asset Owning Department routes | backend/app/services/_orphaned_items/workflow.py and backend/app/core/permission_cache.py; backend/app/services/_orphaned_items/governance.py projects live accountability and applicable fixed protected Process/Asset/Vendor policy across the complete Process-to-Asset/Vendor and Asset-to-Vendor cascade; backend/app/services/_orphaned_items/resolution_plan.py owns shared dry-run/apply requirements and resolution revalidates canonical policy under locks; backend/app/services/_ict_register_lifecycle/policy.py, asset_policy.py, and backend/app/services/_vendor_governance/policy.py admit the same Governance operator only at their purpose-scoped assignment lookup seams; Overview cache identity retains the current actor, effective permissions, scope and request filters, and additionally includes the committed resolved-item count and latest resolution timestamp. Approval in another worker therefore invalidates a cached pending overview even for equal or out-of-order resolution timestamps; this freshness revision does not grant additional read or mutation authority. | backend/app/schemas/orphaned_item.py Orphan list/detail field request_reason_required plus capabilities: can_resolve, can_view_detail, requires_owner, requires_risk, requires_department | frontend/src/authz/policy.ts mirrors governance route eligibility; frontend/src/components/governance/ uses backend payloads and purpose-scoped owner/Department lookups for orphan actions, including ResolveOrphanModal.tsx and useResolveOrphanWorkflow.ts; frontend/src/pages/GovernancePage.tsx owns the page surface | authoritative | None | tests/backend/pytest/test_admin_orphans.py<br>tests/backend/pytest/test_orphaned_items_scan_and_stats.py<br>tests/backend/pytest/test_orphan_accountability_reassignment.py<br>tests/backend/pytest/test_aggregate_overviews.py<br>tests/frontend/unit/src/components/governance/OrphanedItemsTable.test.tsx<br>tests/frontend/unit/src/components/governance/__tests__/ResolveOrphanModal.test.tsx<br>tests/frontend/unit/src/pages/__tests__/rbac_gating.test.tsx<br>tests/backend/pytest/test_orphan_resolution_plan.py |
| AUTHZ-ACTIVITY-LOG | Activity log | Read activity log, entity types, actions, and scoped actor options | Requires activity_log:read and blocks platform admins from business activity views; actor options expose only minimal identities represented in activity rows within the caller's audit scope and do not grant user-directory access. An optional Department filter applies identically to rows and actor options, so the Department Activity tab cannot reveal actors represented only outside its locked scope; omission preserves the top-level actor universe | backend/app/api/v1/endpoints/activity_log.py | backend/app/core/security.py require_business_permission; backend/app/services/_activity_log_query/policy.py, backend/app/services/_activity_log_query/query.py, backend/app/services/_activity_log_query/criteria.py, and backend/app/services/_activity_log_query/projection.py own business-view eligibility, Department scope, query construction, and ActivityLogCapabilities projection | backend/app/schemas/activity_log.py ActivityLogCapabilities on ActivityLogListResponse and ActivityLogActorLookup for minimal actor options; response rows and actor options remain scoped server-side | frontend/src/authz/BusinessRouteGuards.ts, frontend/src/pages/ActivityLogPage.tsx, frontend/src/pages/EvidencePage.tsx, frontend/src/hooks/useActivityLogPageState.ts, frontend/src/services/activityLogApi.ts, and frontend/src/components/activity-log/ActivityLogFilterBar.tsx; the Department scope is passed to both rows and actor options while the top-level route omits it | authoritative | None | tests/backend/pytest/test_activity_log.py<br>tests/frontend/unit/src/hooks/__tests__/useActivityLogPageState.test.tsx<br>tests/frontend/unit/src/authz/__tests__/BusinessRouteGuards.test.tsx |
| AUTHZ-AUTH-SESSION | Auth and sessions | Authenticate, issue access tokens, refresh sessions, bootstrap session, read auth config, read platform admin capabilities/logs, and revoke sessions | Session authority is backend JWT/refresh/session version; cookie-issuing password login requires an allowed Origin/Referer; refresh replay of a rotated token is confirmed under the affected User lock only when the transaction newly revokes an active descendant, then atomically revokes every other active refresh session, advances token_version once, and records one complete containment audit. Repeated or concurrent stale-token presentations are idempotent. Admin session revocation requires `admin:session.revoke` and admin role only; CRO wildcard does NOT apply. Structured log reads are platform-admin-only. Access-token issuance uses the canonical platform-administrator predicate: managed production gives platform administrators 15 minutes, while CRO and every other role receive the ordinary 30-minute lifetime; a shorter remaining absolute SSO session lifetime caps either value. Replay containment and the lifetime split do not change permissions, scope, capabilities, business-action authority, token format, wire responses, or frontend gates | backend/app/api/v1/endpoints/auth/ and backend/app/api/v1/endpoints/admin/ | backend/app/core/security.py remains role-agnostic; backend/app/api/v1/endpoints/auth/_shared.py selects the configured role-aware lifetime and caps it at remaining absolute SSO session expiry; backend/app/api/v1/endpoints/auth/_request_protection.py, backend/app/api/v1/endpoints/auth/sso.py as the SSO HTTP Adapter, backend/app/services/_auth_session/ owns transport-neutral SSO/refresh outcomes including User-before-RefreshToken locking, fresh rotated-chain reread, conditional active-descendant confirmation, all-active refresh revocation, one token_version increment, and one complete containment audit; the named auth-session workflow commit boundary owns atomic transaction completion; and backend/app/services/sso_token_service.py verifies the external identity token; shared JWKS refresh is limited to one attempt per 60-second interval across callers (including failed attempts), valid cached keys avoid the refresh lock, and only unknown-key or signature failures request a bounded rotation retry without changing issuer, audience, algorithm or claim validation; Native completed password-only and factor logins explicitly emit LOGIN; denied password, factor, recent-auth and exhausted-grant authentication emit FAILED_LOGIN, including known-user denials. Credential and factor enrollment mutations retain UPDATE. These audit classifications do not change session eligibility, authority or optional-MFA policy; existing security-transition audit events additionally expose controlled event_type and revoke_count facts through already-allowlisted scalar fields. Nested session-authority, credential, token and operator free-text evidence remains redacted; event ownership and transaction boundaries are unchanged; manager-deactivation cleanup records one scalar-code/count USER/UPDATE per changed subordinate inside the caller transaction, preserving the initiating actor or explicit system None and emitting no subordinate event on a repeated no-op; both refresh eligibility checks and the ordered identity-transition actor recheck receive explicit deployment Settings from their caller; there is no ambient-settings fallback, new eligibility rule or changed lock/transaction order; ordinary native factor decisions have one owner in _local_auth.factor_policy, used by login, session validation, both recent-proof checks, enrollment, account security and bootstrap. Under optional policy an already-confirmed factor still requires factor authentication, while accounts without one retain password-only completion. Required policy with a confirmed factor remains valid for bootstrap, and unknown policy fails closed. Enrollment permission is separate from readiness, recovery, grants and factor generation; restore confidence, artifact lifecycle and shared token issuance remain unchanged | GET /api/v1/admin/capabilities exposes admin-console action metadata; session/user permissions are returned through auth/bootstrap responses, not per-business-action capabilities | frontend/src/contexts/AuthContext.tsx, frontend/src/contexts/SessionContext.tsx, frontend/src/contexts/PreferencesContext.tsx, frontend/src/contexts/AuthActionsContext.tsx, frontend/src/contexts/PrincipalQueryBoundary.tsx, frontend/src/services/api/ApiClientCore.ts, and frontend/src/services/session/ fence bootstrap, refresh, response consumption, and protected query state to the initiating principal; auth configuration and session bootstrap run concurrently but frontend/src/contexts/auth/useAuthBootstrap.ts withholds authenticated protected mount until configuration succeeds and fails closed when it is unavailable. frontend/src/authz/useAuthz.ts, frontend/src/authz/policy.ts, frontend/src/lib/capabilities.ts, frontend/src/routing/, frontend/src/components/layout/Sidebar.tsx, frontend/src/pages/AdminConsolePage.tsx, and frontend/src/pages/admin-console/sections/ use route/session projection plus backend admin capabilities for admin action buttons; business route navigation read projections mirror backend read guards and are route-context validated by scripts/security/validate_authz_capability_contract.py | authoritative | None | tests/backend/pytest/test_admin_directory_sync.py<br>tests/backend/pytest/test_admin_sessions.py<br>tests/backend/pytest/test_admin_structured_logs.py<br>tests/backend/pytest/test_auth_password_hardening.py<br>tests/backend/pytest/test_auth_refresh.py<br>tests/backend/pytest/test_auth_demo_refresh.py<br>tests/backend/pytest/architecture/test_issue123_refresh_replay_containment_red.py<br>tests/backend/pytest/architecture/test_w12_sso_token_exchange_boundary_red.py<br>tests/backend/pytest/test_sso_exchange.py<br>tests/backend/pytest/test_sso_token_service.py<br>tests/frontend/unit/src/contexts/__tests__/AuthContext.compatShim.test.tsx<br>tests/frontend/unit/src/contexts/__tests__/SessionProvider.split.renderCounter.test.tsx<br>tests/frontend/unit/src/contexts/__tests__/AuthActions.split.test.tsx<br>tests/frontend/unit/src/contexts/__tests__/AuthSessionAuthority.test.tsx<br>tests/frontend/unit/src/contexts/__tests__/AuthBootstrapConfig.test.tsx<br>tests/frontend/unit/src/contexts/PrincipalQueryBoundary.test.tsx<br>tests/frontend/unit/src/services/__tests__/apiClient.sessionOwnership.test.ts<br>tests/frontend/unit/src/services/session/__tests__/coordinator.singleFlight.test.ts<br>tests/frontend/unit/src/pages/admin-console/__tests__/AdminConsoleAuditPanels.test.tsx<br>tests/frontend/unit/src/pages/admin-console/__tests__/AdminConsoleOpsPanels.sessions.test.tsx<br>tests/frontend/unit/src/services/__tests__/sessionManager.test.ts<br>tests/backend/pytest/test_identity_status_audit_contracts.py |
| AUTHZ-ADMIN-CONSOLE-CAPABILITIES | Admin console | Read admin-console action capabilities and render session, directory, log-config, and loaded-audit-log client actions | Platform-admin-only route; non-admin users receive 403 from the capability endpoint and existing admin action endpoints | backend/app/api/v1/endpoints/admin/capabilities.py and existing backend/app/api/v1/endpoints/admin/ action endpoints | backend/app/api/v1/endpoints/_auth_dependencies.py require_platform_admin, backend/app/services/_authorization_capabilities/admin.py build_admin_capabilities, backend/app/services/_admin_telemetry/ projection helpers for ops telemetry payloads | backend/app/schemas/admin.py AdminConsoleCapabilities with can_revoke_sessions, can_run_directory_check_all, can_update_log_config, and can_export_loaded_audit_logs | frontend/src/pages/admin-console/sections/ops/SessionsPanel.tsx, frontend/src/pages/admin-console/sections/ops/SessionsTable.tsx, frontend/src/pages/admin-console/sections/audit/AuditLogsPanel.tsx, and frontend/src/pages/admin-console/sections/audit/LogSettingsPanel.tsx hide action controls when admin capabilities are missing or false | authoritative | None | tests/backend/pytest/api/v1/admin/test_capabilities_builder.py<br>tests/backend/pytest/api/v1/admin/test_capabilities_structural.py<br>tests/backend/pytest/api/v1/admin/test_capabilities_parity.py<br>tests/backend/pytest/test_admin_directory_sync.py<br>tests/frontend/unit/src/pages/admin-console/__tests__/AdminConsoleOpsPanels.sessions.test.tsx<br>tests/frontend/unit/src/pages/admin-console/__tests__/AdminConsoleAuditPanels.test.tsx<br>tests/backend/pytest/test_admin_telemetry.py |
| AUTHZ-ICT-REGISTER-REFERENCE-READ | ICT Register | Read ICT Register reference data: closed lists, ICT service taxonomy, country categories, CZ-EN RoI maps, and the versioned workbook parameter set | Requires vendors:read (the standard business-entity read); reference data is global and carries no per-row or department scope; the surface is read-only with no mutating routes | backend/app/api/v1/endpoints/ict_register.py read-only GET routes under /api/v1/ict-register | backend/app/services/_ict_register_reference/ owns the verbatim workbook reference registry and the ADR-008-style parameter overlay; backend/app/db/seed.py seeds the non-editable ict_register_parameters global_config rows | None — plain read schemas in backend/app/schemas/ict_register.py; reference rows carry no per-user state, so no per-row action metadata is exposed | None yet — backend-only reference surface (issue #41); later ICT Register slices add the register pages | authoritative | None | tests/backend/pytest/test_ict_register_reference.py |
| AUTHZ-ICT-REGISTER-DQ-READ | ICT Register | Read the ICT Register data-quality read model: the workbook's 52 DQ checks with OK/NÁLEZ status, bounded previews, and paginated violating-row drill-downs, computed on read | Requires vendors:read (the standard business-entity read, matching the reference surface it extends); check counts, OK/NÁLEZ statuses, and the finding tally are GLOBAL oversight aggregates over the whole register, while each check's preview and paginated violating-row drill-down are filtered per viewer through the entities' canonical visibility predicates (see the ICT Register read-model visibility notes below this matrix); the surface is read-only with no mutating routes; platform admins hold no business permissions and are denied | backend/app/api/v1/endpoints/ict_register.py GET /api/v1/ict-register/dq and GET /api/v1/ict-register/dq/{check_id}/violations | backend/app/services/_ict_register_lifecycle/dq.py owns the pure 52-check DQ engine and visible_dq_result per-viewer row filter; backend/app/services/_ict_register_lifecycle/dq_cache.py owns the 15-second revision-keyed single-flight global evaluation cache; backend/app/services/_ict_register_lifecycle/derivation_inputs.py owns the whole-register graph load and load_dq_viewer_scope, which resolves the caller's scope from canonical read predicates; parameters come from backend/app/services/_ict_register_reference/ (ADR-008 overlay) | None — compute-on-read models in backend/app/schemas/ict_register.py (IctRegisterDqRead and IctDqViolationsPageRead); findings carry no per-user state, so no per-row action metadata is exposed | frontend/src/routing/business.tsx gates the /ict-register/data-quality route and sidebar entry on the vendors:read projection; frontend/src/pages/IctRegisterDqPage.tsx renders backend read authority, lazily loads paginated details, and denies on backend 403 | authoritative | None | tests/backend/pytest/test_ict_register_dq.py<br>tests/frontend/unit/src/pages/__tests__/IctRegisterDqPage.presentation.test.tsx |
| AUTHZ-ICT-COMMITTEE-READ | ICT Register | Read the ICT Risk Committee page read model: the workbook's 16_Dashboard and 18_CRO_přehled tile inventory (register-state tiles, key metrics, CRO KPI strip, gross heatmap, gross→net migration matrix, Top-10 risks, Top-5 vendor concentration, narrative values, band aggregates), computed on read | Requires ict_committee:read — the committee page's OWN resource permission, granted by the RBAC seed to executive/oversight roles (ceo, cfo, coo, ciso, compliance, internal_audit), the business administrator role risk_manager, and CRO via wildcard; employee, department_head, and viewer are not granted, and platform admins hold no business permissions and are denied; every figure is a register-global aggregate (the workbook sheets the committee saw), so no per-row or department scope applies — drill-downs land on row-scoped surfaces that enforce their own visibility | backend/app/api/v1/endpoints/ict_register.py GET /api/v1/ict-register/committee | backend/app/services/_ict_register_lifecycle/committee.py owns the pure committee engine over the derivation and DQ outputs (never recomputing their rules); backend/app/services/_ict_register_lifecycle/derivation_inputs.py owns the committee graph load (the DQ graph plus threat labels); grants live in backend/app/db/rbac_seed_contract.py and the b3c4d5e6f7a8 permission-sync data migration (parity-pinned by the backend test) | None — a compute-on-read model in backend/app/schemas/ict_register.py (IctCommitteeRead); tiles carry no per-user state, so no per-row action metadata is exposed | frontend/src/pages/DashboardPage.tsx computes committee-tab visibility from the ict_committee:read projection (authz.can('read', 'ict_committee')); frontend/src/pages/dashboard/DashboardViewTabs.tsx exposes the URL-addressable ?view=ict-committee tab and frontend/src/components/dashboard/IctCommitteeSection.tsx renders the backend read model and denies on backend 403; frontend/src/routing/business.tsx redirects the legacy /ict-register/committee route to /?view=ict-committee and exposes no sidebar entry; an unauthorized or unrecognized ?view is normalized to the overview default with no committee fetch | authoritative | None | tests/backend/pytest/test_ict_register_committee.py<br>tests/frontend/unit/src/pages/__tests__/IctCommitteeSection.presentation.test.tsx |
| AUTHZ-IDENTITY-OWN-CREDENTIALS | Native account security | Read own nonsecret factor status and manage own password, verified email, authenticator and backup codes | An eligible native principal with a current session; recent authentication is bound to the same actor, target and requested mutation. Completed credential changes invalidate prior sessions. | backend/app/api/v1/endpoints/auth/local.py applies the current-user dependency and native identity/readiness guards; no client-supplied user selector is accepted by GET /auth/local/account. | backend/app/services/_local_auth/common.py and backend/app/services/_local_auth/credentials.py enforce native eligibility, factor policy, recent action proof and session invalidation. | backend/app/api/v1/endpoints/auth/_shared.py projects existing me_capabilities.identity.can_manage_own_credentials into completed native TokenResponse; /auth/me remains authoritative. GET /auth/local/account returns only mfa_enabled, factor_required and mfa_policy. | frontend/src/pages/SettingsPage.tsx and frontend/src/pages/native/NativeSecurityPage.tsx consume backend can_manage_own_credentials; frontend/src/pages/native/NativeFactor.tsx, frontend/src/pages/native/NativeLoginView.tsx, frontend/src/pages/native/NativePublicPage.tsx and frontend/src/pages/native/useNativeAction.ts keep partial challenges anonymous and discard stale credential work. | authoritative | None | tests/backend/pytest/test_local_account_security.py<br>tests/frontend/unit/src/pages/__tests__/LoginPage.native.test.tsx<br>tests/frontend/e2e/native-account.spec.ts |
| AUTHZ-NATIVE-ADMIN-LIFECYCLE | Native user administration | Invite accounts, inspect private lifecycle state, resend/cancel invitations, request reset, suspend/resume and initiate ordinary recovery | Eligible native platform Admin; current-user and per-target capabilities are required. Privileged recovery is offline-only. CRO business access and read-only directory access confer no identity lifecycle authority. | backend/app/api/v1/endpoints/users/invitations.py applies native context and authenticated actor; backend/app/api/v1/endpoints/access.py applies access mutation authorization. | backend/app/services/_local_auth/enrollment.py, backend/app/services/_local_auth/admin.py and backend/app/services/_local_auth/recovery.py enforce eligibility and exact target/version/operation proof; backend/app/services/_identity_access_lifecycle/access_scope.py preserves atomic updates, last-Admin protection and redacted reason auditing. | backend/app/services/identity_capabilities.py projects MeCapabilities.identity.can_invite_users and AccessUserCapabilities invitation/reset/recovery flags, can_resume and field ownership; lifecycle status is a separately authorized nonsecret read. | frontend/src/pages/UserNewPage.tsx and frontend/src/pages/UsersPage.tsx require native configuration and current identity capability; frontend/src/pages/users/NativeInviteForm.tsx and frontend/src/pages/users/NativeUserLifecyclePanel.tsx use backend target flags, owned abortable requests and no-retry identity transport; frontend/src/components/access/accessEditModalLogic.ts excludes directory-owned and verified email from ordinary updates. | authoritative | None | tests/backend/pytest/test_access_management.py<br>tests/backend/pytest/test_identity_directory_isolation.py<br>tests/frontend/unit/src/pages/__tests__/UserNewPage.native.test.tsx<br>tests/frontend/unit/src/pages/__tests__/NativeUserLifecyclePanel.test.tsx<br>tests/frontend/e2e/native-admin.spec.ts |

| AUTHZ-IDENTITY-RESTORE | Identity restore maintenance | Restore same-profile identity and explicitly review quarantined access | Protected operator maintenance; existing User IDs only; unknown freshness denies authentication and access. Existing privileged credential recovery requires independent dual approvals. | backend/app/core/identity_policy.py denies restore_quarantined users; backend/app/services/_access_workflow/policy.py and backend/app/services/_identity_access_lifecycle/policy.py deny ordinary resume and break-glass bypass. | backend/app/services/_identity_restore/ verifies signed manifests, actual decryption, current checkpoint commitments, exclusive PostgreSQL maintenance, new signing authority, complete artifact revocation and exact cutover admission. Explicit access review binds current epoch/version/role and ownership digests; Entra also requires current upstream eligibility. Restore and review use shared session invalidation; Entra eligibility is fetched before User locking and its subject/version are rechecked under the lock. Backup key references use the signed capture time. Installed signing authority and cutover markers preserve root/service reader ownership; private evidence remains owner-only. Unsafe symlinks, hard links, writable ancestry and broader file access fail closed. | AccessUserCapabilities.can_resume and can_change_active_status stay false during quarantine, with RESTORE_QUARANTINED as the active-status block reason; native management projections preserve recovery boundaries. | Existing account-management screens consume backend capabilities; no web action clears restore quarantine. | authoritative | None | tests/backend/pytest/test_identity_restore.py<br>tests/backend/pytest/test_identity_restore_cli.py |

### Governed Vendor capability notes

`VendorCapabilities` is authoritative for the ordinary action and the governed
pending state. In addition to the existing Vendor read/update/archive/link and
child-register flags, it exposes
`protected_change_requires_approval`, `can_request_change`,
`can_cancel_pending_change`, `has_pending_change`, and
`business_edit_blocked`. A pending-change projection separately exposes only
`can_view_diff` and `can_cancel`.

The requester and a currently eligible independent resolver may receive the
safe Vendor proposal. Other authorized Vendor readers receive a total redacted
projection: no reason, requester, snapshots, relationship payload, derived
impact, affected resources, or cancel authority. The frontend consumes these
flags for the Vendor banner, edit lock, cancellation, Approvals, and My
Requests; it does not infer proposal visibility or cancellation from roles.
Protected mutation authorization remains the ordinary Vendor/Contract/
Sub-outsourcing/link write policy followed by the fixed scenario policy. A
typed HTTP 202 response never broadens authority.

### ICT Register read-model visibility notes

**Data-quality endpoints (AUTHZ-ICT-REGISTER-DQ-READ).** `GET /api/v1/ict-register/dq`
and `GET /api/v1/ict-register/dq/{check_id}/violations` serve two deliberately
different scopes. Check COUNTS, OK/NÁLEZ statuses, and the
"checks with findings" tally are GLOBAL: computed over the whole register with
oversight semantics — a scoped viewer still sees that a check found N rows, and the
totals never vary by viewer. The summary includes at most 10 viewer-visible preview
rows plus visible/truncation metadata; each check's paginated violating-ROW
drill-down, by contrast, is
filtered per viewer through the same canonical visibility predicates the entities'
own endpoints apply: `load_dq_viewer_scope`
(`backend/app/services/_ict_register_lifecycle/derivation_inputs.py`) resolves the
caller's permission gates (processes, assets, vendor_contracts) and the
Process/Asset/Vendor/Risk row-visibility id sets from the entities' canonical read
predicates, and the pure `visible_dq_result` filter
(`backend/app/services/_ict_register_lifecycle/dq.py`) drops any row whose entity or
route gate the caller lacks, or whose process/asset/vendor/risk scope ids fall outside
the caller's visible sets — a hidden Process's, Asset's, Risk's, or Vendor's name never
appears anywhere in the payload. Pinned by scoped-employee HTTP tests in
`tests/backend/pytest/test_ict_register_dq.py`.

**Protected Asset governance (AUTHZ-ASSETS-WRITE).** Backend Asset authority
authorizes an attempted mutation, not direct application. With the fixed Asset
scenario enabled, current/proposed CIF Yes or resulting criticality Critical
protects create/edit/link/archive. The server requires a reason and independent
configured Risk Manager/CRO, preserves approved truth, locks every affected
Asset, and returns a typed 202. Process-to-Asset operations use one Composite
proposal whenever either Process or Asset consequences are protected and apply
the fully rederived graph atomically or not at all.

**Register-reader vendor-name exposure (AUTHZ-REGISTER-VENDOR-LINKS-READ and
engine-derived blocks).** Link and derivation payloads embed BOTH ends' display
names server-side (the raw-id display guardrail). For the Vendor end this is a
signed-off design decision (commits 7e187331 and 4c2c41b5): a reader of the
REGISTER end (Asset/Process detail, gated by the dual permission — e.g. assets:read
plus vendors:read) sees the counterpart Vendor's NAME on link rows and inside
engine-derived blocks (for example the sub-outsourcing `contract_vendor_name`) even
when that Vendor row lies outside the reader's own Vendor row visibility
(department scope or outsourcing ownership). The exposure is contextual and
name-only: the Vendor record itself (detail, contracts, sub-outsourcing chain)
stays behind `can_read_vendor`, and the Vendor-end link lists 404 for invisible
parent Vendors. Rationale: the ICT register's subject matter IS the third-party
dependency — an Asset/Process register row is meaningless without naming the
serving provider (workbook sheets 10_VAD and 11 §1), and every register-end reader
already holds vendors:read. This deliberately differs from the RISK end, which
follows strict row filtering (invisible Risks are absent from link lists entirely,
and add-link 404s an invisible Risk byte-identically to a nonexistent one): Risk
rows are the most tightly scoped business entity and even their names are withheld,
while Vendor names are the register's shared vocabulary. The DQ drill-down (above)
filters vendor-scoped rows by Vendor visibility because it is a cross-register
oversight surface, not a register-end detail view.

## Capability Gap Register

| Priority | Contract IDs | Finding | Required next step |
|---|---|---|---|
| P0 | none found in this mapping pass | No backend-enforcement bypass was identified by this documentation audit. | Treat any future P0 as a fix-before-refactor blocker. |
| P1 | none found in this mapping pass | No concrete backend/frontend capability contradiction was identified by this documentation audit. | Re-run focused tests before changing capability semantics. |
| P2 | none open after this pass | Dashboard, activity-log, and user-directory action visibility now has backend capability metadata where actions are rendered. | Keep using backend capabilities for protected mutations when adding or changing UI action gates. |
| P3 | none open after this pass | Risk Hub and department rows now document either backend capability metadata or read-oriented server-scoped behavior. | Re-open this register if new config panels add local-only action gates. |

## Evidence Map

| Evidence | What it supports |
|---|---|
| `backend/app/core/security.py` | Permission dependency factories and business-view platform-admin block. |
| `backend/app/core/permissions.py` and `backend/app/core/_permissions/` | Shared role, scope, ownership, sensitive-change, issue, and entity visibility policy. |
| `backend/app/services/_access_workflow/policy.py` | Access-user backend capability metadata. |
| `backend/app/services/_control_execution/capabilities.py` | Control execution capability metadata. |
| `frontend/src/pages/detail/useKriDetailState.ts`, `frontend/src/components/kris/KRIDetailHistoryTab.tsx` | #177 adds bounded, page-owned history continuation and truthful subset/date/comparison windows. Backend read visibility, history correction capabilities and eligibility, exact mutation identities, and period algebra are unchanged. |
| `backend/app/services/_kri_history/workflow.py` | KRI history read, submit, correction, and capability policy. |
| `backend/app/services/_risk_questionnaires/policy.py` | Questionnaire submit, clarification, and capability policy. |
| `backend/app/services/notification_visibility.py` | Current-user notification list/count linked-resource filtering policy. |
| `backend/app/services/_vendor_workflow/policy.py` | Vendor owner exception and lifecycle capability metadata. |
| `backend/app/services/vendor_report_policy.py` | Vendor report role and capability metadata. |
| `backend/app/services/_riskhub_config/` | Role and department configuration capability metadata. |
| `backend/app/services/_orphaned_items/workflow.py` | Orphan resolution capabilities and requirements. |
| `backend/app/services/_issue_register/` | Issue register grouping, linked-context redaction, and grouped count helpers used by issue list HTTP adapters. |
| `docs/security/capability-catalog.json` | Typed, explicitly opted-in backend Pydantic and frontend Zod capability field-shape validation, including declared booleans, boolean maps and identity string arrays; it is not universal resource coverage or authorization policy. |
| `backend/app/services/_vendor_links/` | Shared vendor link list/create/delete workflow across risk, control, and KRI target types. |
| `backend/app/services/_kri_history/intake.py` | KRI value intake routing between direct recording and approval-gated submission. |
| `backend/app/services/_kri_history/loading.py`, `approval_intake.py`, and `direct_application.py` | KRI value intake loading, approval submission, direct recording, linked-vendor visibility, and response capability projection. |
| `backend/app/services/_orphaned_items/resolution_plan.py` | Shared orphan resolution requirements and dry-run/apply plan semantics. |
| `backend/app/services/_admin_telemetry/` | Admin operations telemetry projection helpers for scheduler/outbox/session/log payloads. |
| `backend/app/api/v1/endpoints/_collection_execution.py`, `backend/app/api/v1/endpoints/reports/unified_exports/pipeline.py`, `backend/app/services/_approval_execution/helpers.py`, and `scripts/security/authz_contract_manifest.py` | 2026-05-03 architecture-only refactor: collection listing execution, tabular report export rendering, approval side-effect helper reuse, and validator static data moved behind deeper Modules. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/core/_permissions/entity_visibility.py`, `backend/app/api/v1/endpoints/_collection_execution.py`, `backend/app/api/v1/endpoints/reports/unified_exports/pipeline.py`, `backend/app/services/_approval_execution/resolution.py`, and `backend/app/services/_kri_history/governance.py` | 2026-05-03 architecture-only deepening: entity visibility projections, collection listing definitions, export pipeline definitions, approval resolution plans, and KRI value governance were moved behind deeper Modules. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_entity_mutation_lifecycle/`, `backend/app/services/_register_listings/`, `backend/app/services/_monitoring_response.py`, `backend/app/services/_risk_questionnaires/lifecycle.py`, `backend/app/services/_kri_history/governance.py`, and `frontend/src/components/linking/linkManagementPresentation.ts` | 2026-05-03 architecture-only deepening: mutation outcomes, register listing execution, monitoring response projection, questionnaire lifecycle, KRI history governance, and link-row capability presentation were moved behind shared Modules. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_approval_queue/`, `backend/app/services/_collection_contracts.py`, and `backend/app/services/_kri_history/projection.py` | 2026-05-03 architecture-only split: approval queue projection, collection listing contracts, and KRI history response projection moved into service-owned Modules. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_kri_history/approval_intake.py`, `backend/app/services/_kri_history/direct_application.py`, `backend/app/services/_auth_session/`, `backend/app/services/_register_listings/`, `backend/app/services/_issue_workflow/`, `backend/app/core/logging.py`, `backend/app/core/scheduler.py`, `scripts/security/release_parity_audit/`, and `frontend/src/components/governance/useResolveOrphanWorkflow.ts` | 2026-05-04 corrective architecture-only pass: KRI value direct application and approval intake, auth session outcomes, register listing planners, issue workflow planning, logging/scheduler runtime, release tooling, and frontend helper ownership moved behind production-owned Modules. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/api/v1/endpoints/auth/sso.py`, `backend/app/api/v1/endpoints/issues/crud/list.py`, and `backend/app/services/_register_listings/issues.py` | 2026-05-05 architecture-only reconciliation: SSO HTTP adaptation and issue register listing planning remain contract-covered after corrective Module ownership changes. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_entity_mutation_lifecycle/approval_plans.py`, `policy.py`, `direct_apply.py`, `archive_plans.py`, `projection.py`, `backend/app/services/_control_execution/access.py`, `projection.py`, `link_policy.py`, and `link_governance.py` | 2026-05-05 corrective architecture-only split: entity mutation approval/policy/direct/archive planning and control execution access/projection/link policy moved behind service-owned Modules. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_identity_access_lifecycle/`, `backend/app/services/_approval_queue/`, `backend/app/services/_vendor_governance/`, `backend/app/services/_reporting/exports/`, `backend/app/services/_activity_log_query/`, `backend/app/services/_deadline_execution/`, `backend/app/services/_riskhub_config/global_config.py`, `scripts/security/authz_contract_validator/`, and `frontend/src/components/access/useAccessUsersWorkflow.ts` | 2026-05-05 nine-area corrective architecture-only pass: identity/access, approval queue, vendor governance, report export, activity log, deadline execution, authz validator, global config, and users access workflow behavior moved behind production-owned Modules. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_authorization_capabilities/riskhub_config.py`, `backend/app/services/_authorization_capabilities/perimeter.py`, `backend/app/services/_riskhub_config/roles.py`, `backend/app/services/_riskhub_config/departments.py`, `backend/app/api/v1/endpoints/riskhub/risk_types.py`, `backend/app/api/v1/endpoints/riskhub/approval_scenarios.py`, `backend/app/services/_entity_mutation_lifecycle/archive_plans.py`, `backend/app/services/_vendor_links/kri_bridge.py`, and `backend/app/services/_vendor_governance/links.py` | 2026-05-06 architecture-only authorization perimeter pass: Risk Hub config capabilities and service-level permission checks moved behind the existing authorization capability Module. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/kri_deadline_service.py`, `backend/app/services/kri_deadline_support.py`, `backend/app/services/_kri_history/constants.py`, and `backend/app/services/_kri_history/periods.py` | 2026-05-09 architecture-only KRI deadline cleanup: reporting grace-window defaults moved to the KRI period-algebra SSOT. User-visible notification visibility, manual trigger authorization, and capability semantics unchanged. |
| `backend/app/api/v1/endpoints/users/summary.py` | 2026-05-10 shell summary resilience pass: questionnaire inbox badge counting degrades to zero on non-fatal data-shape errors while preserving backend permission checks, permission-sensitive cache semantics, and capability semantics. |
| `backend/app/api/v1/endpoints/admin/orphans.py`, `backend/app/api/v1/endpoints/orphaned_items.py`, `backend/app/services/_orphaned_items/`, `backend/app/services/outbox/dispatcher.py`, `frontend/src/lib/queryKeys/`, `frontend/src/services/api/schemas/crudCapabilitySchema.ts`, `frontend/src/components/layout/Sidebar.tsx`, `frontend/src/components/riskhub/useRiskHubCapabilities.ts`, and `frontend/src/pages/admin-console/sections/` | 2026-05-09 architecture cleanup Wave 6a: orphaned-item access moved behind direct package functions, outbox dispatch records scheduler-run visibility, frontend query keys moved behind typed factories, and capability schema parser-compat contracts were added. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/core/_permissions/_ownership_factory.py`, `backend/app/core/_permissions/ownership.py`, `backend/app/services/_approval_execution/privilege_context.py`, and `backend/app/api/v1/endpoints/approvals/` | 2026-05-09 architecture cleanup Wave 7: KRI/control ownership resolvers moved behind a shared factory and approvals endpoints now consume `PrivilegeContext` as their FastAPI dependency. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_activity_log_query/README.md`, `backend/app/services/_approval_queue/README.md`, `backend/app/services/_auth_session/README.md`, `backend/app/services/_dashboard_metrics/README.md`, `backend/app/services/_deadline_execution/README.md`, `backend/app/services/_entity_mutation_lifecycle/README.md`, `backend/app/services/_identity_access_lifecycle/README.md`, `backend/app/services/_register_listings/README.md`, `backend/app/services/_reporting/exports/README.md`, and `backend/app/services/_vendor_governance/README.md` | 2026-05-10 documentation-only README coverage pass for authz-sensitive service packages. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_approval_execution/delete_side_effects.py` | 2026-05-25 Postgres compatibility fix changed the KRI delete side-effect loader from joined eager loading to select-in loading so row locking does not target nullable outer-join relations. User-visible authorization policy and capability semantics unchanged. |
| `backend/app/services/_ict_register_lifecycle/`, `backend/app/services/_register_listings/`, ICT register endpoints, and ICT register frontend pages | 2026-07-14 DORA remediation added semantic committee drill-down filters, shared lifecycle/list-state adapters, RoI readiness normalization, and serialized sub-outsourcing validation. All filtered register queries continue to compose with their canonical row-visibility predicates; route guards, mutation authority, and capability field shapes are unchanged. |
| `backend/app/services/_register_listings/lifecycle.py`, Process/Asset/Threat list endpoints, and shared frontend register-list state | 2026-07-16 ICT-GOV #83 removed unused collection/frontend orchestration facades and routed the three in-memory registers through the shared response lifecycle. Permission-scoped facets, groups, counts, exports, route guards, mutation authority, and capability field shapes are unchanged. |
| `backend/app/services/_ict_register_lifecycle/asset_projection.py` and `frontend/src/pages/assets/AssetLinkSections.tsx` | 2026-07-31 ICT-GOV #91 aligned actor-safe Process, Vendor, and Asset pending-impact labels and mirrored the existing protected-Asset approval-reason requirement in link-request presentation. Route guards, row visibility, mutation authority, and capability field shapes and semantics are unchanged. |
| `backend/app/services/_governed_mutations/`, `backend/app/services/_ict_register_lifecycle/`, `backend/app/services/_register_listings/`, `backend/app/services/_vendor_governance/`, `backend/app/services/_approval_queue/`, `backend/app/services/_orphaned_items/`, `backend/app/services/_vendor_links/workflow.py`, `backend/app/services/_riskhub_config/approval_scenarios.py`, `backend/app/services/approval_queue_visibility.py`, `backend/app/services/approval_scenario_policy.py`, `backend/app/services/notification_visibility.py`, `backend/app/core/_permissions/entity_scope_clauses.py`, and Risk/Issue list endpoints | 2026-08-08 mypy strict-debt elimination pass: a behavior-preserving type-driven pass (precise annotations, invariant-commented casts, and equivalence-audited structural refactors: generic lineage dispatch, boolean-literal SQL construction, walrus narrowing) across authz-sensitive backend modules, full-suite-verified with zero test-outcome delta. Route guards, row visibility, mutation authority, and capability field shapes and semantics are unchanged. |
| `backend/scripts/import_ict_register_workbook.py`, `backend/app/services/transaction_boundary.py`, `backend/app/services/_vendor_governance/lifecycle.py`, `backend/app/services/_entity_mutation_lifecycle/direct_apply.py`, and `backend/app/services/_vendor_links/workflow.py` | 2026-08-10 issue #53 transaction-only correction: importer-reachable service commits now use the existing named boundary so the manifest-pinned offline cutover can defer them and commit its complete service-layer run once. Existing permission checks, approval routing, row visibility, mutation authority, audit facts, and capability field shapes and semantics are unchanged. |
| `backend/scripts/_ict_register_cutover.py` and `backend/scripts/import_ict_register_workbook.py` | 2026-08-11 issue #53 offline cutover policy: apply mode is unreachable from API/runtime, requires the seeded active Risk Manager plus a distinct active CRO, authorization reference #53, and one explicit digest-pinned private map with synthetic assignments covering all 148 Processes and 183 Assets. The map retains exact source-owner provenance, resolves only the active non-admin seeded Risk Manager and active `RISK` Department, supplies required Process and Asset ownership relationships, is not real-accountability evidence, and binds its digest to cutover audits and the full-state completion marker. Non-PostgreSQL, identity drift, source/map drift, or a changed exact-rerun map is rejected before mutation. Ordinary protected service calls continue to queue approval; route guards, ordinary row visibility, runtime mutation authority, and capability field shapes and semantics are unchanged. |
| `frontend/src/lib/capabilities.ts` | Backend-first capability fallback resolver. |
| `frontend/src/authz/policy.ts` | Local route/navigation policy projection that mirrors backend policy. |
| `docs/TESTING.md` | Existing RBAC, authz, capability, report, dashboard, vendor, KRI, questionnaire, and access verification lanes. |

## Required Verification

When this contract changes, run:

```bash
python3 scripts/security/validate_authz_capability_contract.py
make -f scripts/Makefile quality-repo-contracts
```

When authorization behavior changes, also run the focused rows from
[`../TESTING.md`](../TESTING.md) that match the affected contract IDs.

## Out Of Scope

- SQL row-level security.
- API route changes.
- Frontend route changes.
- Auth/session wire-shape changes.
- Database schema changes.
- Behavior fixes for the P2/P3 gaps above without a separate approved plan.

## Strict Cutover Policy

The frontend authorization layer was migrated from local permission predicates (`hasPermission(...)`) to backend-served capability projections (`MeCapabilities`). Strict-cutover is gated by a runtime feature flag.

### `STRICT_CAPABILITIES` flag
Source: `/auth/config` (mounted for clients at `/api/v1/auth/config`) runtime config; consumed in `frontend/src/services/capabilityFlags.ts:1-9` and read in `frontend/src/authz/policy.ts:90,100`. Defaults OFF until the flip-criterion is met.

When OFF: `policy.ts` calls `buildLegacyAuthz(...)` which retains `?? hasPermission(...)` fallbacks for resilience to missing `MeCapabilities` payloads.

When ON: `policy.ts` reads `meCapabilities.X` directly with no fallback; missing fields surface as immediate authorization failures.

### Flip criterion
Backend emits structured-log counters `me_capabilities.parsed` and `me_capabilities.parse_error` from the `/auth/me` handler. The flag may be flipped ON in production once `parsed / (parsed + parse_error) >= 0.99` over a rolling 7-day window.

### Invariant locks
- `tests/frontend/unit/src/authz/useAuthz.invariant.test.ts` — asserts no `?? hasPermission(` patterns inside `buildAuthz` body and no `hasPermission(` calls in `routing/business.tsx`.
- `tests/backend/pytest/architecture/test_w10_capabilities_all_allowlist_red.py` — asserts `__all__` of the capabilities module matches the curated allowlist TOML.


`AUTHZ-IDENTITY-OWN-CREDENTIALS`: Native account-security screens use the existing
`identity.can_manage_own_credentials` capability. Completed native sessions project
that same metadata from the backend; `/auth/local/account` is a current-actor,
read-only MFA status projection, not a new mutation capability. All credential
mutations continue to enforce eligibility and exact recent proof in the backend.

## Identity restore quarantine

See [identity-safe restore](identity-restore.md). Restore quarantine is an independent
backend eligibility condition. Profile synchronization, ordinary activation and
break-glass cannot clear it. Protected maintenance review and the existing credential
recovery protocol remain separate; neither restores obsolete authority automatically.

### Creation access read outcomes (#179)

All shared creation gates require explicit backend capability `true`. A network or
server failure is a retryable inability to check access, not a backend denial.
HTTP 401 keeps centralized session handling; HTTP 403/404 share non-leaky denial.
Required checks compose as denied > loading > error > allowed. Retry repeats only
failed checks, suppresses overlap and obsolete-route responses, and preserves the
intended route. This covers Risk/Control/KRI creation, their linked-vendor reads,
and Asset/Process/Threat/Vendor creation modes without altering authorization.

### ARCH-12 KRI current-view parity (#244, #245)

`backend/app/services/kri_populations.py` owns live, breaching, overdue and due-soon
membership and row classification. Widget and register visibility use the same
canonical KRI read authority, followed by any explicit department intersection;
existing cross-department Risk/reporting/linked-control ownership remains readable.
Archived KRIs and KRIs under archived Risks are excluded from live populations.
Department list KRI counts are unavailable (`null`), never factual zero, without
`risks:read`, matching Department detail. The UI renders the existing unavailable
label and omits a breach badge. Evidence: `test_kri_population_http.py`,
`test_department_kri_permission_parity.py`, and `test_kri_due_population_http.py`.

The department list and lookup clients preserve each nullable aggregate through
response validation. A hidden count or score does not invalidate the visible
department or change the remaining metrics. The dashboard loads its department
choices only when the overview grants `can_use_department_filter`. The server
continues to enforce department scope and each aggregate's read permission.
See `DepartmentsPage.authority.test.tsx` and `DashboardWidgetErrors.test.tsx`.


### Governed outcome presentation (#246)

The Process, Asset, Vendor and Threat forms and the canonical detail mutation
workflow consume `frontend/src/lib/governedMutationOutcome.ts`. Both queued
response envelopes share one discriminator and existing approval navigation;
reason-required and pending-mutation codes map to localized recoverable errors.
This presentation adds no authority: backend capabilities and atomic mutation
checks remain decisive. Drafts are accepted only after applied/valid queued
outcomes, and existing stale-owner/routing-signature checks remain in force.
Proposal `request_reason` normalization is owned by `services/api/governedReason.ts`;
legacy archive query `reason` contracts remain unchanged. Evidence:
`tests/frontend/unit/src/lib/governedMutationOutcome.test.tsx` plus the four
rendered form suites and governed request transport tests.

### Current-record reason advisory (#247)

Process, Asset and Vendor `protected_change_requires_approval` share one meaning:
the corresponding protected-edit scenario is enabled and the current canonical
record is protected. Protection is Process CIF Yes, Asset CIF Yes or current
resulting criticality Critical, and Vendor tier Critical or Significant. Asset
and Vendor list/detail facts remain available when classification context is
redacted; only this boolean is projected, not hidden relationship identifiers or
names. The flag is independent of edit permission and pending impact locks.

This is advisory presentation, never mutation authority or a prediction about
proposed values. Backend reason rejection still preserves the submitted draft
and focuses its localized reason field. Composite actions consume all actual
participants, including a displaced primary Process. A known true fact requires
a reason; false is established only when every participant supplies false.
Missing/loading/denied exact reads remain unavailable without broadening read
permission. Risk retains its separate legacy governance contract.

Successful scenario updates invalidate session-scoped Process/Asset/Vendor
detail prefixes and their cached counterpart option and exact-reason reads.
Register lists use local collection state and reload on mount. Failed updates do
not invalidate these caches. Public HTTP and rendered tests are maintained in
`test_governed_reason_capabilities.py`, `useGovernedReasonRequirement.test.tsx`,
`RiskHubConfigPanels.test.tsx` and the existing form/dialog suites.


### Relation outcome ownership (#248)

The Process, Asset, Vendor, Threat and Risk relation lanes delegate response
classification to `governedMutationOutcome.ts`. Register mutations capture their
submitted variables and callback closure through `useOwnedGovernedMutation`;
legacy Vendor adapters and Risk-Control continuations use the same classifier.
Owner generations include A-to-B-to-A navigation and unmount, while the existing
keyed Risk detail route retains its owner boundary. Superseded results cannot
announce approvals, close or alter the current draft, refresh a different owner,
or release its busy state. Current backend failures remain rejected so the
current dialog can preserve its draft. Applied-mutation presentation failures do
not become a second backend rejection. No link permission or backend decision
authority is added, and Threat's direct-applied API remains direct-applied.

The executable lane inventory and seeded bypass check are in
`governedLinkOutcomeOwnership.test.ts`; rendered owner/dialog tests and
`useOwnedGovernedMutation.test.tsx` cover continuation ownership. Dialog render
sites remain in their existing files, so the dialog-surface inventory is unchanged.

### Dashboard existing-contract drill-through (#249, partial slice A)

The existing `pages/dashboard/dashboardStats.ts` presentation owns canonical
Issue tile/card, KRI overdue/due-soon, Vendor count, and Risk Committee links.
Overview department scope is retained where its count applies it; Risk-level and
Control filters are not attached to KRI, Issue or Vendor populations because the
backend filter-scope contract excludes them. Committee populations are actor-scoped
independently of Overview filters. Their critical Risk link uses the configured
threshold via the register's canonical critical filter, with active-only status;
the Vendor link uses canonical score filters. Permission-hidden counts remain
unavailable, and backend read authorization is unchanged.

This is not completion of #249. Filtered Active Departments and the
breached-KRI-to-Risk population remain separate unresolved prerequisites. The
existing grain-changing link already names the Risk Register in English and Czech;
production-inert ICT materiality still has no link. Old bookmark translators remain.
Evidence pairs the presentation-to-register request adapters with seeded HTTP
count/list comparisons; median age remains an informational aggregate, not a count.


### Configured Risk destinations (#249, partial slice B)

Overview Risk destinations retain the configured `risk_level` and explicit all-live
status sentinel; Committee remains active-only. Listing and current-view CSV share
one actor-scoped planner and the same range policy as Dashboard metrics. Canonical
`critical=true` resolves the server configuration and intersects any selected range;
it no longer derives an extra numeric restriction from cached frontend thresholds.
Explicit legacy numeric minimum and workbook bands retain their distinct meaning.
Totals, groups and CSV share the filtered population; existing scope-only facet
catalog semantics are preserved. Mean score is checked as an aggregate over that
population, not equated with row count. No read/export permission is added.

Successful threshold changes refresh the public threshold and Overview query
families; Overview cache identity includes configured thresholds and selected Risk
population identity changes with them. Existing per-process configuration TTL and
permission-sensitive cache dimensions remain intact.

Global and Department Risk registers refuse dated snapshot export while configured
Risk level or Critical-only criteria are active. The dialog explains the specific
criterion in English/Czech, preserves its date and filters, and offers current-view
export. The callback independently refuses before any report request. Historical
replay does not reinterpret old rows with today's thresholds. Status-all with live
lifecycle preserves active and emerging report rows. Existing historical search,
lifecycle-all, workbook-band and breach parity gaps remain outside this narrow
refusal; #265 stays separate. Active Departments and breached-KRI population destinations remain unresolved for #249.


### Control-form destinations (#249, partial slice C)

Overview total-Control links carry selected manual/automatic form and domain status,
with all live statuses when none is selected. Department links open the existing
Department Controls view, retaining its locked scope. Risk-level criteria do not
apply to Control counts. The Control list/current-view CSV share the validated form
criterion; existing scope-only facet catalogs retain their established meaning.

Control listing department selection delegates to the canonical read clause:
without a selected department, legitimate cross-department owner access remains;
an explicit allowed department selects only its rows, and a forbidden department
selects none. This corrects selected-population drift without changing ownership
permissions. Groups, facets and current CSV use the same selected scope; read and
report permissions remain independent guards.

Dated Control exports explicitly refuse a selected form with an English/Czech
explanation and a pre-network callback guard. Current-view export preserves form.
The dialog/date/filter draft stays intact, and clearing form restores the existing
dated path. No historical form replay, migration, null coercion or legacy form alias
is introduced. Existing historical lifecycle-all/process/category gaps remain
separate. Active Departments and breached-KRI grain remain unresolved for #249.


### Exact Department and breached-KRI destinations (#249, slice D)

The Department tile and DepartmentTable use one populated-department selector over
one Overview response. The tile focuses the existing labelled section and retains
the Dashboard URL filters. It does not substitute the differently scoped active
Department register. Row actions use canonical Department Controls/Risks routes
and carry only applicable Control form/status or configured Risk-range criteria.

The breached-KRI badge counts KRIs; its footer explicitly opens their distinct
parent Risks, using canonical `has_breach=true` and all-live status. Selected
Department destinations use that Department's Risks view. A false or unknown
`can_use_department_filter` makes this footer unavailable: owned outside-scope KRI
visibility does not establish selected-department Risk-list authority. Each fetch
belongs to its keyed Department generation; old results cannot restore a stale
count or footer after A→B→A transitions. Existing backend read rules are unchanged.

Both explicit `has_breach=true` and `false` refuse dated Risk export with localized
explanation and a pre-network callback guard, including Department views. Current
CSV retains the canonical listing criterion. This is not historical reconstruction
or completion of #265. Earlier B/C unresolved Department/grain notes are superseded
by this bounded destination contract; hosted and actual-main acceptance remains
required for issue completion.

Evidence: `test_dashboard_exact_destination_populations.py`,
`dashboardExactDestinations.test.tsx`, `KRIBreachWidget.test.tsx`,
`DepartmentTable.test.tsx`, `RisksPage.archived-visibility.test.tsx`, and
`riskSnapshotEligibility.test.tsx` cover same-response population, distinct-parent
HTTP/CSV parity, the actual Department route, ownership races and refusal controls.


Department-shell authority is separate from global filter scope. The session's
backend-derived `canReadDepartments` also gates selected Risk/Control tiles, the
KRI footer and all Department row route actions. Missing permission leaves a
localized unavailable explanation; it does not change the counted population,
filter controls, direct resource authority or Department endpoint permissions.
The real DepartmentDetailPage denial path and a global domain reader's HTTP403
control prove why embedded-register tests alone cannot establish route access.


### Public per-panel Dashboard adapters (#250)

The nine unused frontend per-panel fetchers are retired; their public HTTP routes
remain supported. Department metrics forward Control status/form and configured
Risk level, Control trends forward form, and Risk trends forward configured level
to the same existing loaders used by Overview. These are optional parameters with
the same enum validation as Overview. No query formula or authority is duplicated.

Only applicable criteria are forwarded. Control trends and KRI/Issue panels retain
their existing live/archive behavior; Risk/Control filters do not alter KRI/Issues.
Issues endpoints still require issues:read independently: an eligible Risk reader
without that permission receives null Overview issue panels and 403 from an Issue
panel endpoint. Issue-only readers may use their panels without Overview access.
No Department workspace permission is added to Dashboard metric endpoints.

HTTP parity compares all nine panel routes, both matrix types, warmed Overview
cache keys, applicable and irrelevant filters, archive variants and scoped actors.
The adapter architecture lock continues to prohibit query-building in HTTP adapters.
Five client fetchers remain: Overview, matrix cell, quarterly comparison, available
periods and Committee. The live matrix-cell loader's ignored risk_level is a
separate source finding pending runtime reproduction; it is not changed here.

### Risk report final-row criteria (#265)

Risk listing and report export share SQL search over code, name, description and
process, preserving database ILIKE wildcard/collation behavior. Category alone is
not searchable. Report filtering applies to parameter-bound final reconstructed
facts, after audit replay and final authorization scope, in bounded batches;
current ORM facts are never substituted for historical values. Lifecycle is
independent of business status: omitted lifecycle retains active defaults and the
legacy `status=archived` alias, while explicit active/archived/all uses canonical
archive semantics. Explicit lifecycle plus legacy archived status remains invalid.
Existing reports/read and Risks/read checks, selected-department denial, direct
ownership and KRI-reporting/Control-owner scope remain unchanged. KRI and Control
export/redaction contracts are unchanged. The public Risk summary mapper's legacy
archived-status enum limitation is separately unresolved.

Dated export refuses configured Risk level, critical, either breach choice,
workbook net band and selected groups with localized explanation and a guarded
callback. Current-view export keeps the complete listing planner criteria. Replay
proof covers seeded before/after audit facts, not reconstruction of deleted or
otherwise unavailable candidates. Search parity is within the executing database's
collation semantics, not a cross-database Unicode equivalence claim.

### Dashboard matrix-cell population (#249 follow-up)

The live risks-by-cell endpoint accepts the same configured Risk-level criterion
as Overview/distribution and delegates to their existing Risk-range owner. This
criterion classifies net score even for a gross matrix; gross/net only selects the
cell coordinates and displayed score. Cell coordinates, canonical Risk visibility,
strict selected department, owner exception without a department selection and
archive filtering remain intersected. Control form/status remain irrelevant.
No permission or output-shape change is introduced. Public HTTP tests reproduce
and close gross-cell count-one/list-two drift, retain net/unfiltered controls,
and exercise the existing configuration PATCH/cache invalidation path.

### Obsolete Risk lifecycle intent refusal

A persisted Risk edit whose proposed status is outside the unchanged canonical
RiskStatusEnum is refused with `risk_edit_status_unsupported` after authorization
and canonical stale checking, before any pending field assignment. The existing
resolution transaction rolls back the tentative approval transition; no Risk,
approval, audit or outbox effect is committed. Missing status is permitted and
canonical active/emerging edits are unchanged. Historical archive-through-edit
intent is not translated into a current archive action with different authority.

Restoration of an already-flagged Risk with unsupported stored status returns
`risk_restore_status_unsupported` after existing authority/archive eligibility and
before archive metadata, audit or commit effects. It requires explicit migration
review, not automatic normalization. Legacy read serialization/data-integrity
limitations remain separate; public enums, historical logs and migration history
are unchanged. Repeated refusal and fresh-session rollback observations pin the
no-effect contract, alongside stale, unauthorized and canonical positive cases.


### Reporting/listing boundary maintenance (#267, partial #254)

Register listing and reporting callers consume the fixed, reviewed declarations
at their package roots. Lazy root bindings preserve cold import composition;
implementation locations may move without changing caller authority. Issue
exports share bounded actor-filtered linked-context row projection, with explicit
current-register versus evaluation-report overdue modes and evaluation timestamps.
Current KRI projection remains separate from historical replay. Authorization,
row grain, final reconstructed-row filtering and CSV semantics are unchanged.

### Capability catalog maintenance (partial #268)

The Markdown contract remains the policy authority. Its explicit review date must
match the JSON manifest; missing, duplicate or invalid calendar declarations fail
validation in both CLI modes. The catalog is a typed opt-in field-shape check,
including declared string-array identity fields and boolean-map fields. An
interface-only entry proves its declared interface, not exhaustive field coverage.
Remaining structure/count and broad alias migration work is outside this tranche.


### Capability catalog and validator test ownership (#268)

The catalog's explicit registrations and typed field lists own schema-shape
coverage. Tests retain reviewed surface opt-ins and exclusions, rather than a
minimum catalog size or another copy of each field list. Synthetic repositories
exercise the public validator CLI with real Git base references, preserving
matrix/path/discovery findings, paired-document sensitivity, local frontend
classifications, navigation authority, and boolean/map/string-array shape
failures. Separate integration checks retain actual policy registrations and
hook/CI wiring. Conservative no-diff sensitivity remains a focused unit contract.
This does not change Markdown authority or expand catalog opt-ins.

Protected-detail and restore follow-up (#260/#261/#264, 2026-10-15): all four protected detail adapters use the same read/restore and pending/archive/cancellation skeleton. Restore Retry repeats the captured action in the seven registers that offer restore; Issues has no restore action. Canonical session generation and eligibility, committed route/query ownership, per-target restore attempt generations and backend capabilities fence continuations; newer attempts dismiss old Retry toasts and same-target overlap is blocked while different targets remain independent; silent token refresh preserves action ownership. Existing failed-restore feedback was already visible (DEF-15 not reproduced). The rendered suites `tests/frontend/unit/src/pages/detail/protectedDetailLifecycle.test.tsx` and `tests/frontend/unit/src/pages/shared/registerRestoreRetry.network.test.tsx` cover the corrected ownership, cancellation and Retry behavior; seeded browser coverage lives in `tests/frontend/e2e/threats.spec.ts` and `tests/frontend/e2e/approval-workflows/governed-asset.spec.ts`.
