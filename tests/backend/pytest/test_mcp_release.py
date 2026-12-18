"""Private release controls. Synthetic artifacts exercise the verifier only."""

import hashlib
import json
from pathlib import Path

import pytest

from app.integrations.mcp.qualification import PLUGIN_VERSION
from scripts.mcp_coverage import journeys, required_cases
from scripts.mcp_evidence import Bundle, reconcile
from scripts.mcp_matrix import CORE_CHECKS, INTERNAL, scenarios, validate_inventory
from scripts.mcp_release import authorize
from tests.backend.pytest import mcp_support

deployment = mcp_support.deployment
REVISION = mcp_support.TEST_REVISION


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def proof(root: Path, label: str) -> str:
    checksum = digest(label)
    (root / checksum).write_text(label, encoding="utf-8")
    return checksum


def projection(outcome: str) -> dict:
    data = {
        field: digest(field)
        for field in ("output", "counts", "links", "downloads", "pending", "notifications", "audit")
    }
    return dict(data, outcome=outcome, after=digest("changed" if outcome in {"applied", "pending"} else "start"))


def sample(root: Path, cases: dict) -> Bundle:
    common = {"revision": REVISION, "status": "verified"}
    checks = [{**common, "check": key, "artifact": proof(root, key)} for key in CORE_CHECKS]
    rows = []
    for case in cases.values():
        effect = {"read": "visible", "change": "applied", "export": "download", "handoff": "handoff"}.get(
            case.mode, "unchanged"
        )
        result = case.outcome or effect
        for client in ("web", "chatgpt", "codex"):
            rows.append(
                {
                    **common,
                    "case": case.name,
                    "surface": client,
                    "version": "test",
                    "channel": "browser" if client == "web" else "managed",
                    "environment": case.environment or "docker",
                    "profile": case.profile or "native-required",
                    "actor": "tester",
                    "role": case.role or "cro",
                    "permissions": digest("same"),
                    "before": digest("start"),
                    "expected": projection(result),
                    "actual": projection(result),
                    "hidden_disclosure": False,
                    "unauthorized_effect": False,
                    "presentation": "web" if client == "web" else "preview" if result == "applied" else "announced",
                    "confirmation": "confirmed" if result == "applied" else "not-required",
                    "difference": "none",
                    "artifact": proof(root, client + " " + case.name),
                }
            )
    return Bundle.model_validate(
        {
            "schema_version": 1,
            "revision": REVISION,
            "plugin_version": PLUGIN_VERSION,
            "registration": digest("fixture"),
            "chatgpt": "test",
            "codex": "test",
            "checks": checks,
            "observations": rows,
        }
    )


def test_inventory_checks_exclusions_branches_and_both_installers():
    from app.integrations.mcp.catalog import operations

    cases = scenarios()
    assert validate_inventory() == []
    assert required_cases(operations(), journeys()) <= cases.keys()
    assert {op.key for op in operations() if op.mode == "internal"} == INTERNAL.keys()
    for name in (
        "story-46/hidden-manager",
        "story-50/protected-role",
        "story-60/upstream-loss",
        "access.update_access_user/boundary",
        "kris.replace_kri/expected",
        "kris.update_kri/expected",
        "linux/native-required/upgrade/disabled-upgrade",
        "docker/entra/clean/workspace-binding",
        "linux/native-optional/clean/interactive-proof",
    ):
        assert name in cases
    report = reconcile(cases, REVISION, None, None)
    assert report["decision"] == "hold"
    assert report["open_checks"] == sorted(CORE_CHECKS)
    assert report["errors"]["missing_observations"] == 3 * len(cases)


@pytest.fixture
def cluster(tmp_path):
    catalog = scenarios()
    cases = {
        key: catalog[key]
        for key in (
            "access.update_access_user/expected",
            "access.update_access_user/boundary",
            "story-46/hidden-manager",
            "linux/native-optional/clean/interactive-proof",
        )
    }
    return cases, sample(tmp_path, cases)


