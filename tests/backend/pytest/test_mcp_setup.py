"""Public installation controls, including clean startup and stale admin changes."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.integrations.mcp.policy import active_registration
from app.models.plugin import PluginEvent, PluginPolicy
from tests.backend.pytest import mcp_support

deployment = mcp_support.deployment

URL = "/api/v1/admin/ai-integration"


@pytest.mark.asyncio
async def test_default_is_silent_and_disable_survives_reload(client_platform_admin, db_session):
    client = client_platform_admin
    initial = await client.get(URL)
    assert initial.status_code == 200 and initial.headers["cache-control"] == "no-store"
    assert initial.json()["enabled"] and initial.json()["state"] == "setup"
    assert initial.json()["reason"] == "missing" and not initial.json()["can_approve"]
    assert await db_session.get(PluginPolicy, 1) is None
    invalid = await client.post(URL, json={"revision": 0, "action": "approve"})
    assert invalid.status_code == 409
    disabled = await client.post(URL, json={"action": "disable", "revision": 0})
    assert disabled.status_code == 200 and disabled.json()["state"] == "disabled"
    db_session.expire(await db_session.get(PluginPolicy, 1))
    assert (await client.get(URL)).json() == disabled.json()
    assert (await client.post(URL, json={"action": "enable", "revision": 0})).status_code == 409
    resumed = await client.post(URL, json={"action": "enable", "revision": disabled.json()["revision"]})
    assert resumed.json()["state"] == "setup"
    assert (await db_session.scalars(select(PluginEvent.operation).order_by(PluginEvent.id))).all() == [
        "integration.disable",
        "integration.enable",
    ]


@pytest.mark.asyncio
async def test_business_admin_cannot_manage_plugin(client_factory, test_user_cro):
    async with client_factory(current_user=test_user_cro) as client:
        assert (await client.get(URL)).status_code == 403
        assert (await client.post(URL, json={"action": "disable", "revision": 0})).status_code == 403


@pytest.mark.asyncio
async def test_invalid_or_partial_registration_never_enables_access(
    client_factory, test_user_platform_admin, deployment, db_session
):
    deployment.file.write_text("{", encoding="utf-8")
    async with client_factory(current_user=test_user_platform_admin, settings=deployment.settings) as client:
        assert (await client.get(URL)).json()["reason"] == "invalid"
        deployment.data["codex"]["callback"] = "failed"
        deployment.save()
        partial = (await client.get(URL)).json()
        assert partial["reason"] == "verification" and not partial["can_approve"]
        assert partial["checks"]["codex"]["callback"] == "failed"
        deployment.data["installation_id"] = str(uuid4())
        deployment.save()
        assert (await client.get(URL)).json()["reason"] == "identity"
        assert await active_registration(db_session, deployment.settings) is None


@pytest.mark.asyncio
async def test_approval_is_bound_to_registration_and_disable_invalidates_it(
    client_factory, db_session, deployment, test_user_platform_admin
):
    async with client_factory(current_user=test_user_platform_admin, settings=deployment.settings) as client:
        initial = await client.get(URL)
        assert initial.json()["can_approve"]
        assert deployment.data["client_secret_sha256"] not in initial.text
        assert deployment.data["interaction_key"] not in initial.text
        assert deployment.data["installation_id"] not in initial.text
        change = {"revision": 0, "action": "approve", "candidate": initial.json()["candidate"]}
        assert (await client.post(URL, json=dict(change, workspace="other"))).status_code == 422
        deployment.data["workspace"] = "Second"
        deployment.save()
        assert (await client.post(URL, json=change)).status_code == 409
        assert (await client.get(URL)).json()["reason"] == "qualification"
        deployment.attest()
        change["candidate"] = (await client.get(URL)).json()["candidate"]
        ready = await client.post(URL, json=change)
        assert ready.json()["state"] == "ready"
        assert await active_registration(db_session, deployment.settings)
        deployment.data["workspace"] = "Third"
        deployment.save()
        assert await active_registration(db_session, deployment.settings) is None
        assert (await client.get(URL)).json()["state"] == "setup"
        disabled = await client.post(URL, json={"action": "disable", "revision": ready.json()["revision"]})
        assert await active_registration(db_session, deployment.settings) is None
        assert (await db_session.get(PluginPolicy, 1)).approved_registration == change["candidate"]
        resumed = await client.post(URL, json={"action": "enable", "revision": disabled.json()["revision"]})
        assert resumed.json()["state"] == "setup"


@pytest.mark.asyncio
async def test_private_package_contains_only_portable_connection_and_skill(deployment):
    import io
    import json
    import zipfile

    from scripts.mcp_package import package

    payload = package(deployment.registration, public_key=deployment.settings.mcp_release_public_key)
    assert package(deployment.registration, public_key=deployment.settings.mcp_release_public_key) == payload
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert set(archive.namelist()) == {"plugin.json", "mcp.json", "skills/riskhub/SKILL.md"}
        assert json.loads(archive.read("plugin.json"))["name"] == "riskhub"
        assert archive.read("skills/riskhub/SKILL.md").startswith(b"---\nname: riskhub\n")
        config = json.loads(archive.read("mcp.json"))["mcpServers"]["riskhub"]
        assert config["url"] == deployment.registration.resource
        assert config["extensions"]["com.openai"]["auth"]["client"]["tokenEndpointAuthMethod"] == "client_secret_basic"
        for field in ("client_secret_sha256", "workspace", "interaction_key", "installation_id", "callback"):
            assert deployment.data[field].encode() not in payload
        assert deployment.secret.encode() not in payload
    deployment.data["chatgpt"]["transport"] = "pending"
    deployment.save()
    with pytest.raises(ValueError):
        package(deployment.registration, public_key=deployment.settings.mcp_release_public_key)
    with pytest.raises(ValueError):
        package(deployment.registration, rehearsal=True, public_key=deployment.settings.mcp_release_public_key)


@pytest.mark.asyncio
async def test_codex_package_format_is_reviewed_and_cannot_change_the_connection(deployment):
    import io
    import json
    import zipfile

    from scripts.mcp_package import package

    key = deployment.settings.mcp_release_public_key
    config = deployment.registration
    portable = package(config, public_key=key)
    assert package(config, public_key=key, codex=True) == portable
    deployment.data["codex_package"] = "compatibility"
    deployment.save()
    assert deployment.registration.operator_fingerprint() != config.operator_fingerprint()
    # Changing the requested layout without renewed approval invalidates both outputs.
    for codex in (True, False):
        with pytest.raises(ValueError):
            package(deployment.registration, public_key=key, codex=codex)

    deployment.attest()
    approved = deployment.registration
    assert package(approved, public_key=key) == portable
    codex_archive = package(approved, public_key=key, codex=True)
    assert package(approved, public_key=key, codex=True) == codex_archive
    with zipfile.ZipFile(io.BytesIO(portable)) as common, zipfile.ZipFile(io.BytesIO(codex_archive)) as archive:
        assert sorted(archive.namelist()) == [".codex-plugin/plugin.json", "mcp.json", "skills/riskhub/SKILL.md"]
        spec = json.loads(common.read("plugin.json"))
        assert json.loads(archive.read(".codex-plugin/plugin.json")) == {
            **{name: spec[name] for name in ("name", "version", "description")},
            "interface": spec["extensions"]["com.openai"]["interface"],
            "skills": "./skills/",
            "mcpServers": "./mcp.json",
        }
        for path in ("mcp.json", "skills/riskhub/SKILL.md"):
            assert archive.read(path) == common.read(path)
    assert deployment.secret.encode() not in codex_archive
    for field in ("client_secret_sha256", "workspace", "interaction_key", "installation_id", "callback"):
        assert deployment.data[field].encode() not in codex_archive
    deployment.data["codex_package"] = "other"
    deployment.save()
    with pytest.raises(ValueError):
        _ = deployment.registration


@pytest.mark.asyncio
async def test_codex_cli_writes_a_private_archive_only_once_for_the_approved_registration(
    deployment, monkeypatch, tmp_path
):
    import sys
    import zipfile

    from scripts.mcp_package import main

    deployment.data["codex_package"] = "compatibility"
    deployment.attest()
    path = tmp_path / "private.zip"
    monkeypatch.setenv("MCP_RELEASE_PUBLIC_KEY", deployment.settings.mcp_release_public_key)
    args = ["packaging", "--registration", str(deployment.file), "--codex", "--output", str(path)]
    monkeypatch.setattr(sys, "argv", args)
    main()
    assert path.stat().st_mode & 0o777 == 0o600
    with zipfile.ZipFile(path) as archive:
        assert ".codex-plugin/plugin.json" in archive.namelist()
    payload = path.read_bytes()
    for rejected in (args, ["packaging", "--schema", "--codex"]):
        monkeypatch.setattr(sys, "argv", rejected)
        with pytest.raises(SystemExit) as failure:
            main()
        assert failure.value.code != 0
    assert path.read_bytes() == payload


@pytest.mark.asyncio
async def test_reenable_preserves_verified_workspace_and_rotates_authority(
    client_factory, db_session, deployment, test_user_platform_admin
):
    previous = await deployment.approve(db_session)
    original_epoch = previous.epoch
    async with client_factory(current_user=test_user_platform_admin, settings=deployment.settings) as client:
        disabled = await client.post(URL, json={"action": "disable", "revision": previous.revision})
        assert disabled.json()["state"] == "disabled"
        assert not await active_registration(db_session, deployment.settings)
        resumed = await client.post(URL, json={"action": "enable", "revision": disabled.json()["revision"]})
        assert resumed.json()["state"] == "ready"
        assert (await db_session.get(PluginPolicy, 1)).epoch != original_epoch


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"issuer": "https://web.example.test/moved"},
        {"resource": "http://insecure.example.test"},
        {"callback": "https://user@web.example.test"},
        {"callback": "https://web.example.test/../other"},
        {"callback": "https://web.example.test/login?token=hidden"},
        {"client_secret_sha256": "0" * 64},
        {"unexpected": True},
    ],
)
async def test_fail_closed_on_invalid_registration(bad, deployment):
    from app.integrations.mcp.registration import assess

    deployment.data.update(bad)
    deployment.save()
    assert assess(deployment.settings, deployment.identity) == (None, "invalid")


@pytest.mark.asyncio
async def test_operator_evidence_is_separate_and_mock_login_never_activates(deployment):
    from app.integrations.mcp.registration import assess

    mock = deployment.settings.model_copy(update={"mock_auth_enabled": True})
    assert assess(mock, deployment.identity) == (None, "identity")
    deployment.data["codex"]["reference"] = deployment.data["chatgpt"]["reference"]
    deployment.save()
    assert assess(deployment.settings, deployment.identity) == (None, "invalid")
