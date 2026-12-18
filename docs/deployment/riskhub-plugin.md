# RiskHub for managed ChatGPT and Codex

[Deployment](README.md) · [Design](../development/riskhub-plugin-design.md) · [Comparison tests](../security/mcp-parity.md)

The integration is private. **Keep the production registration unset until the release
checks pass.** An installation without one shows **Enabled · Setup required**. The app
can serve its usual users. Opening the Admin Console reads local state and makes no
requests to OpenAI. A private network protects the route to RiskHub. Data returned
to ChatGPT or Codex reaches OpenAI.

## Separate responsibilities

An operator installs the network connection and a protected registration. A Platform
Admin verifies and approves the exact workspace in **Admin Console → AI Integration**.
People then link their own accounts. A business administrator cannot approve the
installation. Every linked person stays within current RiskHub permissions.

Use an isolated installation, synthetic records, dedicated credentials and an
authorized test workspace for the initial rehearsal. Keep all test credentials,
client evidence and the registration outside source control. The operator must
be able to prove the managed workspace and interactive origin at a trusted boundary.
If either client cannot supply the evidence, leave the production registration unset.
A conversation ID, client name, prompt, generic OAuth token or tunnel by itself
cannot establish an active interactive request.

## Register an installation

1. Use the existing identity profile and the exact HTTPS browser origin. Both
   managed installers use `PUBLIC_URL` to derive `CORS_ORIGINS` and allowed hosts.
   For Microsoft Entra check that the bound tenant still matches. Mock identities cannot link. Verify the installation again
   after a restore.
2. Follow the [Secure MCP Tunnel guide](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)
   to connect the private service through an outbound tunnel where supported.
   Restrict the backend to trusted private infrastructure. Never expose the backend,
   a generic API proxy or the tunnel control plane to make a client check pass.
   Check browser sign-in, discovery and the token service separately. Tunnel reachability
   alone proves none of them.
