# CPython 3.13 / Alpine 3.24 amd64 locks

The four generated inputs are `manifest.json`, `requirements-runtime.lock`,
`requirements-dbtasks.lock` and `requirements-pip.lock`. They target CPython
3.13.18 on Alpine 3.24, musl and linux/amd64; regenerate them through hosted CI.

The [canonical lock contract](../../../scripts/tools/RUNTIME_DEPENDENCY_LOCK.md)
records the imported artifact and verification requirements. CI compares every
generated input byte-for-byte with fresh native output. This README is the sole
documentation exception to that directory comparison.

## Resolver provenance update, 2026-12-15

The resolver now uses the shared process launcher. The regenerated manifest
records the generator hash and both imported launcher files. The three
`requirements-*.lock` files, resolved packages and wheel hashes are unchanged.

## uvicorn and OpenTelemetry refresh: 2026-12-14 (Refs #341, #344)

This compatible refresh takes the part of the grouped Dependabot update that
the framework migration below left out. Direct production pins move:
uvicorn[standard] 0.54.0 -> 0.56.0, and opentelemetry-sdk and
opentelemetry-exporter-otlp-proto-http 1.45.2 -> 1.46.1. Their exact family
moves with them: opentelemetry-api, opentelemetry-proto and
opentelemetry-exporter-otlp-proto-common 1.45.2 -> 1.46.1, and
opentelemetry-semantic-conventions, opentelemetry-exporter-otlp-common and
opentelemetry-exporter-http-transport 0.66b2 -> 0.67b1. No other package
changes: the new releases declare the same dependencies apart from their own
family pins, and uvicorn 0.56 drops only a `typing-extensions` requirement
limited to Python below 3.11. The runtime graph still contains 63 packages; DB
tasks add only `psycopg2-binary` (64 packages). `requirements-pip.lock` is
unchanged.

msal stays at 1.39.0, not 1.40.0 (published 2026-12-09), and Filelock at
4.3.3, not 4.4.0 or later (first published 2026-12-09); #344 records why. A
later refresh may take them.

uvicorn 0.55 writes the request target to the `uvicorn.access` log as the
client sent it (`raw_path`, with `"` escaped as `%22`) instead of re-quoting
the decoded path, and strips trailing whitespace from header values under
httptools. The container and service commands pass none of the flags whose
handling changed (`--header`, `--limit-max-requests-jitter`, `--uds`).
OpenTelemetry 1.46 stabilises the logs API and SDK and removes the SDK's
`LoggingHandler`; `backend/app` uses neither, FastAPI's native telemetry stays
disabled, and the OTLP/HTTP span exporter still sends through its `requests`
transport, so the urllib3 transport's new proxy and certifi handling does not
apply.

The development lock was regenerated with
`refresh_python_dependency_lock.py --upgrade-package` for exactly these nine
packages, retaining every other pin; `pip check` passed. A full `--check`
resolution differs only by platformdirs 4.15.0, python-discovery 1.9.13 and
virtualenv 21.18.0, the development-only releases the framework refresh below
already left to the scheduled Python Dev Lock Refresh.

The native generator ran twice in the digest-pinned
`python:3.13.18-alpine3.24@sha256:9ef1a599…b960e` image with byte-identical
outputs; `verify` passed two clean, wheel-only, hash-enforced installs, `pip
check` and exact inventories for both lanes, and the rendered candidate
Dockerfile equals `backend/Dockerfile`. All nine changed wheel hashes in the
manifest match PyPI. As before, the local run used the base image rather than
the `builder-base` stage; hosted "Python Runtime Lock" must repeat the native
comparison, and the image builds and container scans must pass on the PR
commit before merge.

## Framework migration refresh: 2026-12-14 (Refs #224, #330)

This refresh lands the framework migrations deferred from the compatible
refresh below, regenerating every lock once for the three reviewed #224
families. Direct production pins move: FastAPI 0.135.4 -> 0.168.0, Starlette
1.6.0 -> 1.10.0, the Prometheus instrumentator 6.1.0 -> 8.1.1, HTTPX 0.28.1 ->
0.29.0, Pydantic 2.13.5 -> 2.14.4 (pydantic-core 2.46.5 -> 2.50.5),
pydantic-settings 2.15.0 -> 2.16.4, SQLAlchemy 2.0.52 -> 2.1.10, asyncpg 0.31.0
-> 0.32.0, pwdlib 0.3.1 -> 0.4.2, bcrypt 4.1.3 -> 5.1.0, PyOTP 2.10.0 -> 2.12.5,
argon2-cffi-bindings 25.1.0 -> 26.2.0, structlog 25.5.0 -> 26.1.0, redis 7.2.0
-> 8.2.0 and protobuf 6.33.6 -> 7.37.0 (input bound `>=7.37.0,<8`).
`requirements-pip.lock` and the resolver bootstrap move pip 26.2.2 -> 26.3.1.
The development/audit graph additionally moves Ruff 0.16.10 -> 0.17.7 and drops
SQLAlchemy-Utils 0.41.2: nothing in the repository imports it. No other
production or development pin changes. The runtime graph still contains 63
packages; DB tasks add only `psycopg2-binary` (64 packages).

redis is pinned at 8.2.0 (published 2026-11-23), not 8.2.1; #224 records why.
8.2.1 changes only cluster, pub/sub, failover and blocking-command paths, none
of which `backend/app` uses, and fixes no advisory. A later refresh may take it.

The development lock was regenerated with
`refresh_python_dependency_lock.py --upgrade-package` for exactly sqlalchemy,
asyncpg, sqlalchemy-utils, fastapi, starlette,
prometheus-fastapi-instrumentator, pydantic, pydantic-core, pydantic-settings,
httpx, pip, pwdlib, pyotp, bcrypt, argon2-cffi-bindings, redis, structlog,
protobuf and ruff, retaining every other pin; `pip check` passed. A full
`--check` resolution differs only by three development-only releases published
on 2026-12-14 (platformdirs 4.15.0, python-discovery 1.9.13 and virtualenv
21.18.0, all below pre-commit); they are left to the scheduled Python Dev Lock
Refresh.

The native generator ran twice in the digest-pinned
`python:3.13.18-alpine3.24@sha256:9ef1a599…b960e` image with byte-identical
outputs; `verify` passed two clean, wheel-only, hash-enforced installs, `pip
check` and exact inventories for both lanes, and the rendered candidate
Dockerfile equals `backend/Dockerfile`. All 33 changed wheel hashes in the
manifest match PyPI. As before, the local run used the base image rather than
the `builder-base` stage; hosted "Python Runtime Lock" must repeat the native
comparison, and the image builds and container scans must pass on the PR
commit before merge.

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

2026-12-14 note (#224): every package deferred above, and pip, has since moved
in the framework migration refresh; SQLAlchemy-Utils was removed instead of
upgraded. See that section for the versions.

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
