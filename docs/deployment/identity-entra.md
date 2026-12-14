# Microsoft Entra identity deployment method

> **Last Updated**: 2026-12-14
> **Audience**: Production administrators

Back to: [Deployment README](./README.md) · Decision record: [ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md)

RiskHub supports two identity deployment methods. Each installation uses exactly
one, chosen explicitly at install time. This guide covers the **Microsoft Entra**
method: users sign in through Entra, RiskHub pre-provisions them from Microsoft
Graph and deprovisions them when Entra disables them. The native method has its
[own guide](./identity-native.md). The two are never mixed in one installation.

The general install/upgrade/rollback flow for both targets is in
[production.md](./production.md); this guide adds what is specific to Entra.

## Release evidence and its limits

Release evidence skips real Entra tenant journeys and real Linux
deployment/runtime journeys by owner decision ([ADR-019 §5](../adr/ADR-019-separate-identity-deployment-methods.md#5-release-parity-treats-the-methods-as-separate-lanes)).
Entra contract regressions with stubbed token/Graph verification and Linux
packaging/static/render checks still apply. Validate sign-in, offboarding and
outage behavior against a dedicated non-production tenant before relying on them.
These documents do not authorize any production deployment.

## 1. Select the method

```bash
./scripts/install.sh production --target docker --user-management entra \
  --backend-image ... --backend-db-image ... --frontend-image ... --redis-image ...
```

`--user-management entra` records `AUTH_MODE=microsoft_sso` and
`DIRECTORY_PROVIDER=graph`. An unattended fresh install without the flag fails
before writing files; an interactive install asks. `--mfa-policy` is refused for
Entra: Entra Conditional Access owns MFA. A legacy configuration without
`AUTH_MODE` keeps its historical Entra meaning. Reruns and upgrades read the
recorded method; a conflicting flag is refused.

## 2. Configure only Entra inputs

Start from `scripts/deploy/templates/riskhub.env.example` and set `PUBLIC_URL`,
`ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID`, the bootstrap Admin/CRO emails and, for
certificate mode, `ENTRA_CLIENT_CERTIFICATE_THUMBPRINT`. Optional:
`ENTRA_BUSINESS_ROLE_ATTRIBUTE_NAME`, `ENTRA_CREDENTIAL_FINGERPRINT`, trusted
`BOOTSTRAP_ADMIN_EXTERNAL_ID`/`BOOTSTRAP_CRO_EXTERNAL_ID` object IDs. The production
contract renders `ENTRA_JIT_PROVISIONING_ENABLED=false`,
`AUTH_SSO_ALLOW_EMAIL_LINK=false`, `AUTH_SSO_REQUIRE_CHALLENGE=true` and the
15-minute deprovision check.

Do **not** add any `LOCAL_*` key, even with a default value. Render, preflight and
startup refuse an Entra configuration carrying native inputs and name each key.

## 3. Prepare the protected secret directory

Shared files: `database_url`, `secret_key`, `redis_password`.

Entra files: `entra_client_secret` (client-secret mode) or
`entra_client_certificate_private_key` (preferred certificate mode). `init`
scaffolds both placeholders; the unused one may keep its placeholder.

The directory must not contain native files (`local_auth_keyring`,
`local_recovery_approvers`, `local_smtp_password`, `local_password_blocklist`,
`local_smtp_ca`). Move any such file out of the protected directory before
rendering. Rotate Graph credentials with the
[Entra credential rotation runbook](./runbooks/entra-credential-rotation.md).

## 4. Admission and bootstrap

Entra admission is unchanged: one confidential Graph credential, no JIT, no email
linking, strict issuer/audience/tenant checks and the backend SSO challenge flow.
Bootstrap pre-links the Admin and CRO through exact Graph lookup or the trusted
object IDs above; verify each supplied `oid` against the configured tenant. Existing
unbound installations follow the explicit
[identity adoption procedure](../security/identity-foundations.md) before upgrade.

## 5. Operate

`install.sh status|doctor` report the Entra method and `local_mfa_policy=not_applicable`.
Directory outages never enable password login or delete accounts; local suspension
survives directory refreshes. Offboarding follows the deprovision interval plus the
remaining access-token lifetime.

## 6. Switching methods

Switching to the native method is not an in-place operation. Upgrades refuse a
changed `AUTH_MODE`, `DIRECTORY_PROVIDER` or `ENTRA_TENANT_ID`, and startup refuses
a database bound to another method or tenant. A move between methods or tenants is a
separately governed maintenance migration (ADR-019 section 6).
