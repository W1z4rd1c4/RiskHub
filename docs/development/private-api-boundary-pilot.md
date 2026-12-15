# Private API boundary pilot (#254)

Each private service package (`backend/app/services/_*`) in the #253
classification declares, in its initializer, which names callers may use
(`CALLER_EXPORTS`, `CALLER_ROLES`, `CALLER_FACADES`). Tests enforce those
declarations for every production caller: all 25 required packages declare. This
document records the declarations, the registries and pinned lists that guard them
("Registries and pinned lists" is the one statement of their policy), the caller
check, the bound-object check, the dependency-direction import rules, and, per
family tranche, where each retired source-text deepening lock (#255) went.
Existing unrelated architecture, transaction, policy, uniqueness and delegation
assertions remain in force.

"Pilot" in this file's and the tests' names is historical: the first step covered
only `_risk_questionnaires` and `_control_execution`. The next three sections are
that step's record.

## Declaration and compatibility

Each package owns one literal `CALLER_EXPORTS` map. Its keys generate `__all__`.
All 35 Questionnaire and 21 Control-execution pre-existing exports remain available
to service callers as an explicit compatibility decision. The pilot declared 38
Questionnaire names; three that nothing called were later deleted (see
"Pre-existing root exports"). This is not a claim that
the surface has been minimized or that low-level operations are endpoint-safe.
The Questionnaire compatibility facade shares the declaration and actual bindings.

HTTP adapters have a restrictive default. Lifecycle/governed operations form that
default surface. Explicit query, administrative-send and execution-record caller
roles preserve the existing specialized adapters. A new or renamed HTTP adapter
cannot silently fall through to unrestricted service access. Other packages'
existing narrower dependency restrictions remain applicable.

The checker scans Python files throughout `backend/app`, `backend/scripts` and
repository `scripts`, including code outside service and endpoint directories.
It resolves absolute/relative imports, aliases, module-member access, simple
namespace assignments and module globals used by later-called functions. Boundary
bindings are conservatively retained across branch traversal. Ambiguous boundary
aliases fail closed. External namespace reflection/escape and unresolved dynamic
imports are unsupported and rejected; known relative dynamic imports use their
actual package argument. Finite literal target maps are trusted only while their
references remain in supported read-only forms and the target has one direct,
unconditional tuple binding in its lexical module/function body. Conditional or
multiply bound targets, global/nonlocal escape, reassignment, branch/function
mutation, alias escape, parameter shadowing and a shadowed metadata `list` call
invalidate that inference and force an unresolved-target rejection. Inference
is fresh in nested lexical scopes; no general branch-state simulation is claimed.
This is a static import/member contract, not a sandbox
for arbitrary Python metaprogramming or a replacement for runtime authorization.

Two capability-projection leaf imports were initially retained in a manually
reviewed caller/symbol-specific exception file, with reasons and a 2026-12-05
expiry. On 2026-12-14 both were retired: the Risk and Control capability builders
import `can_send_questionnaire` and `control_is_executable` through the declared
package roots (the Control import stays deferred because `_control_execution`
re-exports `control_capabilities`). The exception file is now empty and a lock
keeps it empty; its per-entry expiry schema remains for future reviewed
exceptions. Endpoint exceptions are forbidden. The capability export allowlist is
a separate ADR-001 declaration. No exception list is generated from current
imports.

## Replaced assertions and preserved invariants

- Questionnaire route lock: replace three exact private-module symbol-placement
  assertions with declaration, resolution and caller-boundary checks. Preserve the
  existing lifecycle delegation and forbidden low-level adapter assertions.
- Control route lock: replace three exact private-module symbol-placement assertions
  with the same declaration-driven checks. Preserve governed operation delegation,
  output projection and forbidden low-level adapter assertions.
- Service-to-endpoint inversion: replace a raw text substring search with normalized
  import/member checking. Metadata strings naming callers are allowed; actual
  absolute, relative, aliased or module-qualified endpoint dependencies fail.
  Unparseable in-scope source fails rather than disappearing from the scan.

The rest of the original deepening assertions are unchanged. In particular this
pilot does not replace transaction ownership, canonical policy identity, unique
implementation, frontend behavior or shell composition proofs with an export list.

## Executable evidence

Three initial seeded aliases evade the old endpoint locks and fail the new RED
assertions. The replacement rejects them. Additional negative fixtures cover
undeclared names, implementation imports, new endpoint defaults, branch rebinding,
late module globals, star imports, reflective namespace access, dynamic imports,
outside-services callers and expiring exceptions.

The positive move test copies the real application and unchanged HTTP tests to an
isolated temporary repository, renames the entire Questionnaire lifecycle module,
and changes only initializer wiring. The implementation bytes, caller declaration
and HTTP test bytes remain identical. It executes both the existing eligible,
idempotent open journey and the forbidden-user journey through the mounted API.
No expectation is rewritten to follow a renamed implementation path.


## Reporting and listing tranche (#267, partial #254)

The same table-driven boundary checker now covers `_register_listings` and
`_reporting`, alongside the original two packages. Fixed literal caller exports,
roles and facades remain reviewable without executing import discovery. Lazy root
bindings avoid the Risk criteria/listing initialization cycle. They do not grant
additional exports or expand exceptions.

Selected private file-placement locks now resolve the declared canonical planner
or operation and retain uniqueness, no-forwarder, transaction and policy checks.
Mounted HTTP delegation tests and seeded bypasses supplement those checks. Real
Issue-planner and KRI-projection moves retain declaration data and unchanged public
CSV/denial journeys. Explicit current versus evaluation-date Issue overdue modes,
100-row linked-visibility batches, and historical KRI replay remain distinct.

Caller declarations settle only which names a caller may import. Non-import
invariants keep their own behaviour tests and import rules.

## Read-model tranche (partial #254/#255)

The declared boundary also covers `_dashboard_metrics`, `_monitoring_status` and
`_quarterly_comparison`. Reviewed named exports replace cross-package leaf
imports. Monitoring row projections are service-only. The quarterly endpoint
has a dedicated role for `build_quarterly_comparison` through the public
`quarterly_comparison_service`. Existing endpoint metric/query names have explicit
endpoint roles. Schema enum consumers retain their existing bindings.
`classify_kri_breach` remains the canonical `kri_populations` function, re-exported
without a second implementation.
Lazy exports use a literal module path and attribute in each loader. The caller
selects a declared export and cannot supply an import path. Unknown names still
raise `AttributeError`.
No formula, replay stage, permission condition or transaction behavior changes.

The following lock decisions remain protected while private filename coupling is
removed:

| Classified lock | Preserved decision and executable evidence |
|---|---|
| Dashboard metric composition | Declared canonical Summary, Committee and available-period identity; mounted HTTP call-through and HTTP200 bypass negatives; existing scoped/nondefault-threshold populations |
| Dashboard Issue metrics | One exception-aware, department/actor-scoped population; canonical call-through; selected-department, severity and active-exception omission mutants fail existing public destination parity; Issues403 versus Overview-null remains intentional |
| Monitoring export projections | Shared Control/KRI derivation with explicit evaluation dates; one implementation/no forwarders; actual report calls and HTTP200 bypass negatives; different as-of periods/stale windows, replayed facts and current-view semantics remain independently tested |
| Quarterly compatibility facade | One declared composition owner and unique typed result decisions; unchanged live, stored, missing/partial/incomparable and selected-scope behavior; mounted invocation and bypass proof |
| Later Dashboard-cell addendum | Both distribution and drilldown retain the same configured net-level policy and Risk visibility owner, including gross coordinates; live-by-default and explicit archive inclusion remain distinct; unchanged public matrix plus range, forwarding, archive, scope and stale-threshold mutants |

The Dashboard-cell lock was added after the original #253 classification and is
explicitly classified here. Its location coupling is replaceable; its population,
current configuration, shared policy identity and authority invariants are not.
The existing cell matrix is byte-preserved. Canonical identity is checked for both
loaders so independently duplicated but currently equivalent formulas cannot
satisfy the ownership contract merely by returning the same sample values.

Real internal moves cover each of these package families by changing only root
binding targets and retaining declaration values, implementation bytes and public
HTTP assertions. A test clock follows the declared quarterly function's module
instead of a private filename; it still patches the same clock with the same
frozen dates. Cold interpreter tests evaluate Pydantic schemas and mounted OpenAPI
under each reviewed first-import order through the single call-local subprocess
allowance, which is durable since 2026-12-14 (a fresh interpreter is the only
place a first-import cycle can be observed).

The checker rejects supported import/member/alias forms and recognized
`importlib.import_module`/`builtins.__import__` calls with literal or supported
stable literal-map targets. Recognized unresolved targets fail closed. It does
not claim general detection of arbitrary computed Python imports. This tranche
added no manual exceptions; the two original exceptions were later retired
(2026-12-14, see above). Remaining #254/#255 families,
ADR016 lock-order obligations and later replay/refusal/frontend assertions remain
outside this tranche. The #269 documentation-authority change was declined by the
owner on 2026-12-14
([decision](https://github.com/W1z4rd1c4/RiskHub/issues/269#issuecomment-7698232385));
the authorization contract Markdown stays canonical.


## Declaration discovery and package registries (#254)

The checker no longer reads a hand list of packages. `declared_packages(root)` in
`tests/backend/pytest/architecture/_private_api_boundary.py` reads every module
under `backend/app` and discovers each top-level `backend/app/services/_*/__init__.py`
that assigns `CALLER_EXPORTS`, `CALLER_ROLES` or `CALLER_FACADES`; a declaration
anywhere else is an error. The table-driven lock enforces each declared package.
Declaring a package is therefore enough to put its callers under the rule; no
checker edit is needed. Discovery fails closed: a declaration must be one plain
top-level literal assignment in the package initializer, used afterwards only as
`list(NAME)` for `__all__`. Conditional, nested, annotated, augmented, chained or
imported declarations, declarations in a leaf module or a nested package, and any
later mutation or reflection (a method call or item assignment on the
declaration, `except`/`match` captures of its name, `setattr`/`globals()` with
its name as a string, a module attribute store, a wildcard import, a rebound
`list`) are rejected rather than ignored.

`test_every_declared_package_rejects_seeded_bypasses` runs once per discovered
package. It takes a declared name whose runtime object is defined in an
implementation module of the package, then checks three cases. Importing that
name from the leaf module fails for endpoint and service callers. Importing an
undeclared name from the package root fails for an endpoint. Importing the
declared name from the root passes for a service caller and for each endpoint
the declaration allows. A package whose declared names are all defined in its
initializer fails this proof.

### Pre-existing root exports

Every tranche kept the root exports a package already had, including names with no
caller outside the package, and declared them for service callers. They were
already the package's public names; removing one is a surface change judged per
name, not a side effect of declaring. A name nothing calls at all, inside its
package or out, is different: `_governed_mutations.is_governed_approval` had no
caller, test, script or doc anywhere, so it was deleted rather than declared. The
same rule later removed `_dashboard_metrics.load_control_dashboard_metrics`,
`load_kri_dashboard_metrics` and `load_risk_dashboard_metrics`,
`_directory_identity.normalize_directory_user_record`,
`_orphaned_items.get_pending_orphans`, `_riskhub_config.ConfigEntityDefinition`,
`_governed_mutations.JsonArrayLength`,
`_directory_identity.DirectoryProfileUpdateOutcome`,
`_identity_access_lifecycle.AccessProfileUpdateOutcome` and `AccessScopePlan`, and
`_risk_questionnaires.can_submit_questionnaire`, `QUESTION_KEYS_V2` and
`validate_submit_answers_v1` (also dropped from the
`risk_questionnaire_service` facade), together with their declarations and
bindings. Names that callers inside the package still use stay declared.

### Registries and pinned lists

This is the one statement of the policy; the TOML headers, the test constants and
the architecture README point here. Every list below lives in
`tests/backend/pytest/architecture/`, is hand-written (never generated from the
code it guards), and is compared exactly with what the code shows, so a missing
entry and a stale entry both fail. Each pinned list is shrink-only: its length may
not exceed a ceiling constant in `test_private_api_boundaries.py`. A change that
must add an entry raises the ceiling in the same reviewed change, with a reason;
the change that removes the entry lowers it again. Entries carry a non-empty
`reason` and `issue = "#254"`. Only caller exceptions carry a calendar expiry; no
other list does.

- `_private_api_required_packages.toml`: the 25 packages of the #253
  classification, a durable ARC-05 declaration. Every required package
  declares or is pending. `REQUIRED_PACKAGE_FLOOR` (25) pins it from below, so a package cannot
  leave it, with or without its declaration, unless the pin changes in the same
  change. A package that becomes required declares in the change that adds it.
- `_private_api_pending_declarations.toml`: required packages that do not declare
  yet. It must equal required minus declared. It is empty and
  `PENDING_DECLARATION_CEILING` is 0; both stay, so a re-added entry fails. A newly
  required package that cannot declare at once gets an entry under the rule above.
- `_private_api_undeclared_packages.toml`: the 11 private packages outside the
  #253 classification (`UNDECLARED_PACKAGE_CEILING` = 11). Every
  `app/services/_*` package directory is required or listed here, exactly: a new
  private package must declare (and join the required list), and a listed package
  that declares or disappears leaves a stale entry.
- `_private_api_pinned_holdings.toml`: endpoints that hold a declared object
  outside their role. This list is empty and `PINNED_HOLDING_CEILING` is 0.
  The real-endpoint bound-object walk checks roles. Reintroducing an exception
  fails even if the entry exactly matches the new violation.
- `_private_api_exceptions.toml`: reviewed caller-to-leaf exceptions, with a
  per-entry expiry. It stays empty and a lock keeps it empty; endpoint exceptions
  are forbidden.

`caller_violations(root)` in `_private_api_boundary.py` is the one repository-wide
caller scan (`backend/app`, `backend/scripts`, `scripts`). Move proofs that run this
scan copy all three folders. The scan fails if any folder is missing.

The nine sandbox moves start from a declared operation. `move_implementation`
resolves its current module, moves the file intact and rewires imports and lazy
bindings inside that package. Each proof checks that the export follows the
move and the caller declaration stays unchanged. This lets a subsequent real
rename pass without editing the test. The negative inbox probe leaves the old
binding in place to demonstrate detection of a stale target. Tests of independent
transaction and audit registries still require their own reviews.

### Import rules and bound objects

Dependency-direction rules ask whether a module reaches another module at all,
which the declaration checker does not answer. They share one resolver,
`import_targets` in `_private_api_boundary.py`, through `forbidden_import_targets`
(the #33 service-to-HTTP rule included). It resolves absolute, relative, deferred
and star imports; `importlib.import_module`, `__import__` (with `fromlist`),
`importlib.util.find_spec`, `pkgutil.resolve_name` and `sys.modules[...]` with
string literals, positional or `name=`; `getattr` and `vars(...)[...]` /
`__dict__[...]` with a literal name; `exec`/`eval` of literal code (analysed as
code); attribute chains on imported names and their simple aliases; and names
re-exported through a package root (eagerly or by its literal `_BINDINGS` map) or
another module (imports, star imports, `name = module.attribute`), read from the
binding module's source. A dynamic import, `sys.modules` lookup or `exec`/`eval`
without a literal fails closed. `lazy_root_violations` keeps that map complete:
every module with a module-level `__getattr__` must define one top-level literal
`_BINDINGS` map of `lambda: import_module("app.services.example").operation`
loaders, the canonical `__getattr__` over it, and (for a declared root) the
same names and targets in its type-checking imports, `_BINDINGS` and
`CALLER_EXPORTS`. The caller check (`violations`) follows the same dynamic forms.
`calls_only` returns what a module calls, ignoring locally shadowed names, for
rules that require a bound name to be used. Not covered: imports by file path and
namespace mutation such as `globals().update(...)`.

The static checker sees import statements, so a public module that re-exports a
declared name hands it to any caller of that module. `bound_object_violations`
compares a loaded caller's globals with the declared objects by identity. No
endpoint module (nor `app.main`, whose `@app.get` routes make it an endpoint
caller) may hold a function or class defined inside a declared package that no
package exports, or a declared object outside its role.

Two public service modules expose operations with dedicated endpoint roles.
`controls.crud.detail` has the `control_detail_adapter` role for
`_control_execution.control_capabilities` via `authorization_capabilities`.
`dashboard.quarterly` has the `quarterly_adapter` role for
`_quarterly_comparison.build_quarterly_comparison` via
`quarterly_comparison_service`. Each role permits only that operation in its
package. Other endpoints cannot acquire it through either import path.
`CALLER_FACADES` requires all exports to match by identity. The authorization
module has a different surface and the quarterly module wraps `parse_quarter`,
so neither qualifies as a full package facade.

### Family A tranche

`_approval_queue`, `_approval_execution`, `_entity_mutation_lifecycle`, `_kri_history`
and `_governed_mutations` declare their caller names. Each root binds them through a
lazy literal `_BINDINGS` map with typed `TYPE_CHECKING` re-exports. Lazy roots keep
the `_monitoring_status` → `_kri_history` load order and the queue/entity/governed
mutual imports acyclic; cold imports of every rewritten module and of `app.main` pass.
Production callers import the package roots, which the codemod rewrote as
imports-only. Endpoint roles: `approval_read_adapter` (approvals detail/resolve:
read projections and "my queue" reads) and `kri_read_adapter` (KRI breaches/detail/
due-soon/overdue: `KRIHistoryService`, `visible_linked_vendors`). The default
endpoint surface is the queue, entity-lifecycle, KRI-history governance and
privilege-context operations. `_governed_mutations` is service-only. Cross-package
private names became public (`process_identity` `IdentityTrim`/`Json*`). Duplicate
leaf names got distinct root names (`asset_`/`vendor_impact_from_derived`,
`PROCESS_`/`ACCOUNTABILITY_ALLOWED_APPROVER_ROLES`). The forwarding
`asset_mutations` resolvers were deleted. This was the last pending tranche: the
pending list is empty and its ceiling is 0. The registry seeds use synthetic
registries. `test_approvals_private_boundaries.py` moves the implementation of
`_kri_history.record_kri_value_governance` and rejects seeded role violations
and undeclared names.

| Lock (`test_architecture_deepening_approvals.py`, #) | Outcome |
|---|---|
| #4 notification helpers: no duplicate `can_view` | Removed → `test_approval_workflow.py::TestApprovalWorkflow::test_notification_recipients_skip_hidden_approval_resource` |
| #5 `can_resolve_approvals` call sites | Kept (D) on the shared resolver: no module outside the policy/permissions owners reaches it by any `import_targets` form or names it; seeded call, alias, getattr, `partial`, `map` and dynamic-import uses |
| #6 `resolve_approval_privilege_tier` location | Removed (P) → `test_approval_privilege_tier.py::test_privilege_tier_matches_legacy_ladder_for_privileged_scenario_match` |
| #7 fixed vendor policy authority | Kept (D) on the shared resolver: the module behind the declared `is_live_eligible_vendor_resolver` calls `approval_privilege_tier` and reaches no `can_resolve_approvals`; seeded aliased-permission and mention-only sources, and a mention-only rewrite of the real module, fail |
| #21 entity routes use lifecycle | P deleted; import half → `_entity_mutation_lifecycle` endpoint surface (seeded in `test_approvals_private_boundaries.py`); behaviour → `test_approvals.py::test_delete_request_allowed_when_edit_request_pending`, `test_kris_rbac.py::test_non_privileged_edit_requires_approval`, `test_kris_rbac.py::test_privileged_user_can_edit_directly` |
| #22 lifecycle split modules | P/S deleted (declaration); endpoint ban → `test_architecture_deepening_tooling.py::test_backend_service_modules_do_not_import_endpoint_adapters`; policy → `test_pending_delete_policy.py::test_pending_delete_assertions_preserve_active_completed_and_pending_contracts` |
| #23 split modules own implementation | Kept the D half as an `import_targets` rule (`approval_plans` may not reach `lifecycle` in any form, including root names bound to it by `_BINDINGS`) + seeded imports; name/forwarder S deleted |
| #41 KRI history routes use governance | P deleted; import half → `kri_read_adapter`/default roles (seeded); behaviour → `test_kris_value_submission_api.py::test_non_privileged_value_submission_returns_202`, `test_kris_history_corrections_api.py::test_kri_correction_requires_privileged_approval`, `::test_reporting_owner_without_write_can_read_but_not_correct_history` |
| #42 KRI intake/projection modules | Deleted (P/S); endpoint ban → `test_architecture_deepening_tooling.py::test_backend_service_modules_do_not_import_endpoint_adapters` |
| #43 no private direct-apply wrapper | Removed → `test_kris_value_submission_api.py::test_direct_record_value_creates_kri_value_activity` |
| #44 approval KRI audit owner | Replaced → `test_approved_kri_history_audit_once.py` (HTTP; one KRI_VALUE + one KRI UPDATE per approval) |
| #45 KRI vendor assignment via bridge | Kept as a rule on `kri_generic_edit`: its binding is the bridge object, it calls the bridge, and it reaches no `ensure_vendors_exist`/`assign_vendors_to_kri` (no import line pinned) + seeded second implementation and rerouting mutants; S → `test_kris_rbac.py::test_non_privileged_vendor_link_edit_is_approval_gated_and_applies_on_approval`, `test_kri_protected_vendor_link_guard.py::test_approval_execution_rejects_removing_protected_vendor` |
| #46 approved delete archives via plan | Replaced → `test_approved_delete_archive_unit_of_work.py` (HTTP, risk/control/KRI; audit failure → 500, approval pending, record live) |
| #47 restore activity redaction | Removed → `test_activity_log.py::test_risk_restore_activity_log_keeps_safe_restore_description` |
| #48 queue routes use the package | Deleted (P/S); import rule → `_approval_queue` declaration and roles (seeded) |
| #49 queue root uses helper modules | Deleted (P; rewritten from S when the root became lazy); declaration owns it |
| #50 queue root inlines no intake/query | Removed → `test_approval_intake_boundary.py::test_intake_commits_approval_audit_and_outbox_once`, `test_approval_queue_visibility.py::test_visibility_filter_applies_before_pagination` |
| #68 auto-reject consolidated | Removed (P) → `test_approval_side_effect_dispatch.py::test_kri_auto_reject_paths_propagate_reason_through_apply_auto_rejection`, `test_approvals.py::test_stale_kri_history_correction_auto_rejects_at_apply_time` |
| #69 endpoints use `build_approval_read` | Removed → `test_approval_response_parity.py::test_approval_resolution_and_detail_endpoints_return_same_read_shape`; import half → `approval_read_adapter` role |
| #73 legacy status refusal order | Removed (S, source order) → `test_legacy_risk_status_characterization.py::test_public_resolution_of_historical_status_intent`, `::test_public_restore_preserves_atomic_outcome_for_legacy_storage`; both also capture the SIEM audit stream (emitted outside the transaction) and require it to equal the committed activity rows, so a refusal after the audit call fails |

Mutation evidence: an inlined control archive without audit and a commit before the
risk archive audit fail #46's replacement. A duplicated value-created audit, a
dropped correction KRI UPDATE, and an extra approval-side audit fail #44's.
Ordering the refusal before the staleness check fails #73's pointer. Moving the
restore refusal after `risk_restored(...)`, or the edit status check after
`risk_updated(...)`, emits a SIEM "update" event for a refused request and fails
the SIEM assertions (SQLite and PostgreSQL); before them both mutants passed.
Persisting the display name fails #47's.

### Family B tranche

`_directory_identity`, `_identity_access_lifecycle`, `_auth_session` and
`_orphaned_items` declare their caller names. Every pre-existing root export stays
available to service callers, except names nothing called, which were later
deleted (see "Pre-existing root exports"). HTTP adapters get a restrictive default
and three narrow roles. `admin.orphans` is `repair_adapter`, the only route allowed direct
(ungoverned) orphan resolution and its plan. `access` is `access_roster_adapter`
and also reads `effective_platform_admin_ids`. `auth._shared` is
`default_role_adapter` and may only resolve the safe default role. Five
cross-package leaf imports moved to the package roots. They come from the
`access`, `admin.orphans` and `orphaned_items` endpoints, from
`ad_deprovision_service`, and from `_identity_restore` (three modules).
`_orphaned_items` no longer re-exports the unused private
`_get_fallback_owner_id`. No caller exception was added.
`architecture/test_identity_private_boundaries.py` moves the implementation of
`_orphaned_items.build_resolution_plan` inside the package. The
declaration and every real caller still pass. It also checks undeclared names
and the adapter roles.

| Lock (`test_architecture_deepening_identity.py`) | Outcome |
|---|---|
| `directory_identity_package_uses_lifecycle_module` | P deleted (declaration). S "package defines no helpers" removed: layout only. The helpers' decisions are tested in `test_directory_import.py::test_directory_import_reactivates_user_for_auto_deprovision_reasons` and in the reenable test below |
| `identity_access_routes_use_lifecycle_module` | P deleted. Routes reaching `requires_break_glass_for_reenable`, `flag_orphaned_items` or the import role rule is now an import rule: `test_identity_private_boundaries.py::test_identity_routes_cannot_reach_lifecycle_rules`, and by any path (public re-export, dynamic import) a bound-object rule: `::test_identity_routes_hold_no_lifecycle_rule_object`. Directory reenable replaced by `test_directory_reenable_break_glass.py`: 403 on both user PATCH adapters with the refusing rule's exact detail, 200 under active break-glass, the same refusals after expiry. Deactivation flags orphans → `test_user_deactivation_orphans.py::test_user_deactivation_flags_orphaned_risks_and_controls`. Admin-only import → `test_directory_import.py::test_directory_import_requires_admin`. Role override flags stewarded threats → `test_directory_import.py::test_directory_role_override_flags_ciso_stewarded_threats` |
| `identity_access_lifecycle_split_modules_own_decisions` | P deleted. S removed, with pointers. Commit and rollback with revocation and audit → `test_identity_revocation_acceptance.py::test_failed_transition_commit_rolls_back_authority_refresh_and_audit`. Last admin → `test_user_access_boundary.py::test_last_effective_admin_cannot_be_deactivated_through_either_patch`. Directory-owned fields → `test_user_access_boundary.py::test_sso_directory_identity_remains_read_only` and `::test_native_email_remains_on_verified_workflow`. CISO stewardship → `test_ict_register_ciso_stewardship.py::test_ciso_deactivation_and_role_loss_flag_stewarded_threats`. Reenable → the reenable test above |
| `orphan_services_use_governance_definitions` | P and data check deleted. Replaced by `test_orphan_capability_requirements.py`. HTTP list capability flags must equal the requirements of the plan `build_resolution_plan` builds per type. Dry-run admin repair accepts exactly the advertised fields and refuses a missing owner or risk |
| `orphan_resolution_requirements_come_from_governance` | P deleted. S removed → `test_orphan_resolution_plan.py::test_orphan_resolution_plan_requirements_match_supported_item_types`. A second rule copy is caught by the parity test above |
| `auth_routes_use_session_outcome_module` | P deleted. S removed. Routes cannot import JIT or replay containment (import rule above). Behaviour pointers: `test_auth_refresh.py::test_refresh_endpoint_revokes_rotated_child_on_stale_replay`, `test_sso_exchange.py::test_sso_exchange_jit_creates_unknown_user`, `::test_sso_exchange_blocks_unknown_user_when_jit_disabled` |
| `auth_session_outcomes_delegate_to_split_modules` | P and the positive "outcomes imports six modules" rule removed: layout only. The endpoint ban is `test_architecture_deepening_tooling.py::test_backend_service_modules_do_not_import_endpoint_adapters` |
| `auth_session_split_modules_are_not_facade_back_wrappers` | D kept as an AST import rule. `refresh`, `sso_challenges` and `jit` import nothing from `_auth_session.outcomes`, with seeded relative, aliased, absolute, dynamic and root re-export back-imports rejected (`import_targets`) and sibling imports allowed. The varargs-forwarder and "outcomes contains no implementation" text checks were removed: facade thinness only. Pointers: `test_auth_refresh.py::test_refresh_endpoint_revokes_rotated_child_on_stale_replay`, `test_sso_exchange.py::test_sso_exchange_strict_mode_rejects_stale_tab_challenge` and `::test_sso_exchange_updates_entra_business_role_from_token_when_present` |
| `corrective_architecture_gate_rejects_shallow_split_modules_identity` | D kept as an AST import rule. No `_auth_session` module except the cookie applier reaches `fastapi.responses`, `starlette.responses` or `JSONResponse` by any `import_targets` form (including `fastapi.responses.JSONResponse` by attribute, which the retired text pin caught), with seeded imports rejected. The `error_response` text check was removed: `contracts.py` cannot hold a response type without that import. The failure projection is tested by `test_sso_exchange.py::test_sso_exchange_strict_mode_rejects_stale_tab_challenge` |

Mutation evidence. Disabling `ensure_directory_reenable_allowed` turns the users PATCH
refusal into the generic upstream refusal, and the detail assertion fails. Making
either expiry rule ignore expiry (`requires_break_glass_for_reenable` or the upstream
eligibility check) fails the expired case on the adapter where that rule refuses. Disabling it
together with the upstream eligibility guard returns 200 on both adapters (12 failures).
A break-glass check that is never active fails the 200 case. If the orphan capability
projection keeps its own owner rule, or the resolution plan hard-codes risk/control
requirements, the parity assertion fails. If the KRI definition stops advertising the
risk requirement that resolution enforces, the dry-run acceptance fails.

### Family C tranche

Declared: `_riskhub_config` (30 names), `_issue_workflow` (15), `_issue_register`
(30), `_vendor_governance` (46), `_vendor_links` (15), `_deadline_execution` (8),
`_notification_inbox` (8), `_activity_log_query` (6), `_admin_telemetry` (6).
Their pending entries are deleted. Each root holds a literal lazy `_BINDINGS` map
and imports nothing at load time, so `_vendor_governance` and `_governed_mutations`,
or `_issue_workflow` and `_issue_register`, cannot form a first-import cycle.
Implementation submodules (`lifecycle`, `links`, `reports`, `projection`,
`source_mutation`) are no longer root exports. Every production caller imports
the package root; the codemod commit changed import lines only.

Declared names are the names production callers used, plus the pre-existing root
exports that are still package-owned (see "Pre-existing root exports"). Names that only lifecycle routes need are
`endpoint` names. Low-level names keep a role, so a new endpoint cannot use them:

- `config_adapter`: the Risk Hub entity routes (`riskhub._shared`,
  `approval_scenarios`, `departments`, `risk_types`, `roles`) assemble
  `run_config_*` with entity helpers. Global config operations stay `endpoint`.
- `link_adapter`: `issues.links` uses the writable-issue loader, the closed-issue
  guard, vendor department resolution and the link serializer.

Four underscore names crossed a package boundary. They are now public at their
definition (`ensure_issue_not_closed`, `is_remediation_complete`, `status_value`,
`serialize_exception_with_user_names`). `_reporting` imports the public
`issue_source_link` and `link_display` under its existing local names, because
that tranche changes only its import lines.

`test_operations_private_boundaries.py` moves the module that defines
`_notification_inbox.list_notification_inbox` and checks every affected export.
The declaration and endpoint bytes stay the same, and the checker reports no
caller violations. Seeded undeclared, service-only, role-restricted and leaf
imports fail. The table-driven seeded-bypass proof covers all nine packages.

#### Family C locks after #255

`test_architecture_deepening_operations.py` now keeps only dependency rules, as
import rules with seeded violations. A caller takes the named functions from the
owning package root, the declaration allows them for that caller, and the
caller's binding is the root's object, not a copy. A second rule forbids Issue
serialization from importing the workflow lifecycle module (that would form an
import cycle). Name-location pins are deleted: the declarations own them. The
source-text pins are retired as follows. Paths are under `tests/backend/pytest/`.
"#33" is `test_backend_service_modules_do_not_import_endpoint_adapters` in
`test_architecture_deepening_tooling.py`.

| Retired lock | Decision | Now asserted by |
|---|---|---|
| Corrective gate (operations part): Issue list route has no listing SQL, grouping or visibility code | The register planner owns Issue listing scope, grouping and sort fields | `api/v1/test_collection_grouping_api.py::test_issues_grouping_redacts_hidden_linked_risk_and_vendor_contexts`, `::test_issues_grouped_summary_does_not_serialize_all_rows`; `api/v1/test_issues_crud_api.py::test_issue_list_rejects_invalid_sort_params` |
| Corrective gate: update plan has no commit, serializer or `setattr` | An Issue update commits once, with its audit entry | New: `api/v1/test_issue_workflow_atomicity.py::test_issue_update_is_rolled_back_when_its_audit_entry_fails` (+ seeded early commit) |
| Corrective gate: lifecycle defines no exception selectors | One exception-selection path (structure only) | `api/v1/test_issue_workflow.py::test_issue_workflow_happy_path`, `::test_revoke_exception_rejects_expired_exception` |
| #18 Risk Hub config routes use lifecycle contracts | Config mutation, audit and commit are one unit | `test_riskhub_roles.py::test_create_role_rolls_back_when_activity_log_fails`; the same for departments and risk types; `test_riskhub_config_transactions.py::test_approval_scenario_update_rolls_back_when_activity_log_fails`, `::test_config_commit_failure_rolls_back_before_returning`; route surface: `config_adapter` role |
| #19 Global config routes use config lifecycle | Update is atomic with audit; cache cleared after commit | `test_riskhub_config_transactions.py::test_global_config_update_rolls_back_when_activity_log_fails`; `test_global_config_usage.py::test_global_config_update_clears_threshold_cache_after_commit` |
| #40 Issue routes use register linked-context contracts | Create validates source metadata and visibility and links the source | `api/v1/test_issues_contextual_api.py::test_contextual_create_returns_404_for_out_of_scope_source`; `api/v1/test_issues_crud_api.py::test_issue_create_rejects_ambiguous_or_unlinked_source_metadata`, `::test_issue_update_source_metadata_validates_and_creates_matching_link`; import rule kept |
| #51 Vendor link services use vendor governance | Link authority and audit atomicity | `test_vendor_links.py::test_vendor_links_require_vendor_write_or_owner`, `::test_vendor_risk_link_blocks_cross_department_risk`, `::test_vendor_link_audit_failure_rolls_back_link_mutation`; import rule kept; endpoint ban is #33 |
| #52 Vendor routes are adapters | Read, write and delete authority; audit-atomic mutations; scoped list | `test_vendors.py::test_vendors_requires_read_permission`, `::test_vendor_create_requires_vendors_write`, `::test_vendor_restore_requires_vendors_delete`, `::test_vendor_update_rolls_back_when_audit_logging_fails`, `::test_vendor_archive_rolls_back_when_audit_logging_fails`, `::test_vendors_scoped_users_do_not_see_unassigned_vendors` |
| #53 Deadline services use deadline execution | One deadline engine: dedupe and visibility gate | Import rule kept for Issue and KRI deadline services. The bans on the deleted `deadline_notifications` and `deadline_runner` modules were vacuous and are dropped. `test_kri_deadline_service.py::test_duplicate_notification_prevented`, `::test_breached_kri_does_not_notify_out_of_scope_risk_manager`; `test_deadline_notifications.py::test_create_deadline_notification_respects_visibility_gate` |
| #54 Deadline execution owns plans | Per-item failure isolation, plan dedupe (structure only) | `test_issue_deadline_service.py::test_issue_deadline_service_rolls_back_failed_issue_and_continues`; `test_deadline_notifications.py::test_execute_deadline_notification_plan_dedupes_visibility_and_results` |
| #55 Issue workflow routes use lifecycle module (no route-owned outbox enqueue) | A transition and its outbox event commit together | New: `api/v1/test_issue_workflow_atomicity.py::test_issue_workflow_transition_is_rolled_back_when_its_outbox_event_fails[assign, request-exception, approve-exception]` (+ seeded early commit); happy path `api/v1/test_issue_workflow.py::test_issue_workflow_happy_path` |
| #56 Lifecycle uses service-owned helpers | Writable and readable Issue checks (structure only) | `api/v1/test_issues_rbac_api.py::test_kri_reporting_owner_direct_issue_scope_is_read_only`, `::test_out_of_scope_issue_hidden_with_404`; endpoint ban is #33 |
| #57 Owner validation lives in its module | Owner must exist, be in scope, not be a platform admin | `api/v1/test_issues_owner_validation_api.py::test_assign_issue_rejects_out_of_scope_owner`, `::test_assign_issue_rejects_platform_admin_owner` |
| #58 Lifecycle no longer owns update source mutation | Switching to a concrete source needs `source_id` and links it | `api/v1/test_issues_crud_api.py::test_issue_update_requires_source_id_when_switching_concrete_source_types`, `::test_issue_update_source_metadata_validates_and_creates_matching_link`; serialization-to-lifecycle import rule kept |
| #59 Lifecycle delegates mutation execution | One commit per workflow command | The two new atomicity tests above |
| #65 Notification routes use inbox module | Inbox is scoped to the user and to visible resources | `test_notifications.py::test_list_notifications_filters_linked_resources_without_current_visibility`, `::test_list_notifications_returns_user_own`, `::test_mark_as_read_not_owner`, `::test_mark_all_as_read` |
| #66 Activity log routes use query module | Department scope; platform admins denied | `test_activity_log.py::test_activity_log_department_scoping`, `::test_platform_admin_is_denied_business_activity_log`, `::test_activity_log_returns_backend_capabilities` |
| #67 Admin console routes use telemetry module | Session revoke bumps the token version and refuses self-revoke; service-built status | `test_admin_sessions.py::test_admin_revoke_session_revokes_refresh_rows_and_bumps_token_version`, `::test_admin_revoke_session_blocks_self_revoke`; `test_scheduler_runtime.py::test_admin_outbox_status_returns_queue_health_and_dispatch_state` |

The routes-delegate-to-lifecycle halves of #18, #55, #65 and #67 are now carried
by the declarations: an endpoint can import only the names its role allows. Each
new atomicity test was mutation-checked against production code. An early
`db.commit()` in `assign_issue`, in `request_exception`, before the
approve-exception outbox enqueue, or after the update is applied in
`update_issue_detail` turns the matching test red. Its in-tree seeded
sibling proves the oracle rejects an early commit. No family C lock needed to be
kept for lack of a behaviour seam.

### Tooling and frontend tranche

This tranche applies #255 to the tooling, core-runtime and frontend locks, and
#254 to the name pins on the already-declared read-model packages. Name-location pins on declared packages
are deleted: the declaration and the checker own them. Source-text checks become
behaviour tests at the highest existing seam, or are removed with a pointer to a
test that already fails when the decision breaks. Each pointer and each new test
was mutation-checked against production code. Two kinds of lock remain because no
behaviour test can express them. One is runtime identity of a single canonical
implementation, since an equivalent copy returns the same values. The other is an
import-direction rule. Each remaining lock has a seeded violation.

Tooling (`test_architecture_deepening_tooling.py`):

| Lock | Outcome |
|---|---|
| #17 (tooling part), #62, #63: release-parity layout, placeholders, facade literals | Replaced: `test_release_parity_audit.py::test_release_parity_facade_delegates_each_phase_to_its_owner` (14 operations) and `::test_release_parity_cleanup_owner_issues_local_and_compose_cleanup`. Kept as an `import_targets` rule: `test_release_parity_audit_facade_does_not_spawn_processes`; seeds include sibling-module `subprocess`, `asyncio` subprocess functions, `pty` and `multiprocessing` |
| #17: prod-readiness shell literals | Replaced: `test_release_parity_audit.py::test_prod_readiness_shell_is_a_launcher_for_the_python_cli` |
| #17, #60: logging facade literals | Removed, structure only: `test_log_rotation_config.py` configures and reconfigures handlers through the facade |
| #17, #61: `core/scheduler.py` absent, runtime names, no `ModuleType` | Removed: `architecture/test_tombstones.py` scheduler entry (path, banned imports, canonical names) and `test_scheduler_runtime.py` start, stop, failure and tracked-job tests |
| #33: services do not import endpoint adapters | Kept, checker rule; seeds in `architecture/test_private_api_boundaries.py::test_service_inversion_rejects_real_dependencies` |
| #36: access rows consume projections | Replaced: vitest `UsersTable.test.tsx`, rows render the projected models, not the raw record |
| #37: remediation card capabilities | Replaced: vitest `RemediationPlanCard.workflow-visibility.test.tsx`, one false capability hides only its actions; owner lookup gate |
| #38: meta-test of another test file | Removed: it pins how a test is written, not a product decision. The row-lock decision stays in `test_edit_risk_control_concurrency.py` |
| #39: runtime commands owned by one module | Replaced: `test_release_parity_audit.py::test_release_parity_runtime_executes_the_owned_prod_dry_run_commands` |
| #64: workflow helpers used by production | Kept as import rule, now TypeScript import analysis instead of substring counts: helpers imported from their owner and used; six detail workflows call `useApprovalQueued`; 3 seeds |
| #70: one governed-outcome rule owner | Replaced: vitest facade identity in `governedMutationOutcome.test.tsx`; malformed-202 and pending-change outcomes in the Asset and Threat form tests; Vendor link and sub-outsourcing reason normalization in `processGovernedMutationApi.test.ts`. Process and Vendor forms were already covered |

Read models (`test_architecture_deepening_read_models.py`):

| Lock | Outcome |
|---|---|
| #1, #2: questionnaire and Control-execution route text | Removed: endpoint roles in the declarations reject the low-level names. Seeds: `architecture/test_private_api_boundaries.py::test_real_endpoint_sources_reject_aliased_low_level_access`. HTTP: `api/v1/test_risk_questionnaires.py`; new `test_executions.py::test_execution_list_and_detail_hide_linked_risks_without_risk_read` and `test_cross_department_access.py::test_risk_control_links_hide_controls_outside_reader_scope`; `test_controls.py::test_control_linked_risks_show_direct_owner_risk_and_redact_hidden_risk` |
| #3, #8: split-module names | Deleted P pins. The `_monitoring_response` import is already locked by `architecture/test_control_execution_monitoring_inlined_red.py`; the endpoint ban is #33 |
| #17 (read-model part): Issue planner, grouped helpers | Planner: identity lock below and `test_char_register_listings_non_kri.py::test_issue_department_group_highlight_is_high_critical`. Helpers: `test_endpoint_collection_helpers_reuse_service_contracts` |
| #20, #24-#26, #28, #29, #32, #34, #35, #72: declared canonical names | One lock, `test_declared_read_models_bind_one_canonical_implementation`: root, facade and adapter bindings are the single non-forwarding implementation, and HTTP adapters call it. HTTP: `test_reporting_boundary_http.py::test_actual_http_listing_reaches_declared_canonical_planner` and the `test_read_model_boundary_http.py` call-through and bypass mutants |
| #24-#29: list route substrings | Removed: identity lock and HTTP planner call-through above |
| #27: collection contracts | Replaced by runtime identity: `test_endpoint_collection_helpers_reuse_service_contracts` |
| #30, #31: export definitions | Removed: `test_reporting_boundary_http.py` CSV and denial journeys; `test_reports_rbac.py::TestUnifiedExportEndpoints::test_scoped_as_of_risk_export_excludes_replayed_foreign_department` |
| #32: monitoring derivation names | Kept as an AST rule; report builders own no monitoring derivation |
| #34, #35: dashboard route substrings | Kept as an `import_targets` rule `test_dashboard_metric_adapters_do_not_import_metric_policy` (also module attributes, `from app import models`, dynamic imports and service re-exports); HTTP issue-population mutants unchanged |
| #71: report criteria literals and stage order | Removed: `test_risk_report_population_parity.py` replay-order and shared-predicate mutants; the search population is now also asserted absolutely |
| #72: configured range and visibility owners | Kept as runtime identity of the loaders' policy dependencies |

Seeds for the read-model locks are in `architecture/test_read_model_boundaries.py`
and `architecture/test_reporting_listing_boundaries.py`. They cover forwarders,
adapter copies, private policy copies, builder derivations, contract copies and
policy imports.

The deepening locks are split per family into
`tests/backend/pytest/test_architecture_deepening_{approvals,identity,operations,tooling,read_models}.py`.
Shared resolution helpers live in `architecture/_private_api_boundary.py`.
