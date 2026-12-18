# RiskHub Backend Dockerfile
# Multi-stage Alpine build for reduced runtime attack surface.

# =============================================================================
# Stage 1: Build dependencies
# =============================================================================
FROM python:3.13.18-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e AS builder-base

ARG TARGETPLATFORM
RUN test "$TARGETPLATFORM" = "linux/amd64" || { \
    echo 'RiskHub backend locks require --platform linux/amd64; ARM hosts need amd64 emulation.' >&2; \
    exit 1; \
    }

WORKDIR /app

# Build deps for cffi/bcrypt/psycopg2 and other native wheels.
RUN apk upgrade --no-cache && apk add --no-cache \
    "zlib>=1.3.2-r1" \
    build-base \
    libffi-dev \
    openssl-dev \
    postgresql-dev

# Keep the release ABI used to resolve the wheels. Only the production
# interpreter is rebuilt, with pinned backports from CPython (see security/).
FROM builder-base AS builder-cpython
RUN apk add --no-cache bzip2-dev expat-dev findutils gdbm-dev linux-headers \
    ncurses-dev patch readline-dev util-linux-dev xz-dev zlib-dev
WORKDIR /usr/src/python
ADD --checksum=sha256:abb0102e6d4ae027509bcb82327d9dd85515b44a3ba8ad538cfc5e9847029f68 \
    https://www.python.org/ftp/python/3.13.18/Python-3.13.18.tar.xz /tmp/cpython.tar.xz
ADD --checksum=sha256:efb5500ad241df147b57690a31fa69227e2db2d1e560c1b58acae33f14229db8 \
    https://codeload.github.com/python/cpython/tar.gz/c710551691189c331c5e0f58b88195fcfb7f82ee /tmp/backports.tar.gz
COPY security/build_cpython.sh security/cpython.patch /tmp/
RUN --network=none sh /tmp/build_cpython.sh

FROM builder-base AS builder-runtime

COPY locks/cpython313-alpine324-x86_64/requirements-pip.lock ./requirements-pip.lock
COPY locks/cpython313-alpine324-x86_64/requirements-runtime.lock ./requirements-runtime.lock
RUN python -m pip install --force-reinstall --no-cache-dir --require-hashes --only-binary=:all: -r requirements-pip.lock && \
    python -m pip install --force-reinstall --no-cache-dir --user --require-hashes --only-binary=:all: -r requirements-runtime.lock && \
    python -m pip check

FROM builder-base AS builder-dbtasks

COPY locks/cpython313-alpine324-x86_64/requirements-pip.lock ./requirements-pip.lock
COPY locks/cpython313-alpine324-x86_64/requirements-dbtasks.lock ./requirements-dbtasks.lock
RUN python -m pip install --force-reinstall --no-cache-dir --require-hashes --only-binary=:all: -r requirements-pip.lock && \
    python -m pip install --force-reinstall --no-cache-dir --user --require-hashes --only-binary=:all: -r requirements-dbtasks.lock && \
    python -m pip check

# =============================================================================
# Stage 2: Assemble the production filesystem, separately from the build tools.
# =============================================================================
FROM python:3.13.18-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e AS runtime-os
RUN apk upgrade --no-cache && apk add --no-cache "zlib>=1.3.2-r1" \
    libexpat bash uutils-coreutils findutils grep sed gawk
COPY security/strip_unused_sqlite.py security/strip_unused_sqlite.sh /tmp/
# Retain the official image's non-SQLite shared libraries. Discard its complete
# Python prefix (including pip) before installing the patched interpreter.
RUN sh /tmp/strip_unused_sqlite.sh && \
    rm /tmp/strip_unused_sqlite.py /tmp/strip_unused_sqlite.sh && \
    rm -rf /usr/local/bin /usr/local/include /usr/local/lib /usr/local/share/man
RUN addgroup -S -g 10001 riskhub && adduser -S -D -u 10001 -G riskhub riskhub

# Switch Alpine's /bin/sh dependency to bash, then remove BusyBox (including
# wget and ssl_client) and the applet links created by its install trigger.
RUN apk add --no-cache --no-network --virtual /bin/sh bash && \
    ln -sfn /bin/bash /bin/sh && apk del --no-network busybox && \
    find /bin /sbin /usr/bin /usr/sbin -type l -lname /bin/busybox -delete

