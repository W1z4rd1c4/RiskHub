from __future__ import annotations

import importlib.util
import re
import sys
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SECURITY_DIR = REPO_ROOT / "backend" / "security"
FIXED_IMAGE = (
    "python:3.13.18-alpine3.24@sha256:"
    "9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e"
)


def _runtime_verifier():
    spec = importlib.util.spec_from_file_location(
        "verify_runtime_security", SECURITY_DIR / "verify_runtime_security.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sqlite_removal_only_retains_verified_upstream_dependencies() -> None:
    spec = importlib.util.spec_from_file_location("strip_unused_sqlite", SECURITY_DIR / "strip_unused_sqlite.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    upstream = ".python-rundeps-1 depends on:\nso:libssl.so.3\nso:libsqlite3.so.0\nso:libz.so.1\n"
    assert module.retained_dependencies(upstream) == ["so:libssl.so.3", "so:libz.so.1"]
    for extra in ("--untrusted", "so:libz.so.1 extra", "so:libsqlite3.so.1"):
        with pytest.raises(RuntimeError):
            module.retained_dependencies(upstream + extra)
    with pytest.raises(RuntimeError):
        module.retained_dependencies(upstream.replace("so:libsqlite3.so.0", ""))


def test_all_backend_image_lanes_require_fixed_official_packages() -> None:
    dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text()
    images = re.findall(r"^FROM (python:\S+) AS (\S+)$", dockerfile, re.MULTILINE)
    assert images == [(FIXED_IMAGE, "builder-base"), (FIXED_IMAGE, "runtime-os")]
    assert dockerfile.rstrip().endswith("FROM runtime AS final")

    def stage(name):
        return dockerfile.split(f" AS {name}\n", 1)[1].split("\nFROM ", 1)[0]

    for name in ("builder-base", "runtime-os"):
        assert '"zlib>=1.3.2-r1"' in stage(name)
    assert "FROM runtime-os AS dbtasks-os" in dockerfile
    assert "postgresql16-client" in stage("dbtasks-os")
    assert "apk del --no-network busybox" in stage("runtime-os")
    assert "apk add --no-cache --no-network --virtual /bin/sh bash" in stage("runtime-os")
    assert "uutils-coreutils" in stage("runtime-os")
    assert "sh /tmp/strip_unused_sqlite.sh" in stage("runtime-os")
    for lane in ("runtime", "dbtasks"):
        body = stage(lane)
        assert f"FROM scratch AS {lane}" in dockerfile
        assert body.startswith(f"COPY --from={lane}-os / /\n")
        assert "COPY --from=builder-cpython /output/usr/local/ /usr/local/" in body
        assert "python -IB /checks/verify_runtime_security.py" in body
        assert "python -IB /checks/verify_cpython.py" in body
        assert "RUN --network=none --mount=type=bind,source=security,target=/checks" in body
    sources = re.findall(r"^ADD --checksum=sha256:([a-f0-9]{64})", stage("builder-cpython"), re.MULTILINE)
    assert sources == [
        "abb0102e6d4ae027509bcb82327d9dd85515b44a3ba8ad538cfc5e9847029f68",
        "efb5500ad241df147b57690a31fa69227e2db2d1e560c1b58acae33f14229db8",
    ]
    assert "RUN --network=none sh /tmp/build_cpython.sh" in stage("builder-cpython")
    build = (SECURITY_DIR / "build_cpython.sh").read_text()
    assert "patch -p1 --batch --fuzz=0" in build
    assert "--without-ensurepip" in build
    assert "_sqlite3" in build
    assert "builder-security" not in dockerfile
    assert (
        "COPY --from=builder-base /usr/local/lib/python3.13/tarfile.py"
        not in dockerfile
    )
    assert not (SECURITY_DIR / "apply_cpython_backport.py").exists()


@pytest.mark.parametrize("version", [(3, 13, 15), (3, 13, 16), (3, 13, 17), (3, 12, 15), (3, 14, 8)])
def test_runtime_verifier_rejects_unreviewed_python_releases(
    monkeypatch, version
) -> None:
    verifier = _runtime_verifier()
    monkeypatch.setattr(verifier.sys, "version_info", version)
    with pytest.raises(RuntimeError, match=r"fixed Python 3\.13\.18"):
        verifier.verify_python_release()


@pytest.mark.parametrize("version", [(3, 13, 18), (3, 13, 19)])
def test_runtime_verifier_accepts_fixed_python_release(monkeypatch, version) -> None:
    verifier = _runtime_verifier()
    monkeypatch.setattr(verifier.sys, "version_info", version)
    verifier.verify_python_release()


def test_hostname_regression_rejects_silent_verification_bypass(monkeypatch) -> None:
    verifier = _runtime_verifier()

    class BrokenContext:
        check_hostname = True

        def wrap_bio(self, *_args, **_kwargs):
            return object()

    monkeypatch.setattr(verifier.ssl, "SSLContext", lambda _protocol: BrokenContext())
    with pytest.raises(AssertionError, match="missing verification hostname"):
        verifier.verify_ssl_hostname_validation()


def test_tar_regression_rejects_unexpected_members_before_extraction(monkeypatch) -> None:
    verifier = _runtime_verifier()
    getmembers = tarfile.TarFile.getmembers

    def extra_member(archive):
        return [*getmembers(archive), tarfile.TarInfo("unexpected")]

    monkeypatch.setattr(tarfile.TarFile, "getmembers", extra_member)
    with pytest.raises(RuntimeError, match="unexpected tar regression fixture"):
        verifier.verify_tarfile_filters()


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13) or sys.version_info[:3] < (3, 13, 18),
    reason="The runtime regressions require the fixed container's Python 3.13.18+",
)
def test_fixed_python_passes_tls_and_tarfile_regressions() -> None:
    verifier = _runtime_verifier()
    verifier.verify_python_release()
    verifier.verify_ssl_hostname_validation()
    verifier.verify_ssl_sni_context_release()
    verifier.verify_tarfile_filters()


@pytest.mark.parametrize("module", ["sqlite3", "_sqlite3"])
def test_production_verifier_rejects_sqlite_modules(monkeypatch, module) -> None:
    verifier = _runtime_verifier()
    monkeypatch.setattr(
        verifier.importlib.util, "find_spec", lambda name: object() if name == module else None
    )
    with pytest.raises(RuntimeError, match="SQLite Python modules"):
        verifier.verify_sqlite_absent()


@pytest.mark.parametrize("package", ["busybox", "busybox-binsh", "ssl_client"])
def test_runtime_verifier_rejects_busybox_even_without_wget(monkeypatch, package):
    verifier = _runtime_verifier()
    monkeypatch.setattr(Path, "read_text", lambda *args, **kwargs: f"P:bash\nP:{package}\n")
    with pytest.raises(RuntimeError, match="BusyBox packages"):
        verifier.verify_runtime_tools()


@pytest.mark.parametrize("command", ["busybox", "wget", "ssl_client", "pip", "pip3"])
def test_runtime_verifier_rejects_unmanaged_commands(monkeypatch, command):
    verifier = _runtime_verifier()
    monkeypatch.setattr(Path, "read_text", lambda *args, **kwargs: "P:bash")
    monkeypatch.setattr(verifier.shutil, "which", lambda name: name if name == command else None)
    with pytest.raises(RuntimeError, match="Unexpected production command"):
        verifier.verify_runtime_tools()