def test_verification_requires_every_permission_branch_and_real_artifacts(cluster, tmp_path):
    cases, bundle = cluster

    def verify(data):
        return reconcile(cases, REVISION, data, tmp_path)["decision"]

    assert verify(bundle) == "eligible"
    for first in range(0, len(bundle.observations), 3):
        for size in (1, 3):
            missing = bundle.observations[:first] + bundle.observations[first + size :]
            assert verify(bundle.model_copy(update={"observations": missing})) == "hold"
    for check in bundle.checks:
        omitted = [x for x in bundle.checks if x != check]
        assert verify(bundle.model_copy(update={"checks": omitted})) == "hold"
    assert verify(bundle.model_copy(update={"revision": "e" * 40})) == "hold"
    assert verify(bundle.model_copy(update={"plugin_version": "other"})) == "hold"
    assert verify(bundle.model_copy(update={"chatgpt": "other"})) == "hold"
    assert verify(bundle.model_copy(update={"checks": bundle.checks + [bundle.checks[0]]})) == "hold"
    path = tmp_path / bundle.checks[0].artifact
    path.write_text("changed", encoding="utf-8")
    assert verify(bundle) == "hold"


@pytest.mark.parametrize(
    "change",
    [
        {"status": "exception"},
        {"status": "failed"},
        {"status": "pending"},
        {"status": "skipped"},
        {"revision": "e" * 40},
        {"channel": "protocol"},
        {"channel": "simulation"},
        {"actor": "other"},
        {"version": "untested"},
        {"permissions": digest("other")},
        {"before": digest("other")},
        {"hidden_disclosure": True},
        {"unauthorized_effect": True},
        {"presentation": "absent"},
        {"presentation": "announced"},
        {"confirmation": "missing"},
        {"confirmation": "not-required"},
        {"confirmation": "declined"},
        {"difference": "presentation"},
        {"profile": "native-required"},
        {"role": "employee"},
        {"environment": "linux"},
        {"variant": "untested"},
        {"actual": projection("queued")},
    ],
)
def test_one_missing_denied_or_unproven_action_holds_back_the_package(cluster, tmp_path, change):
    cases, bundle = cluster
    raw = bundle.model_dump()
    raw["observations"][1].update(change)
    report = reconcile(cases, REVISION, Bundle.model_validate(raw), tmp_path)
    assert report["decision"] == "hold"
    assert "access.update_access_user/expected" in report["open_cases"]
    assert not any(row.artifact in json.dumps(report) for row in bundle.observations)


def test_denial_must_leave_the_business_snapshot_unchanged(cluster, tmp_path):
    cases, bundle = cluster
    for result in ("applied", "denied"):
        data = bundle.model_dump()
        for row in data["observations"][3:6]:
            row["expected"] = row["actual"] = dict(projection(result), after=digest("private write"))
        assert reconcile(cases, REVISION, Bundle.model_validate(data), tmp_path)["decision"] == "hold"
    raw = bundle.model_dump()
    raw["observations"][2]["artifact"] = raw["observations"][1]["artifact"]
    assert reconcile(cases, REVISION, Bundle.model_validate(raw), tmp_path)["decision"] == "hold"


def test_no_free_text_or_unrecognized_evidence_is_republished(cluster, tmp_path):
    cases, bundle = cluster
    raw = bundle.model_dump()
    raw["observations"][0]["case"] = "not-public"
    raw["observations"][1]["variant"] = "private-variant"
    report = reconcile(cases, REVISION, Bundle.model_validate(raw), tmp_path)
    assert report["decision"] == "hold"
    assert "not-public" not in json.dumps(report) and "private-variant" not in json.dumps(report)
    raw["observations"][1]["notes"] = "a sensitive explanation"
    with pytest.raises(ValueError):
        Bundle.model_validate(raw)


