# CPython 3.13 / Alpine 3.24 amd64 locks

The four generated inputs are `manifest.json`, `requirements-runtime.lock`,
`requirements-dbtasks.lock` and `requirements-pip.lock`. They target CPython
3.13.18 on Alpine 3.24, musl and linux/amd64; regenerate them through hosted CI.

The [canonical lock contract](../../../scripts/tools/RUNTIME_DEPENDENCY_LOCK.md)
records the imported artifact and verification requirements. CI compares every
generated input byte-for-byte with fresh native output. This README is the sole
documentation exception to that directory comparison.

## Compatible dependency refresh: 2026-12-14 (Refs #330)

The compatible, non-framework part of the grouped Dependabot update moves these
direct production pins: uvicorn[standard] 0.52.4 -> 0.54.0, alembic 1.19.2 ->
1.20.1, cryptography 50.0.1 -> 50.0.2, email-validator 2.3.0 -> 2.4.0, msal
1.38.0 -> 1.39.0 and, in the DB-task lane only, psycopg2-binary 2.9.12 ->
2.9.13. The development/audit graph additionally moves Mypy 2.4.0 -> 2.4.1 and
Setuptools 84.1.0 -> 84.2.1. Every locked wheel hash was compared with PyPI.
FastAPI, Starlette, SQLAlchemy, SQLAlchemy-Utils, asyncpg, pwdlib, PyOTP,
HTTPX, structlog, redis, bcrypt, argon2-cffi, the Prometheus instrumentator,
protobuf, Ruff and pip stay pinned for the framework migration (#224);
pydantic, pydantic-core and pydantic-settings are deferred with them because
their new minor releases change validation, JSON-schema and settings-decoding
behaviour. The development lock was regenerated with
`refresh_python_dependency_lock.py --upgrade-package` for exactly the eight
changed packages, and a full `--check` resolution agrees. uvicorn 0.54 also
trusts `::1` alongside `127.0.0.1` in its default `FORWARDED_ALLOW_IPS`; the
container entrypoints do not override it. The runtime graph still contains 63
packages; DB tasks add only `psycopg2-binary` (64 packages).
`requirements-pip.lock` is unchanged. Generation, verification and Dockerfile
equality were repeated exactly as for the development lock refresh below.

## Development lock refresh: 2026-12-14 (supersedes #332)

The canonical full development-lock refresh
(`refresh_python_dependency_lock.py`, as the scheduled Python Dev Lock Refresh
workflow runs it) does not change any direct production pin, but the runtime
locks are constrained by the development lock, so it moves these transitive
production wheels: annotated-doc 0.0.5 -> 0.0.7, anyio 4.15.1 -> 4.16.0,
certifi 2026.10.19 -> 2026.11.20, charset-normalizer 3.5.2 -> 3.5.3, click
8.5.0 -> 8.5.1, googleapis-common-protos 1.75.5 -> 1.76.0, httptools 0.8.0 ->
0.9.0, idna 3.20 -> 3.22, MarkupSafe 3.0.3 -> 3.0.4, pycparser 3.0 -> 3.12,
PyYAML 6.0.3 -> 6.0.4, typing-inspection 0.4.4 -> 0.4.5, tzlocal 5.4.4 ->
5.4.5, uvloop 0.23.0 -> 0.24.0 and websockets 17.1 -> 17.4. The runtime graph
still contains 63 packages; DB tasks add only `psycopg2-binary` (64 packages).
`requirements-pip.lock` is unchanged.

Generated twice in the digest-pinned `python:3.13.18-alpine3.24@sha256:9ef1a599…b960e`
image with byte-identical outputs; `verify` passed two clean, wheel-only,
hash-enforced installs, `pip check` and exact inventories for both lanes, and
the rendered candidate Dockerfile equals `backend/Dockerfile`. As for the
previous refresh, the local run used the base image rather than the
`builder-base` stage; hosted CI must repeat the native comparison, image builds
and container scans against the PR commit before merge.

## Previous security refresh: 2026-12-14

dnspython is updated from 2.9.0 to 2.9.2 for CVE-2026-128089
(GHSA-vvf4-9x63-8xvv, unbounded WKS service numbers in zone text). This is the
only production package change: the wheel is
`dnspython-2.9.2-py3-none-any.whl`, SHA256
`af15f7d385a6ae2fb35a796fde2138004c8c42c7389090e2addc83e3b3340fd8`, matching
PyPI. The development/audit graph also updates Filelock from 4.2.1 to 4.3.3 for
the advisories fixed in 4.3.0; Filelock is not part of either production lane.
The development lock was regenerated with
`refresh_python_dependency_lock.py --upgrade-package dnspython --upgrade-package filelock`,
which retains every other pin. The runtime graph still contains 63 packages; DB
tasks add only `psycopg2-binary` (64 packages). `requirements-pip.lock` is
unchanged.

The generator ran twice in the digest-pinned
`python:3.13.18-alpine3.24@sha256:9ef1a599…b960e` image with byte-identical
outputs, and `verify` passed two clean, wheel-only, hash-enforced installs,
`pip check` and exact inventories for both lanes. The rendered candidate
Dockerfile equals `backend/Dockerfile`. Hosted "Python Runtime Lock" run
49258979593 (commit `32242a3`) regenerated the inputs natively, matched the
committed locks byte-for-byte and built both hash-enforced production candidates.

## Previous security refresh: 2026-11-13

The November refresh moved to the official CPython 3.13.18 image, fixing
CVE-2026-115557. dnspython is updated from 2.8.0 to 2.9.0 for CVE-2026-114605.
The OpenTelemetry SDK/exporter family is updated to 1.45.2 to consume the
patched API for CVE-2026-126360. The development/audit graph also updates
Filelock to 4.2.1 and Setuptools to 84.1.0. Package pins outside these reviewed
updates and all unchanged production wheel artifacts are retained. The runtime graph
still contains 63 packages; DB tasks add only `psycopg2-binary` (64 packages).

The repository generator produced byte-identical outputs twice on the pinned
Alpine platform. Both production lanes passed two clean, wheel-only,
hash-enforced installs, `pip check` and exact package inventory verification.
Final CI must repeat those checks against the PR commit before merge.

## Previous security refresh: 2026-10-23

The October refresh introduced certifi 2026.10.19 (compromised emSign
root removal) and the coherent OpenTelemetry 1.45.1 / 0.66b1 family
(tracestate parser denial of service fix). Existing runtime pins outside this
bounded security batch remain unchanged. The new OpenTelemetry exporter requires
two additional upstream packages: `opentelemetry-exporter-http-transport` and
`opentelemetry-exporter-otlp-common`.

This refresh was generated twice on the exact pinned CPython 3.13.16 / Alpine
3.24 / musl / linux/amd64 platform. The outputs were byte-identical, and both
production lanes passed two clean, wheel-only, hash-enforced installs, `pip check`
and exact package inventory verification. The runtime graph contains 63 packages;
DB tasks add only `psycopg2-binary` (64 packages). The separately hashed pip
bootstrap now uses pip 26.2.2, whose vendored certifi bundle also excludes the
compromised emSign ECC Root CA - G3. The native generator checks this independent
trust store before resolution and after every clean installation. The generated
Dockerfile matches the committed Dockerfile byte-for-byte. Hosted CI must repeat
validation against the final commit before merge.
