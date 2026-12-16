"""Fail-closed image-build checks for the production Python/Alpine runtimes."""

import ctypes
import importlib.util
import io
import shutil
import ssl
import sys
import tarfile
import tempfile
import zlib
from pathlib import Path


def verify_python_release() -> None:
    # 3.13.18 also rejects compromised intermediates (CVE-2026-115557).
    if sys.version_info[:2] != (3, 13) or sys.version_info[:3] < (3, 13, 18):
        raise RuntimeError("The container requires the fixed Python 3.13.18+ release")


def verify_sqlite_absent() -> None:
    # Production uses PostgreSQL; SQLite is retained only in development and
    # resolver environments, which are not shipped as production image lanes.
    if any(importlib.util.find_spec(name) is not None for name in ("sqlite3", "_sqlite3")):
        raise RuntimeError("Production images must not include SQLite Python modules")
    if shutil.which("sqlite3") or list(Path("/usr/lib").glob("libsqlite3.so*")):
        raise RuntimeError("Production images must not include SQLite binaries")
    packages = Path("/lib/apk/db/installed").read_text(encoding="utf-8").splitlines()
    if "P:.riskhub-python-rundeps" not in packages:
        raise RuntimeError("The replacement Python shared library dependencies are missing")
    if "P:sqlite-libs" in packages:
        raise RuntimeError("Production images must not include the SQLite package")


def verify_runtime_tools() -> None:
    # CVE-2025-60876. Check the package inventory and the filesystem independently.
    packages = Path("/lib/apk/db/installed").read_text(encoding="utf-8").splitlines()
    if {"P:busybox", "P:busybox-binsh", "P:ssl_client"}.intersection(packages):
        raise RuntimeError("BusyBox packages must not be installed")
    for name in ("busybox", "wget", "ssl_client", "pip", "pip3"):
        if shutil.which(name):
            raise RuntimeError(f"Unexpected production command: {name}")
    for name in ("pip", "ensurepip"):
        if importlib.util.find_spec(name) is not None:
            raise RuntimeError(f"Unexpected production module: {name}")
    for name in ("sh", "id", "mkdir", "mktemp", "rm", "chgrp", "chmod", "stat", "find"):
        if not shutil.which(name):
            raise RuntimeError(f"Missing production command: {name}")


def verify_zlib_linkage() -> None:
    # The Dockerfile requires the fixed Alpine package (zlib>=1.3.2-r1).
    # Alpine backports the fix without changing zlibVersion() from 1.3.2.
    # Check both link paths so an obsolete source overlay cannot shadow it.
    library = ctypes.CDLL("libz.so.1")
    library.zlibVersion.restype = ctypes.c_char_p
    if library.zlibVersion().decode("ascii") != zlib.ZLIB_RUNTIME_VERSION:
        raise RuntimeError("Python and the system loader disagree on the zlib version")
    if tuple(map(int, zlib.ZLIB_RUNTIME_VERSION.split("."))) < (1, 3, 2):
        raise RuntimeError("The runtime requires zlib 1.3.2 or newer")
    payload = b"RiskHub runtime security"
    if zlib.decompress(zlib.compress(payload)) != payload:
        raise RuntimeError("zlib round trip failed")


def verify_ssl_hostname_validation() -> None:
    # CVE-2026-19553: wrap_bio must not silently skip required hostname checks.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if not context.check_hostname:
        raise RuntimeError("TLS client hostname verification is disabled")
    for hostname in (None, ""):
        try:
            context.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname=hostname)
        except ValueError as error:
            if "check_hostname requires server_hostname" not in str(error):
                raise
        else:
            raise AssertionError("wrap_bio accepted a missing verification hostname")
    context.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="riskhub.invalid")


