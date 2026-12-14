# Native credential lifecycle

The native `password` + `none` profile uses the existing RiskHub User, capabilities,
transaction boundary, JWT issuer and refresh lineage. Production admission requires
the complete secure native profile (ADR-019 section 4); there is no override. There is
no separate app-session model here.

| Module | Responsibility |
|---|---|
| `common.py` | Validated installation/key/rate-limit context; transaction and audit adapters |
| `keys.py` | Strict secret files, versioned independent purpose keys, AES-GCM and keyed intent binding |
| `limiter.py` | Atomic shared Redis admission; no memory fallback |
| `artifacts.py` | Purpose-bound opaque grant issuance, locked one-time consumption and revocation |
| `enrollment.py` | Admin invitations and password-only restricted enrollment |
| `factors.py` | TOTP/backup codes, locked MFA completion and recent-auth action proofs |
| `credentials.py` | Reset/change and verified address changes using common authority revocation |
| `delivery.py` | Encrypted delivery envelopes dispatched through the existing outbox over verified TLS SMTP |
| `admin.py` | Admin reset-link requests and nonsecret delivery/enrollment status |
| `factor_management.py` | Pending replacement and atomic recovery-code replacement |
| `recovery.py`, `recovery_policy.py`, `recovery_approvals.py` | Restricted recovery and exact dual-approved operator authority |
| `key_rotation.py`, `operator_io.py` | Locked re-encryption, actual key verification and operator output |
| `sessions.py` | Validate native authentication metadata on the common JWT/refresh lineage |

Lock order: lifecycle administration/ownership guards (only when needed) → User
rows → grants → factor/code → refresh rows. No network or KDF under these locks.
MFA HTTP adapters retain the transaction through the existing session issuer and
commit using the auth service boundary. Failed single-use attempts either mutate
nothing or explicitly commit a failure/revocation before returning generic denial.

See `docs/security/identity-local-credentials.md` for operational inputs, limitations,
rate limits, status meanings, key-handling requirements and developer handoff.
