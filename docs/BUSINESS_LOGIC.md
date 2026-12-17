# RiskHub Business Logic Reference

> **Version**: 1.2
> **Last Updated**: 2026-04-25
> **Audience**: Product, Engineering, QA, Compliance
> **Source of Truth**: Backend RBAC and approval enforcement in `backend/app/`

---

## Table of Contents

0. [Companion Guides](#0-companion-guides)
1. [Roles & Access Scopes](#1-roles--access-scopes)
2. [Entity Ownership Rules](#2-entity-ownership-rules)
3. [Department Relationships](#3-department-relationships)
4. [Permission Matrix](#4-permission-matrix)
5. [Approval Workflows](#5-approval-workflows)
6. [Sensitive Field Rules](#6-sensitive-field-rules)
7. [Cross-Department Access](#7-cross-department-access)
8. [Quick Reference Tables](#8-quick-reference-tables)
9. [Activity Logging & Audit Trail](#9-activity-logging--audit-trail)
10. [Reporting Exports](#10-reporting-exports)
11. [Issue Lifecycle](#11-issue-lifecycle)
12. [Risk Assessment Questionnaires](#12-risk-assessment-questionnaires)
13. [Committee Quarterly Comparisons](#13-committee-quarterly-comparisons)

---

## 0. Companion Guides

Use this document as policy truth. Use the guides below for operational workflow details:

- Platform administration (admin role only):
  - `docs/admin/README.md`
  - `docs/admin-cs/README.md`
- Business/end-user workflows (all non-admin roles):
  - `docs/user/README.md`
  - `docs/user-cs/README.md`
- Localization and docs parity process:
  - `docs/LOCALIZATION.md`
  - `docs/README.md`

## 1. Roles & Access Scopes

### Personal connections

RiskHub checks the same visible rows and actions for a deployment's personal tools
as for the web app. Additional installation limits can narrow linked access.
A restored right requires a fresh authenticated link. For example, removing and
restoring Risk read access does not reopen an existing link to the register.
Department filters, cross-ownership and archived records retain their web rules.

Only the Platform Admin may approve the [private integration](deployment/riskhub-plugin.md).
A user decides whether to link their own account to that workspace. Each link has
its own lifetime. Disconnecting one leaves other connections and web sessions
intact. Ordinary sign-out ends web access. Signing out everywhere also ends all
links. Completed recovery, credential reset, suspension and confirmed compromise
invalidate existing grants. Enabling the integration again cannot revive them.

A linked person can preview an edit in RiskHub and review the actual changes and
approval path. Reviewing a request never decides it. Only a separate, explicit
decision with a mandatory note may approve or reject it. A requester cannot act as
their own independent approver. A score change always requires personal confirmation,
even if it would apply immediately. A small nonpriority spelling correction with
no added consequences needs verified presentation. Any required business approval
remains independent. A pending request does not change the official score.

One confirmation covers the exact ordered plan shown. An ineligible step prevents
the entire plan from starting. After execution begins, independent committed steps
survive interruption. A change to the expected effect or a pending prerequisite stops
the remaining work. Check the existing plan before retrying an interrupted operation.

Reporting through a linked account uses the web reporting calendar. A recorded zero
is a measurement. A missing required period stays missing even when an earlier
measurement exists. A shared overdue issue counts once in a briefing and retains
each visible relationship. The Risk Committee and ICT Committee have separate
entitlements. A request for analysis alone creates no proposals or deliveries.

A CRO may change business access for an eligible account. A Platform Admin
may maintain its identity, suspension, sessions and Admin assignment. A
request combining the two authorities saves nothing. Preview the permitted
subset separately. A delegation cannot expand its own authority or reduce
the approval required for its own work. The native invitation or reset
email goes only to the account address reviewed before confirmation.
A reset email alone leaves the existing link valid.

A Platform Admin may revoke a selected link, add restrictions or disable
the integration. A confirmed policy change ends the current plan. Verify
the resulting setting in the web console. Enabling or broadening access
requires an authorized administrator working directly in RiskHub.

Platform mapping diagnostics cannot resolve an accountability-bearing
orphan. The governance workflow keeps the original owner and edit lock
until required independent approval succeeds. A rejected or stale request
leaves the orphan pending. A confirmed manual scan records one run.

Linked ICT requests use current owner eligibility and the ordinary approval
scenarios. A pending creation has no operational record. A protected edit
leaves the approved record in force until independent approval. The linked
data-quality summary counts only inspectable violations. The web oversight
screen continues to show its global counts and filtered drill-down.

A linked report request gives the requester a personal, single-use link.
RiskHub regenerates the selected CSV under current access when the requester
collects it. External distribution is unavailable. Each person sees only their
own preferences and visible notifications. A change to the unread selection
invalidates a pending bulk action. A manual deadline check uses the normal
reminder permissions, delivery preferences and deduplication rules.

Sending a questionnaire requires review of each recipient and the deadline interval.
A skipped recipient stops the batch before delivery. Reading history does not open a
questionnaire. Only the assigned respondent may take the open or submit action under
the existing workflow. A pending correction leaves official history unchanged.

### 1.1 Role Definitions

| Role | Display Name | Category | Business Data Access | Platform Admin | Risk Hub Config |
|------|--------------|----------|---------------------|----------------|-----------------|
| `ceo` | CEO | C-Suite | ✅ Privileged | ❌ | ❌ |
| `cfo` | CFO | C-Suite | ✅ Privileged | ❌ | ❌ |
| `cro` | CRO | C-Suite | ✅ Privileged | ❌ | ✅ **Only CRO** |
| `ciso` | Chief Information Security Officer | C-Suite | ✅ Threat stewardship and contextual read | ❌ | ❌ |
| `coo` | COO | C-Suite | ❌ | ❌ | ❌ |
| `risk_manager` | Risk Manager | Governance | ✅ Privileged | ❌ | ❌ |
| `compliance` | Compliance | Governance | ✅ Privileged | ❌ | ❌ |
| `legal` | Legal | Governance | ✅ Privileged | ❌ | ❌ |
| `internal_audit` | Internal Audit | Governance | ✅ Privileged | ❌ | ❌ |
| `actuarial` | Actuarial | Governance | ✅ Privileged | ❌ | ❌ |
| `department_head` | Department Head | Department | ❌ Department-scoped | ❌ | ❌ |
| `CONTROL_OWNER` | **Reserved** Control Owner | Department | Reserved for future granular control ownership workflow | ❌ | ❌ |
| `employee` | Employee | Department | ❌ Department-scoped | ❌ | ❌ |
| `admin` | Administrator | System | ❌ **No business data** | ✅ | ❌ |
| `viewer` | Viewer | System | ❌ Read-only | ❌ | ❌ |

> [!NOTE]
> Some deployments do not use a separate `legal` role. `CONTROL_OWNER` is reserved for a future granular control ownership workflow and is not seeded as an active role today. Vendor contract governance permissions are reserved for a future DORA contract-governance workflow.

The CISO role is deliberately narrow: it owns the full Threat lifecycle and Threat-to-Risk links, with read-only context across related ICT registers, reports, the committee view, Departments, and activity history. It has no User/platform administration, approval authority, or write access to non-Threat registers. Because Threat Steward eligibility depends on this canonical role, its permission contract is protected from runtime role editing or deletion. Every new Threat names one active CISO as Threat Steward. CISO deactivation or role loss preserves the former assignment, raises an orphan-governance record, and requires explicit reassignment to another active CISO.

### 1.2 Access Scopes

Each user has an `access_scope` that determines data visibility:

| Scope | Value | Description | Who Has It |
|-------|-------|-------------|-----------|
| **GLOBAL** | `global` | See all departments' data | C-Suite, Governance roles |
| **DEPARTMENT** | `department` | See only own department's data | Department Head, Employee |
| **MANAGER** | `manager` | See data via manager relationship | Delegated employees |

### 1.3 Privileged vs Non-Privileged

```
┌─────────────────────────────────────────────────────────────┐
│                    PRIVILEGED USERS                         │
│  (access_scope = GLOBAL for business-data roles)            │
│                                                             │
│  CEO, CFO, CRO, Risk Manager, Compliance, Legal,           │
│  Internal Audit, Actuarial                                  │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                 NON-PRIVILEGED USERS                        │
│  (access_scope = DEPARTMENT/MANAGER, require approval)      │
│                                                             │
│  Department Head, Employee                                  │
│  (Can request but NOT approve deletions/edits)              │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                     ADMIN (Special)                         │
│         Platform access only - NO business data             │
│         Can manage users, logs, system health               │
└─────────────────────────────────────────────────────────────┘
```

### 1.4 Access Management Write Policy

Access-management read/list behavior and write behavior are intentionally different:

| Surface | Who Can Access | Notes |
|---------|----------------|-------|
| `GET` and `POST /api/v1/admin/ai-integration` | Platform Admin | The operator verifies the private workspace and installs the signed decision for this release. A Platform Admin approves it and can disable all access. Every person links their own account. |
| `GET /api/v1/access/users` | GLOBAL-scope users | Platform-wide list/read endpoint. Platform Admin users are returned only to platform Admin callers; all non-Admin callers receive a business-user-only list. |
| `GET /api/v1/access/users/my-department` | Department Head OR GLOBAL-scope users | Department-scoped list/read endpoint. Platform Admin users are excluded for non-Admin callers even when they share a department. |
| `GET /api/v1/users/{id}/subordinates` | Self-lookup OR GLOBAL scope with `users:write` | Direct-report organization roster. Like Access rosters, only platform Admin callers receive Admin rows. Self-lookup remains available without `users:read`; ordinary direct reports retain cross-department and inactive visibility. This does not restrict the separately permissioned generic directory or assignment lookups. |
| `GET /api/v1/access/roles` | GLOBAL-scope users | Role option endpoint. The `admin` role is returned only to platform Admin callers. |
| `PATCH /api/v1/access/users/{id}` | **Admin or CRO only** | Single transactional save for `/users` access modal. CRO owns business-access fields (`department_id`, `manager_id`, `access_scope`) and non-admin `role_id` assignment for non-Admin users, including department assignment. Admin owns platform identity/lifecycle fields (`name`, `email`, authentication/local-account lifecycle) and Admin-role assignment only. Non-Admin callers cannot target platform Admin users; unavailable Admin targets are concealed with not-found behavior. Validation failures reject the whole patch. |

`PATCH /api/v1/users/{id}` remains platform-Admin-only and applies the same field-level policy as `/access/users`: identity/lifecycle and Admin-role assignment are allowed; department/manager changes and business-role assignments are rejected atomically. The legacy schema does not expose `access_scope`; CRO business changes use `/access/users`. Unchanged role values are permitted, and native credential, SSO field-ownership, self-deactivation, and last-effective-Admin safeguards still apply.

The manager field in an access response follows the same visibility rule as the manager selector. A hidden Admin contributes neither a name nor an ID. The API rejects attempts to assign a hidden manager with the same response as a missing manager. An unrelated edit leaves an omitted manager unchanged.

Access-user responses may include additive `capabilities` metadata (`can_edit_identity`, `can_edit_business_access`, `can_edit_role`, `can_deactivate`, `can_change_active_status`, `can_break_glass_enable`, `can_revoke_sessions`). The frontend should prefer those 7 backend-authoritative flags over local role guesses per ADR-001; when a flag is absent, older local fallback behavior remains acceptable.

Admin session operations use the shared auth-session workflow. `/api/v1/admin/sessions` lists only active users with unrevoked, unexpired refresh-token sessions; inactive or deleted users are excluded from the active-session projection. `/api/v1/admin/sessions/{user_id}/revoke` rejects self-revocation, locks the target user row, revokes active refresh-token rows, bumps the target `token_version` exactly once, and writes the admin activity entry in the same transaction.

Additional identity-governance rule for `microsoft_sso` mode:

- For users with `external_id`, `name` and `email` are Entra-authoritative and cannot be edited locally.
- `entra_business_role`, when configured, is also Entra-authoritative metadata. It is visible to the signed-in user and admin read surfaces, but it must not be used for RiskHub authorization.
- Local `role_id`, `department_id`, `access_scope`, and `manager_id` remain RiskHub-authoritative in this release. CRO may override `department_id` locally even for SSO-linked users.
- If an externally linked user was auto-deprovisioned because the directory account is missing or disabled, normal local re-enable is blocked; operators must use the explicit break-glass flow with expiry and audit.
- Entra ID token verifier instances are cached only across equivalent security settings: tenant, client, discovery URL, clock skew, allowed email domains, and business-role token claim must all match. Discovery and JWKS fetches stay behind the outbound egress guard.

> [!IMPORTANT]
> `admin` is a platform role, not a business-data superuser. Admin capabilities must not be interpreted as unrestricted business access. Direct business `/governance` and `/activity-log` access remains blocked for `admin`, including direct route/API requests.

### Native account recovery

Existing factors can be replaced only after recent password/factor proof and successful
confirmation of a new factor. Ordinary assisted recovery is Admin-only and requires
independent identity verification plus a specific recorded operation. Privileged
accounts use two independent offline approvals under maintenance. Recovery preserves
the existing User, role, scope, business assignments and local suspension. A recovering
account has no ordinary access until approved enrollment completes, regardless of MFA
policy. See [the recovery operating contract](security/identity-recovery.md).

### Native account and password management

Native local-login deployments support `LOCAL_MFA_POLICY=required` (default) and
`optional`. Optional policy allows users and platform administrators to sign in
with a password after completing account setup. Users who enable MFA must still
complete their factor challenge, even when the installation does not require MFA.

Platform administrators create native accounts by name, email, role and organization
assignment through the invitation workflow. The recipient chooses a password using
the setup link. Users can change their own password or recover it through a reset
link; administrators can initiate a reset link. Sensitive changes require the current
password and, for accounts using MFA, their factor. Password changes/reset revoke old
sessions and do not remove a configured factor. These backend contracts are delivered
in #209/#210 and the installer/UI in the subsequent identity groups; native production
admission requires the complete secure profile (ADR-019, #208).

### 1.5 Documentation Library Visibility

Settings and platform documentation use a strict audience split:

| Role | Documentation Audience |
|------|------------------------|
| `admin` | `admin` docs only |
| All non-admin roles (`cro`, `risk_manager`, `department_head`, `employee`, etc.) | `user` docs only |

Rules:
- `GET /api/v1/admin/docs` always returns exactly one audience (`admin` or `user`) per request.
- Payload includes metadata for UI navigation (`audience`, `tags`) so clients can show tag filters.
- Locale lookup uses per-file fallback to English if a localized file is missing.
- User-audience documents are written as task-oriented manuals. The reader hides maintainer-only source references and raw version chips for user manuals, while preserving those metadata fields in the response for validation and admin/operator documentation.
- Admin-audience documents remain operator runbooks and may expose maintainer references where they help platform support or incident handoff.

---

### 1.6 Creation access checks

Risk, Control and KRI creation, and Asset, Process, Threat and Vendor creation
modes, open their forms only after the backend explicitly permits creation.
Creating a Risk, Control or KRI from a Vendor additionally requires the relevant
linked-creation permission for that Vendor. A frontend role does not substitute
for either decision.

A network or server failure while checking access shows a localized inability to
check access with **Retry**. This does not mean permission was denied. The form
stays unavailable while a required check is pending or failed. Retry repeats only
failed checks, prevents overlapping retries, and keeps the intended page and
return context; results from a previous route cannot admit the current form.
For combined checks, denial takes precedence over pending, then failure, and only
all-allowed checks admit the form. Protected forbidden/not-found responses share
one non-leaky denial; existing sign-in/session-loss behavior is preserved. This
presentation and recovery contract does not change backend authorization policy.

## 2. Entity Ownership Rules

### 2.1 Risk

| Field | Type | Description | Who Can Be Owner |
|-------|------|-------------|------------------|
| `owner_id` | FK → User | Risk Owner | Any active user |
| `department_id` | FK → Department | Owning department | Must match department with `is_active=True` |

**Ownership Hierarchy:**
1. **Risk Owner** (`owner_id`) - Primary responsible person
2. **Department** (`department_id`) - Organizational ownership
3. **Department Head** - Fallback approver if no owner

**Who Can Own a Risk:**
- Any user can be assigned as Risk Owner regardless of their department
- The assigned owner is typically someone in the same department, but this is not enforced
- In the Risk form, owner search queries the assignment-specific, actor-scoped lookup with a maximum of 50 candidates per query. Text and role filters only change displayed candidates; they never change the draft owner or department. Refine the name/email query when the result cap is reached.
- Explicit owner selection sets the owner and, when available, that user's department in the visible Department field. Explicit clear removes only the owner. The existing owner remains readable while searching, including in edit mode; failed searches offer Retry without changing the assignment.
- Changing `owner_id` is a **sensitive field change** requiring approval

### 2.2 Control

| Field | Type | Description | Who Can Be Owner |
|-------|------|-------------|------------------|
| `control_owner_id` | FK → User | Control Owner | Any active user |
| `department_id` | FK → Department | Owning department | Any active department |
| `created_by_id` | FK → User | Creator | Automatically set |
| `updated_by_id` | FK → User | Last updater | Automatically set |

**Ownership Hierarchy:**
1. **Control Owner** (`control_owner_id`) - Responsible for control execution
2. **Department** (`department_id`) - Organizational ownership
3. **Risk Owners of Linked Risks** - Fallback approvers

**Who Can Own a Control:**
- Any user can be Control Owner (cross-department assignment allowed)
- Control Owner can edit the control (subject to approval if linked to high-risk)
- Changing `control_owner_id` is a **sensitive field change**

**Canonical Monitoring Status:**
- Controls expose a derived `monitoring_status` for detail views, list filters, stats, and exports.
- Status precedence is: `new` -> `needs_review` -> `failed` -> `passed`.
- Derivation always uses the **latest execution log only**.
- `new`: no execution logs and control age in days is within `control_execution_stale_days`.
- `needs_review`: no execution logs and control age exceeds `control_execution_stale_days`, or latest execution is older than that threshold.
- `failed`: latest execution exists and result is anything other than `passed`.
- `passed`: latest execution result is `passed`.
- Supporting fields include `latest_execution_result`, `latest_executed_at`, `days_since_last_execution`, and `execution_log_count`.
- Thresholds are configuration-backed in Risk Hub global config, not hardcoded in UI code.
- Control detail responses may include additive `capabilities` metadata for execution logging and risk-link management. The frontend should prefer those flags over local permission guesses and refresh after `403` or `409` mutation failures.

### 2.3 Key Risk Indicator (KRI)

| Field | Type | Description | Who Can Be Owner |
|-------|------|-------------|------------------|
| `risk_id` | FK → Risk | **Required** parent risk | Must link to existing Risk |
| `reporting_owner_id` | FK → User | Reporting Owner | Any active user (optional) |

**Ownership Hierarchy:**
1. **Reporting Owner** (`reporting_owner_id`) - Responsible for submitting KRI values
2. **Risk Owner** (of linked risk) - Fallback if no reporting owner
3. **Department** (inherited from linked risk)

**Who Can Own a KRI:**
- Any user can be assigned as Reporting Owner
- If no Reporting Owner, the linked Risk's owner is responsible
- KRIs **inherit department access** from their linked Risk
- KRIs can also be linked to one or more vendors as secondary monitoring context
- Vendor linkage does **not** replace the required `risk_id`; every KRI must still belong to exactly one parent risk
- Vendor-context KRI create uses the same vendor-link authorization boundary as other vendor link mutations: vendor read + KRI/risk read for visibility, vendor write/owner rules for link changes
- Direct KRI create/update accepts the full desired vendor set via `linked_vendor_ids`; client-side follow-up reconciliation is not authoritative
- Direct vendor-context KRI create may also request `ensure_parent_risk_vendor_ids` to create missing vendor-risk links atomically before the KRI is saved
- For a protected Vendor, the KRI is created without that Vendor and the Vendor link is submitted afterward through the governed relationship endpoint. If its parent Risk is not linked, the user may instead request that governed link first; a queued request stops before KRI creation, while a direct result continues the normal create flow. The alternative creates the KRI and requests its Vendor link while leaving the parent Risk unchanged.
- Direct vendor assignment failures roll back the whole KRI create/update request; a protected post-create Vendor-link request is a separate boundary, so the KRI can remain created while its relationship awaits approval or if that link request fails

**Canonical Monitoring Status:**
- KRIs expose a derived `monitoring_status` for detail views, list filters, stats, and exports.
- Status precedence is: `new` -> `not_submitted` -> `breach` -> `warning` -> `optimal`.
- Derivation uses the **latest closed required reporting period**, not any historical submission.
- `new`: no submission history exists and the required period is not overdue.
- `not_submitted`: no submission exists for the required period after its due date.
- `breach`: required-period submission exists and `breach_status != within`.
- `warning`: required-period submission exists, `breach_status == within`, and the value is inside the upper warning margin.
- `optimal`: required-period submission exists, `breach_status == within`, and the value is outside the upper warning margin.
- Supporting fields include `required_due_date`, `days_overdue`, `is_submitted_for_required_period`, and the configured warning margin ratio.
- The upper warning margin is configuration-backed in Risk Hub global config and defaults to 10% of the configured range.
- Period algebra and the reporting grace-window default are governed by [ADR-012](./adr/ADR-012-kri-time-series.md).

**History and Value Governance:**
- KRI list, detail, history, breach, export, and dashboard breach-trend surfaces delegate read access to canonical KRI visibility (`can_read_kri_id`): department access, direct risk ownership, KRI reporting ownership, and linked-control ownership are evaluated by the backend policy layer.
- Explicit KRI department filters remain strict. Ownership and reporting exceptions do not leak rows from a department the caller explicitly cannot access.
- KRI value submission is period-based. Only one value may exist for a given `(kri_id, period_end)`.
- Direct duplicate submissions for an already-recorded period return `409 Conflict`; corrections are the supported way to change an existing period value.
- Non-privileged value submissions queue approval requests and preserve request-time period-window validity using the queued server `recorded_at`. If an approved queued value is stale because that period was recorded while the approval was pending, approval execution auto-rejects without creating a duplicate history row.
- Future `recorded_at` timestamps are rejected for direct privileged value submissions.
- KRI history defaults to recorded-at descending order for API compatibility and also supports period-first sorting; the KRI detail UI requests period-first descending order.
- KRI detail history uses bounded 50-entry pages persisted as `history_page` in the detail URL (page 1 is the default). The displayed range, trend period-end dates, and comparison choices describe only the loaded page. Period labels and trend windows preserve calendar dates independently of the viewer’s timezone. Explicit 403 denial is distinguished from non-leaky 404 unavailability; neither offers retry. Older/newer navigation preserves existing authorization and exact correction identities; failed continuation never labels previous-page rows as the requested page.
- History correction requires `risks:write` plus canonical KRI read access. Reporting-owner status alone grants read/submit authority, not correction authority.
- KRI history responses expose backend capability metadata such as `can_request_correction`; frontend action visibility should consume this metadata when present.
- Current-value correction uses deterministic latest-row selection: `period_end DESC`, then `recorded_at DESC`, then `id DESC`.

### 2.4 Department

| Field | Type | Description |
|-------|------|-------------|
| `manager_id` | FK → User | Department Manager/Head |
| `is_active` | Boolean | Active flag (Departments use `is_active` for deactivation; not the Archivable mixin) |
| `is_system` | Boolean | System departments cannot be deleted |

**Who Can Manage Departments:**
- Only CRO can create/edit/delete departments through Risk Hub configuration
- Admin is platform-only and must not create/edit/delete business departments
- Manager assignment determines fallback approval authority
- Department manager assignment is validated server-side: the manager must exist and be active.
- Department deletion is blocked while the department has active users, risks, controls, KRIs through risks, vendors, or pending orphan records.
- Inactive departments, roles, and risk types cannot be edited until restored.
- Risk Hub role, department, risk type, approval scenario, settings, and questionnaire collection actions are driven by backend `capabilities` metadata. Role permission replacement is all-or-nothing: unknown permission IDs reject the request before existing permissions are removed.

---

## 3. Department Relationships

### 3.1 Entity-Department Mapping

```
┌─────────────────────────────────────────────────────────────┐
│                      DEPARTMENT                             │
│  manager_id → User (Department Head)                        │
└─────────────────────────────────────────────────────────────┘
         │                    │                    │
         ▼                    ▼                    ▼
    ┌─────────┐         ┌──────────┐         ┌─────────┐
    │  USERS  │         │  RISKS   │         │ CONTROLS│
    │ dept_id │         │ dept_id  │         │ dept_id │
    └─────────┘         └──────────┘         └─────────┘
         │                    │
         │                    └──────────────► KRIs (through Risk)
         │
         ├──────────────► ISSUES / VENDORS (department_id)
         └──────────────► PROCESSES / ASSETS (owning_department_id)
```

### 3.2 Department Access Rules

| User Access Scope | Can See Risks | Can See Controls | Can See KRIs |
|-------------------|--------------|------------------|--------------|
| GLOBAL | All departments | All departments | All departments |
| DEPARTMENT | Own department only | Own department only | Own dept's risks' KRIs |
| MANAGER | Via manager's department | Via manager's department | Via manager |

**Special Cases:**
- **Unassigned items** (`department_id = NULL`): Only GLOBAL users can access
- **Cross-department ownership**: See Section 7
- **Department summaries** show each permitted total, including zero. The server sends `null` for a withheld aggregate. The directory shows it as unavailable and keeps the department selectable. Dashboard department choices load only when the overview grants `can_use_department_filter`.
- **Department detail workspace**: exactly ten tabs are exposed: Overview, Risks, Controls, KRIs, Issues, Processes, Assets, Vendors, Users, and Activity. Threats remain global and are not a Department tab.
- **Locked drill-down scope**: the eight entity tabs reuse their canonical top-level register controllers, filters, grouped views, sorting, pagination, capabilities, archive/pending presentation, and filtered export. The Department constraint is merged after user-controlled URL filters and cannot be cleared or replaced.
- **Canonical membership**: Process and Asset membership uses `owning_department_id`; KRI membership uses its Risk's `department_id`; the other entity tabs use their direct canonical Department relationship. An Accountable owner's home Department never changes record membership.
- **Non-leakage**: rows, totals, facets, group counts, linked summaries, and exports are calculated from the same permission-visible, Department-constrained universe. Pending creations remain excluded from operational counts and standard exports.

---

## 4. Permission Matrix

### 4.1 Resource Permissions

| Permission | Description | Typical Roles |
|------------|-------------|---------------|
| `risks:read` | View risks | All (scoped by department) |
| `risks:write` | Create/edit risks and design/create/edit KRIs | CRO, Risk Manager |
| `risks:delete` | Delete risks | CRO, Risk Manager |
| `controls:read` | View controls | All (scoped) |
| `controls:write` | Create/edit controls | CRO, Risk Manager, Compliance, Actuarial, Dept Head |
| `controls:delete` | Delete controls | CRO, Risk Manager |
| `controls:approve` | **Reserved** for future granular control approval workflow | Reserved |
| `controls:execute` | Log control executions | CRO, Risk Manager, Compliance, Internal Audit, Actuarial, Department Head, Employee |
| `kri:submit` | Submit KRI values | CRO, Risk Manager, Department Head, KRI Reporting Owner, Risk Owner fallback |
| Approval queue read (no standalone permission) | Requester, primary approver, matching scenario approver, or `approvals:write` resolver | Identity/scenario scoped |
| `approvals:write` | Approve/reject requests | CRO, Risk Manager |
| `users:read` | View `/users` directory mode and user directory API | Admin, CRO, Risk Manager |
| `users:write` | Create/edit users | Admin only |
| `activity_log:read` | View activity log | CRO, Risk Manager, Department Head |
| `vendors:read` | View vendors (Vendor Risk Management) | Governance + business users (scoped) |
| `vendors:write` | Create/edit vendors | Outsourcing Owners, Risk Manager, Department Head |
| `vendors:delete` | Archive vendors | Privileged users only |
| `vendor_contracts:read` | View ICT Register Contracts and Sub-outsourcing chains inside a Vendor's detail (one governed surface: the fourth-party contract chain, issue #45) | Every vendors:read holder (CRO, Risk Manager, Compliance, Internal Audit, Actuarial, Dept Head, Employee, Viewer) |
| `vendor_contracts:write` | Create/edit/archive/restore ICT Register Contracts and Sub-outsourcing entries | CRO, Risk Manager |
| `processes:read` | View ICT Register processes | Business users within canonical Department scope; assigned Process Owners receive record-specific access |
| `processes:write` | Create/edit ICT Register processes | CRO, Risk Manager; assigned Process Owner and Owning Department Head for that active record |
| `processes:delete` | Archive/restore ICT Register processes | CRO, Risk Manager |
| `assets:read` | View ICT Register assets | Business users within canonical Department scope; either assigned Asset Owner receives record-specific access |
| `assets:write` | Create/edit ICT Register assets | CRO, Risk Manager; either assigned Asset Owner and Owning Department Head for that active record |
| `assets:delete` | Archive/restore ICT Register assets | CRO, Risk Manager |
| `issues:read` | View issues/findings | CRO, Risk Manager, Compliance, Internal Audit, Dept Head (scoped) |
| `issues:write` | Create/edit issues and remediation | CRO, Risk Manager, Dept Head (scoped) |
| `issues:approve` | Approve issue exceptions | CRO, Risk Manager (global approvers) |

> [!NOTE]
> Platform admins are console-only and are explicitly blocked from business Activity Log and Governance surfaces, including direct route/API access.

> [!NOTE]
> Every new active Process requires an active canonical Process Owner and Owning Department. The owner may belong to another Department; owner selection fills only an empty Department and never overwrites a prior choice. Process Owner and Owning Department Head access is record-specific: it grants read/update of that active Process, not archive/restore, general register administration, or access to linked records. User deactivation preserves the prior relationship and creates a pending Governance reassignment instead of silently clearing or replacing it. Controlled Process meaning is stored as locale-independent codes, localized in English/Czech presentation, mapped explicitly at workbook import, and mapped separately to mandated B_06.01 terminology for formal regulatory output.

> [!NOTE]
> Every new Asset requires an active Business Owner, active ICT Owner, and active Owning Department. The two responsibility roles may use the same User and may cross Department boundaries. Business Owner selection fills Department only when empty; ICT Owner never changes it. Either Asset Owner and the Owning Department Head receive record-specific read/update authority, never archive/restore or general Asset-register authority. Deactivating either owner preserves the relationship and creates a role-specific Governance orphan; while either role is pending, ordinary Asset edits and link mutations are locked. Governance selects an active replacement and active Department atomically. Controlled Asset values are locale-independent codes localized in English/Czech; Czech workbook labels are mapped only at the import boundary and rejected on runtime writes.

> [!NOTE]
> Every new Vendor requires an active Outsourcing Owner User and active Department. The owner may belong to any Department and may hold any role; assignment uses purpose-scoped active User and Department lookups rather than the general directory. An assigned Outsourcing Owner without `vendors:read` may list, read, and ordinarily update only that active Vendor. This record-specific exception grants no create, archive/restore, export, derived graph, linked-risk/control/KRI, Contract, Sub-outsourcing, Asset-link, Process-link, or accountability-reassignment authority. Deactivation preserves the former owner relationship, creates a pending Governance orphan, and locks ordinary Vendor and child mutations until an active replacement is assigned atomically with audit evidence. Controlled Vendor values are locale-independent canonical codes, localized in English/Czech presentation, explicitly translated from workbook labels at import, and mapped separately for formal regulatory output; runtime writes do not accept legacy labels as fallback.

Orphaned item governance uses backend workflow helpers:
- Orphan list/detail payloads are scoped from the current target entity department, not only orphan metadata.
- The Governance overview cache preserves actor, effective-permission, scope and filter isolation. Its key also includes the committed resolved-item count and latest resolution timestamp, so another worker’s approval cannot leave the requesting operator viewing a cached pending orphan; equal or out-of-order resolution timestamps still change the count.
- Responses include backend-authoritative `request_reason_required` on every orphan list/detail row without requiring separate read authority for the target resource. It is true when the live accountability policy can govern the reassignment or when an enabled fixed Process, Asset, or Vendor policy protects the target or its complete applicable downstream cascade (Process to Asset/Vendor; Asset to Vendor). Threat reassignment uses the accountability policy only.
- Responses may include additive `capabilities` metadata for resolve/detail visibility and required resolution fields.
- Resolution locks the orphan row and target entity, validates the orphan is still pending, and rejects stale resolutions with conflict semantics instead of overwriting a target that has already been reassigned.
- Resolution revalidates the canonical live policy and derived cascade under its existing locks; the read projection does not replace that authority.
- Admin batch orphan fixes categorically refuse accountability-bearing item types (Asset, Process, Threat, Vendor) in both dry-run and execution modes with an error directing callers to the governed reassignment workflow; only Risk, Control, and KRI orphans are batch-repairable, and those use the same validation and resolution helper as the business Governance endpoint.

> [!NOTE]
> User discovery and user administration are separate contracts. `/api/v1/users/lookup` is the scoped generic picker/search primitive for callers with `users:read`; optional filters never grant access to callers that lack that permission. Narrow business assignments use purpose-scoped lookups instead. `/api/v1/users/lookup/risk-owners` and `/control-owners` require the matching write permission, retain the caller's user visibility scope, exclude inactive and platform-admin identities, and return only assignment fields; the Risk surface also serves KRI reporting-owner assignment. Vendor accountability is intentionally different: `/api/v1/users/lookup/vendor-owners` and `/api/v1/departments/lookup/vendor-owners` are available only to Vendor accountability managers with `vendors:write`, search all active Users and Departments across ordinary scope boundaries, and return only safe assignment metadata. Active record-only Outsourcing Owners cannot enumerate either assignment directory. `/api/v1/users/lookup/threat-stewards` requires `threats:write`, returns only active canonical CISO identities, and intentionally searches across Departments. `/api/v1/users/directory` is the explicit paginated collection for `/users` directory mode and requires `users:read`. Its response also carries `available_roles` facet metadata derived from the caller's visible directory universe so the frontend role filter stays backend-driven. `/api/v1/access/users*` remains the access-management contract for privileged and department-head access views.

> [!NOTE]
> Manual user lifecycle actions are least-privilege operations. Direct user creation (`POST /api/v1/users`) and directory import (`POST /api/v1/directory/users/{oid}/import`) are Admin-only lifecycle actions even when broader read or access-review surfaces are available to other privileged roles.

> [!NOTE]
> Admin lifecycle/detail endpoints stay separate from access-management review endpoints. `GET /api/v1/users/{id}` and `GET /api/v1/users/roles` are Admin-only lifecycle helpers; the active access-management UI reads role options from `GET /api/v1/access/roles` instead.

> [!NOTE]
> Vendor visibility and vendor-linked risk visibility are related but not identical. Canonical `vendors:read` holders receive only linked risks within their own Risk visibility. A record-only Outsourcing Owner without `vendors:read` receives no linked-risk summaries or `By Risk` grouping data at all, even if another role permission would independently expose the Risk; the owner exception exposes the Vendor record, not its linked registers.

> [!NOTE]
> Vendor governance uses a shared backend policy. Unfiltered scoped vendor lists, vendor reports, and dashboard vendor metrics for `vendors:read` holders include vendors in the user's department scope plus directly owned vendors, but unassigned vendors remain global-only. A record-only Outsourcing Owner receives only directly assigned Vendor list/detail/update access and is excluded from reports, dashboard aggregates, linked and child registers, archive/restore, and accountability changes. When a canonical reader supplies an explicit `department_id`, the filter is strict: owner exceptions do not include vendors from another department. Vendor responses include additive `capabilities` metadata; `can_manage_accountability` is true only for broad Vendor writers with canonical Vendor visibility and is false for record-only owners. Asset-Vendor links compose canonical Asset row visibility/update authority with independent Vendor visibility; assigned Asset Owners and active Owning Department Heads may read and mutate their active non-orphan Asset links without broad Asset permissions, while archived visible Vendors remain readable/removable cleanup targets and pending Asset orphans remain readable but immutable. Process-Vendor links compose two independent row policies: the Process end is readable by its assigned Process Owner, its Owning Department Head within canonical Department scope, or globally permitted Process readers; the Vendor end still requires `vendors:read` and canonical Vendor visibility. Process-end lists omit unreadable Vendor counterparts without leaking names, and Vendor-end lists omit unreadable Processes. Creating or removing a Process-Vendor link requires canonical update authority for that active Process (`processes:write`, assigned Process Owner, or Owning Department Head) plus a visible Vendor; a pending Process ownership orphan locks these ordinary mutations until Governance reassignment completes. The frontend prefers backend Vendor row capabilities and per-row removal capabilities, using local checks only as a compatibility fallback when metadata is absent.

> [!NOTE]
> Vendor detail now mirrors the individual risk page interaction model for linked entities. `Link existing` requires canonical `vendors:read` authority, a visible parent Vendor, and the relevant backend link capability/domain read permission. `Add risk` and `Add control` additionally require the corresponding domain write permission (`risks:write` or `controls:write`). The record-only Outsourcing Owner edit exception does not grant any of these linked-record actions. Create-from-vendor uses routed forms and auto-links the new entity back to the originating vendor after save.

> [!NOTE]
> Grouped register views are multi-membership, not exclusive partitions. `By Vendor` on Risks, Controls, Issues, and KRIs must place one record into every readable linked-vendor bucket, while `By Flag` on Vendors must place one vendor into every applicable flag bucket (`DORA relevant`, `Supports core function`, `Significant vendor`). Vendors with none of those flags fall into `Insignificant vendors`.

> [!NOTE]
> Threats are a global CISO-stewarded catalog, but their linked-Risk list context is independently permission-scoped. The shared Threat register searches name, description, typical weaknesses, relevant subject, and Steward; applies AND across filter fields and OR within repeated values; and groups one Threat into every caller-readable linked Risk. Hidden Risk identifiers, labels, facet counts, lookup options, group memberships, and CSV cells are never exposed. Standard Threat export requires both `threats:read` and `reports:read`, reuses the filtered/group-selected list plan, and ignores pagination.

### 4.2 Role-Permission Grid

| Role | Risks / KRI Design | Controls | KRI Values | Approvals | Users | Risk Hub / Departments |
|------|--------------------|----------|------------|-----------|-------|------------------------|
| CRO | Full | Full | Submit | Resolve | Read | Configure + department lifecycle |
| Risk Manager | Full | Full | Submit | Resolve | Read | Read departments |
| Compliance | Read | Read/write/execute | No seeded submit | No | No | Vendor contracts |
| Internal Audit | Read | Read/execute | No seeded submit | No | No | Read departments |
| Actuarial | Read | Read/write/execute | No seeded submit | No | No | No seeded department read |
| Dept Head | Read | Read/write/execute | Submit | No | No | Read departments |
| Employee | Read | Read/execute | No seeded submit | No | No | Read departments |
| Viewer | Read | Read | No seeded submit | No | No | Read departments |
| Admin | No business data | No business data | No | No | Write | Platform only, read departments |

---

## 5. Approval Workflows

### 5.1 Approval Status Flow

```
                    User submits request
                           │
                           ▼
                    ┌─────────────┐
                    │   PENDING   │
                    │ (awaiting   │
                    │  primary)   │
                    └──────┬──────┘
                           │
           ┌───────────────┼───────────────┐
           ▼               ▼               ▼
    ┌─────────────┐ ┌─────────────┐ ┌─────────────┐
    │  CANCELLED  │ │  REJECTED   │ │  Primary    │
    │ (by user)   │ │ (by approver)│ │  Approved   │
    └─────────────┘ └─────────────┘ └──────┬──────┘
                                           │
                           ┌───────────────┴───────────────┐
                           │  requires_privileged = true?  │
                           └───────────────┬───────────────┘
                                   │               │
                               Yes ▼               ▼ No
                    ┌─────────────────────┐ ┌─────────────┐
                    │ PENDING_PRIVILEGED  │ │  APPROVED   │
                    │ (awaiting CRO/RM)   │ │  (action    │
                    └──────────┬──────────┘ │  executed)  │
                               │            └─────────────┘
               ┌───────────────┼───────────────┐
               ▼               ▼               ▼
        ┌─────────────┐ ┌─────────────┐ ┌─────────────┐
        │  CANCELLED  │ │  REJECTED   │ │  APPROVED   │
        │             │ │             │ │  (action    │
        └─────────────┘ └─────────────┘ │  executed)  │
                                        └─────────────┘
```

### 5.2 Tiered Approval Model

| Stage | Approver | Condition |
|-------|----------|-----------|
| **Primary Approval** | Risk Owner or Department Head | Always required for non-privileged users |
| **Privileged Approval** | CRO or Risk Manager | Required if `requires_privileged_approval = true` |

**When is Privileged Approval Required?**
- Risk has `is_priority = true`
- Risk has `net_score >= high_risk_min_net_score` threshold (default: 10)
- Control is linked to any high-risk/priority risk

### 5.3 Who Can Approve What

| Action Type | Primary Approver | Privileged Approver |
|------------|------------------|---------------------|
| **Delete Risk** | Risk Owner → Dept Head | CRO, Risk Manager |
| **Delete Control** | Risk Owner of highest-priority linked risk → Dept Head | CRO, Risk Manager |
| **Edit Risk (sensitive)** | Risk Owner → Dept Head | Required if high-risk |
| **Edit Control (sensitive)** | Risk Owner of linked risk → Dept Head | Required if linked to high-risk |
| **Edit KRI** | Risk Owner of linked risk | Required if linked risk is high-risk |
| **KRI History Correction** | User with `risks:write` and canonical KRI read access | Non-resolver requests require CRO/Risk Manager approval |

KRI edit notes:

- non-privileged KRI edits create approval requests instead of mutating immediately
- vendor-link changes (`linked_vendor_ids`) are stored in the same approval payload and are only applied when that approval is approved
- approval execution locks the approval row, validates stored `old` values against the current target state, and auto-rejects stale edits before mutating the target
- KRI vendor-link staleness is preflighted before ordinary KRI fields are applied, so a rejected stale approval cannot partially mutate a KRI

### 5.4 Self-Approval Prevention

- Users **cannot approve their own requests**
- If the primary approver (owner) is the requester, it escalates to Department Head
- If Department Head is also the requester, it escalates directly to Privileged
- API approval authorization enforces this rule; UI flags mirror backend (`can_approve=false` when requester)

### 5.5 Pending Queue Semantics

- Users with approval-resolution authority (`CRO`, `Risk Manager`) see pending statuses: `PENDING` + `PENDING_PRIVILEGED`.
- Non-privileged users see pending items by combined predicate:
  - own requests with status in `{PENDING, PENDING_PRIVILEGED}`, plus
  - items where they are `primary_approver_id` and status is `PENDING`.
- Approval list/detail payloads include backend-computed row actions:
  - `can_approve`
  - `can_reject`
  Frontend must consume these flags directly rather than inferring from role.

### 5.6 Request Cancellation

| Status | Who Can Cancel | Result |
|--------|---------------|--------|
| `PENDING` | Request creator OR approval-resolution authority | Status → `CANCELLED` |
| `PENDING_PRIVILEGED` | Request creator OR approval-resolution authority | Status → `CANCELLED` |
| `APPROVED` / `REJECTED` / `CANCELLED` | No one | Cannot cancel terminal states |

> [!NOTE]
> Cancellation is logged in the activity log with action `CANCEL`.

### 5.7 Governed Protected Process Mutations

The fixed `protected_process_edit` scenario governs protected Process create,
edit, relationship, and archive proposals under ADR-016:

- A Process is protected when its current **or proposed** derived CIF is Yes.
  With the scenario enabled, an authorized business-data edit requires a
  request reason and creates an immutable versioned proposal instead of
  changing the approved Process.
- Protected creation creates only an approval and immutable proposal. No
  Process row, F-code, operational count, export row, or graph node exists
  until approval inserts the Process and assigns `F<id>`. Because there is no
  operational row, the pending creation has no Process impact lock or base
  governance version; duplicate proposals are serialized by their immutable
  rowless-creation identity.
- A relationship mutation is protected when any impacted Process has current
  derived CIF Yes and locks every impacted Process whose approved relationship
  state or primary designation changes. Ticket #85 governs that Process-side
  operation only. Protected downstream Asset effects, Asset locks, and the
  Composite Process-to-Asset approval are ticket #86. Protected archive
  preserves the active row until approval. Restore remains direct.
- The proposal snapshots approved before-values, proposed after-values,
  derived CIF/class impact, the scenario policy, and the Process governance
  version for each existing impacted Process. A unique active impact lock
  permits only one pending proposal per existing Process and blocks later
  business edits while leaving comments and evidence available; rowless
  creation uses no impact lock.
- Exactly one active Risk Manager or CRO matching the scenario snapshot may
  approve or reject. The requester never qualifies, including when the
  requester is a Risk Manager or CRO. Submission fails closed when no
  independent eligible approver exists, and rejection requires a reason.
- Approval revalidates every stored Process governance version; rowless
  creation instead revalidates its owner, Department, derivation references,
  scenario, and duplicate identity before insert. A stale proposal expires
  without applying any proposed value; a valid approval
  applies the proposal, increments the Process governance version, records
  the governed-mutation audit fact, releases the lock, and enqueues the
  outcome notification in the same transaction boundary.
- Governed relationship domain audit facts use safe business labels/types, not
  numeric target IDs. A primary-Process swap also records the resolver-attributed
  demotion and demoted Process version change in that transaction.
- Process lifecycle and pending-change state are separate. Permission-scoped
  before/after and derived-impact data may appear in Process detail,
  Approvals, and My Requests, while approved Process values remain effective.
- Disabling the scenario permits an otherwise authorized mutation to use the
  ordinary direct lifecycle. It does not weaken Process authorization
  or validation. The workflow has no SLA, reminder, overdue state, timer,
  automatic decision, or escalation.

### 5.8 Governed Protected Asset Mutations

The fixed `protected_asset_edit` scenario protects an Asset when its current or
proposed CIF is Yes, or its current or proposed resulting criticality is
Critical. Protected create, edit, Asset/Process/Vendor link, and archive
requests require a reason and independent active Risk Manager/CRO approval;
the requester cannot approve. Creation remains rowless, while existing-Asset
proposals lock every affected Asset and preserve approved values and links.
Submission acquires those Asset locks in stable identifier order before it
derives or stores the proposal, so a concurrent direct mutation cannot race
the pending-change visibility check.

Process-to-Asset changes produce one Composite proposal whenever either the
Process or downstream Asset consequence is protected. Approval locks and
rederives the complete Process-to-Asset graph, rejects stale versions, and
applies every relationship and derived consequence atomically or none. Reject,
cancel, and stale expiry preserve operational truth and release all locks.
Malformed Asset proposal envelopes and proposals whose fixed scenario is
missing, disabled, or no longer authorizes their snapshotted approver roles are
bounded-expired by an independent active Risk Manager/CRO resolver. That
recovery path never grants ordinary Asset readers approval authority.
Restore remains direct. The Settings API exposes the threshold, covered actions,
and disabled self-approval as a fixed read-only policy definition.

Queued Asset edits and archives retain every captured downstream Vendor tier
snapshot, base version and impact lock even when Vendor approval is disabled.
Only actual enabled approval triggers determine resolver policy. Approval applies
the Asset and captured Vendor version advances atomically; incomplete legacy
cascade envelopes expire without changing business state.

All proposal JSON is bounded and total-validated before actor identifiers are
collected or any actor/resource row is locked. Deep, oversized, wrong-shaped,
or non-string approver-role data therefore cannot select lock targets or cause
a resolution error.

Pending Asset detail is confidential to the requester and a currently eligible
resolver. Other Asset readers receive a redacted pending-change payload for the
generic banner: only its safe pending status, timestamp, and generic label are
meaningful; reason, requester, snapshots, relationship, impacts, and diff/cancel
capabilities are empty or false. The approval detail API remains unavailable to
those readers. Authorized detail uses typed, localized-safe mutation,
relationship, affected-resource, and derived-impact fields and never exposes
raw database identifiers as display fallbacks.

Asset relationship and archive submission services acquire their own sorted
Asset row locks before pending checks, impact derivation, or base-version
capture. Governed approval notifications use correlated SQL visibility for the
linked Asset approval and requester/live resolver rather than materializing a
platform-wide Asset proposal or identifier set.

### 5.9 Governed Protected Vendor Mutations

The fixed `protected_vendor_edit` scenario protects a Vendor when its current
or proposed derived tier is **Critical** or **Significant**. Protected Vendor
create/edit/archive, Contract and Sub-outsourcing create/edit/archive, and
Vendor-managed Risk/Control/KRI link add/remove requests require
a non-blank reason and independent active Risk Manager/CRO approval. The
requester cannot approve.

Creation remains rowless. Existing Vendor proposals preserve approved Vendor,
child, and link truth and hold one active impact lock per affected Vendor.
Process/Asset changes whose derivation affects a protected Vendor create one
Composite proposal with Process, Asset, and Vendor snapshots and deterministic
locks. Approval revalidates scenario authority, resource versions, referenced
rows, and the complete derived graph, then applies all effects atomically or
expires without mutation. Reject/cancel also preserve approved truth and
release locks. Asset-to-Vendor and Process-to-Vendor mutations preserve their
Asset/Process composite identities; there are no parallel direct
`vendor.link.asset.*` or `vendor.link.process.*` proposal kinds. Restore remains
direct.

Vendor detail exposes a pending banner. Only the requester and a currently
eligible resolver may see the safe before/after, tier impact, affected business
labels, requester, reason, or cancel action; other authorized Vendor readers
receive the redacted banner. A pending proposal blocks overlapping Vendor,
child, and link business mutations. The same safe proposal is available in
Approvals and My Requests, and notification preferences suppress delivery only,
not queue visibility or approval state.

---

### 5.10 Governed Accountability Reassignments

The fixed `accountability_reassignment` scenario applies whenever an authorized
edit actually changes a Process Owner/Owning Department, Asset Business
Owner/ICT Owner/Owning Department, Vendor Outsourcing Owner, or Threat Steward.
The requester must give a reason. RiskHub creates one immutable pending
proposal, keeps approved accountability unchanged, and exposes the request in
My Requests. A configured Risk Manager or CRO other than the requester must
approve or reject it.

Approval applies the full delta atomically. Cancellation, rejection, stale
expiry, and failed revalidation preserve the prior approved values. Orphan
reassignment follows the same rule: the Governance row and business-edit lock
remain until approval succeeds. Disabling the scenario permits the typed direct
response but does not weaken RBAC or resource validation. CISO can request and
read its own Threat-stewardship proposals, but receives no approval-resolution
authority from that role.

## 6. Sensitive Field Rules

### 6.1 Sensitive Fields by Entity

| Entity | Sensitive Fields | Approval Trigger |
|--------|------------------|------------------|
| **Risk** | `owner_id`, `department_id`, `category`, `is_priority` | Any change requires approval |
| **Control** | `control_owner_id`, `department_id` | Any change requires approval |
| **KRI** | (none - inherits from linked Risk) | Value changes may require approval; vendor-link changes are included in the KRI edit approval payload for non-privileged users |

### 6.1.1 Ordinary Risk-Owner Updates

The assigned Risk owner may update that Risk without `risks:write`; other callers
need write permission and applicable scope. Existing archive and pending-deletion
locks still apply. For a nonpriority Risk, changing probability/impact (including a
score decrease), `active`/`emerging` status, or acceptance approver/justification/date
alone is an ordinary direct edit. A high net score alone does not trigger a
Risk-edit approval: it determines privileged escalation only once an existing
sensitive-field or priority-edit trigger has created an approval requirement.

Acceptance fields record business metadata; they do not prove an approval or
transition the Risk into an accepted state. The API accepts only `active` and
`emerging` status, so `status=accepted` returns 422 without changing the Risk.
These are the existing business rules, retained after the October 2026 audit;
this clarification adds no new governance requirement.

### 6.2 Priority Risk Edit Rule

> [!IMPORTANT]
> **Any edit on a priority risk (`is_priority = true`) requires approval from Risk Manager or CRO.**

This applies to **ALL fields**, not just sensitive ones:

| User Type | Editing Priority Risk | Result |
|-----------|----------------------|--------|
| CRO / Risk Manager | Any field | ✅ Immediate update |
| Department Head | Any field | ⏳ Creates approval request |
| Employee | Any field | ⏳ Creates approval request |
| Risk Owner (non-privileged) | Any field | ⏳ Creates approval request |

### 6.3 Approval Scenario Policy

Approval scenarios configured in Risk Hub are live runtime policy for newly created approval-backed mutations:

- `requires_approval=false` lets the authorized original mutation apply directly when the endpoint can safely apply the change without an approval record.
- `approver_roles` is snapshotted onto the approval request and controls who can approve or reject that request. Existing legacy approval requests without a scenario snapshot keep the historical approval-resolution fallback.
- Seeded scenario keys cover risk/control/KRI deletes, priority risk edits, control edits, KRI value submissions, KRI edits, and KRI history corrections.

### 6.4 Special Cases

**is_priority Field (Risk):**
- `true → false` (downgrade): **REQUIRES approval** (removing from priority watch)
- `false → true` (upgrade): NO approval needed (adding to priority is always allowed)

**Clearing to NULL:**
- `owner_id: 5 → null`: **REQUIRES approval** (removing owner)
- This prevents accidental orphaning of entities

---

## 7. Cross-Department Access

### 7.1 Ownership-Based Access

Non-privileged users can access resources **outside their department** if they are:

| Role | Can Access |
|------|-----------|
| **Risk Owner** | The risk they own, regardless of department |
| **Control Owner** | The control they own + linked-risk workflows for that control, subject to endpoint permission checks |
| **KRI Reporting Owner** | The KRI they own + its linked risk, including related linked-control workflows when endpoint permission checks pass |

> [!NOTE]
> Ownership helpers establish cross-department scope. They are not a substitute for normal write permissions. Mutation endpoints still enforce the resource write permission and any target-side access checks required by the workflow.

### 7.2 Access Inheritance

```
┌─────────────────────────────────────────────────────────────┐
│   KRI Reporting Owner (Dept A)                              │
│                    │                                        │
│                    ▼                                        │
│   Can view KRI → Can view linked Risk (even if Dept B)      │
│                → Can view Risk's linked Controls            │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│   Control Owner (Dept A)                                    │
│                    │                                        │
│                    ▼                                        │
│   Can edit Control → Can view linked Risks (even if Dept B) │
│                    → Can view Risk's linked Controls        │
└─────────────────────────────────────────────────────────────┘
```

### 7.3 Risk-Control Linking Access

| Endpoint | Access Rule | Approval Required? |
|----------|-------------|--------------------|
| `GET /risks/{id}/controls` | Ownership OR department | No (read-only) |
| `POST /risks/{id}/controls` | `risks:write` + risk access (ownership OR department) + canonical `controls:read` and control scope | No |
| `DELETE /risks/{id}/controls/{id}` | `risks:write` + risk access (ownership OR department) + canonical `controls:read` and control scope | No |
| `POST /controls/{id}/risks` | `controls:write` + control access (ownership OR department) + canonical `risks:read` and risk scope | No |
| `DELETE /controls/{id}/risks/{id}` | `controls:write` + control access (ownership OR department) + canonical `risks:read` and risk scope | No |

> [!NOTE]
> Linking/unlinking controls is **not subject to approval** because:
> - User must already have write permission
> - It's metadata management, not entity modification
> - Both entities must be accessible to the user
> - Ownership on one side does not grant arbitrary cross-department linking; the other side must still be in scope by department or its own ownership rule
> - The managing entity is authorized before the target or link is looked up. An unreadable target is indistinguishable from a missing target (`Risk not found` or `Control not found`), and a missing link is disclosed only after both entity checks pass.

---

## 8. Quick Reference Tables

### 8.1 Who Can Create Entities

| Entity | Who Can Create | Default Department |
|--------|----------------|-------------------|
| Risk | Users with `risks:write` | Creator's department |
| Control | Users with `controls:write` | Creator's department |
| KRI | Users with `risks:write` | Inherits from linked Risk |

### 8.2 Who Can Delete (Archive) Entities

| Entity | Archive Permission | Immediate Archive | Requires Approval |
|--------|---------------------|-------------------|-------------------|
| Risk | `risks:delete` | Users with approval-resolution authority | Non-resolvers: creates ApprovalRequest |
| Control | `controls:delete` | Users with approval-resolution authority | Non-resolvers: creates ApprovalRequest |
| KRI | `risks:delete` | Users with approval-resolution authority | Non-resolvers: creates ApprovalRequest |
| Vendor | `vendors:delete` | Direct only when unprotected or the fixed scenario is disabled | Yes when current tier is Critical/Significant |
| Vendor SLA | `vendors:delete` | Immediate | No |

> [!NOTE]
> Deletion is implemented as **archive** semantics to preserve audit trails per ADR-005.
> - Risks: `status = 'archived'`
> - Controls: `status = 'archived'`
> - KRIs: `is_archived = true`, `archived_at`, `archived_by_id`
> - Vendors: archive truth is `is_archived=true`; `Vendor.status` was removed in the forward-only migration `k6l7m8n9o0p1`.
> - Vendor SLAs: `is_archived = true`, `archived_at`, `archived_by_id`
> - Non-privileged risk deletions use the shared **high-risk** escalation rule: `is_priority = true` or `net_score >= high_risk_min_net_score` requires privileged follow-up after primary approval.
> - Vendor archive truth: is_archived=true. Restore is the only lifecycle mutation allowed while archived; edit, link/unlink, and issue vendor-context/link mutations reject with conflict semantics.

### 8.3 Archived Visibility Defaults and Restore

| Surface | Default Behavior | Opt-in Behavior |
|--------|-------------------|-----------------|
| Risks list/search | Archived hidden | `include_archived=true` includes archived risks |
| Controls list/search | Archived hidden | `include_archived=true` includes archived controls |
| KRIs list/detail/history | Archived hidden | `include_archived=true` allows archived KRIs within read scope |
| Vendors list/search | Archived hidden | `include_archived=true` includes `is_archived` rows |
| Vendor SLA list | Archived hidden | `include_archived=true` includes archived SLAs |

| Restore Endpoint | Required Permission | Restore State |
|------------------|---------------------|---------------|
| `POST /api/v1/risks/{id}/restore` | `risks:delete` | `status='active'` |
| `POST /api/v1/controls/{id}/restore` | `controls:delete` | `status='active'` |
| `POST /api/v1/kris/{id}/restore` | `risks:delete` | `is_archived=false`, clear archive metadata |
| `POST /api/v1/vendors/{id}/restore` | `vendors:delete` | `is_archived=false`, clear archive metadata (`status='active'` alias appears only in tabular CSV exports synthesized at `backend/app/services/_reporting/exports/`, not in REST responses) |
| `POST /api/v1/vendor-slas/{id}/restore` | `vendors:delete` | `is_archived=false`, clear archive metadata |

KRI detail restore uses backend `can_restore` metadata and allows one in-flight action. A successful response supplies the authoritative restored KRI and current capabilities directly; a later history read failure is a separate warning and does not reverse the restore. Definite request rejections remain adjacent to the action. Network/timeout errors, malformed success responses, and server errors are uncertain outcomes: users must refresh the record through its actor/record-owned detail query before another restore is offered. Denials require a fresh authorized read rather than reuse of cached eligibility. Delayed results are discarded after record navigation or a session/principal change; pending, error, and success feedback is localized and announced.

### 8.4 Approval Action Decision Tree

```
User requests action (DELETE or EDIT sensitive field)
                │
                ▼
┌───────────────────────────────────────┐
│ Does user have approval-resolution    │
│ authority?                            │
└───────────────────┬───────────────────┘
                    │
        Yes ───────►│◄──────── No
        │                      │
        ▼                      ▼
    IMMEDIATE           CREATE APPROVAL
    EXECUTION           REQUEST
        │                      │
        │                      ▼
        │           ┌─────────────────────────┐
        │           │ Set primary_approver_id │
        │           │ (Risk Owner or Dept Head)│
        │           └────────────┬────────────┘
        │                        │
        │                        ▼
        │           ┌─────────────────────────┐
        │           │ Is risk high-priority?  │
        │           │ (is_priority OR         │
        │           │  net_score >= threshold)│
        │           └────────────┬────────────┘
        │                        │
        │            Yes ────────┴──────── No
        │            │                     │
        │            ▼                     ▼
        │   requires_privileged    requires_privileged
        │         = TRUE                 = FALSE
        │            │                     │
        │            └──────────┬──────────┘
        │                       │
        └───────────────────────┴─────► DONE
```

### 8.5 KRI Value Submission Flow

| Submitter | Action | Approval Required |
|-----------|--------|-------------------|
| KRI Reporting Owner | Submit value | Always creates approval; high-priority linked risks also require privileged follow-up |
| Risk Owner (fallback) | Submit value | Always creates approval; high-priority linked risks also require privileged follow-up |
| Approval resolver (CRO/Risk Manager) | Submit value | Never (immediate) |

Additional KRI value rules:
- Reporting period selection uses the backend KRI history clock and the latest closed required period.
- Direct privileged writes are locked on the parent KRI before creating history.
- KRI collection `can_create` is true only when the caller has `risks:write` and at least one non-archived parent risk accepted by the KRI create endpoint.
- Duplicate period writes return `409`; duplicate/stale approved submissions are auto-rejected during approval execution.

### 8.6 Control Execution Logging

| Logger | Permission Required | Department Scope |
|--------|---------------------|------------------|
| Control Owner | `controls:execute` | Can log own controls (cross-dept) |
| Department Member | `controls:execute` | Department controls only |
| GLOBAL user with `controls:execute` | `controls:execute` | All controls |

Default seeded roles with `controls:execute`: `cro`, `risk_manager`, `compliance`, `internal_audit`, `actuarial`, `department_head`, `employee`.
The canonical RBAC seed contract and the idempotent permission-convergence script must stay aligned on that same role set.

Execution creation is locked on the parent control row. Only active and draft controls are executable; inactive and archived controls reject new execution logs with `409 Conflict`. Both `/api/v1/executions` and `/api/v1/controls/{id}/executions` use the same next-scheduled calculation and the same department-or-control-owner access policy. Generic and control-scoped execution history is ordered by `executed_at DESC, id DESC`, and generic execution list/detail/create responses filter linked risk names through canonical risk visibility before serialization.

### 8.7 Notification Types (Stable Keys)

Notification types are stable string keys shared across backend model, backend API schemas, and frontend TypeScript unions.

**Core types:**
- Approval workflow: `approval_pending`, `approval_resolved`, `approval_cancelled`
- Governed mutation delivery preferences: `governed_approval_action_required`, `governed_approval_request_updates`
- KRI deadlines/breaches: `kri_due_soon`, `kri_due_tomorrow`, `kri_overdue`, `kri_near_breach`, `kri_breach_detected`
- Questionnaires: `questionnaire_sent`, `questionnaire_due_soon`, `questionnaire_overdue`, `questionnaire_submitted`, `questionnaire_clarification_requested`
- Issues: `issue_assigned`, `issue_due_soon`, `issue_overdue`, `issue_exception_requested`, `issue_exception_approved`

---

## 9. Activity Logging & Audit Trail

### 9.1 Entity-Level Logging

All significant actions are logged to the `activity_logs` table for audit compliance:

| Entity Type | Actions Logged |
|-------------|----------------|
| RISK | CREATE, UPDATE, ARCHIVE |
| CONTROL | CREATE, UPDATE, ARCHIVE |
| KRI | CREATE, UPDATE, ARCHIVE |
| KRI_VALUE | CREATE (value submission), UPDATE (value correction) |
| APPROVAL | CREATE, APPROVE, REJECT, CANCEL |
| VENDOR | CREATE, UPDATE, ARCHIVE |
| VENDOR_ASSESSMENT | **Reserved** for future vendor extended domains |
| VENDOR_INCIDENT | **Reserved** for future vendor extended domains |
| VENDOR_SLA | **Reserved** for future vendor extended domains |
| VENDOR_REMEDIATION | **Reserved** for future vendor extended domains |
| ISSUE | CREATE, UPDATE, STATUS_CHANGE |
| ISSUE_REMEDIATION | CREATE, UPDATE, STATUS_CHANGE |
| ISSUE_EXCEPTION | CREATE, UPDATE, APPROVE, STATUS_CHANGE |

### 9.2 Change Tracking

For UPDATE actions, the `changes` column stores a JSON object:
```json
{
  "field_name": {"old": "previous_value", "new": "new_value"},
  "another_field": {"old": 5, "new": 10}
}
```

> [!IMPORTANT]
> Date/datetime values are serialized to ISO format strings. Enum values are stored as their `.value`.

### 9.3 Approval Execution Logging

When an approval is executed:
- The APPROVAL entity logs `APPROVE` or `REJECT`
- The underlying entity (RISK/CONTROL/KRI) logs the actual change (ARCHIVE or UPDATE)
- All entity-level logs include a description like "Archived via approval #123"

---

## 10. Reporting Exports

### 10.1 Unified Export Endpoints

RiskHub provides unified list export endpoints for:
- Risks: `/api/v1/reports/risks/export`
- Controls: `/api/v1/reports/controls/export`
- KRIs: `/api/v1/reports/kris/export`
- Vendors: `/api/v1/reports/vendors/export`
- Issues: `/api/v1/reports/issues/export`

Shared query contract:
- `format` = `csv` (`xlsx` returns `410 excel_export_removed`)
- `as_of_date` = `YYYY-MM-DD` (optional; defaults to current date)
- Issues export supports additional filters:
  - `status`
  - `severity`
  - `owner_user_id`
  - `department_id`
  - `overdue_only`
- Issues export includes canonical source metadata (`source_type`, `source_id`) plus human-readable source display/source-link labels. Existing linked entity IDs and names remain present for traceability.

### 10.2 UI Export Contract

List pages (Risks, Controls, KRIs, Vendors) use:
- One **Export** button per page
- Modal selection of as-of date (CSV export only)
- Page filter-aware exports (status/search/type where relevant)

### 10.3 Access Scope Enforcement

Exported data is always scoped to what the requesting user can access under RBAC:
- Department-scoped users only receive in-scope entities
- Privileged/global users can export across departments
- Ownership/reporting-owner exceptions follow the same logic as list/detail views
- Controls as-of CSV exports expose linked Risk metadata and counts only for Risks the caller can read independently. The first readable linked Risk supplies the displayed name/code; no readable links means blank Risk fields and a zero count without removing the visible Control. Search uses the same redacted context, and historical replay cannot restore hidden linked-Risk metadata.
- Risks, Controls, KRIs, and Vendors unified exports apply scope after as-of replay and row rehydration. The final row state, not the row selected before replay, is authoritative.
- KRI report exports use the canonical population row rules for effective lifecycle, overdue and due-soon. As-of KRI replay selects the historical parent Risk before parent replay/classification; currently forbidden, missing, post-cutoff-created or explicitly unavailable parent facts omit the row. Derived parent labels are rebound before search/output, so KRI audit fields cannot restore hidden Risk context. Explicitly redacted or malformed lifecycle/period facts do not become live or never-reported values. Existing period-end-based KRI value-history selection remains unchanged; absent audit evidence does not establish a complete historical reconstruction. Persisted quarterly snapshots and their v1/v2 definitions are not rewritten.
- Issues exports are fetch-time scoped and do not use as-of replay; their row scope is enforced at fetch time plus explicit issue filters.
- An Issue export `as_of_date` is an evaluation date for age and overdue calculations over current Issue rows. The export records both the evaluation date and its independent generation time and makes no historical-reconstruction promise. A zero-row result contains one explicitly typed `Export Metadata` record with that context and blank Issue identity fields.
- When a caller supplies an explicit `department_id`, that filter is strict after replay for risks, controls, KRIs, and vendors. Ownership/reporting exceptions do not override an explicit department filter.
- Without an explicit `department_id`, scoped exports preserve actor-visible rows, including direct risk/control/vendor ownership, KRI reporting-owner risk visibility, and linked-control owner risk visibility.
- Legacy/peripheral report exports use the same department-validation context: summary exports count actor-visible risks and controls, issue exports reject out-of-scope explicit departments, and audit-trail exports include visible control executions while filtering linked risk labels through canonical risk visibility.

### 10.4 Dashboard Visibility

- The Dashboard summary CSV action belongs only to Overview and requires its backend `can_export_or_report` capability. Committee views never fetch Overview merely to enable an export. Activation captures normalized Overview filters (department, Risk Level, Control Status, Control Form); delayed completion and Retry retain that context across filter or tab changes. Failure recovery appears only in Overview while export remains permitted. The canonical actor-scoped read model and independent export generation time are unchanged.

- Unfiltered dashboard summaries, risk distributions, risk drilldowns, risk trends, KRI breach trends, control trends, and vendor metrics aggregate rows visible to the actor rather than department rows alone.
- Dashboard explicit `department_id` filters remain strict. Ownership/reporting exceptions do not include rows outside the requested department.
- Department filter UI is backend-capability driven through `DashboardOverviewCapabilities.can_use_department_filter`.
- Dashboard tabs are URL-addressable via `?view=`: `/` is the overview default (no parameter), `/?view=risk-committee` selects the Risk Committee view, and `/?view=ict-committee` selects the ICT Risk Committee view. Committee-tab visibility is capability-driven — the Risk Committee tab requires committee access and the ICT Committee tab requires `ict_committee:read` — and both committee tabs render independently of the overview fetch.
- An unauthorized or unrecognized `?view=` is normalized to the overview default: `DashboardPage` strips the `view` query parameter via `setSearchParams(next, { replace: true })`, so the URL becomes `/`, the overview renders, and no committee data is fetched. Authorized committee views are never stripped, so browser back/forward keeps working.
- The DORA ICT Register export is discoverable from the ICT Register readiness screens (the Data Quality page and the ICT Risk Committee view) through a link gated on the `can_download_dora_register` capability read from `GET /api/v1/vendor-reports/capabilities`; the link fails closed when the capability is absent. The export itself remains on the Vendor Reports page (`/vendor-reports`).
- `GET /api/v1/ict-register/dq` retains all 52 global check summaries but returns at most 10 viewer-visible preview rows per check, with `visible_count` and `violating_rows_truncated`. `GET /api/v1/ict-register/dq/{check_id}/violations` provides viewer-scoped pages (`limit` 1–100). Both reuse a 15-second, revision-keyed single-flight cache of the unfiltered global evaluation; canonical visibility is applied only after cache retrieval. The endpoint family is rate-limited to 30 requests per minute per authenticated principal/IP.

### 10.5 Archived/Inactive Semantics

- Risks/Controls: archived items included when status filter is `archived`
- KRIs: archived items included when status filter is `archived`
- Vendors: archived semantics use `is_archived`

### 10.6 Monitoring Status in Exports

- Controls export accepts `monitoring_status` and includes:
  - `Monitoring Status`
  - `Latest Execution Result`
  - `Latest Executed At`
  - `Days Since Last Execution`
- KRIs export accepts `monitoring_status` and includes:
  - `Monitoring Status`
  - `Required Due Date`
  - `Days Overdue`
- Export filtering uses the same canonical backend-derived monitoring status model as list/detail views.

### 10.7 Specialized CSV Exports

Specialized report exports are CSV:
- `/api/v1/reports/summary/export?format=csv`
- `/api/v1/reports/audit-trail/export?format=csv`
- `/api/v1/vendor-reports/annual?format=csv`
- `/api/v1/vendor-reports/dora-register?format=csv`

Vendor annual and DORA report endpoints also accept optional `department_id`. Without an explicit department filter, reports include every active vendor visible to the actor, including direct cross-department outsourcing-owner exceptions. With an explicit `department_id`, the filter is strict: a department outside the caller's scope is rejected and directly owned vendors in other departments are not included in the selected department's evidence export. The Vendor Reports UI reads backend report capabilities before showing downloads or department filters.

Legacy Excel endpoints return `410` with replacement metadata.

---

## 11. Issue Lifecycle

### 11.1 Core Workflow States

Issue status transitions:
- `open` -> `triaged` -> `in_progress` -> `ready_for_validation` -> `closed`

Remediation status transitions:
- `draft` -> `active` -> `blocked` -> `completed`

Exception status transitions:
- `requested` -> `approved` -> `revoked|expired`

Invalid transitions return `409` from backend workflow endpoints.

Remediation completion invariant:
- A remediation is complete only when `status=completed`, `progress_percent=100`, and `completed_at` is present or normalized by the workflow action.
- `remediation_status=completed` normalizes progress to `100` and sets `completed_at` if missing.
- `progress_percent=100` normalizes status to `completed` and sets `completed_at` if missing.
- Contradictory payloads return `409 Conflict`, including `progress_percent=100` with `active|blocked`, or `remediation_status=completed` with explicit progress below `100`.
- If a `ready_for_validation` issue is updated below complete progress, it moves back to `in_progress`; existing `completed_at` is preserved.

Workflow mutation contract:
- `PATCH /api/v1/issues/{id}` does **not** allow `status` updates.
- Closed issues reject generic field updates, relationship creation, and relationship deletion with stable `409 Conflict` details before generic field checks, linked-target resolution, or link lookup. Rejected operations preserve both Issue/link state and audit history.
- Status changes are allowed only through workflow endpoints:
  - `POST /api/v1/issues/{id}/assign`
  - `POST /api/v1/issues/{id}/start-remediation`
  - `POST /api/v1/issues/{id}/update-progress`
  - `POST /api/v1/issues/{id}/close`
  - `POST /api/v1/issues/{id}/revoke-exception` (exception lifecycle)
- The closed-state guard is scoped to the generic PATCH/link/unlink interfaces. Deliberate workflow operations retain their existing closed-Issue semantics, including exception revocation.

### 11.2 Scope and Non-Leaky Access

- Issue reads are backend-scoped by department visibility plus ownership exception paths, including issues linked directly to KRIs where the actor is the KRI reporting owner. The direct KRI reporting-owner issue path is read-only; issue mutations still require department, issue-owner, risk-owner, or control-owner scope in addition to `issues:write`.
- Out-of-scope issue reads return `404` (not `403`) to prevent resource leakage.
- Backend remains source of truth for authorization; frontend only mirrors gating.
- Owner assignment (`create`, `patch owner_user_id`, `assign`) is allowed only when owner has global scope or belongs to the issue department.
- Department reassignment is blocked when existing links would become cross-department inconsistent.

### 11.3 Deadline and Exception Semantics

- Due-soon and overdue notifications are generated by scheduled deadline checks.
- KRI reporting reminders dedupe by KRI, notification type, and reporting period text, so a reminder from an earlier period does not suppress a later period inside the lookback window.
- KRI breach reminders dedupe by the current breach direction/threshold message, so a materially different breach state can notify even when an older breach notification exists.
- High-severity overdue issues generate escalation notifications.
- Approved exceptions suppress issue overdue/open dashboard counting while active.
- Requesting a new issue exception is rejected while an approved, unexpired exception is already active for the issue.
- Expired exceptions are auto-marked `expired`; closed issues can be re-opened when remediation is incomplete.
- Expired exceptions do not reopen closed issues whose remediation is complete under the shared completion invariant.
- Explicit exception revocation is available via `POST /api/v1/issues/{id}/revoke-exception`.
- Revocation transitions exception state `approved -> revoked`.
- Revoking an exception re-opens a closed issue to `in_progress` when remediation is not complete.
- Assignment and exception-approved notifications are emitted only to recipients that can read the issue.

### 11.4 Issue Dashboard Metrics

Issue dashboard endpoints:
- `/api/v1/dashboard/issues-summary`
- `/api/v1/dashboard/issues-aging`
- `/api/v1/dashboard/issues-by-severity`

Metric rules:
- Open issues exclude `closed` and active approved exceptions.
- Overdue issues require `due_at < now` and open/not-suppressed.
- Severity breakdown counts open/not-suppressed issues.

### 11.5 Contextual Issue Intake

Contextual creation endpoint:
- `POST /api/v1/issues/contextual`

Supported contextual source entities:
- `risk`
- `control`
- `execution`
- `kri`
- `vendor`

Contextual behavior:
- Backend resolves issue department from linked source entity.
- `execution` creates `source_type=control_execution`, `source_id=<execution id>`, and an `IssueLink.execution_id`.
- `kri` creates `source_type=kri_breach`, `source_id=<kri id>`, and an `IssueLink.kri_id`.
- `risk`, `control`, and `vendor` contextual issues use `IssueLink` for the concrete entity and do not store misleading concrete source IDs.
- Raw issue create/update accepts non-manual source metadata only when the source is visible and can be backed by the matching issue link. `manual` and `audit` issues cannot carry arbitrary `source_id` values.
- Issue list/detail responses expose `source_display` and `source_link` from the explicit `IssueLink.is_source_link` provenance marker. For manual contextual risk/control/vendor issues, the contextual link is marked as the source while `source_type` remains `manual`; ordinary links added later to manually created issues are not source links.
- The current source link cannot be deleted until source metadata is changed or cleared; older source links and ordinary manual links remain contextual traceability and can be unlinked.
- Linked risk/control filters include derived contexts. A risk filter matches direct risk links, KRI parent risks, control-linked risks, and execution parent control risks. A control filter matches direct control links and execution parent controls. Unreadable linked filter targets return an empty result set rather than leaking existence.
- Vendor links support direct `vendor_id` in `IssueLink`.
- Inactive vendors cannot be used as contextual issue sources or added as issue vendor links (inactive ≡ archived per §10.5; status column is dropped); callers must restore the vendor first.
- Vendor department fallback:
  - if `vendor.department_id` is null, fallback uses vendor owner department.
  - if both are unresolved, contextual create fails with `409` and explicit validation detail.
- A `risk`, `control`, `execution` or `kri` source without a department cannot back a department-scoped Issue: contextual create fails with `409` and error code `issue_source_department_missing`, which the quick-create dialog shows as a translated message.
- Out-of-scope or missing contextual entities return non-leaky `404`.

UI entry points:
- Risk detail (`/risks/:id`)
- Control detail (`/controls/:id`)
- KRI detail (`/kris/:id`)
- Vendor detail (`/vendors/:id`)

Entry-point actions are permission-gated by `issues:write` and use business labels only (no raw numeric IDs in UI copy).

Vendor detail-specific behavior:
- linked risks, linked controls, and linked KRIs render as risk-detail-style card grids with separate archived groups
- `Link existing` and `Manage existing links` mutate vendor links only when vendor edit access is allowed
- `Add risk` navigates to `/risks/new?vendor_id=:id&return_to=/vendors/:id`
- `Add control` navigates to `/controls/new?vendor_id=:id&return_to=/vendors/:id`
- `Add KRI` navigates to `/kris/new?vendor_id=:id&return_to=/vendors/:id`
- successful create returns to vendor detail with a confirmation banner and deep link to the created entity
- direct vendor-context KRI create is transactional; a protected Vendor is linked through an independent governed request after KRI creation, or its missing parent Risk link is requested first without automatically resuming KRI creation after approval
- KRI edit requests from detail preserve the current KRI state until approval resolves when the user is not allowed to mutate immediately

Register grouped-view behavior:
- Risks, Controls, Issues, and KRIs expose `By Vendor` using readable linked-vendor summaries from backend list payloads.
- Vendors expose `By Flag` using multi-membership buckets derived from `dora_relevant`, `supports_important_core_insurance_function`, and `is_significant_vendor`.
- Unreadable linked vendors must be omitted from grouped views; items with no readable linked vendors fall back to the unlinked bucket.

### 11.6 Simplified Workflow UX (Frontend)

The backend state machine remains authoritative and unchanged.

Frontend simplification rules:
- Workflow summary card shows current status and next guided step.
- Closed issues render summary-only mode (mutation actions hidden).
- Advanced remediation fields (blockers/completion notes) are collapsed by default under an explicit advanced section.
- Action emphasis follows issue status:
  - `open|triaged`: assignment/start remediation emphasized.
  - `in_progress`: progress update and exception actions emphasized.
  - `ready_for_validation`: close action emphasized.

---

## 12. Risk Assessment Questionnaires

Risk questionnaires are risk-assessment workflows attached to a parent risk.

### 12.1 Visibility and Capabilities

- Questionnaire read access delegates to canonical risk visibility (`can_read_risk_id`).
- Users who can read a risk through ownership or linked-entity exceptions can read questionnaire history for that risk.
- Acting on a questionnaire remains narrower than reading: the assigned risk owner or the department head for the risk department can open, save draft, submit, and respond to clarifications.
- RM/CRO users with canonical risk read access can request clarifications for submitted questionnaires.
- Questionnaire inbox rows and shell-summary questionnaire counts use the same open-questionnaire action policy as the inbox endpoint.
- List/detail responses expose additive `capabilities` metadata (`can_open`, `can_save_draft`, `can_submit`, `can_request_clarification`, `can_respond_to_clarifications`) so UI action visibility mirrors backend authority.
- Risk detail responses expose `RiskCapabilities.can_send_questionnaire` for single-risk questionnaire send affordances.

### 12.2 Lifecycle and Uniqueness

- Normal lifecycle: `sent` -> `in_progress` -> `submitted`; clarification requests are tracked separately on submitted questionnaires.
- Only one open questionnaire (`sent` or `in_progress`) may exist per risk. This is enforced by both a locked send path and a partial unique database index.
- Single-send and batch-send use the same workflow helper and return/record the same skip reason when an open questionnaire already exists.
- `GET /questionnaires/{id}` is read-only; `/open` is the explicit read-adjacent transition and is idempotent for eligible actors.
- Draft/submit after submission return `409`.

### 12.3 Notifications and Deadlines

- Sent and clarification notifications continue to point users to the parent risk workflow.
- Deadline reminder dedupe is per questionnaire instance, so a later questionnaire for the same risk can generate its own due-soon or overdue reminder.
- Notification navigation remains risk-based (`resource_type="risk"`, `resource_id=<risk_id>`).

---

## 13. Committee Quarterly Comparisons

- `current_quarter` must not be later than the actual current quarter.
- `compare_quarter` must be strictly before the selected `current_quarter`.
- Live snapshot metrics are used only for the actual in-progress current quarter.
- Completed selected quarters use stored quarterly snapshots; historical or future labels never receive live current metrics.
- Department-scoped users resolve department snapshots by their scoped department; global snapshots are not a fallback for scoped historical comparisons.
- Flow metrics for the actual in-progress quarter use equal elapsed current and comparison windows. Completed selected quarters use complete quarter windows. Exact half-open observation ranges and Live sources are returned with each flow metric.
- Snapshot observations identify their exact capture time, metric-definition identifier, and Live, Stored, or Missing source. Stored stock observations must first have the same snapshot type. `QUARTER_END` pairs compare; `MANUAL` pairs compare when both are captured at their exact quarter ends or at equivalent within-quarter positions. Mixed `MANUAL`/`QUARTER_END` pairs are suppressed. Snapshot deltas are also suppressed when an observation is missing, manual positions are genuinely unequal, or metric-definition identifiers differ; named reasons are returned and the UI renders N/A.
- A non-zero value against a zero baseline has a nullable percentage with reason `baseline_zero`; the UI shows “New (from 0)” and the absolute change rather than a fabricated percentage.
- Available period choices are scoped to the user and always include the current year plus the default previous-quarter year.
- The ICT Risk Committee and Risk Committee are surfaced as URL-addressable dashboard tabs, not standalone routes. `DashboardPage` computes tab visibility from `authz.can('read', 'ict_committee')` (ICT Committee) and the committee capability (Risk Committee), `DashboardViewTabs` exposes the tabs, and `IctCommitteeSection` renders the ICT committee read model. Backend read authority is unchanged: the committee read model is served by `GET /api/v1/ict-register/committee` under `ict_committee:read`.
- The legacy `/ict-register/committee` route redirects to `/?view=ict-committee` and there is no committee sidebar entry. An unauthorized or unrecognized `?view=` normalizes to the overview default without fetching committee data (see §10.4).

---

## Appendix A: Code References

| Concept | File | Function/Class |
|---------|------|----------------|
| Role Types | `app/models/role.py` | `RoleType` enum |
| Access Scope | `app/models/user.py` | `AccessScope` enum |
| Privileged Check | `app/core/permissions.py` | `is_privileged_user()` |
| Department Access | `app/core/permissions.py` | `check_department_access()` |
| Sensitive Fields | `app/core/permissions.py` | `SENSITIVE_FIELDS` dict |
| High-Risk Check | `app/core/permissions.py` | `is_high_risk_for_approval_async()` |
| Approval Model | `app/models/approval_request.py` | `ApprovalRequest` |
| Primary Approver | `app/core/approval_helpers.py` | `get_primary_approver_for_control()` |
| Cross-dept Access | `app/core/permissions.py` | `is_control_owner()`, `is_kri_reporting_owner()` |

---

## Appendix B: Configuration (Risk Hub)

These values are configurable by CRO in Risk Hub:

| Key | Default | Description |
|-----|---------|-------------|
| `high_risk_min_net_score` | 10 | Threshold for requiring privileged approval |
| `medium_risk_min_net_score` | 5 | Medium risk threshold for reporting |
| `critical_risk_min_net_score` | 16 | Critical risk threshold |

Risk-threshold writes preserve the global invariant
`1 <= medium < high < critical <= 25`. Before validating or mutating one of
these three keys, the service locks every existing threshold row in key order
and uses the canonical defaults for any absent peer; it does not create missing
peer rows. The winning value and its audit entry commit atomically. Other global
configuration keys retain their single-row update path.

---

## Appendix C: Admin Log Config Contract

Admin Console log configuration uses canonical split fields:

- `app_log_rotation_size_mb`
- `app_log_retention_count`
- `audit_log_rotation_size_mb`
- `audit_log_retention_count`

Compatibility behavior:

- `POST /api/v1/admin/logs/config` accepts canonical payloads.
- Legacy payload (`log_rotation_size_mb`, `log_retention_count`) is accepted temporarily and mirrored to app/audit values.
- Mixed canonical+legacy payloads are rejected (`422`).
- Successful `POST /api/v1/admin/logs/config` persists the values and reapplies log rotation to the current backend process immediately.

`GET /api/v1/admin/logs/config` returns canonical fields.

Absent persisted overrides, application files rotate at 10 MiB with 10 backups;
audit files rotate at 50 MiB with 30 backups. Existing saved overrides remain in
force. These limits retain file size/count rather than a number of days and do
not change database activity history. See the operator-owned
[audit file retention policy](deployment/reference.md#audit-file-retention-policy)
for disk sizing, multi-process limits, persisted overrides and external archival.

---

*Document generated from codebase analysis. See individual model files for authoritative definitions.*

Native identity runtime disables external directory clients, checks and scheduled jobs while preserving local user lookup and business access. Backend identity capabilities separate Admin credential lifecycle from CRO business access. Privileged recovery remains offline-required; recovery-pending users cannot be resumed through ordinary lifecycle controls. See [directory isolation](security/identity-directory-isolation.md).

Native initial onboarding creates distinct inactive Admin/CRO principals with restricted enrollment grants. Recipients choose credentials; completed bootstrap cannot restore removed access or reset passwords/factors. Protected handoff failures resume the same valid grant; explicit reasoned reissue is limited to never-enrolled targets. See [native bootstrap](security/identity-bootstrap.md).

### Native account security experience

Eligible native users manage passwords, verified email and factors from Settings →
Account security. The current-account status endpoint exposes only MFA enabled,
factor-required and installation-policy metadata. It never changes authority or
returns stored factor secrets. Completed native login and refresh responses carry
the same backend capabilities as `/auth/me`; partial challenges carry no principal.
An optional-MFA account can change/reset its password without a factor until it
voluntarily enables one. Thereafter the factor remains enforced under either policy.
Public credential pages retain display-once codes through their own session clearing;
protected principal caches are still disposed on ownership changes. Native production
admission requires the complete secure profile (ADR-019, #208).

### Native account administration

Native Admins invite users through `/users/new` without choosing permanent passwords.
Both password-only optional-MFA and MFA sessions use the same capability-gated flow.
`/users` provides authorized setup/delivery status, invitation resend/cancel, reset
requests, suspension/resumption and ordinary assisted recovery in the existing access
dialog. Recovery requires exact-target recent proof and independent identity
verification; privileged recovery remains offline with two operators. CRO business
access authority does not confer identity lifecycle authority. Verified native email
and Entra-owned profile fields cannot be changed through ordinary access PATCHes.
Account-creation success, delivery degradation, failed reload and unknown mutation
outcome are separate states. The access update accepts an optional bounded reason
as audit metadata, redacted by the existing free-text audit policy.

### Identity restore and access freshness

Same-profile restore preserves User IDs and business ownership but cannot establish
current authority from old data. Protected maintenance validates the dump and decrypt
keys, captures current security evidence, replaces the sole JWT signing authority,
and revokes old refresh/purpose artifacts and recovery codes. `restore_quarantined`
independently blocks login, refresh, API authority and ordinary activation/break-glass.
Unknown credentials require existing-account recovery; unknown access requires an
explicit operator review. Recovery alone cannot clear restore quarantine. Entra also
requires current upstream eligibility. No available platform administrator means
ordinary access stays quarantined pending existing-admin recovery. See
[the restore contract](security/identity-restore.md).

### ARCH-12 canonical current KRI populations

Live KRI counts require both the child and its parent Risk to be live (ADR-005).
The breach population tests the measurement against its limits independently of
monitoring presentation precedence. Overdue and due-soon populations share the
ADR-012 period algebra, including the monthly never-reported grace-window rule.
The due-soon window uses the notification default (seven days), inclusive at its
start and exclusive at period end; a submitted current period is excluded.
Deadline jobs exclude archived parents while retaining configured notification
cadence and grace overrides. Live quarterly overdue uses definition
`riskhub.snapshot.overdue_kris.v2`, including never-reported obligations. Stored
snapshots and historical v1 reconstruction retain their original metrics and
version; incomparable definitions suppress deltas rather than rewrite history.

Default live-surface breach parity does not remove the breach widget endpoint's
explicit `include_archived=true` inspection mode: that opt-in can return archived
children and children of archived Risks. The register's `breach_only` filter keeps
its existing live-only definition even with `lifecycle=all`. The dedicated HTTP
archive-inspection test preserves this deliberate distinction; overdue and due-soon
widgets have no archive opt-in and match their live register populations.

### Department list aggregate authority

Department cards apply the same domain authority as the workspace: Risk count,
high-risk count, and total net score require `risks:read`; Control count requires
`controls:read`. Denied metrics are unavailable (`null`), and their aggregate
queries are skipped. User counts use the canonical access-roster eligibility,
target resolution, and query: Department Heads retain own-only access without
`users:read`; eligible privileged callers can explicitly target a Department even
when unassigned; only true platform Admins see Admin users. Inactive users stay
excluded. Authorized empty counts remain zero. Cards render unavailable metrics
as N/A and omit unavailable warning badges without changing navigation or layout.

### Identity response and audit contract corrections (#196, #199)

Healthy upstream directory checks preserve local `suspended` and `inactive` states
in single responses and distinct check-all counters. They do not reactivate local
accounts or relabel them deprovisioned. Native completed logins use `login` audit
actions, authentication failures use `failed_login`, and credential/factor
mutations retain `update`; existing operational filters and warning severity apply.
