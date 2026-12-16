# Container runtime security

The wheel resolver and production filesystem builder use the official
`python:3.13.18-alpine3.24` image pinned to
`sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e`.
The two final images start from scratch. Each receives the prepared Alpine
filesystem, a security-patched CPython 3.13.18 and its own hash-locked wheels.
The resolver, development environments and native VM installs are separate.

## December 2026 security fixes

Alpine 3.24 still ships BusyBox 1.37. The same wget advisory (CVE-2025-60876)
matched `busybox`, `busybox-binsh` and `ssl_client`. Both images use Bash for
`/bin/sh` and uutils for core commands. APK removes BusyBox and its companion
packages before the production filesystems are copied. The database image
retains the PostgreSQL 16 client.

`build_cpython.sh` builds the [3.13.18 release](https://www.python.org/downloads/release/python-31318/)
with selected security changes from the [3.13 maintenance branch](https://github.com/python/cpython/compare/v3.13.18...c710551691189c331c5e0f58b88195fcfb7f82ee).
The Dockerfile verifies both source archives against pinned SHA-256 digests.
Seven fixes come from that branch. `cpython.patch` carries the remaining
two upstream changes for POP3 and TLS. The build runs offline after download,
rebuilds the native modules and frozen code, and retains the original
[CPython license](https://github.com/python/cpython/blob/v3.13.18/LICENSE).

| Advisory | Upstream fix exercised by `verify_cpython.py` |
| --- | --- |
| CVE-2025-15367 | [Reject control characters in POP3 commands](https://github.com/python/cpython/commit/b234a2b67539f787e191d2ef19a7cbdce32874e7) |
| CVE-2026-103995 | [Validate HTTP lengths and chunk sizes](https://github.com/python/cpython/commit/950b3787b3a63e9d1175c456c22a63f0b0e5df0d) |
| CVE-2026-107784 | [Reject drive-relative tar entries and link targets](https://github.com/python/cpython/commit/0f15713e237d478862c0e948882fba8defd9ca4b) |
| CVE-2026-115559 | [Discard plaintext IMAP state on STARTTLS](https://github.com/python/cpython/commit/ffe572873595c6d12c9d96a6a0b0363f497432c4) |
| CVE-2026-115791 | [Remove the launch path in archive CLIs](https://github.com/python/cpython/commit/cf8df7df7f0fe282d98828878547034230dd0c81) |
| CVE-2026-116566 | [Reject NUL bytes in address and port inputs](https://github.com/python/cpython/commit/ce7576dd2e92016a16a4b3dd7be06b6131a67524) |
| CVE-2026-124249 | [Check cookie policy before deleting expired cookies](https://github.com/python/cpython/commit/56d893d8d44b75f2bd70d41d4a943346247d4603) |
| CVE-2026-16052 | [Reject separators in cookie attributes](https://github.com/python/cpython/commit/b502bf03a8ad97dd4a146c77b475073f6678b5ba) |
| CVE-2026-19552 | [Verify certificate identity with custom roots](https://github.com/python/cpython/commit/8dde46eaa6baf5f027a7234845b20d50b509624e) |

## Reading the reports

Grype's NVD version ranges still match the 3.13.18 binary. CI tags each local
image with its full Docker ID so Syft can identify it even without a registry.
[`cpython_vex.py`](../../scripts/security/cpython_vex.py) checks that the SBOM
contains the expected image and interpreter, then runs the regressions again
on the immutable image ID with networking disabled. Missing, skipped or failing
checks prevent generation of the OpenVEX document.

Each `cpython-<lane>.vex.json` statement applies to one image, one Python
component and one CVE. Grype shows these matches as suppressed by VEX in the
table and retains them under `ignoredMatches` with `vex-status: fixed`.
`matches` contains unresolved findings. The Grype policy remains `ignore: []`.
To reproduce the raw version matches, rerun Grype against the same SBOM and
database without `--vex`. Never reuse a previous build's document.

At the next CPython security release, compare its fixes to the table, run the
regressions against the unmodified release and retire backports and records
as upstream coverage allows. Refresh the native locks when the release changes.


## Fixed upstream releases

- CPython 3.13.18 rejects compromised eMudhra intermediate CA keys
  (CVE-2026-115557). See the
  [Python release](https://www.python.org/downloads/release/python-31318/).
- dnspython 2.9.2 bounds WKS service numbers parsed from zone text
  (CVE-2026-128089, GHSA-vvf4-9x63-8xvv); 2.9.0 already bounds DNS name
  decompression work (CVE-2026-114605). Both production lanes and the
  development/audit lock use dnspython 2.9.2.
- CPython 3.13.16 fixes CVE-2026-82049 (tarfile hard-link-to-symlink extraction),
  CVE-2026-19445 (SNI callback context lifetime), and CVE-2026-19553 (missing
  hostname validation in `SSLContext.wrap_bio`). See the
  [Python release](https://www.python.org/downloads/release/python-31316/),
  [versioned release notes](https://github.com/python/cpython/blob/v3.13.16/Misc/NEWS.d/3.13.16.rst)
  and [official image source](https://github.com/docker-library/python/blob/d2a898cb88e46203577eabc62cdcf6e92aaee176/3.13/alpine3.24/Dockerfile).
- Alpine 3.24's `zlib 1.3.2-r1` fixes CVE-2026-85091. The
  [Alpine security database](https://secdb.alpinelinux.org/v3.24/main.json) and
  [package recipe](https://gitlab.alpinelinux.org/alpine/aports/-/blob/0afa2da0e8c8051c6f8f64a7a388e5a259904245/main/zlib/APKBUILD)
  record that fix. Every image lane requires `zlib>=1.3.2-r1` through `apk`, so
  an unavailable fixed package fails construction. This is necessary because
  the pinned Python base predates the October 6 Alpine package update.

## Build-time regression checks

Both final targets run `verify_runtime_security.py` to check the release,
required shell commands and absence of BusyBox and pip. It also checks the
following behaviors.

- Missing and empty TLS verification hostnames raise `ValueError`, while a
  supplied hostname is accepted
- An SNI callback can switch context, release the original application reference
  and raise the expected callback error without a use-after-free
- Both `data` and `tar` extraction filters keep outside-file contents private
- CPython and the normal `libz.so.1` soname load the same library, with a
  compression/decompression round trip

Alpine backports the zlib fix without changing its upstream runtime version
string (`1.3.2`). The Dockerfile enforces the minimum package revision directly.

## PostgreSQL-only production images

The runtime and DB-task images omit the unused SQLite Python modules and Alpine
`sqlite-libs` package. Alpine 3.24 still supplied SQLite 3.53.4-r0 on November 13,
2026, with unresolved HIGH findings CVE-2026-119373, CVE-2026-119374,
CVE-2026-119379 and CVE-2026-119586. RiskHub's container deployment uses PostgreSQL.
SQLite remains available to the separate development/test and lock-resolution
environments.

The removal helper preserves every other dependency from the official Python
image's virtual runtime package, then uninstalls that package through `apk`.
Image construction fails if SQLite modules, binaries or the package remain.
The PostgreSQL deployment, migration and onboarding checks must pass on both
production lanes. No scanner exception is added.

Rebuild and rescan both targets before release. Deploy a new immutable image
for APK updates. The separate Python package audit policy lives in
`pip-audit-allowlist.txt`.