3. Register one confidential OAuth client for this workspace and private package.
   Use the callback URI shown by the managed client, with exact matching. The server
   advertises [RFC 9207 issuer identification](https://developers.openai.com/plugins/build/auth)
   and returns the exact issuer on both consent outcomes. Provision a
   fresh high-entropy secret through the managed credential store. Keep only the
   SHA-256 digest of the random secret in the registration. Use a separate Ed25519
   verification key for interactive request evidence. Keep its private counterpart
   in the trusted ingress. Never use the browser session signing key for this purpose.
4. From the backend directory, generate the registration schema in a protected working
   directory. Use the supported application environment with the locked dependencies.

```sh
umask 077
python -m app.integrations.mcp.packaging --schema > "$PRIVATE_DIR/registration.schema.json"
```

| Field | Source |
| --- | --- |
| `schema_version` | Registration format 1 |
| `installation_id` | Installed RiskHub identity UUID |
| `workspace` | Managed workspace identifier verified out of band |
| `issuer` | Exact public HTTPS origin of RiskHub, with no trailing slash |
| `resource` | The approved client-facing HTTPS MCP endpoint |
| `callback`, `client_id` | Exact HTTPS callback and public client identifier for this private installation |
| `client_secret_sha256`, `interaction_key` | Hex digest and raw Ed25519 public key, each encoded in 64 lowercase hex characters |
| `chatgpt`, `codex` | Independent operator checks with client version and a distinct opaque reference to each reviewed evidence set |
| `codex_package` | Optional. Use `portable` by default. Choose `compatibility` only for a Codex loader that requires the [Codex manifest](#codex-package-format). Record the same choice for rehearsal and review. |
| `qualification` | Omit on initial input. The [release review](../security/mcp-parity.md#sign-an-installation) adds a signed decision for the exact registration and candidate. |

Store the registration in a protected regular JSON file up to 16 KiB. Only the operator
may write it. For a managed installation, use the same persistent runtime directory
as `redis_url` and the filename `mcp-registration.json`. Make it readable by the API
service account with the same ownership and mode as `redis_url`. Keep your signed
copy outside the deployment tree. The Docker installer mounts that directory read-only.
The Linux API reads it directly. Never place the registration in the application repo.

Set the public key in the persistent deployment input, then render the runtime
configuration and restart the API through the normal deployment process. Both
managed targets derive the `MCP_REGISTRATION_FILE` path. A custom installation can
supply this variable as an absolute read-only path. Leave both settings absent
when the integration is unused. Registration changes are read on the next request.
Revoking or replacing a registration stops authorization against the previous file.
Disable the integration before a planned replacement to withdraw all earlier links.

Set `MCP_RELEASE_PUBLIC_KEY` separately to the trusted release authority's 64-character
lowercase hex Ed25519 public key. Obtain it through your normal release trust process.
Use different keys for release decisions and interactive requests. Keep both private
keys outside the server. Installing a registration cannot replace the verification key.
The release workflow records the checked-out commit in both the Docker application and
the Linux manifest. A development image without this marker cannot authorize access.
For a rehearsal, build the runtime image from the same clean commit with
`--build-arg RISKHUB_CANDIDATE="$(git rev-parse HEAD)"`.

## Private routes and authentication

Allow browsers to use the normal site, OAuth discovery and `/api/oauth/authorize`.
Make the registered token endpoint reachable by the confidential client. Do not log
OAuth query strings, cookies, authorization headers, message bodies or redirects on
any intermediary. The supplied web proxy denies `/mcp`. Direct the private ingress to
the backend's exact `POST /mcp` path. Block direct untrusted access to the backend.
Require TLS throughout the network and strip any incoming interaction header at the
trust boundary. See [the ingress contract](../../backend/app/integrations/mcp/README.md).

The sign-in screen belongs to RiskHub. Once signed in, the user opens **Settings →
Connected Applications**, checks the workspace and account, and approves or cancels
the request within ten minutes of signing in. For an older session, sign in again
through the configured provider and restart linking. Never paste an authorization
code into chat. Successful linking allows the client to renew access for interactive
use. Ordinary logout leaves that connection active. Disconnect it separately or use
**Sign out everywhere** to end all connections and browser sessions.

## Build and rehearse

For a local check, run the [isolated browser rehearsal](../TESTING.md#private-plugin-browser-rehearsal)
to check native account linking and permission enforcement on the Linux build.
Its test workspace and credentials are disposable. Use separate evidence for both
managed clients when following the steps below.

Use the installed backend with its application environment. Obtain the signed
rehearsal registration and opt in the synthetic installation as described below
before generating the ZIP. Both packages contain
a manifest, MCP connection declaration and RiskHub instructions. The generated connection
refers to the selected HTTPS endpoints and a public client identifier. Keep the ZIP
private. It excludes the installation identity, workspace, credentials and evidence.

```sh
python -m app.integrations.mcp.packaging --registration "$TEST_REGISTRATION" --rehearsal --output "$PRIVATE_DIR/rehearsal.zip"
```

The rehearsal option requires a valid rehearsal decision and an exact installation
match. The resulting archive cannot authorize requests.
To exercise pending checks, use an isolated deployment containing only synthetic records.
Request a [signed rehearsal registration](../security/mcp-parity.md#sign-an-installation)
and set `MCP_REHEARSAL_INSTALLATION_ID` only there, to that installation's exact UUID.
The decision expires within one day. The admin must still approve the workspace.
The same client authentication, signed interaction, user consent, business permissions
and confirmation rules apply. A failed or transient check still blocks approval.
Disable the workspace after rehearsal, remove the temporary setting and registration
and destroy the test credentials. A rehearsal cannot become a production registration.

Exercise the [client matrix](../security/mcp-parity.md) on the separate synthetic
deployment. Record results for **both** clients before approving any live workspace.

| Check | Evidence needed and recovery |
| --- | --- |
| Private connection and discovery | Verify routing and the exact advertised resource. Check tunnel health, private DNS and allowed metadata paths on failure. |
| Browser sign-in and redirect | Check a working login with the configured method, MFA where required, cancellation and rejection of a different callback. Correct the registration in the managed client. |
| Token service and account | Exercise authorization code exchange with S256, rotation, scope and audience checks, then compare an allowed and a denied synthetic record. Recheck client registration and credentials on failure. |
| Workspace and interaction | Refuse an unapproved workspace and an unattended invocation. Verify the trusted ingress can distinguish these attempts. Leave access closed if this cannot be demonstrated. |
| Presentation and review | Show an exact reversible edit, cancel it, change a target and try a stale review. Verify a fresh review succeeds once and a host block cannot apply a change. Use authenticated RiskHub review when presentation or confirmation cannot be attested. |

Record each check as `pending`, `failed`, `transient` or `verified`. A temporary failure
calls for a retry of the affected check. The console displays the operator's results.
**Ready** means a Platform Admin approved a matching signed registration. A rehearsal
has a visible warning. Each person still needs a personal connection. A changed
registration, client version or application build requires new release evidence and
approval. A registration for another commit stays in setup even after a successful
core upgrade.

For a qualified deployment use the generator from the installed backend directory
under the same application environment. Keep the output in a private directory.
The production ZIP contains no registration file, secrets, signatures or evidence.

```sh
python -m app.integrations.mcp.packaging --registration "$MCP_REGISTRATION_FILE" --output "$PRIVATE_DIR/riskhub.zip"
```

Use the managed workspace's private distribution flow. Check both manifests, the
skill, tool discovery and the identity of the connected user before release. Never
publish to a public marketplace. Keep the integration unavailable if the client
rejects the package or the agreed security properties cannot be demonstrated.

### Codex package format

Use one portable ZIP for both clients by default. It contains `plugin.json`,
`mcp.json` and `skills/riskhub/SKILL.md`. A successful schema check does not
prove that an installed client can load the package. Test the exact managed
client versions that people will use.

Some Codex versions require the [compatibility manifest](https://developers.openai.com/plugins/build/plugins).
For example, the local marketplace loader in Codex CLI 0.159.2 rejected the
portable 1.1 manifest during an isolated test. It installed the compatibility
layout and listed the configured MCP server. This verifies local loading only.

If the managed Codex client needs that format, set `codex_package` to
`compatibility` before obtaining the signed rehearsal registration. Generate the
Codex copy separately. Use the same signed registration for the portable ChatGPT
copy. Keep the two outputs in distinct private directories.

```sh
python -m app.integrations.mcp.packaging --registration "$TEST_REGISTRATION" \
  --rehearsal --codex --output "$CODEX_PRIVATE_DIR/rehearsal.zip"
```

With this choice, `--codex` writes `.codex-plugin/plugin.json` as the sole entry
point. Preserve the hidden directory when unpacking. The skill and MCP
configuration are byte-for-byte identical in both layouts. The signed choice
also applies to production. Changing it invalidates the approval. After
qualification, run the production packaging command with `--codex` and a new
private output path.

Install only the selected layout in an isolated managed test workspace. Verify
that the client loads the skill and discovers exactly the registered HTTPS
server. Confirm that the private credential store can supply the OAuth client
secret and that the registered callback, interaction proof and reviewed changes
work end to end. A client that only loads the manifest or lists the server
still fails these checks. Do not copy secrets into the package or bypass the
interaction check to make a connection work.

## Operate linked accounts

From **Admin Console → AI Integration** a Platform Admin can open the following sections.

- **Linked accounts** lists the account, connection reference, time and last client.
  Match the reference in the person's Connected Applications screen before disconnecting.
  Disconnecting one link leaves other links and ordinary browser sessions active.
- **Plugin activity** gives the time, actor when known, surface, outcome and correlation
  reference. The list excludes business records, input values, credentials and chat text.
- **Access limits** lets the admin block individual actions, whole tool modules,
  changes and exports, or all data except account information. Review the checkboxes
  and confirm. These restrictions do not grant rights or change web access.
  A module limit disables that tool family. Use the account-only restriction to
  stop all business results, including reports that span several modules.

Narrowing takes effect when the change commits. Removing a restriction allows a
freshly authenticated link to use the restored right. Older links keep the narrower
permission set. To recover access, sign in again and link the account. Disconnect
superseded links after checking the new one.

## Verify a change

1. Use a disposable test account and a nonpriority test risk. Ask the assistant to
   correct one typo. Inspect the old and new values and check that a preview has
   produced no activity entry for an edit and no notification.
2. Check presentation evidence. If the managed client cannot attest the visible
   preview, open the authenticated RiskHub review from the same account. Read the
   complete correction. A score change instead requires **Confirm these changes**.
   Cancelling a plan ends it. Browser confirmation by itself never executes a step.
3. Return to the client within ten minutes. Submit the same reviewed plan. Check
   the official web result, pending approvals and audit events. A fresh request
   for the same plan must return the receipt without another effect.
4. Stop after the first step of a two-step test. Disconnect the link and verify the
   second step cannot run. Keep the first committed result. Reconcile interrupted
   requests in RiskHub if the plan has expired. Never recreate the whole batch to
   recover from an ambiguous timeout.

Use the [signed request contract](../../backend/app/integrations/mcp/README.md)
when verifying a managed client. A bearer token by itself is insufficient. Verify
the required trusted interaction path before enabling access for real users.

## Disable and recover

**Disable integration** invalidates the existing connection generation. It leaves web
sessions alone. Explicit disablement survives upgrades. After enabling an unchanged
approved registration, everyone must create a new link. A different registration
requires fresh approval. Replacing an unavailable network path with a public fallback
is unsupported. Correct the private route and repeat the failed checks.

### Upgrade safety

Rehearse the forward-only PostgreSQL migrations on a staging clone and back up the
database before rollout. The downgrade guard preserves revocation history and audit
evidence. To stop traffic, disable AI Integration and close the private ingress.
Keep the schema in place when rolling back to a compatible service. If recovery
requires restoring a backup, keep the service isolated, rotate the registration
and revoke any restored grants before reconnecting.

## Test business permissions before rollout

Use synthetic records. Compare a department user and an authorized committee
member against the web app. Request the same quarter, a missing historical
snapshot and an invalid future period. Check Risk Committee and ICT Committee
independently. Link two risks to one control with one overdue issue, then
remove one link. Confirm a fresh briefing shows the new relationship and
a single issue. Restrict issue access and verify the total is unavailable.

Have two clients prepare the same measurement and the same questionnaire send.
Confirm the two reviews independently. Check the history, inbox, approval queue
and outbox for a single effect. Repeat with an ineligible batch recipient and
check no delivery was committed. Preserve only redacted evidence in the
release comparison records.

## Test a personal report

Use synthetic data and a user with both source and report permissions.
Prepare the same CSV and filters through the web app and both linked clients.
Collect the files in the personal settings screen and compare their contents,
accounting for the report generation time. Attempt to reuse the link, open it
under another account and collect after withdrawing report rights. Each attempt
must fail. The URL alone cannot authorize a download. Report data stays in the
browser download flow. Keep temporary storage private and provision space for
the largest native report. Exports above 2 MiB use temporary file storage
during generation. All links for one account share a preparation limit based
on the report rate policy (five per minute by default). ICT quality calls
share the configured data-quality limit (30 per minute by default). A dropped response requires a new request.

Review an ICT proposal with the requester and a different eligible reviewer.
Verify the approved register before and after the decision. Use an account
outside the department to verify that the plugin reports only visible quality
violations. Test the ability to read a vendor and to read its contracts separately.

## Rehearse administration

Use separate synthetic accounts for a Platform Admin, a CRO, a Department
Head, an employee and an eligible independent approver. Rehearse both
supported identity modes on separate installations.

1. Compare department rosters, personal reports, role choices and permitted
   actions with RiskHub. Verify that hidden Admin targets look like absent
   targets and that a manager still sees their inactive direct reports.
2. Combine a business change and a suspension. Check that the entire request
   is refused. Preview and confirm the eligible change separately. Remove
   a permission and verify the next call is denied. Restore it and check
   that a fresh sign-in is required while other work continues.
3. Preview an invitation or a directory import, change the target, and check
   that stale approval has no effect. Confirm a fresh request and retry.
   Check the delivery queue or user record for duplicates. Keep enrollment,
   provider credentials, recent authentication and recovery in trusted screens.
4. Verify that log previews leave the running process unchanged. Confirm
   log rotation and compare the web settings. Check the quarterly snapshot
   and each department row. Confirm one orphan scan, submit a governed
   reassignment, then verify the lock before independent approval.
5. Revoke a single connection, then add a restriction as a standalone
   confirmed action. Check another linked account and ordinary web access.
   Test shutdown last. Expect a minimal completion receipt and no further
   linked access. If the response is interrupted, check AI Integration
   directly before taking any other action. Re-enable from the console
   and reconnect each test account.

Keep the installation, build, client, role, time and sanitized outcome
of each check. Do not include personal data, logs, grants or proof values.
A simulated client run provides no evidence of workspace support.
