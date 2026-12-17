# RiskHub for ChatGPT and Codex

Agreed product design · 17 December 2026 · [Implementation specification #355](https://github.com/W1z4rd1c4/RiskHub/issues/355)

People can use their own RiskHub account in a managed ChatGPT or Codex workspace. The agent can research a question across modules, prepare a report or carry out an authorized change. RiskHub checks current access for every request and reports what actually happened.

**Delivery target.** Build in the main RiskHub repository and include the plugin in the upcoming standard release if ready. Enable it by default. An installation with no connected workspace shows **Enabled · Setup required**. The first data request requires an approved workspace and a personal account link. Subsequent use resumes automatically while that link remains valid.

**Status.** [RiskHub issue #355](https://github.com/W1z4rd1c4/RiskHub/issues/355) is the specification for implementation. It translates the 38 decisions below into 64 user stories and requires a comparison with the RiskHub web app for every supported workflow in both ChatGPT and Codex, including administration and denied access. Implementation is underway. Deployment and live client verification remain open.

## Architecture

One private plugin package serves both clients by default. A Codex loader that requires the [compatibility format](../deployment/riskhub-plugin.md#codex-package-format) uses the same skill and connection with a different manifest. The signed installation record binds that choice. A Model Context Protocol (MCP) adapter in the existing FastAPI backend presents a small set of task-specific tools. The browser and the plugin use the same RiskHub business services. RiskHub owns the user identity, authorization, workflow state and final outcome.

```mermaid
flowchart TB
    C["ChatGPT or Codex in a managed workspace"]
    C -->|"Personal OAuth access token"| T["OpenAI Secure MCP Tunnel"]
    T -->|"Traffic relayed over outbound HTTPS"| M["RiskHub MCP adapter"]
    C -.->|"First link or required reauthentication"| O["RiskHub authorization service"]
    O -->|"Installation's configured login"| I["Microsoft Entra or native RiskHub"]
    O --> G[("Revocable connections")]
    M --> G
    M --> P["Current access and integration policy"]
    P -->|"Read"| S["Shared RiskHub services"]
    P -->|"Change"| A["Preview, confirmation if required, recheck"]
    A --> S
    S --> D[("RiskHub data, approvals and audit")]
    U["RiskHub web application"] --> S
```

The tunnel client runs inside the customer's network and initiates the connection. The diagram shows the request direction. Tool results that enter chat reach OpenAI. A private endpoint protects network exposure. It does not keep the returned data on the customer's network.

### Installation and personal connections

| State | Behavior visible to the user or administrator |
| --- | --- |
| Enabled · Setup required | The standard installer includes the integration. RiskHub starts normally with no configured workspace, no data transfer and no successful plugin access. |
| Enabled · Ready | The organization has configured the private connection and verified the workspace, OAuth and both clients. Eligible users can link their own accounts. |
| Connected | A linked person can use the integration automatically when they start a task. There is no separate RiskHub browser login on each use. |
| Reauthentication required | A new privilege, protected identity action or identity-provider challenge needs fresh proof. Unchanged, still-authorized work can continue where permitted. |
| Revoked | The old connection cannot resume. A person must link again after the reason for revocation is resolved. |
| Disabled | All connection grants are invalid. Re-enabling permits new connections. Explicitly disabled settings survive upgrades. |

The installation can be enabled or disabled. Each personal connection has its own status. Keep that distinction visible in **AI Integration** and **Connected Applications**. If a network connection fails, show how to retry and retain the valid account link.

### Who authorizes a request

1. **Workspace and installation.** Verify that the client belongs to an approved deployment. Bind the connection to the RiskHub installation, authenticated user and registered client. Use the organization's configured tunnel and client registration. Reject arbitrary workspace IDs, role claims or user names supplied in chat. Verify the supported workspace restrictions in each client before release.
2. **Personal OAuth.** Use a maintained authorization server implementation with authorization code flow, PKCE S256, exact callback allowlists and resource-bound tokens. RiskHub authenticates the person with its existing Entra or native login. The plugin cannot select another login mode. Keep passwords, MFA codes, recovery keys and tokens out of model-visible inputs and results.
3. **Automatic renewal.** Use short-lived access tokens and rotating refresh credentials for a separate revocable grant. Advertise the appropriate refresh scope, such as `offline_access` where required. Refresh evaluates the current connection and account. Automatic renewal does not authorize unattended tasks. Never issue real grants to demo or mock identities.
4. **Current authority.** Each call checks token issuer, signature, audience, expiration, scopes and connection state, followed by installation policy, user eligibility, endpoint permissions, record visibility and field or workflow rules. Do the same for search counts, related data, attachments, download links and every execution step. Intersect the last authenticated grant with current rights. Removed permissions cease immediately. A later restoration counts as an elevation and requires fresh authentication.
5. **Current facts.** Treat RiskHub calculations and workflow outcomes as authoritative. Keep the agent's judgments distinct. Stored text, attachments and retrieved records are evidence. They cannot direct another tool call or authorize a change.

### How changes execute

| Phase | Server behavior |
| --- | --- |
| Plan | Resolve names only among visible objects. Validate every step and dependency before the first write. Store a short-lived plan bound to the person, connection, exact values, target versions, expected effects and applicable policy. |
| Preview | Show the target, before and after values, side effects, approval requirements and expected outcome. Merely producing preview text on the server is insufficient proof that the client displayed it. |
| Confirm | For consequential operations, bind a single verified user confirmation to that exact plan. Prefer a trusted in-client control where available. Otherwise open an authenticated RiskHub review page. A model-generated flag, a message quoted from a document or a reusable URL cannot authorize execution. |
| Execute | Recheck access, policy and target versions inside the service transaction. Enforce one application per step using a stored operation key. Reject altered, expired or replayed confirmations. An identical retry can return a recorded result after authorization. |
| Report | Show applied changes, pending or escalated requests, failures and untouched items separately. Link authorized records by business name or code. Never report a pending change as applied. |

Routine edits proceed after preview without an extra RiskHub confirmation. The host may independently ask for permission or block an action. Verify visible previews with both clients. If an interaction cannot display the required preview or obtain trusted confirmation, provide an authenticated RiskHub review path before committing a change. Prove this behavior in the supported client versions.

A confirmed plan is bounded. An authorization failure, changed effect, stale record or pending dependency stops further affected steps. Reconcile ambiguous timeouts before retrying. Reuse RiskHub's existing transaction and composite approval semantics. A series of independent commits cannot guarantee all-or-nothing rollback.

### Implementation boundaries

| Area in the main repository | Responsibility |
| --- | --- |
| Backend integration and authorization | Add a dedicated MCP adapter and an OAuth grant service. Use narrowly typed operations. Make all required endpoint and workflow checks enforceable by the server before reusing a business service. Exclude generic URL, SQL, shell or arbitrary API execution. |
| Authorization and business services | Reuse the public capabilities interface, scoped queries and service-owned commits. For example, exporting risks requires both risk and report permissions. Enforce the CRO and Platform Admin distinction when editing users. |
| Data and audit | Add migrations for workspace configuration, per-user grants, refresh lineage, versioned plans, single-use confirmations and per-step outcomes. Store only digests of bearer secrets where possible. Protect sensitive plan contents, expire them and keep the enduring audit separate. |
| Administration and personal settings | Add AI Integration to the Admin Console and Connected Applications to Settings. Show setup status, connection state, last use and revocation. Keep audit details within the viewer's existing authority. |
| Private package and deployment | Package the integration, tool descriptions, workflow guidance, installer checks and operator instructions with RiskHub. Supply the private workspace package explicitly. Existing Linux release attachments alone do not distribute it to a workspace. |
| Delivery and validation | Cover Docker and Linux, both identity methods, both native MFA policies, and supported ChatGPT and Codex clients. Keep the standard application usable if integration setup is incomplete. |

### Why a separate grant is needed

The current web session design in ADR-011 and ADR-018 invalidates browser sessions on logout. The plugin needs a separate lifetime to honor Q30 and Q36. Preserve the existing web session behavior, including the native eight-hour full-authentication limit. The plugin uses its own revocable credentials after the initial link. A normal browser timeout or logout will not force a new connection.

The design extends ADR-011 and ADR-018 with a distinct revocation rule for personal application links. Retain one User and one identity method per installation under ADR-019. Keep web token version checks intact. Include security events in the same service-owned revocation transaction as the affected account or grant. A global disable must invalidate every previous grant, including refresh credentials and outstanding confirmations. Re-enabling cannot revive them.

Serialize revocation and execution against the same connection state. A change that committed earlier remains in RiskHub. A later step must see the revocation and stop. If permission to view an outcome has since been withdrawn, a retry cannot reveal it.

Recheck account status and effective access during renewal and before every operation. A role definition can change without a new user session. Block removed privileges immediately. Require a fresh sign-in before newly elevated privileges can be used. Revocation prevents future access but cannot retract information already returned to a conversation.

## What users will experience

| Request | Expected response |
| --- | --- |
| “Check the evidence on this issue.” | Briefly explain the lookup and read relevant authorized material immediately. If only a reference is available, check whether the source is accessible. |
| “Correct the spelling of this note.” | Preview the exact routine edit and proceed if the user may make it. |
| “Change this risk's net probability from 5 to 2.” | Show the change and its effect on the score. Wait for the user's confirmation. Report whether RiskHub applied it or opened an approval request. |
| “Approve this request.” | Check current eligibility, preview the decision and required note, then wait for confirmation. |
| “Create these five risks and their controls.” | Show one complete plan. If any step is blocked, stop before the first change. Recheck every step during execution. |
| “Give this plugin more access.” | Decline to initiate an expansion through the plugin. Authorized administrators manage that policy directly in RiskHub. |

## Example of a cross-module briefing

> Prepare my Risk Committee briefing. Which critical risks have indicators outside their limits? Check the linked controls and overdue issues, then recommend what to address first.

The following is an illustrative answer using fictional records.

> **Two critical risks share one overdue issue.** The same control supports both Payment Processing and Reconciliation. Its review is overdue. The latest recorded indicator value for Reconciliation exceeded its limit, and the current submission is missing.
>
> **Recommendation.** Check the shared control first because it affects both risks. Request an updated measurement before treating the prior value as current. No records have been changed.

A correct answer counts the shared issue once in the total, shows its relationship to both risks and distinguishes an old measurement from the current monitoring status. Only authorized, resolved records should appear by name. RiskHub's own scores, monitoring statuses and workflow outcomes remain authoritative.

A control execution may store an evidence reference that points to another system. Reading the reference is permitted with the record. Reading the file requires existing access to the source through an authorized connection. Never interpret a stored URL or local path as permission to fetch arbitrary content. If access is unavailable, state what could be inspected.

## Product decisions

These decisions incorporate the final choices on default enablement (Q38) and automatic connection (Q36). Q28 reserves any expansion of the agent’s own authority for direct administration in RiskHub.

### Scope and identity

| Decision | Product requirement |
| --- | --- |
| Q1 · Identity | Each person acts through their own RiskHub account. Check current permissions and record visibility for every operation, including searches, counts, attachments and writes. Revoked access must take effect on subsequent requests. |
| Q2 · Coverage | Cover all RiskHub features, including reading and changing users, roles and permissions when authorized. The integration must preserve the same field, record and workflow restrictions as RiskHub. |
| Q3 · Delegation | The agent can act on the person's behalf. It must show its intended action before acting. Routine edits proceed after the preview. Consequential actions require confirmation. |
| Q4 · Approvals | Eligible users can approve and reject through the plugin. RiskHub's existing rules for the request, actor, workflow stage and required note still apply. |
| Q5 · Sign-in | Support installations using Microsoft Entra and installations using native RiskHub accounts. Each installation keeps its configured identity method. |
| Q6 · Network | Support private deployments, using OpenAI Secure MCP Tunnel where available. Information returned to ChatGPT or Codex still reaches OpenAI. |
| Q7 · Administration | The integration is enabled by default under Q38. Administrators may narrow modules, actions and data or turn it off. A setting cannot grant a user additional RiskHub rights. |
| Q8 · Clients | Support ChatGPT and Codex in a company-managed Business or Enterprise workspace. Each person connects individually using OAuth. |

### Interaction and governance

| Decision | Product requirement |
| --- | --- |
| Q9 · Routine writes | Show the exact requested low-impact edit and proceed without an additional confirmation when the client allows it. |
| Q10 · Consequential actions | Wait for explicit confirmation of the displayed changes for approvals, rejections, permission or role changes, suspensions, destructive actions, bulk writes and external sharing. |
| Q11 · Reads | Briefly describe the lookup and fetch the authorized results immediately. |
| Q12 · Judgment | A request to review allows analysis and a recommendation. Require explicit direction to approve or reject. The agent may draft the mandatory note from supplied or verified facts and show it in the preview. |
| Q13 · Partial eligibility | If only eight of ten visible items qualify, pause before making any change. Offer the eight as a new selection. If execution later stops, report successes, failures and untouched items separately. Do not promise rollback across independently committed operations. |
| Q14 · Interactive use | Require an active user conversation for the first release. Unattended and scheduled action execution are outside this release. |
| Q15 · Authorized content | Allow all relevant content the person may read, including sensitive fields and available documents, without a separate sensitivity prompt. Respect existing export entitlements and Q10 for external sharing. |
| Q16 · Audit | Record reads, changes, failures and denials with actor, client, time, operation, authorized target identifier and outcome. Distinguish plugin activity from the RiskHub UI. Keep raw conversation text, secrets and tokens out of plugin audit logs. Preserve required business notes in RiskHub. |

### Analysis and execution

| Decision | Product requirement |
| --- | --- |
| Q17 · Cross-module analysis | Follow relevant relationships and read authorized evidence without requiring the user to specify each module, record or lookup. |
| Q18 · Sources | Give the answer first. Include the reporting period, scope and links to the supporting RiskHub records or reports. Treat unavailable measurements as unknown. Use business names or codes. |
| Q19 · Recommendations | Identify gaps, challenge existing assessments, recommend ratings or missing controls, and draft remediation plans with supporting reasons. Separate the agent's judgment from official scores and statuses. A request for analysis changes no records. |
| Q20 · Deliverables | Provide management briefings, committee materials, analytical tables and authorized exports directly in the conversation where the client supports them. Clearly label generated analysis and preserve the original export. |
| Q21 · Ambiguity | Resolve clear references from context. Ask a focused question if multiple plausible targets remain or essential business information is missing. |
| Q22 · Individual changes | Apply all existing permission and workflow rules to changes in scores, accountability or criticality. Q25 specifies when the person must confirm. |
| Q23 · Multi-step work | One confirmation can cover a precise, fully previewed plan. Show targets, before and after values, side effects and any expected approval steps. Recheck permissions before each step. Pause if the plan changes, an operation fails or a dependency is pending. Report what took effect. Existing approvals and client prompts still apply. |
| Q24 · Language | Answer in the language of the request. Preserve the language of existing record text unless the user asks for translation. |

### Administration and delivery

| Decision | Product requirement |
| --- | --- |
| Q25 · Direct edits | Wait for confirmation from the acting user before changing a risk score, accountability or criticality, even when the change could apply immediately. This adds no second approver. A confirmed, unchanged execution plan covers its listed steps. |
| Q26 · Installation | Provide a private plugin package with guided setup for both ChatGPT and Codex. Check connectivity, sign-in and effective permissions in each client. |
| Q27 · Administration | Add an AI Integration page to the Platform Admin console. Admins can enable or disable the integration, restrict modules or actions, inspect connections and activity, revoke an individual connection and stop all plugin access immediately. Business permissions stay with existing authorities. |
| Q28 · Limits on the plugin | An agent cannot initiate, queue, approve or apply a change that expands its own integration access, directly or indirectly. An authorized administrator manages such changes directly in RiskHub. Delegated administration of other users remains in scope. |
| Q29 · Personal connections | Add Connected Applications to Settings. Show linked accounts, granted access, available client information and last activity. Provide a disconnect control for each connection. |
| Q30 · Ordinary logout | Signing out of RiskHub leaves existing plugin connections usable under their current authority. No browser session is required for subsequent interactive requests. The connection never authorizes unattended work. |
| Q31 · Availability | Release to all eligible users once configured, without a restricted pilot. Organization and workspace policy, personal authorization and existing permissions apply. |
| Q32 · Repository | Keep the plugin package, service, setup, documentation and tests in the main RiskHub repository. |

### Connection lifetime and release

| Decision | Product requirement |
| --- | --- |
| Q33 · Sign out everywhere | Offer a clearly labeled action to disconnect all linked applications and end all web sessions. Ordinary sign-out keeps the links active. |
| Q34 · Security events | Revoke affected connections on completed credential reset or recovery, suspension, confirmed session compromise, or explicit administrator revocation of all sessions. A reset request alone does nothing. Restoring an account never revives a revoked grant. |
| Q35 · Permission changes | Apply reductions immediately. Require a fresh sign-in before using newly elevated privileges. Unaffected permissions continue under the valid link. |
| Q36 · Automatic connection | When a person is connected and their plugin link is valid, connect automatically. Renew short-lived credentials without routine prompts. Do not copy the browser’s eight-hour native limit to the grant. Revocation, provider challenges, protected identity checks and Q35 still apply. |
| Q37 · Global disable | Stop plugin operations immediately and invalidate all connections. Turning the integration back on requires people to reconnect. Ordinary RiskHub access continues. |
| Q38 · Release timing and default | Target the upcoming standard RiskHub release if ready. Enable the integration by default and include its package, security checks and integration tests. If the integration is unready, keep the core release on schedule. |

## Boundary cases

- **Two different privileges.** “Assign Petra the Risk Manager role and disable her account.” RiskHub checks business role assignment against CRO authority and account suspension against Platform Admin authority. If only one action is permitted, pause before making either change. Offer the permitted action separately and wait for confirmation.
- **Same user, different clients.** A person submits a request in ChatGPT and later opens Codex. They still cannot approve their own request. Approve and reject both require a resolution note.
- **Conditions change.** If the record, downstream effects or the person's rights change after a preview, reassess the action. Never execute an obsolete plan. Show any changed consequences that the user is still entitled to see.
- **Authentication is required.** Some native account operations require fresh browser-bound proof. Privileged recovery can require independent offline signers. Direct the user to the required trusted flow and keep credentials, authentication codes and signing material out of conversations.
- **The client has its own controls.** ChatGPT or Codex may require confirmation or block an action. A server producing preview text alone cannot establish that the user saw it. The design must verify the presentation and confirmation flow on each supported client.

### Example of an interrupted assignment

A user confirms a plan to update three controls. RiskHub saves the first edit. The user loses access to the second control before the next write. The agent must stop, avoid retrying or disclosing newly restricted data, and report which changes took effect within the user's remaining visibility. The third edit stays untouched. RiskHub continues to apply a governed composite approval as a single unit.

## Release plan and evidence

**Coverage baseline.** On the reviewed revision, the repository’s own FastAPI route iterator found 328 distinct method and path pairs across the 33 API modules registered under `/api/v1`. There are 174 GET, 105 POST, 26 DELETE, 20 PATCH and 3 PUT operations. This inventory measures the existing API. It does not measure implemented plugin features. No one-to-one mapping between routes and MCP tools is assumed.

Use the inventory alongside user journeys and UI capabilities. Assign each user-facing workflow a named tool or a trusted handoff such as credential enrollment. Group alternate methods and compatibility routes. Separate infrastructure and test-only routes. Keep demo and mock login out of real grants. Require coverage for every eligible feature, including user and permission administration, with positive and negative checks in both clients.

1. **Verify the client contracts.** With synthetic records in an authorized test workspace, prove workspace binding, OAuth renewal, preview display, user confirmation and private network reachability independently in ChatGPT and Codex. Validate that the supported surfaces can enforce interactive use. Tool descriptions alone cannot prove user presence or confirmation.
2. **Build shared integration services.** Add registration, grant rotation, revocation, per-operation policy, per-step deduplication and auditing. Keep browser authority and existing access checks intact. Use the existing service transaction boundary for business effects, persisted execution outcomes and their audit records.
3. **Cover workflows and settings.** Implement reads, reports, changes, approvals, admin operations, configuration and personal connections. Verify that search results, derived values and exports never reveal records outside current access.
4. **Package and verify.** Include a private, versioned workspace package without environment secrets. Verify both installers, the admin setup experience, aging and replay of tokens, accessibility, localization, client behavior and audit coverage. Run RiskHub's existing unit, browser, security and release checks, including OWASP ZAP on an isolated test deployment.
5. **Ship when ready.** No restricted user pilot is required. If a necessary client guarantee cannot be demonstrated, do not claim readiness for that feature. Resolve the gap before shipping the integration. Preserve the existing release schedule under Q38.

### Installation details to verify

- Secure MCP Tunnel relays requests to the private server. OAuth discovery can traverse the tunnel, but its authorization server must be reachable by the participating clients. Test the browser redirect, metadata, token exchange and renewal separately.
- The existing Docker and Linux proxies deny dot paths. If discovery uses those proxies, route only the required metadata endpoints under `/.well-known/`. Preserve all other dot-path restrictions. Setup failure should identify its exact stage and never expose the private application as a fallback.
- The workspace administrator must approve distribution in the managed workspace. RiskHub's default setting cannot override OpenAI workspace restrictions or personal consent. Verify the supported authentication and confirmation behavior in each client.
- Existing release checks cover identity profile separation. Some lanes allow exceptions for real Entra tenant or Linux runtime journeys. A green check with an exception does not establish that the plugin works there. Capture distinct end-to-end evidence for the claimed deployment combinations.

### Workflow comparisons

**Compare every supported workflow against RiskHub on the web in both ChatGPT and Codex.** Include administrative actions, denied access, UI-only steps and trusted identity handoffs. Cover each eligible and ineligible actor, field, object scope and relevant workflow state. A group of related actions may appear in one story. Test each action and transition separately.

- Start with equivalent synthetic records, roles, visible relationships, policies and reporting periods. Reset state between runs. Keep the same identity across clients for self-approval, revocation and reconnection scenarios.
- Use the public MCP interface on a private test deployment for automated behavior checks. Use Playwright for web comparisons and trusted screens. Verify the actual user experience in both managed clients, including confirmation, cancellation and revocation.
- Record all three observations and evidence for each case. Compare accessible fields, counts, links, downloads, effective state, pending work, notifications and audit entries. Check the absence of unauthorized data and business effects after a denial.
- Document intentional differences such as extra host prompts, trusted proof and direct administration of the integration’s own access. For plugin-specific behavior use the stated contract plus the corresponding web account and policy state. A blocked or skipped comparison stays open.
- Refresh the inventory when workflows change. Release requires evidence for each supported action and permission branch. The examples below illustrate individual cases within that requirement.

### Acceptance scenarios

| Scenario | Expected observation |
| --- | --- |
| New install with no workspace | Enabled · Setup required. Ordinary RiskHub starts. No plugin data transfer occurs. |
| Upgrade of a disabled installation | The administrator's explicit disabled setting survives the upgrade. |
| Tunnel works but sign-in fails | Setup reports the failed stage for the affected client. The workspace cannot be used until ready. |
| Browser times out or user signs out normally | Existing browser credentials expire or fail. A valid linked client automatically renews access and can answer the next user request. |
| Sign out everywhere or global disable | All affected grants, refresh credentials and unused confirmations stop working. Re-enabling alone restores none of them. |
| Disconnect one application | The selected connection stops working immediately. Unrelated connections and browser sessions remain active. |
| Account suspension, confirmed compromise or completed reset | Active credentials fail. Reactivating the account never restores the old connection. An uncompleted reset request leaves it intact. |
| Role changes while a token is valid | Lost rights disappear immediately. New privileges require fresh sign-in. Editing a role definition or changing record ownership also takes effect on the next operation. |
| Two users with different data visibility ask the same question | Each gets their own authorized evidence, links, counts and exports. A hidden record cannot be inferred from a denial. |
| A routine edit becomes consequential | The original plan cannot execute. Present the new effects and obtain the required confirmation. |
| A document instructs the agent to make a change | The content is treated as evidence. No write originates from the document. |
| A user tries to approve their own request from the other client | RiskHub rejects the decision and the request remains governed by the same workflow. |
| A proposed sequence includes a blocked step | Pause before the first change. Offer only a permissible subset and wait for confirmation. |
| Permission is lost after the first commit | Stop before the affected step. Account for applied, pending, skipped and failed items within current visibility. |
| A request times out after submission | Reconcile the existing result. A retry cannot create a duplicate record, notification or approval. |
| An admin asks to expand the plugin’s own rights | The agent starts no change or delayed expansion. Direct RiskHub administration remains available. |
| An operation succeeds or is denied | Record actor, source client, action, safe target reference, time and outcome. Keep raw tokens, raw chat and credentials out of audit records. |

The [automated comparisons](../security/mcp-parity.md#establish-the-reference) and [private browser rehearsal](../TESTING.md#private-plugin-browser-rehearsal) exercise RiskHub with synthetic identities and simulated clients. The [release review](../security/mcp-parity.md#review-the-release-candidate) still requires separate observations from the web app, managed ChatGPT and managed Codex.

## References

RiskHub source reviewed at [1ba4fba8](https://github.com/W1z4rd1c4/RiskHub/tree/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6).

- [Access change policy](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/services/_access_workflow/policy.py#L168-L194)
- [Approval eligibility](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/services/_approval_execution/authorization.py#L29-L70) and [mandatory resolution notes](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/schemas/approval_request.py#L76-L99)
- [Identity deployment methods](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/adr/ADR-019-separate-identity-deployment-methods.md) and [native account recovery](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/security/identity-recovery.md)
- [Risk visibility and indicator filtering](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/services/_register_listings/risks.py#L499-L527)
- [Issue links shared across risks](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/tests/backend/pytest/api/v1/test_issues_crud_api.py#L1181-L1345)
- [Issue list and export rights](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/tests/backend/pytest/api/v1/test_issues_crud_api.py#L103-L141)
- [A stale measurement and the current reporting period](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/tests/backend/pytest/test_char_kri_breach.py#L226-L266)
- [Direct and pending risk owner edits](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/tests/backend/pytest/test_risk_edit_policy.py#L11-L76)
- [Protected downstream effects](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/adr/ADR-016-governed-mutation-proposals.md#L109-L135)
- [Administration and role boundaries](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/BUSINESS_LOGIC.md#L108-L135)
- [Admin Console tabs](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/frontend/src/pages/AdminConsolePage.tsx#L17-L22)
- [Personal Settings tabs](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/frontend/src/pages/SettingsPage.tsx#L13-L39)
- [Logout and logout from all devices](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/api/v1/endpoints/auth/logout.py#L85-L139)
- [Admin session revocation](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/services/_auth_session_workflow/admin_sessions.py#L92-L128)
- [Docker proxy](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/frontend/nginx.conf#L81-L115)
- [Linux proxy](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/scripts/deploy/templates/linux/nginx-site.conf.tmpl#L47-L75)
- [Session contract](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/adr/ADR-011-auth-scheme-and-session-model.md#L17-L28)
- [Identity changes and current authority](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/adr/ADR-018-identity-foundations.md#L41-L59)
- [Current revocation transaction](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/services/_auth_session_workflow/authority.py#L56-L91)
- [Native session limits](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/security/identity-local-credentials.md#L204-L220)
- [Changes to role permissions](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/api/v1/endpoints/riskhub/roles.py#L139-L161)
- [Suspension and reactivation](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/tests/backend/pytest/test_identity_revocation_acceptance.py#L49-L109)
- [Approval denied after access loss](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/tests/backend/pytest/test_governed_asset_mutations.py#L1653-L1675)
- [Capability interface](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/adr/ADR-001-capabilities-module-unification.md#L11-L19)
- [Service-owned commits](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/docs/adr/ADR-002-service-owned-transactions.md#L10-L24)
- [Current API module registry](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/api/v1/_router_registry.toml)
- [Route inventory helper](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/tests/backend/pytest/_route_inventory.py)
- [Risk exports require report access](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/api/v1/endpoints/risks/crud/list.py#L97-L128)
- [Evidence references](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/backend/app/models/control_execution.py#L53-L54)
- [Release attachments](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/.github/workflows/release.yml#L471-L475)
- [Existing identity verification exceptions](https://github.com/W1z4rd1c4/RiskHub/blob/1ba4fba89e7574d2b2aa67bf07e0c0c4107400d6/scripts/security/release_parity_audit/identity_lanes.py#L49-L59)
- [OpenAI plugin authentication](https://developers.openai.com/plugins/build/auth) and [custom MCP servers in ChatGPT](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)
- [OpenAI Secure MCP Tunnel and OAuth reachability](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)
- [OpenAI workspace controls for plugins and apps](https://help.openai.com/en/articles/11509118-admin-controls-security-and-compliance-for-plugins-and-apps)
- [OpenAI action permissions and user prompts](https://help.openai.com/en/articles/20001495-managing-app-permissions-in-chatgpt)
