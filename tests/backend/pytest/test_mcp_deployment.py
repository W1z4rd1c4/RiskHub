"""Both managed installers deliver release input to the API while keeping setup optional."""

from uuid import uuid4

import pytest

from tests.backend.pytest.test_deploy_renderer_contracts import (
    _parse_env,
    _render_in_process,
    _render_module,
    _write_config,
    _write_secrets,
)
from tests.backend.pytest.test_native_deploy_contracts import native_files

pytestmark = pytest.mark.usefixtures("unprivileged_write_semantics")


@pytest.mark.parametrize("target", ["docker", "linux"])
@pytest.mark.parametrize("profile", ["entra", "required", "optional"])
def test_renderer_preserves_private_registration_across_rebuilds(tmp_path, capsys, target, profile):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    if profile == "entra":
        config, secrets = tmp_path / "riskhub.env", tmp_path / "secrets"
        _write_config(config)
        _write_secrets(secrets)
    else:
        config, secrets = native_files(tmp_path, LOCAL_MFA_POLICY=profile)

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    original = config.read_text(encoding="utf-8")
    registration = runtime / "mcp-registration.json"
    registration.write_text("synthetic untouched registration", encoding="utf-8")
    registration.chmod(0o440)
    key = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
    rehearsal = str(uuid4())
    for name, additions in [
        ("default", ""),
        ("rehearsal", f"MCP_RELEASE_PUBLIC_KEY={key}\nMCP_REHEARSAL_INSTALLATION_ID={rehearsal}\n"),
        ("upgrade", f"MCP_RELEASE_PUBLIC_KEY={key}\n"),
        ("broken", "MCP_RELEASE_PUBLIC_KEY=not-valid\n"),
        ("unset", ""),
    ]:
        out = tmp_path / name
        config.write_text(original + "\n" + additions + "MCP_REGISTRATION_FILE=/untrusted\n", encoding="utf-8")
        args = [
            "write-runtime",
            "--config",
            str(config),
            "--target",
            target,
            "--secret-dir",
            str(secrets),
            "--runtime-dir",
            str(runtime),
            "--out-dir",
            str(out),
        ]
        rc, stdout, stderr = _render_in_process(_render_module(), args, capsys)
        assert rc == 0, (stdout, stderr)
        backend = _parse_env(out / "backend.env")
        assert backend["PUBLIC_URL"] == "https://riskhub.example.com"
        if name in {"default", "unset"}:
            assert not any(name.startswith("MCP_") for name in backend)
        else:
            assert backend["MCP_REGISTRATION_FILE"] == str(registration)
            assert backend["MCP_RELEASE_PUBLIC_KEY"] == ("invalid" if name == "broken" else key)
            assert backend.get("MCP_REHEARSAL_INSTALLATION_ID") == (rehearsal if name == "rehearsal" else None)
        assert registration.read_text(encoding="utf-8") == "synthetic untouched registration"
        for file in ("frontend.env", "metadata.env"):
            assert "MCP_" not in (out / file).read_text(encoding="utf-8")
        assert key not in stdout + stderr and rehearsal not in stdout + stderr