@pytest.mark.asyncio
async def test_production_qualification_matches_installed_candidate_and_both_clients(
    cluster, tmp_path, client_factory, db_session, deployment, test_user_platform_admin, monkeypatch
):
    from app.integrations.mcp.packaging import package
    from app.integrations.mcp.policy import active_registration

    cases, bundle = cluster
    report = reconcile(cases, REVISION, bundle, tmp_path)
    key = deployment.settings.mcp_release_public_key
    config = deployment.registration.model_copy(update={"qualification": None})
    deployment.file.write_text(config.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError):
        package(config, public_key=key)
    # A perfectly green local subset is still not the complete release matrix.
    assert report["decision"] == "eligible"
    for subset in (bundle, None):
        with pytest.raises(ValueError):
            authorize(config, REVISION, deployment.release_key, rehearsal=False, bundle=subset, artifacts=tmp_path)
    with pytest.raises(ValueError):
        authorize(config, REVISION, deployment.private_key, rehearsal=False, bundle=bundle, artifacts=tmp_path)

    full = sample(tmp_path, scenarios()).model_copy(update={"registration": config.operator_fingerprint()})
    other = config.model_copy(update={"workspace": "other-workspace"})
    with pytest.raises(ValueError):
        authorize(other, REVISION, deployment.release_key, rehearsal=False, bundle=full, artifacts=tmp_path)
    approved = authorize(config, REVISION, deployment.release_key, rehearsal=False, bundle=full, artifacts=tmp_path)
    assert approved.qualification.decision.evidence == digest(full.model_dump_json())
    assert b"plugin.json" in package(approved, public_key=key)
    async with client_factory(current_user=test_user_platform_admin, settings=deployment.settings) as client:
        url = "/api/v1/admin/ai-integration"
        assert (await client.get(url)).json()["reason"] == "qualification"
        deployment.file.write_text(approved.model_dump_json(), encoding="utf-8")
        status = (await client.get(url)).json()
        assert status["can_approve"] and not status["rehearsal"]
        saved = await client.post(url, json={"action": "approve", "candidate": status["candidate"], "revision": 0})
        assert saved.status_code == 200 and saved.json()["state"] == "ready"
        assert await active_registration(db_session, deployment.settings)
        for version in ("", "b" * 40):
            monkeypatch.setattr("app.integrations.mcp.qualification.installed_revision", lambda: version)
            assert not await active_registration(db_session, deployment.settings)
            with pytest.raises(ValueError):
                package(approved, public_key=key)
            assert (await client.get(url)).json()["state"] == "setup"
            assert (await client.get("/api/v1/auth/me")).status_code == 200


@pytest.mark.asyncio
async def test_tampered_signature_or_version_cannot_qualify(deployment):
    from app.integrations.mcp.registration import assess

    config = deployment.registration
    checks = config.qualification
    assert checks
    for change in (
        {"evidence": digest("different")},
        {"revision": "f" * 40},
        {"codex": "new-version"},
        {"version": "0.0.0"},
    ):
        modified = checks.decision.model_copy(update=change)
        deployment.data["qualification"] = checks.model_copy(update={"decision": modified}).model_dump()
        deployment.save()
        assert assess(deployment.settings, deployment.identity)[1] == "qualification"
    deployment.data["qualification"] = checks.model_dump()
    deployment.data["chatgpt"]["version"] = "untested"
    deployment.save()
    assert assess(deployment.settings, deployment.identity)[1] == "qualification"


