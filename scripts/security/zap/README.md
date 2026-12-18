# OWASP ZAP DAST

The [Security Scanning workflow](../../../.github/workflows/security.yml) runs
[ZAP's passive request plan](plan.yaml) on every workflow event. It starts
fresh PostgreSQL and Redis instances, migrates the database, and starts the
production API and frontend images with synthetic credentials and demo auth
disabled. A TCP listener terminates TLS without rewriting HTTP headers.
Only the frontend publishes a port, on loopback. The plan makes fifteen GET
requests and uses neither a crawler nor an active scanner.

| Path | Expected response |
| --- | --- |
| `/`, `/login` | 200 |
| `/api/v1/auth/csrf` | 204 with a matching CSRF header and Secure HttpOnly cookie |
| `/api/v1/auth/me` | 401 without a session |
| `/api/v1/readyz`, `/favicon.svg`, `/nginx-health` | 200 |
| `/api/v1/auth/connections`, `/api/v1/admin/ai-integration` | 401 without a session |
| `/api/oauth/authorize`, `/api/oauth/token` | 400 without parameters and 405 for a token GET |
| `/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/mcp` | 404 before workspace approval |
| `/mcp` | 404 on the public proxy even when a private ingress is available |

OAuth and discovery responses must have exactly one no-store and no-referrer
policy. The ordinary proxy never accepts private tool traffic. The passive
plan cannot establish whether a managed client can connect. Check the
[separate installation matrix](../../../docs/security/mcp-parity.md) before release.

Run from the repository root with Docker Compose v2.23.1 or later, OpenSSL,
Python 3.13, Java 21 and the workflow's checksum-verified ZAP 2.17.1
distribution on `PATH` as `zap.sh`.

```bash
docker build --target dbtasks -t riskhub-dbtasks:dast backend/
docker build -t riskhub-backend:dast backend/
docker build -t riskhub-frontend:dast frontend/
python3 scripts/security/run_zap_dast.py
```

A High or Medium alert, missing coverage, scanner error, unexpected status or
failed response check fails the job. The response checks also reject duplicate
security fields, version disclosures, permissive image sources and insecure
CSRF cookies. Low and Informational alerts remain visible for review.
[10109](https://www.zaproxy.org/docs/alerts/10109/) identifies the SPA and
[10112](https://www.zaproxy.org/docs/alerts/10112/) identifies session management.

Download `zap-dast` or read `tests/results/security/zap-dast.json` for rule
IDs, severity counts by alert type, affected paths and HTTP checks. Raw
scanner evidence may contain cookies. It stays in the temporary directory
and is discarded with the local profile. No deployment credentials are needed.
