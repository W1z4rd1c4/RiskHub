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

1. Configure the normal installation identity and HTTPS `PUBLIC_URL`. Keep the site's
   selected native or Microsoft Entra profile. Mock identities cannot link. Check that
   the identity and URL agree with the installed configuration after any restore.
2. Follow the [Secure MCP Tunnel guide](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)
   to connect the private service through an outbound tunnel where supported.
   Restrict the backend to trusted private infrastructure. Never expose the backend,
   a generic API proxy or the tunnel control plane to make a client check pass.
   Check browser sign-in, discovery and the token service separately. Tunnel reachability
   alone proves none of them.
3. Register one confidential OAuth client for this workspace and private package.
   Use the callback URI shown by the managed client, with exact matching. Provision a
   fresh high-entropy secret through the managed credential store. Keep only the
   SHA-256 digest of the random secret in the registration. Use a separate Ed25519
   verification key for interactive request evidence. Keep its private counterpart
   in the trusted ingress. Never use the browser session signing key for this purpose.
4. From the backend directory, generate the registration schema in a protected working
   directory. Use the supported application environment with the locked dependencies.

```sh
umask 077
python -m scripts.mcp_package --schema > "$PRIVATE_DIR/registration.schema.json"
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

Store the registration in a protected regular JSON file up to 16 KiB. Only the operator
may write it. Set `MCP_REGISTRATION_FILE` to its absolute path on the Linux service or
to its read-only mount path inside the backend container. Leave the variable unset
on installations without the private integration. The browser never supplies the path.

## Build and rehearse

Create the rehearsal package only for the isolated installation. Both packages contain
a manifest, MCP connection declaration and RiskHub instructions. The generated connection
refers to the selected HTTPS endpoints and a public client identifier. Keep the ZIP
private. It excludes the installation identity, workspace, credentials and evidence.

```sh
python -m scripts.mcp_package --registration "$TEST_REGISTRATION" --rehearsal --output "$PRIVATE_DIR/rehearsal.zip"
```

The rehearsal option labels the test archive. It cannot open the authorization gate.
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
**Ready** indicates a fully verified registration approved by a Platform Admin.
It does not indicate a successful connection for a particular person. Replacing the
registration changes its fingerprint and requires explicit approval of the replacement.

```sh
python -m scripts.mcp_package --registration "$MCP_REGISTRATION_FILE" --output "$PRIVATE_DIR/riskhub.zip"
```

Use the managed workspace's private distribution flow. Check both manifests, the
skill, tool discovery and the identity of the connected user before release. Never
publish to a public marketplace. Keep the integration unavailable if the client
rejects the package or the agreed security properties cannot be demonstrated.

## Disable and recover

**Disable integration** invalidates the existing connection generation. It leaves web
sessions alone. Explicit disablement survives upgrades. After enabling an unchanged
approved registration, everyone must create a new link. A different registration
requires fresh approval. Replacing an unavailable network path with a public fallback
is unsupported. Correct the private route and repeat the failed checks.
