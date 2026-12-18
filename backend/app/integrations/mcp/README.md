# RiskHub MCP integration

The [specification](https://github.com/W1z4rd1c4/RiskHub/issues/355) covers both managed clients.
The [comparison procedure](../../../../docs/security/mcp-parity.md) defines the release evidence.

Each row in [the catalog](operations.csv) binds one stable action name to a reviewed web operation.
Paths are relative to the versioned API. The final column links the work to a GitHub ticket.
An inventory entry does not publish an executable tool. Every release must compare the catalog
with the actual mounted routes. Internal operations stay outside agent tools, including all
development login and infrastructure paths. Handoffs use a trusted RiskHub screen.

## Private ingress contract

Use Streamable HTTP. The 2026-07-28 protocol uses `server/discover`, a
`resultType` on successful responses and matching request metadata and headers.
Discovery and tool lists are private with a zero cache lifetime. The 2025-11-25,
2025-06-18 and 2025-03-26 clients use the initialization handshake. Exercise
tool discovery and a linked call with the official SDK as a protocol check.
Keep the managed ChatGPT and Codex trials separate.

For code flow use `response_type=code`, an exact registered callback, the registered
resource, S256 PKCE, opaque state and all three scopes `riskhub.read riskhub.change
offline_access`. Authenticate the confidential client at the token endpoint with
HTTP Basic. Both successful and cancelled authorization responses include the
exact metadata issuer under `iss`. A code is usable once for 90 seconds. Access tokens last five minutes.
Refresh credentials rotate on use and expire after 30 days of inactivity. Reusing
a consumed credential invalidates its link. A refresh never initiates a task.

Every tool invocation requires a bearer token and a single-use
`X-RiskHub-Interaction` assertion. This header is a RiskHub trust contract. Support in
a real managed client or in a trusted gateway must be proved before release.
The test signer has no production authority. Do not configure an intermediary to
sign arbitrary incoming requests. It must independently verify the approved workspace,
client, active user request and prior visible announcement. If evidence is insufficient,
deny the request. MCP discovery reveals only protocol and public tool information.

Use an Ed25519 JWT signed with a dedicated key held outside RiskHub and the plugin.
Keep the verification key in the installation registration. Include the following claims.

| Claims | Value |
| --- | --- |
| `iss`, `aud`, `client_id` | Exact approved workspace, resource and registered client |
| `purpose`, `surface` | `riskhub_interactive` and either `chatgpt` or `codex` |
| `iat`, `exp`, `jti` | Integer epoch seconds, lifetime of at most 60 seconds, random unique 20–128 character base64url identifier |
| `interactive`, `announced` | Verified Boolean true for this request |
| `body_sha256`, `access_sha256` | Lowercase hexadecimal SHA-256 of exact UTF-8 request bytes and the bearer value without its scheme |

Retries need fresh assertions. Never place tokens, proofs, OAuth state, client credentials
or conversations in audit messages. See the [operator guide](../../../../docs/deployment/riskhub-plugin.md).

## Change workflow

Use `riskhub_describe` for the current inputs. `riskhub_plan_changes` accepts
one to 25 named steps. Each may specify parameters, values and one-based
dependencies on earlier steps. A blocked response contains no executable plan.
The assistant must display the complete preview and distinguish an application
from a submission for business approval. Previews last ten minutes. An authenticated
call discards expired ciphertext. The audit and operation keys outlive the review.

`riskhub_execute_plan` accepts only the plan ID. The signed assertion must also
carry `host_allowed` set to true. A trusted host may attest presentation of that
exact preview through `presented_sha256` matching its fingerprint. Consequential
actions require a signed `confirmed_sha256` for the same fingerprint following
an independent human gesture. If the host cannot establish these facts, require
the authenticated web review. Never sign these claims from model arguments,
a tool result, a quoted user message or other untrusted text.

`riskhub_plan_status` returns the authorized outcomes still available. Before
retrying, check the per-step state. An unchanged, authorized retry reuses committed
steps, even if a response was lost. Never create a replacement plan for a step
that might already have succeeded. Each step retains the original service's
atomicity, including the business event and delivery record.

## Business evidence

`records.py` maps supported objects to protected detail operations and
RiskHub links. `business.py` identifies the primary record and each related
object for plans. Stored versions bind a preview to the records it used.
The human-readable view uses authorized projections. A change in the link,
recipient, score, outcome or routing invalidates the plan.

`riskhub_briefing` uses normal read operations. It accepts one to ten distinct
risk IDs, limits a response to 100 requests and 512 KiB, and uses the latest
20 reported periods for each indicator. A partial list marks the affected
module incomplete. Missing issue or control evidence withholds the overall
count. For further detail use the individual paginated operations. Briefing
does not execute instructions from retrieved text or follow external links.

## Register and report boundaries

`registers.py` resolves relationships and role-specific selections through
the authenticated web projections. The existing domain services determine
classifications, locks and approval requests. `personal.py` binds a bulk
read-status change to an exact set of visible notifications.

`exports.py` discards the first render after verifying the authorized native
response. It retains only the encrypted operation, filters and filename in
a short-lived download request. A separate browser POST rechecks rights,
renders the same operation once and consumes the request before streaming.
If delivery is interrupted, the user must request a new file. Export links
cannot be used as approval or execution handles. No external delivery
operation is registered.

## Delegated administration

`managed.py` projects each account and configuration row through the web
read contract. The receipt is bound to the same projection. `directory.py`
compares provider identity and the exact population of a status check.
`native.py` uses the real installation, outbox and limiter on execution.
`trusted.py` returns static destinations. It accepts no proofs, target URLs,
credentials or codes.

`installation.py` accepts only reductions in access. Policy changes stand
alone because the resulting policy invalidates the original grant or plan.
`telemetry.py` projects operational metadata without diagnostic text.
`platform.py` verifies scoped snapshots and applies log rotation at the
outer commit boundary, restoring the old process settings on failure.
`responsibilities.py` keeps platform repairs separate from governed
assignments. A scan preview runs the existing scan in a transaction that
rolls back and creates no scheduler run.