FROM runtime-os AS dbtasks-os
RUN apk add --no-cache libpq postgresql16-client

# Copy only the prepared filesystems. No layer of either final image should
# contain the old interpreter, BusyBox, SQLite or build-time packages.
FROM scratch AS runtime
COPY --from=runtime-os / /
COPY --from=builder-cpython /output/usr/local/ /usr/local/
WORKDIR /app
ENV LANG=C.UTF-8
RUN --network=none --mount=type=bind,source=security,target=/checks \
    python -IB /checks/verify_runtime_security.py && python -IB /checks/verify_cpython.py

COPY --from=builder-runtime /root/.local /home/riskhub/.local
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Copy runtime application files and schema-guard assets.
COPY --chown=riskhub:riskhub app ./app
COPY --chown=riskhub:riskhub alembic ./alembic
COPY --chown=riskhub:riskhub alembic.ini ./alembic.ini

# The release build stamps the source commit. An unstamped development
# image remains a working core install without a production plugin.
ARG RISKHUB_CANDIDATE=""
RUN printf '%s\n' "$RISKHUB_CANDIDATE" > /app/app/integrations/mcp/candidate.txt

# Docker initializes an empty named volume from this directory.
RUN find /app -name '.DS_Store' -delete && mkdir -p /app/logs && \
    chown riskhub:riskhub /app/logs && chmod 0750 /app/logs

USER 10001:10001
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]

# Add local bin to PATH
ENV PATH=/home/riskhub/.local/bin:$PATH

# Environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production \
    WEB_CONCURRENCY=4

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import json, os, sys\nfrom urllib.parse import urlparse\nfrom urllib.request import Request, urlopen\nr = os.getenv('ALLOWED_HOSTS', '').strip()\ntry:\n    hs = json.loads(r) if r.startswith('[') else ([p.strip() for p in r.split(',')] if r else [])\nexcept ValueError:\n    hs = []\nh = next((str(x).strip() for x in (hs if isinstance(hs, list) else [hs]) if str(x).strip() and '*' not in str(x)), '') or (urlparse(os.getenv('PUBLIC_URL', '').strip()).hostname or '')\nh = f'[{h}]' if h.count(':') > 1 and not h.startswith('[') else h\nsys.exit(0 if (urlopen(Request('http://localhost:8000/api/v1/livez', headers={'Host': h}), timeout=5).status == 200 if h else urlopen('http://localhost:8000/api/v1/livez', timeout=5).status == 200) else 1)"]

# Expose port
EXPOSE 8000

# Run the application
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]

FROM scratch AS dbtasks
COPY --from=dbtasks-os / /
COPY --from=builder-cpython /output/usr/local/ /usr/local/
WORKDIR /app
ENV LANG=C.UTF-8
RUN --network=none --mount=type=bind,source=security,target=/checks \
    python -IB /checks/verify_runtime_security.py && python -IB /checks/verify_cpython.py
RUN pg_dump --version && pg_restore --version

COPY --from=builder-dbtasks /root/.local /home/riskhub/.local
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

COPY --chown=riskhub:riskhub app ./app
COPY --chown=riskhub:riskhub alembic ./alembic
COPY --chown=riskhub:riskhub alembic.ini ./alembic.ini
COPY --chown=riskhub:riskhub \
    scripts/__init__.py \
    scripts/seed_roles_permissions.py \
    scripts/seed_departments.py \
    scripts/bootstrap_sso_user.py \
    scripts/bootstrap_local_users.py \
    scripts/identity_preflight.py \
    scripts/identity_restore.py \
    scripts/identity_installation.py \
    scripts/local_recovery.py \
    scripts/local_auth_keys.py \
    scripts/revoke_refresh_sessions.py \
    ./scripts/

# Bootstrap can be the first container to mount the shared log volume.
RUN find /app -name '.DS_Store' -delete && mkdir -p /app/logs && \
    chown riskhub:riskhub /app/logs && chmod 0750 /app/logs

USER 10001:10001
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]

ENV PATH=/home/riskhub/.local/bin:$PATH

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production

CMD ["python", "-V"]

# Keep the default build output aligned with the long-running runtime lane.
FROM runtime AS final
