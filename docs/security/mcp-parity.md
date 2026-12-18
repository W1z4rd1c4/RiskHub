# Comparing RiskHub with ChatGPT and Codex

[Specification #355](https://github.com/W1z4rd1c4/RiskHub/issues/355) requires the same effective
authorization, data visibility and business outcomes in both managed clients. The browser
provides the reference. The agent may require a visible preview, a confirmation or a trusted
identity step. An agent cannot expand its own authority.

## Establish the reference

1. Reconcile the [operation inventory](../../backend/app/integrations/mcp/operations.csv) against
   the mounted API. Read, export and change are distinct operations. A trusted handoff takes
   the user to an authenticated screen. Health, login protocol and mock routes remain internal.
   Include both supported methods of a compatibility route. The KRI update uses PATCH
   and accepts PUT as a compatibility alias (`kris.replace_kri`).
2. Walk every [journey](mcp-journeys.csv), including setup, UI-only actions, personal settings,
   approvals and administration. Split the allowed and boundary scenarios by actor, permission,
   object, field, workflow stage and identity profile. Use equivalent synthetic starting states.
3. For each action, compare visible details, links, totals, files, effective and pending changes,
   notifications and permissible audit. Verify that a refusal hides restricted data and has no
   unauthorized effects. Keep the same identity across clients for self-approval, continuity and
   revocation checks. Reset fixtures between independent writes.
4. Verify the protocol over HTTP and use Playwright for browser journeys. Capture real client
   evidence for display order, authentication, user confirmation, reconnect and cancellation.
   A simulated protocol request cannot demonstrate those behaviors.

Run from the backend directory with the development dependencies installed.

```sh
python -m scripts.mcp_coverage --cases
python -m pytest -q --no-cov ../tests/backend/pytest/test_mcp_coverage.py
python -m pytest -q --no-cov ../tests/backend/pytest/test_mcp_read_parity.py
```

The first command reports the minimum cases for the current inventory. A green inventory
check says nothing about whether an installation or client works. Keep test accounts,
credentials, raw conversations and customer evidence outside Git.

The read comparison exercises the public web API and MCP tools with the same
synthetic employee, CRO and Platform Admin. For the 105 business reads, it
compares the entire returned evidence object on success and checks that no
protected result accompanies a refusal. Quarterly views use one reporting
instant. Dedicated tests cover identity, directory, access administration,
operational data, ICT quality, history and reports. Run the complete
`test_mcp*.py` suite against both database engines. Signed test requests use
simulated client identities and cannot satisfy the managed-client review.

## Evidence review

Use a JSON array of synthetic comparison records. Each record identifies a case, surface
(web, chatgpt or codex), profile, actor, client version and full candidate revision.
Record status, normalized result, effects and a reference to sanitized evidence. Keep
the direct test output and any required explanation of presentation differences in the
controlled run artifacts. Only mark an observation verified after reviewing that evidence.
Use a distinct evidence reference per surface. For each group record the same
`environment` (installation and database profile), `state` (fixture and workflow state)
and `difference` (expected presentation or safety difference, or `none`).
Match the actor, profile and normalized
business result and effects across each group. When an intentional difference applies,
compare compliance with the documented rule and retain the actual outcomes for review.
Each case needs a baseline group. Use an optional `variant` name to add complete
three-surface comparisons for additional actors, profiles or workflow stages.

```sh
python -m scripts.mcp_coverage --evidence "$RUN_EVIDENCE" --revision "$CANDIDATE_COMMIT"
```

Missing, stale, skipped or duplicate checks keep integration verification open. The
inventory is a lower bound. Review the full set of roles, permission branches, profiles
and transitions against the candidate before approving any integration release.

## Review the release candidate

The earlier comparison format is a development check. Production approval uses
`scripts.mcp_release`. Run the following in `backend` on a clean, trusted checkout
of the candidate. Keep all outputs outside the checkout. The release reviewer
needs Git, Python 3.13 and the locked development dependencies. The release CLI
does not contact OpenAI, a deployed application or a customer database.

```sh
umask 077
python -m scripts.mcp_release --inventory > "$PRIVATE_DIR/cases.json"
python -m scripts.mcp_release --schema > "$PRIVATE_DIR/index.schema.json"
python -m scripts.mcp_release --report "$PRIVATE_DIR/open.json"
```

With no evidence the last command records **hold**. The report lists open public
case names, counts per surface and missing checks. It excludes paths, tokens,
actor labels, private variant names, evidence contents and raw errors. The last
command exits successfully to allow a core-only release. Use `--require` in a
private plugin release job to fail if the result is anything other than eligible.

The inventory includes each route and identity profile, including refusal on the
wrong provider, all story branches and explicit role and field comparisons.
Each installation journey is separate for Docker and Linux, first installation
and upgrade, with Entra, native required MFA and native optional MFA. Internal
routes have an individual reason. The inventory also checks that the current
read, change and export implementations match the mounted public API catalog.

### Produce the private index

1. Review the inventory against this commit, including workflows that do not
   map to a single API call. Add any further permission, field, target, transition
   or combination as a named variant of an existing case. Each extra variant
   needs all three observations. Record the reviewed list in `scenario-review`.
   A list of routes cannot establish that every decision was exercised.
2. Keep a distinct sanitized evidence artifact for each observation and each
   required check. Capture the precise client version, installation, visible
   announcement, approval or cancellation, result and follow-up checks. Remove
   secrets, customer data, real identities, raw chat, cookie and token values.
   Store each regular nonempty file under its lowercase SHA-256 name directly
   in `$ARTIFACTS`. Retain the protected originals separately as needed. A digest
   checks the bytes. A reviewer still needs to assess what the evidence proves.
3. Populate the strict JSON schema. The top-level `revision` and every entry's
   `revision` must be the full commit hash. Use the plugin version and the two
   managed client versions that will be signed. Set `registration` to the
   operator fingerprint from the command below. It binds the evidence to the exact
   reviewed production input. For each `check`, record its
   status and artifact digest. An exception, skipped result, simulation, missing
   artifact, mismatched digest or reused artifact cannot pass.
4. For each `case` and `variant` (default `baseline`), use surfaces `web`,
   `chatgpt` and `codex`. Record channel `browser` for the web and `managed`
   for live clients. Use synthetic actor and role labels, the profile, environment,
   effective-permission digest and initial state digest. Use equivalent starting
   state and the same actor across the group. Record the actual web version too.
5. Define each expected projection before the test. Compare it with the observed
   outcome, output fields, counts, links, downloads, pending changes, notifications,
   audit and after-state. Use SHA-256 over stable UTF-8 JSON for each component.
   Sort object keys, omit insignificant whitespace, replace generated identifiers
   with fixed fixture labels and normalize equivalent system timestamps. Keep
   order when meaningful. Use explicit empty arrays or nulls, never placeholders.
   Preserve differences in scope, recipients, workflow status and effective access.
   Include queued and pending work in the after-state. Exclude technical audit and
   last-used timestamps from the business snapshot. Capture the audit separately.
6. Record `denied` for a refused operation or a concealed lookup, including on an
   unavailable identity profile. Verify unchanged business state and the absence of
   disclosures, jobs, unauthorized effects or files. Record a web handoff at the
   credential boundary and exercise the trusted completion separately. For a minor
   spelling correction use variant `spelling` and preserve the exact change in the
   private evidence. Changes to risk score, accountability or criticality always
   require confirmation.
7. Record presentation and confirmation independently for each surface. Normalize
   the business evidence so differences limited to rendering do not alter the
   projection. Every intentional difference requires a reviewed explanation artifact.
   A host refusal or trusted web-only step may leave a client's state unchanged even
   when a direct web action could succeed. Only the six named cases in
   `scripts.mcp_evidence.HOST_DIFFERENCES` permit that difference. In particular,
   a web-only explanation cannot excuse a different count on a denied route. Never treat a generic refusal as coverage
   for a required successful action.

```sh
python -m scripts.mcp_release --evidence "$INDEX" --artifacts "$ARTIFACTS" \
    --require --report "$PRIVATE_DIR/review.json"
```

### Sign an installation

The release authority keeps a dedicated Ed25519 signing key on a protected
release machine. This command accepts a private PKCS#8 PEM file readable only by
the owner. The server receives the raw public key in lowercase hex, separately
from the signed registration. Keep signing keys out of deployment bundles,
application servers, Git, environment variables, container images and CI artifacts.
Verify the checkout before allowing any code on that machine to use the key.

For a separate synthetic installation the reviewer may issue a time-limited
decision. The [operator](../deployment/riskhub-plugin.md#build-and-rehearse)
must also explicitly opt in that installation and obtain Platform Admin approval.

```sh
python -m scripts.mcp_release --rehearsal --registration "$TEST_INPUT" \
    --signing-key "$KEY_FILE" --output "$PRIVATE_DIR/test-registration.json"
```

Before finalizing the evidence index, review the intended production registration.
Record the digest from the following command as the index's `registration`. Any change
to the installation, workspace, endpoints, client credentials, Codex package format
or verification results requires a new review. Include the tested package format in
the client evidence. Local loader checks cannot qualify a managed client. A signed registration cannot be transferred between installations.

```sh
python -m scripts.mcp_release --registration-digest "$LIVE_INPUT"
```

Use the production command only after reviewing all the real client and installation
evidence. The signer rechecks the full inventory and evidence before writing anything
that can authorize production. Never use a test key or simulated artifacts for this step.

```sh
python -m scripts.mcp_release --evidence "$INDEX" --artifacts "$ARTIFACTS" \
    --require --registration "$LIVE_INPUT" --signing-key "$KEY_FILE" \
    --output "$PRIVATE_DIR/approved-registration.json"
```

The versioned installer includes the generator. The private ZIP is built at the
installation because its public client identifier and endpoint are specific to
the approved workspace. No registration or workspace ZIP belongs in public release
assets. A new commit needs a new review. A failed gate leaves normal RiskHub
installation, login, account recovery and administration available.
