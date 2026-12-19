from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from install_lib.common import (
    InstallPaths,
    SharedOptions,
    prompt_value,
)
from install_lib.runtime_state import load_install_state

IMAGE_DIGEST_RE = re.compile(r"@sha256:[0-9a-fA-F]{64}$")
BUNDLE_DIGEST_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
MAX_PRODUCTION_STATE_BACKUPS = 10
METADATA_ENV_BACKUP_ALLOWLIST = {
    "AUTH_MODE",
    "DIRECTORY_PROVIDER",
    "LOCAL_MFA_POLICY",
    "IDENTITY_CONTRACT_VERSION",
    "TARGET",
    "PUBLIC_URL",
    "SERVER_NAME",
    "CORS_ORIGINS_JSON",
    "ALLOWED_HOSTS_JSON",
    "TRUSTED_PROXIES_JSON",
    "SECRET_DIR",
    "RUNTIME_DIR",
    "REDIS_URL_FILE",
    "REDIS_PASSWORD_FILE",
    "ENTRA_GRAPH_CREDENTIAL_MODE",
    "API_WORKERS",
    "FRONTEND_BIND_PORT",
    "FRONTEND_STATIC_IP",
    "BACKEND_BIND_HOST",
    "BACKEND_BIND_PORT",
    "SCHEDULER_BIND_HOST",
    "SCHEDULER_BIND_PORT",
    "SCHEDULER_ENABLED",
    "SCHEDULER_WORKERS",
    "DOCKER_NETWORK_SUBNET",
}


def image_ref_is_immutable(image_ref: str | None) -> bool:
    return bool(image_ref and IMAGE_DIGEST_RE.search(image_ref))


def all_image_refs_are_immutable(*image_refs: str | None) -> bool:
    return all(image_ref_is_immutable(image_ref) for image_ref in image_refs)


def ensure_production_release_input(
    *,
    target: str,
    version: str | None,
    bundle: str | None,
    bundle_sha256: str | None,
    backend_image: str | None,
    backend_db_image: str | None,
    frontend_image: str | None,
    redis_image: str | None,
    options: SharedOptions,
) -> tuple[str | None, str | None, str | None]:
    if target == "docker":
        has_all_images = bool(backend_image and backend_db_image and frontend_image and redis_image)
        if has_all_images and not all_image_refs_are_immutable(
            backend_image,
            backend_db_image,
            frontend_image,
            redis_image,
        ):
            raise RuntimeError("Production docker image refs must be immutable image refs with @sha256:<64 hex>.")
        if version and not has_all_images:
            raise RuntimeError(
                "Production docker --version requires immutable image digests from a digest manifest; "
                "pass all four explicit digest image refs for now."
            )
        if version:
            return version, bundle, bundle_sha256
        if has_all_images:
            return version, bundle, bundle_sha256
        raise RuntimeError("Production docker install requires all image refs as immutable digest refs.")

    if bundle:
        # Hashing this archive here, or trusting a colocated checksum, would not
        # authenticate it. The caller must supply independently trusted evidence.
        match = BUNDLE_DIGEST_RE.fullmatch((bundle_sha256 or "").strip())
        if match is None:
            raise RuntimeError(
                "Production linux install requires --bundle-sha256 with the independently obtained archive digest."
            )
        return version, bundle, match.group(1).lower()
    if options.dry_run or options.yes:
        raise RuntimeError("Production linux install requires --bundle PATH and --bundle-sha256 DIGEST.")
    prompted_bundle = prompt_value(
        "Linux release bundle path", "./riskhub-linux-v1.2.3.tar.gz", options=options
    )
    prompted_digest = prompt_value(
        "Independently obtained Linux release bundle SHA-256",
        "sha256:<64-hex-digest>",
        options=options,
    )
    match = BUNDLE_DIGEST_RE.fullmatch(prompted_digest.strip())
    if match is None:
        raise RuntimeError("Linux release bundle SHA-256 is invalid.")
    return version, prompted_bundle, match.group(1).lower()


def _write_private_text(destination: Path, content: str, mode: int = 0o600) -> None:
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
    finally:
        os.chmod(destination, mode)


def _copy_private_file(source: Path, destination: Path, mode: int = 0o600) -> None:
    content = source.read_bytes()
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
    finally:
        os.chmod(destination, mode)


def _prune_old_backups(backups_dir: Path, *, keep: int, preserve: Path) -> None:
    if keep < 1 or not backups_dir.is_dir():
        return
    entries = sorted(
        (entry for entry in backups_dir.iterdir() if entry.is_dir() and not entry.is_symlink()),
        key=lambda entry: (entry.stat().st_mtime_ns, entry.name),
    )
    excess = len(entries) - keep
    if excess <= 0:
        return
    for candidate in entries:
        if excess <= 0:
            break
        if candidate.resolve() == preserve.resolve():
            continue
        shutil.rmtree(candidate)
        excess -= 1


def backup_non_secret_production_state(
    config_path: Path,
    runtime_dir: Path,
    backup_id: str,
    *,
    max_backups: int = MAX_PRODUCTION_STATE_BACKUPS,
) -> None:
    backups_dir = runtime_dir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(backups_dir, 0o700)

    backup_root = backups_dir / backup_id
    config_backup_dir = backup_root / "config"
    runtime_backup_dir = backup_root / "runtime"
    for directory in (backup_root, config_backup_dir, runtime_backup_dir):
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)

    _copy_private_file(config_path, config_backup_dir / config_path.name, mode=0o600)
    for runtime_name in ("backend.env", "frontend.env", "metadata.env", "install-state.json"):
        runtime_file = runtime_dir / runtime_name
        if runtime_file.exists():
            destination = runtime_backup_dir / runtime_name
            if runtime_name == "metadata.env":
                _write_sanitized_metadata_backup(runtime_file, destination)
            else:
                _copy_private_file(runtime_file, destination, mode=0o600)

    _prune_old_backups(backups_dir, keep=max_backups, preserve=backup_root)


def _write_sanitized_metadata_backup(source: Path, destination: Path) -> None:
    sanitized_lines: list[str] = []
    for raw_line in source.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw_line:
            continue
        key, value = raw_line.split("=", 1)
        if key.strip() in METADATA_ENV_BACKUP_ALLOWLIST:
            sanitized_lines.append(f"{key.strip()}={value}")
    _write_private_text(
        destination,
        "\n".join(sanitized_lines) + ("\n" if sanitized_lines else ""),
        mode=0o600,
    )


def production_existing_install_detected(
    config_path: Path,
    secret_dir: Path,
    runtime_dir: Path,
    paths: InstallPaths,
) -> bool:
    return (
        (runtime_dir / "backend.env").exists()
        or paths.linux_current_link.exists()
        or load_install_state(paths, runtime_dir) is not None
    )