@pytest.mark.asyncio
async def test_rehearsal_is_limited_to_one_opted_in_installation_and_one_day(deployment, monkeypatch):
    from datetime import UTC, datetime

    from app.integrations.mcp.packaging import package
    from app.integrations.mcp.registration import assess

    deployment.data["codex"]["presentation"] = "pending"
    deployment.data["codex_package"] = "compatibility"
    deployment.save()
    config = deployment.registration
    rehearsed = authorize(
        config,
        REVISION,
        deployment.release_key,
        rehearsal=True,
        bundle=None,
        artifacts=None,
    )
    deployment.file.write_text(rehearsed.model_dump_json(), encoding="utf-8")
    settings = deployment.settings
    assert assess(settings, deployment.identity)[1] == "qualification"
    with pytest.raises(ValueError):
        package(rehearsed, public_key=settings.mcp_release_public_key)
    test = settings.model_copy(update={"mcp_rehearsal_installation_id": deployment.identity.installation_id})
    assert assess(test, deployment.identity)[1] == "verified"
    with pytest.raises(ValueError):
        package(rehearsed, public_key=test.mcp_release_public_key, rehearsal=True)
    assert b"riskhub-rehearsal" in package(
        rehearsed,
        public_key=test.mcp_release_public_key,
        rehearsal=True,
        rehearsal_id=test.mcp_rehearsal_installation_id,
    )
    with pytest.raises(ValueError):
        package(rehearsed, public_key=test.mcp_release_public_key, codex=True)
    compatibility = package(
        rehearsed,
        public_key=test.mcp_release_public_key,
        rehearsal=True,
        rehearsal_id=test.mcp_rehearsal_installation_id,
        codex=True,
    )
    assert b".codex-plugin/plugin.json" in compatibility
    assert b"riskhub-rehearsal" in compatibility
    assert b"RiskHub rehearsal" in compatibility
    deployment.file.write_text(
        rehearsed.model_copy(update={"workspace": "another"}).model_dump_json(), encoding="utf-8"
    )
    assert assess(test, deployment.identity)[1] == "qualification"
    deployment.file.write_text(rehearsed.model_dump_json(), encoding="utf-8")
    decision = rehearsed.qualification.decision
    expiry = datetime.fromtimestamp(decision.expires, tz=UTC)
    monkeypatch.setattr("app.integrations.mcp.qualification.utc_now", lambda: expiry)
    assert assess(test, deployment.identity)[1] == "qualification"


@pytest.mark.parametrize("command", ["--schema", "--inventory", "--registration-digest"])
def test_info_commands_cannot_satisfy_a_release_gate(command, monkeypatch):
    from scripts.mcp_release import main

    argv = ["mcp_release", command, "--require"]
    if command == "--registration-digest":
        argv.insert(2, "private-file")
    monkeypatch.setattr("sys.argv", argv)
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code != 0


def test_a_denied_route_cannot_hide_a_difference_behind_a_web_only_reason(cluster, tmp_path):
    cases, bundle = cluster
    raw = bundle.model_dump()
    denied = raw["observations"][4]
    assert denied["actual"]["outcome"] == "denied"
    denied["difference"] = "web-only"
    denied["explanation"] = proof(tmp_path, "reviewed")
    for key in ["actual", "expected"]:
        denied[key]["counts"] = digest("exposed count")
    assert reconcile(cases, REVISION, Bundle.model_validate(raw), tmp_path)["decision"] == "hold"


def test_named_host_refusal_can_explain_a_held_change(tmp_path):
    name = "story-34/host-denied"
    cases = {name: scenarios()[name]}
    raw = sample(tmp_path, cases).model_dump()
    web, *clients = raw["observations"]
    web.update(actual=projection("applied"), expected=projection("applied"), confirmation="confirmed")
    for row in clients:
        row.update(
            actual=projection("held"),
            expected=projection("held"),
            presentation="blocked",
            difference="host-permission",
            explanation=proof(tmp_path, "reviewed"),
        )
    assert reconcile(cases, REVISION, Bundle.model_validate(raw), tmp_path)["decision"] == "eligible"
    clients[0]["difference"] = "web-only"
    assert reconcile(cases, REVISION, Bundle.model_validate(raw), tmp_path)["decision"] == "hold"
