# tests/backend/pytest/architecture

## Purpose

Pytest backend coverage for `architecture`.

## Contents

- `__init__.py`
- `__pycache__/`
- `_archive_allowlist.toml`
- `_auth_idiom_baseline.toml`
- `_bounded_context_adapters.toml`
- `_bounded_context_cross_cutting.toml`
- `_bounded_context_read_shape.toml`
- `_bounded_context_workflow_pairs.toml`
- `_bounded_context_write_side.toml`
- `_capabilities_all_allowlist.toml`
- `_endpoint_commit_allowlist.toml`
- `_naming_allowlist.toml`
- `_riskhub_config_service_commit_allowlist.toml`
- `_vendor_governance_service_commit_allowlist.toml`
- `test_adr_007_amendment_present_red.py`
- `...`

## Notes

Keep this README updated when responsibilities or structure in this folder change.

### Exception review — 2026-09-06

Next review: **2026-12-05** (90 days); owner: RiskHub Maintainer.

- Removed all four raw-commit exceptions for RiskHub configuration and Vendor
  archive/restore. Those service boundaries now use `commit_service_boundary`;
  failure-injection tests verify automatic rollback and unchanged stored state.
- Retained the four auth helper modules under ADR-011's non-increasing baseline:
  `vendor_reports.py` adds the vendor-report role policy, `directory.py` restricts
  directory administration, `access.py` separates privileged reads from user
  administration, and `orphaned_items.py` restricts governance operations. Replacing
  these with a generic permission dependency would not preserve those policies.
  The renewal permits no additional modules or weaker authorization.
- Retained the 27 capability exports as the current public API compatibility
  surface. The ordered export contract remains exact; the schema test now also
  enforces expiry. This renewal changes neither exports nor capability decisions.

### Registry lifetime policy — 2026-10-14

The five `_bounded_context_*` files are ADR-007 architecture declarations. The
four exact `_archive_allowlist.toml` paths are permanent ADR-005 schema/ORM
owners and forward-only migrations. Their consumers pin the policy and scope;
no calendar expiry applies to these accepted decisions.

`_endpoint_commit_allowlist.toml` and `_naming_allowlist.toml` are empty temporary
exception registries. Each future exception table requires an owner, rationale,
and per-entry `expires_at` (valid through that calendar day). Top-level expiry
is rejected. Both current zero-exception invariants remain enforced; metadata
alone cannot authorize new exceptions. Naming entries additionally require a
repository `path` under the persistence naming contract in
`test_w8a_persistence_contracts_red.py`.

`_registry_policy.py` validates the explicitly selected policy and schema.
`test_registry_policy.py` freezes day-before/day-of/day-after behavior and
checks that missing metadata or policy substitution cannot disable debt expiry.
Other registries retain their existing policies; this change does not renew
capability/auth exceptions or silently forgive remaining raw service commits.

### Exception review — 2026-12-14

The 2026-12-05 expiries were resolved by retiring debt or by moving accepted
decisions to the durable registry policy above; no date was renewed.

- `_private_api_exceptions.toml` is empty. The Risk and Control capability
  builders import `can_send_questionnaire` and `control_is_executable` through
  the owning packages' declared `CALLER_EXPORTS`, not their leaf modules (#254).
  A leaf import already ran the package initializer, so import behaviour is
  unchanged; the cold first-import test now also starts from both packages and
  `_authorization_capabilities`. The exception mechanism and its per-entry
  expiry remain for future reviewed exceptions.
- `_capabilities_all_allowlist.toml` is an ADR-001 architecture declaration.
  The unused `can_view_loaded_vendor` and `can_view_vendor_link` were deleted;
  the 25 remaining names must match `__all__` exactly, and each needs a
  production caller unless ADR-001 names it as the Interface (`Capabilities`).
- `_auth_idiom_baseline.toml` is an exact ADR-011 registry keyed by repository
  path and helper name; unlisted helpers, stale entries and any difference from
  the exact `POLICY_HELPER_CEILING` pin fail (a retirement trims both). The
  Governance and Vendor-report gates moved into `_auth_dependencies.py` with
  unchanged conditions (evaluation order changed; see the authorization
  capability contract note of 2026-12-14). The
  access-management helpers (bound by `_access_management_endpoints.toml`) and
  the directory-admin dependency (named by the authorization contract) remain.
- The single call-local cold-composition subprocess in
  `test_reporting_listing_boundaries.py` is a durable allowance: only a fresh
  interpreter can observe first-import cycles.

### ORM declarations under SQLAlchemy 2.1 — 2026-12-14

`test_orm_attributes_declare_mapped_annotations.py` requires every mapped
attribute to be declared as `Mapped[...]` (directly, on a mixin, or as a
`declared_attr` return type); only relationships generated by `backref=` on the
other side are exempt. SQLAlchemy 2.1 types class access to an unannotated
`x = Column(...)` as `Never`, so Mypy silently stops checking every statement
after `select(Model.x)`. `QuarterlyMetricSnapshot` was the last such model.

### Private API declaration registries — 2026-12-14

`_private_api_boundary.py` discovers the packages it enforces from their
`CALLER_EXPORTS` declarations (`declared_packages`); the hand-maintained
`PILOT_PACKAGES` tuple is gone. Two ARC-05 registries are compared with that
discovery in `test_private_api_boundaries.py`:

- `_private_api_required_packages.toml` is a durable architecture declaration of
  the 25 packages from the #253 classification. It has no expiry.
- `_private_api_pending_declarations.toml` lists the required packages that have
  not declared yet. It has no calendar expiry. It must equal required minus
  declared exactly, its length is capped by `PENDING_DECLARATION_CEILING`, and
  each entry needs a reason and an `issue` reference to #254. It only shrinks,
  and the tranche that empties it deletes it.

Neither file is generated from imports. `_private_api_exceptions.toml` is
unchanged: it stays empty, with per-entry expiry for future reviewed caller
exceptions. See `docs/development/private-api-boundary-pilot.md`.

#### Correction — 2026-12-14

Two statements in the section above are superseded. Discovery accepts any of
`CALLER_EXPORTS`, `CALLER_ROLES` or `CALLER_FACADES` as a declaration (and
rejects later mutation or reflection of them), not only `CALLER_EXPORTS`. The
pending file is not deleted when it empties: the empty list and
`PENDING_DECLARATION_CEILING = 0` stay, so a re-added entry fails, and the
required list is also pinned from below by `REQUIRED_PACKAGE_FLOOR`.