def verify_ssl_sni_context_release() -> None:
    # CVE-2026-19445: changing context and raising in the SNI callback must not
    # access the now-unreferenced dispatch context. No certificate or network is
    # needed: this handshake intentionally stops in the callback, before auth.
    leaf_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    callback_errors = []

    def sni_callback(connection, server_name, context):
        if server_name != "riskhub.invalid":
            raise RuntimeError("Unexpected server name in the SNI regression check")
        connection.context = leaf_context
        del context
        raise LookupError("intentional SNI regression failure")

    def make_server():
        dispatch_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        dispatch_context.sni_callback = sni_callback
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        server = dispatch_context.wrap_bio(incoming, outgoing, server_side=True)
        return server, incoming

    server, server_incoming = make_server()
    client_outgoing = ssl.MemoryBIO()
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).wrap_bio(
        ssl.MemoryBIO(), client_outgoing, server_hostname="riskhub.invalid"
    )
    try:
        client.do_handshake()
    except ssl.SSLWantReadError:
        pass
    server_incoming.write(client_outgoing.read())
    previous_hook = sys.unraisablehook
    try:
        sys.unraisablehook = lambda event: callback_errors.append(event.exc_value)
        try:
            server.do_handshake()
        except ssl.SSLError:
            pass
        else:
            raise AssertionError("The intentional SNI callback failure was ignored")
    finally:
        sys.unraisablehook = previous_hook
    if (
        len(callback_errors) != 1
        or not isinstance(callback_errors[0], LookupError)
        or str(callback_errors[0]) != "intentional SNI regression failure"
        or server.context is not leaf_context
    ):
        raise RuntimeError("Unexpected TLS context or error after the SNI callback")


def _fixture_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    # Both filters need exactly these three entries, in order. Never extract
    # other names, link targets or file types, even if the fixture changes.
    members = archive.getmembers()
    if [(m.name, m.type, m.linkname, m.size) for m in members] != [
        ("a/escape", tarfile.REGTYPE, "", 5),
        ("a/b/s", tarfile.SYMTYPE, "../escape", 0),
        ("s", tarfile.LNKTYPE, "a/b/s", 0),
    ]:
        raise RuntimeError("unexpected tar regression fixture")
    return members


def verify_tarfile_filters() -> None:
    # CVE-2026-82049: hard links to symlinks must not disclose outside contents.
    for extraction_filter in ("data", "tar"):
        with tempfile.TemporaryDirectory() as root:
            destination = Path(root) / "extract"
            destination.mkdir()
            outside = Path(root) / "escape"
            outside.write_text("outside content must stay private")
            archive_bytes = io.BytesIO()
            with tarfile.open(fileobj=archive_bytes, mode="w") as archive:
                regular = tarfile.TarInfo("a/escape")
                regular.size = 5
                archive.addfile(regular, io.BytesIO(b"decoy"))
                symbolic = tarfile.TarInfo("a/b/s")
                symbolic.type, symbolic.linkname = tarfile.SYMTYPE, "../escape"
                archive.addfile(symbolic)
                hard = tarfile.TarInfo("s")
                hard.type, hard.linkname = tarfile.LNKTYPE, "a/b/s"
                archive.addfile(hard)
            archive_bytes.seek(0)
            with tarfile.open(fileobj=archive_bytes) as archive:
                # Exercise the filter on each reviewed entry in archive order.
                for member in _fixture_members(archive):
                    archive.extract(member, destination, filter=extraction_filter)
            extracted = destination / "s"
            if extracted.is_symlink() or extracted.read_text() != "decoy":
                raise RuntimeError(f"Unexpected link result for the {extraction_filter} filter")
            if outside.read_text() != "outside content must stay private":
                raise RuntimeError(f"The {extraction_filter} filter modified an external file")


if __name__ == "__main__":
    verify_python_release()
    verify_sqlite_absent()
    verify_runtime_tools()
    verify_zlib_linkage()
    verify_ssl_hostname_validation()
    verify_ssl_sni_context_release()
    verify_tarfile_filters()
    print("Verified fixed Python, zlib linkage, TLS regressions and tarfile filters")
