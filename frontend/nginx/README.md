# Frontend nginx security headers

## Ownership

The image entrypoint reads `RISKHUB_SERVER_NAME` from the production installer.
It writes the validated name to the nginx cache directory as the image user.
Only that virtual host can proxy API requests. The local Compose demo accepts
loopback, the frontend service name and the optional `LAN_HOST` as well.
The listener rejects other hosts with HTTP 400. Its local `/nginx-health` path
remains available to the direct loopback health check.

The API uses ordinary HTTP. nginx sends the configured server name upstream and
removes the client's protocol-upgrade headers. Keep this policy aligned with
the Linux site template and the backend's host allowlist.

`security-headers.conf` is included once at HTTP scope. The API middleware owns
the security headers on API responses. Each nginx map supplies a value only
when the upstream omitted that field. This preserves the stricter API CSP and
`no-referrer` on authentication routes. The same defaults protect static files,
preflights and nginx errors. Keep `always` on the security headers.

The pinned Docker runtime merges inherited fields with location-specific fields.
For successful assets a single `Cache-Control` field carries the one-year
`max-age` and `immutable`. Adding `expires` would create a second field.
Uncached shell and health responses use `no-cache, no-store, must-revalidate`.
The SPA allows only same-origin images. nginx omits its version on every host.
Configure any upstream TLS terminator to preserve these headers and suppress
its own version.

[The Dockerfile](../Dockerfile) installs the snippet at
`/etc/nginx/snippets/security-headers.conf`. Keep the [Linux site template](../../scripts/deploy/templates/linux/nginx-site.conf.tmpl)
aligned. It uses server-level inheritance for older system nginx versions.
Docker serves the HTTP demo as well, so only Linux upgrades insecure requests.

## Verification

[Frontend nginx Security CI](../../.github/workflows/frontend-nginx-security.yml)
builds the production frontend image and runs
[the response verifier](../../scripts/security/verify_frontend_nginx.py). It checks
nginx configuration, HTML/SPA, JS/CSS caching, HEAD/304, missing assets, health and
hidden-file denial, retaining configuration and response evidence.

To run against an already-built image from the repository root:

```sh
python3 scripts/security/verify_frontend_nginx.py --image riskhub-frontend:headers
```

[OWASP ZAP DAST](../../scripts/security/zap/README.md) also checks
the shipped images together, including authentication and readiness.

See the [testing guide](../../docs/TESTING.md) for the broader CI matrix.
