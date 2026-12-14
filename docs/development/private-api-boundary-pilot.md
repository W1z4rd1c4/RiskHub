# Private API boundary pilot (#254)

This is a bounded first migration, not completion of the 69-test classification.
It covers `_risk_questionnaires` and `_control_execution`, plus the service-to-HTTP
adapter inversion assertion. Existing unrelated architecture, transaction, policy,
uniqueness and delegation assertions remain in force.

## Declaration and compatibility

Each package owns one literal `CALLER_EXPORTS` map. Its keys generate `__all__`.
All 38 Questionnaire and 21 Control-execution pre-existing exports remain available
to service callers as an explicit compatibility decision. This is not a claim that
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

Local source/test approval is distinct from future exact-head hosted, PostgreSQL
and integrated-main acceptance. Issue #254 remains open for the remaining mapped
assertions and packages.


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

This is a partial #254 migration. Remaining classified packages and non-import
invariants are not considered satisfied merely by adding caller declarations.

## Read-model tranche (partial #254/#255)

The declared boundary also covers `_dashboard_metrics`, `_monitoring_status` and
`_quarterly_comparison`. Reviewed named exports replace cross-package leaf
imports. Monitoring row projections and quarterly composition are service-only;
existing endpoint metric/query names have explicit endpoint roles. Schema enum
consumers retain their existing bindings. `classify_kri_breach` remains the
canonical `kri_populations` function, re-exported without a second implementation.
Lazy resolution retains literal declaration data and normal unknown-name errors.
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
