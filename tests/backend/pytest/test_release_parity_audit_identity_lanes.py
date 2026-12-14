"""ADR-019 section 5: release parity records one status per identity deployment-method lane."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.production_contract import (
    IDENTITY_METHOD_SECRET_FILES,
    IDENTITY_PROFILE_CHOICES,
    foreign_identity_method_inputs,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SECURITY_SCRIPTS = REPO_ROOT / "scripts" / "security"
if str(SECURITY_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SECURITY_SCRIPTS))

LANES = importlib.import_module("release_parity_audit.identity_lanes")
DECISION = importlib.import_module("release_parity_audit.decision")
REPORTING = importlib.import_module("release_parity_audit.reporting")
CLI = importlib.import_module("release_parity_audit.cli")
ENV_PREPARATION = importlib.import_module("release_parity_audit.env_preparation")

CANDIDATE_SHA = "c" * 40
# The recorder's suffix policy is the one source of Microsoft identity hosts.
RECORDER = importlib.import_module("tests.backend.pytest._native_egress_recorder")
REQUIRED_BLOCKED_WILDCARDS = [f"*.{suffix}" for suffix in RECORDER.MICROSOFT_IDENTITY_SUFFIXES]
ALL_LANE_IDS = (
    "entra-docker",
    "entra-linux",
    "custom-docker-required",
    "custom-docker-optional",
    "custom-linux-required",
    "custom-linux-optional",
)
SHARED_SECRET_FILES = {"database_url", "secret_key", "redis_password"}


def _lane(lane_id: str):
    return next(lane for lane in LANES.IDENTITY_LANES if lane.id == lane_id)


def _parse_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def _check(check_id: str, status: str):
    return LANES.LaneCheckResult(check_id=check_id, status=status, reason=f"{check_id} {status}")


def _all_checks(lane, status: str = "PASS"):
    return [
        _check(check_id, "SKIPPED_BY_OWNER" if check_id in LANES.OWNER_SKIPPED_CHECKS else status)
        for check_id in LANES.lane_checks(lane)
    ]


_DROP = object()  # override sentinel: remove the field from the result


def _negative_network_payload(lane, /, **overrides):
    payload = {
        "schema": LANES.NEGATIVE_NETWORK_SCHEMA,
        "lane": lane.id,
        "method": lane.method,
        "target": lane.target,
        "mfa_policy": lane.mfa_policy,
        "candidate_git_sha": CANDIDATE_SHA,
        "status": "PASS",
        "microsoft_identity_connection_attempts": 0,
        "blocked_hosts": ["login.microsoftonline.com", "graph.microsoft.com", *REQUIRED_BLOCKED_WILDCARDS],
        "journeys": list(LANES.NEGATIVE_NETWORK_REQUIRED_JOURNEYS),
        "exit_code": 0,
        "process_exits": [
            {"process": "alembic upgrade", "exit_code": 0},
            {"process": "uvicorn app.main:app", "exit_code": -15, "stopped_by_lane": True},
        ],
        "command": "pytest tests/example_negative_network.py",
        "attempts": [],
        "observed_events": 412,
        "internal_destinations": ["127.0.0.1:5432", "127.0.0.1:6379", "127.0.0.1:41025"],
        "internal_dependencies": {
            "postgres": "localhost:5432",
            "redis": "localhost:6379",
            "smtp": "localhost:41025",
        },
        "images": {"runtime": "riskhub-negative-network-backend", "dbtasks": "riskhub-negative-network-dbtasks"},
        "image_ids": {"runtime": "sha256:" + "a" * 64, "dbtasks": "sha256:" + "b" * 64},
        "boundary": {
            "network": "riskhub-negnet-internal",
            "dns_sinkhole": True,
            "forward_blocked": True,
            "input_blocked": True,
            "rules_present_after_run": True,
            "probe_results": {
                "external_tcp": "blocked",
                "microsoft_dns": "blocked",
                "external_dns_udp": "blocked",
                "host_input": "blocked",
            },
            "control": {"internal_tcp": "reachable"},
            "probe_stages": ["before_run", "after_run"],
            "reject_rule_hits": 4,
            "rules": [
                "-A FORWARD -j DOCKER-USER (FORWARD position 1)",
                "-I DOCKER-USER -i rhnn0123abcd -j RISKHUB-NEGNET-0123ABCD (position 1)",
            ],
        },
    }
    for key, value in overrides.items():
        if value is _DROP:
            payload.pop(key, None)
        else:
            payload[key] = value
    return payload


def _write_negative_network(results_dir: Path, lane, /, **overrides) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"{lane.id}.json"
    path.write_text(json.dumps(_negative_network_payload(lane, **overrides)), encoding="utf-8")
    return path


# --- lane matrix and status semantics -------------------------------------------------


def test_lane_matrix_is_exactly_the_adr_019_method_target_policy_lanes() -> None:
    lanes = LANES.IDENTITY_LANES
    assert tuple(lane.id for lane in lanes) == ALL_LANE_IDS
    for lane in lanes:
        assert lane.method in IDENTITY_PROFILE_CHOICES
        assert lane.target in {"docker", "linux"}
        assert (lane.mfa_policy is None) == (lane.method == "entra")
    assert {lane.id for lane in lanes if lane.mandatory} == {
        "custom-docker-required",
        "custom-docker-optional",
    }
    assert LANES.LANE_STATUSES == ("PASS", "FAIL", "INFRA_BLOCKED", "SKIPPED_BY_OWNER")


def test_owner_skips_cover_only_real_tenant_and_linux_runtime_journeys() -> None:
    assert set(LANES.OWNER_SKIPPED_CHECKS) == {"entra_real_tenant", "linux_runtime"}
    for lane in LANES.IDENTITY_LANES:
        checks = LANES.lane_checks(lane)
        # Still-applicable checks run in every lane, including skipped ones.
        assert {"method_config", "mixed_method_refused", "runtime_render"} <= set(checks)
        assert ("entra_real_tenant" in checks) == (lane.method == "entra")
        assert ("entra_stubbed_graph_contracts" in checks) == (lane.method == "entra")
        assert ("linux_runtime" in checks) == (lane.target == "linux")
        assert ("linux_packaging_static" in checks) == (lane.target == "linux")
        assert ("negative_network" in checks) == (lane.mandatory)
        if lane.mandatory:
            assert not set(checks) & set(LANES.OWNER_SKIPPED_CHECKS)


@pytest.mark.parametrize("lane_id", ["entra-docker", "entra-linux", "custom-linux-required"])
def test_skipped_by_owner_never_counts_as_pass(lane_id: str) -> None:
    lane = _lane(lane_id)
    status = LANES.aggregate_lane_status(lane, _all_checks(lane))
    assert status == "SKIPPED_BY_OWNER"
    assert status != "PASS"
    payload = LANES.summarize_lanes(
        [LANES.LaneRecord(lane=lane, checks=tuple(_all_checks(lane)))],
        candidate_git_sha=CANDIDATE_SHA,
        negative_network_dir=Path("/unused"),
    )
    assert payload["status_counts"]["PASS"] == 0
    assert payload["status_counts"]["SKIPPED_BY_OWNER"] == 1
    assert payload["owner_skipped_lanes"] == [lane_id]
    assert payload["lanes"][0]["owner_amendment"] == LANES.OWNER_AMENDMENT


def test_failed_still_applicable_check_in_skipped_lane_is_fail_not_skip() -> None:
    lane = _lane("entra-docker")
    checks = [
        _check(c.check_id, "FAIL") if c.check_id == "entra_stubbed_graph_contracts" else c
        for c in _all_checks(lane)
    ]
    assert LANES.aggregate_lane_status(lane, checks) == "FAIL"
    assert LANES.lane_blocks_release(lane, "FAIL")


def test_owner_skip_claimed_for_a_mandatory_or_unlisted_check_fails() -> None:
    lane = _lane("custom-docker-required")
    forged = [
        _check(c.check_id, "SKIPPED_BY_OWNER") if c.check_id == "negative_network" else c
        for c in _all_checks(lane)
    ]
    assert LANES.aggregate_lane_status(lane, forged) == "FAIL"
    entra = _lane("entra-docker")
    forged_entra = [
        _check(c.check_id, "SKIPPED_BY_OWNER") if c.check_id == "method_config" else c
        for c in _all_checks(entra)
    ]
    assert LANES.aggregate_lane_status(entra, forged_entra) == "FAIL"


def test_missing_or_unknown_check_results_are_never_pass() -> None:
    lane = _lane("custom-docker-optional")
    assert LANES.aggregate_lane_status(lane, []) == "INFRA_BLOCKED"
    partial = [c for c in _all_checks(lane) if c.check_id != "negative_network"]
    assert LANES.aggregate_lane_status(lane, partial) == "INFRA_BLOCKED"
    bogus = [*_all_checks(lane)[:-1], _check(_all_checks(lane)[-1].check_id, "GREEN")]
    assert LANES.aggregate_lane_status(lane, bogus) == "FAIL"
    assert LANES.aggregate_lane_status(lane, _all_checks(lane)) == "PASS"


def test_release_blocks_unless_lane_passes_or_is_an_authorized_owner_skip() -> None:
    mandatory = _lane("custom-docker-required")
    optional_lane = _lane("custom-linux-optional")
    assert not LANES.lane_blocks_release(mandatory, "PASS")
    for status in ("FAIL", "INFRA_BLOCKED", "SKIPPED_BY_OWNER"):
        assert LANES.lane_blocks_release(mandatory, status)
    assert not LANES.lane_blocks_release(optional_lane, "SKIPPED_BY_OWNER")
    assert LANES.lane_blocks_release(optional_lane, "INFRA_BLOCKED")


# --- negative-network interface (agent-independent result file) ---------------------


def test_missing_negative_network_result_blocks_the_mandatory_lane(tmp_path: Path) -> None:
    lane = _lane("custom-docker-required")
    result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
    assert result.check_id == "negative_network"
    assert result.status == "INFRA_BLOCKED"
    assert str(tmp_path / "custom-docker-required.json") in result.reason
    checks = [result if c.check_id == "negative_network" else c for c in _all_checks(lane)]
    assert LANES.aggregate_lane_status(lane, checks) == "INFRA_BLOCKED"


def test_passing_negative_network_result_for_this_lane_and_candidate_passes(tmp_path: Path) -> None:
    lane = _lane("custom-docker-optional")
    path = _write_negative_network(tmp_path, lane)
    result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
    assert result.status == "PASS", result.reason
    assert result.details["microsoft_identity_connection_attempts"] == 0
    assert str(path) in result.evidence


@pytest.mark.parametrize(
    ("overrides", "expected", "fragment"),
    [
        ({"microsoft_identity_connection_attempts": 1}, "FAIL", "attempt"),
        ({"microsoft_identity_connection_attempts": True}, "FAIL", "attempt"),
        ({"microsoft_identity_connection_attempts": None}, "FAIL", "attempt"),
        ({"status": "FAIL"}, "FAIL", "FAIL"),
        ({"status": "INFRA_BLOCKED", "reason": "no docker"}, "INFRA_BLOCKED", "no docker"),
        ({"status": "SKIPPED_BY_OWNER"}, "FAIL", "status"),
        ({"lane": "custom-docker-optional"}, "FAIL", "lane"),
        ({"mfa_policy": "optional"}, "FAIL", "mfa_policy"),
        ({"candidate_git_sha": "d" * 40}, "FAIL", "candidate"),
        ({"schema": "something-else"}, "FAIL", "schema"),
        ({"exit_code": 1}, "FAIL", "exit"),
        ({"exit_code": False}, "FAIL", "exit"),
        ({"exit_code": 0.0}, "FAIL", "exit"),
        ({"exit_code": "0"}, "FAIL", "exit"),
        ({"blocked_hosts": ["example.com"]}, "FAIL", "*.microsoftonline.com"),
        ({"blocked_hosts": ["login.microsoftonline.com", *REQUIRED_BLOCKED_WILDCARDS[1:]]}, "FAIL",
         "*.microsoftonline.com"),
        ({"blocked_hosts": []}, "FAIL", "blocked_hosts"),
        ({"journeys": ["startup", "login"]}, "FAIL", "journeys"),
    ],
)
def test_negative_network_result_must_prove_zero_attempts_for_this_lane(
    tmp_path: Path, overrides, expected: str, fragment: str
) -> None:
    lane = _lane("custom-docker-required")
    _write_negative_network(tmp_path, lane, **overrides)
    result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
    assert result.status == expected
    assert fragment in result.reason


# #208 criteria 17/24 (R2-A17, R2-A24): the native Docker matrix row is "fresh install,
# bootstrap/enrollment, password+MFA, recovery, administration, upgrade/restore".
# Written out literally, not derived from the evaluator constant under test.
NATIVE_DOCKER_JOURNEYS = (
    "startup", "onboarding", "login", "refresh", "admin", "status", "recovery", "doctor", "upgrade", "restore",
)


def test_negative_network_required_journeys_include_upgrade_and_restore() -> None:
    assert set(LANES.NEGATIVE_NETWORK_REQUIRED_JOURNEYS) == set(NATIVE_DOCKER_JOURNEYS)


@pytest.mark.parametrize("dropped", NATIVE_DOCKER_JOURNEYS)
def test_negative_network_result_lacking_any_native_docker_journey_is_not_pass(tmp_path: Path, dropped: str) -> None:
    """Seeded omission: a PASS-labelled result without one journey (e.g. restore) fails its lane."""
    lane = _lane("custom-docker-optional")
    journeys = [name for name in NATIVE_DOCKER_JOURNEYS if name != dropped]
    _write_negative_network(tmp_path, lane, journeys=journeys)
    result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
    assert result.status == "FAIL"
    assert result.reason == f"negative-network result does not cover journeys: {dropped}"
    _write_negative_network(tmp_path, lane, journeys=list(NATIVE_DOCKER_JOURNEYS))
    assert LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).status == "PASS"


_MICROSOFT_ATTEMPT = {"event": "connect", "host": "login.microsoftonline.com", "port": 443, "violation": "microsoft"}
_EXTERNAL_ATTEMPT = {"event": "connect", "host": "203.0.113.9", "port": 443, "violation": "external"}
_BOUNDARY = _negative_network_payload(_lane("custom-docker-required"))["boundary"]


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        # Vacuous runs: nothing observed, no internal traffic, no images (R1-P3 PoC).
        ({"observed_events": 0}, "observed_events"),
        ({"observed_events": _DROP}, "observed_events"),
        ({"observed_events": True}, "observed_events"),
        ({"internal_destinations": []}, "internal_destinations"),
        ({"internal_dependencies": _DROP}, "internal_dependencies"),
        ({"internal_dependencies": {"postgres": "localhost:5432", "redis": "localhost:6379"}}, "smtp"),
        ({"internal_destinations": ["127.0.0.1:5432", "127.0.0.1:6379"]}, "smtp"),
        ({"images": None}, "runtime image"),
        ({"images": {"runtime": "riskhub-negative-network-backend", "dbtasks": ""}}, "dbtasks image"),
        ({"image_ids": _DROP}, "image_ids.runtime"),
        ({"image_ids": {"runtime": "sha256:" + "a" * 64, "dbtasks": "riskhub:latest"}}, "image_ids.dbtasks"),
        ({"image_ids": {"runtime": "sha256:" + "A" * 64, "dbtasks": "sha256:" + "b" * 64}}, "image_ids.runtime"),
        # The docker network boundary must be recorded and proven closed.
        ({"boundary": _DROP}, "boundary"),
        ({"boundary": {**_BOUNDARY, "network": ""}}, "network"),
        ({"boundary": {**_BOUNDARY, "dns_sinkhole": "true"}}, "dns_sinkhole"),
        ({"boundary": {**_BOUNDARY, "forward_blocked": False}}, "forward_blocked"),
        ({"boundary": {**_BOUNDARY, "network": 7}}, "network"),
        ({"boundary": {**_BOUNDARY, "input_blocked": False}}, "input_blocked"),
        ({"boundary": {**_BOUNDARY, "input_blocked": 1}}, "input_blocked"),
        ({"boundary": {**_BOUNDARY, "rules_present_after_run": False}}, "rules_present_after_run"),
        ({"boundary": {k: v for k, v in _BOUNDARY.items() if k != "rules_present_after_run"}},
         "rules_present_after_run"),
        # R3-2: the producer must have verified FORWARD enters DOCKER-USER first.
        ({"boundary": {k: v for k, v in _BOUNDARY.items() if k != "rules"}}, "FORWARD"),
        ({"boundary": {**_BOUNDARY, "rules": _BOUNDARY["rules"][1:]}}, "FORWARD"),
        ({"boundary": {**_BOUNDARY, "rules": "-A FORWARD -j DOCKER-USER (FORWARD position 1)"}}, "FORWARD"),
        ({"boundary": {**_BOUNDARY, "probe_results": {"external_tcp": "blocked"}}}, "microsoft_dns"),
        *(
            ({"boundary": {**_BOUNDARY, "probe_results": {**_BOUNDARY["probe_results"], probe: outcome}}}, probe)
            for probe in ("external_tcp", "microsoft_dns", "external_dns_udp", "host_input")
            for outcome in ("reachable", "Blocked", None)
        ),
        ({"boundary": {**_BOUNDARY, "probe_results": None}}, "external_dns_udp"),
        ({"boundary": {k: v for k, v in _BOUNDARY.items() if k != "control"}}, "control probe"),
        ({"boundary": {**_BOUNDARY, "control": {"internal_tcp": "blocked"}}}, "control probe"),
        ({"boundary": {**_BOUNDARY, "control": "reachable"}}, "control probe"),
        ({"boundary": {**_BOUNDARY, "probe_stages": ["before_run"]}}, "probe_stages"),
        ({"boundary": {**_BOUNDARY, "probe_stages": ["after_run"]}}, "probe_stages"),
        ({"boundary": {k: v for k, v in _BOUNDARY.items() if k != "probe_stages"}}, "probe_stages"),
        ({"boundary": {**_BOUNDARY, "reject_rule_hits": 0}}, "reject rule"),
        ({"boundary": {**_BOUNDARY, "reject_rule_hits": -1}}, "reject rule"),
        ({"boundary": {**_BOUNDARY, "reject_rule_hits": True}}, "reject rule"),
        ({"boundary": {**_BOUNDARY, "reject_rule_hits": "4"}}, "reject rule"),
        ({"boundary": {k: v for k, v in _BOUNDARY.items() if k != "reject_rule_hits"}}, "reject rule"),
        # The count field must agree with the recorded attempts, which must be empty.
        ({"attempts": _DROP}, "attempts list"),
        ({"attempts": [_MICROSOFT_ATTEMPT]}, "attempts list records 1"),
        ({"attempts": [_EXTERNAL_ATTEMPT]}, "egress violation"),
        ({"attempts": ["login.microsoftonline.com"]}, "attempts list"),
        # A Microsoft destination fails whatever the producer labelled it (R2P-5).
        ({"attempts": [{**_MICROSOFT_ATTEMPT, "violation": None}]}, "attempts list records 1"),
        ({"attempts": [{**_MICROSOFT_ATTEMPT, "host": "GRAPH.microsoft.com.", "violation": False}]},
         "attempts list records 1"),
        ({"attempts": [{**_EXTERNAL_ATTEMPT, "violation": None}]}, "attempt(s) recorded"),
        ({"internal_destinations": ["127.0.0.1:5432", "127.0.0.1:6379", "127.0.0.1:41025",
                                    "login.microsoftonline.com:443"]}, "Microsoft identity destination"),
        # R3-5: every destination is a declared dependency host (or the bridge gateway);
        # an IP literal is never classified, so a Microsoft address cannot slip through.
        *(
            ({"internal_destinations": ["127.0.0.1:5432", "127.0.0.1:6379", "127.0.0.1:41025", extra]},
             "internal_destinations")
            for extra in ("20.190.128.1:5432", "40.126.0.1:443", "10.0.0.5:5432", "172.18.0.1:5432",
                          "localhost.attacker.example:5432", "0.0.0.0:5432", "5432", "127.0.0.1:https")
        ),
        # R3-5: the exit status is recomputed from process_exits with the producer's rule.
        ({"process_exits": [{"process": "uvicorn app.main:app", "exit_code": 1}]}, "process_exits"),
        ({"process_exits": [{"process": "alembic upgrade", "exit_code": 0},
                            {"process": "uvicorn app.main:app", "exit_code": 1}]}, "process_exits"),
        ({"process_exits": [{"process": "uvicorn app.main:app", "exit_code": -15, "stopped_by_lane": False}]},
         "process_exits"),
        ({"process_exits": [{"process": "uvicorn app.main:app", "exit_code": 143}]}, "process_exits"),
        ({"process_exits": [{"process": "uvicorn app.main:app", "exit_code": 137, "stopped_by_lane": True}]},
         "process_exits"),
        ({"process_exits": [{"process": "uvicorn app.main:app", "exit_code": -9, "stopped_by_lane": True}]},
         "process_exits"),
        ({"process_exits": [{"process": "alembic upgrade", "exit_code": False}]}, "process_exits"),
        ({"process_exits": [{"process": "alembic upgrade", "exit_code": "0"}]}, "process_exits"),
        ({"process_exits": [{"process": "alembic upgrade"}]}, "process_exits"),
        ({"process_exits": [{"process": "alembic upgrade", "exit_code": 0, "stopped_by_lane": "yes"}]},
         "process_exits"),
        ({"process_exits": ["alembic upgrade"]}, "process_exits"),
        ({"process_exits": []}, "process_exits"),
        ({"process_exits": {"exit_code": 0}}, "process_exits"),
        ({"process_exits": _DROP}, "process_exits"),
    ],
)
def test_vacuous_or_inconsistent_negative_network_result_fails(tmp_path: Path, overrides, fragment: str) -> None:
    lane = _lane("custom-docker-required")
    _write_negative_network(tmp_path, lane, **overrides)
    result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
    assert result.status == "FAIL"
    assert fragment in result.reason


def test_negative_network_destinations_may_be_the_recorded_bridge_gateway(tmp_path: Path) -> None:
    """R3-5: a Docker lane reaches its relays at the bridge gateway the boundary records, and only there."""
    lane = _lane("custom-docker-required")
    docker_run = {
        "internal_destinations": ["172.18.0.1:41001", "172.18.0.1:41002", "127.0.0.1:41025"],
        "internal_dependencies": {"postgres": "host.docker.internal:41001", "redis": "host.docker.internal:41002",
                                  "smtp": "localhost:41025"},
    }
    _write_negative_network(tmp_path, lane, **docker_run, boundary={**_BOUNDARY, "gateway": "172.18.0.1"})
    assert LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).status == "PASS"
    for boundary in ({**_BOUNDARY, "gateway": "172.18.0.9"}, _BOUNDARY, {**_BOUNDARY, "gateway": ["172.18.0.1"]}):
        _write_negative_network(tmp_path, lane, **docker_run, boundary=boundary)
        result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
        assert result.status == "FAIL" and "internal_destinations" in result.reason, result.reason


def test_negative_network_loopback_destinations_need_a_declared_localhost(tmp_path: Path) -> None:
    """R3-5: a loopback address stands for ``localhost`` only when a dependency declares it."""
    lane = _lane("custom-docker-required")
    declared = {"postgres": "db.internal:5432", "redis": "cache.internal:6379", "smtp": "mail.internal:41025"}
    named = ["db.internal:5432", "cache.internal:6379", "mail.internal:41025"]
    _write_negative_network(tmp_path, lane, internal_dependencies=declared, internal_destinations=named)
    assert LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).status == "PASS"
    _write_negative_network(tmp_path, lane, internal_dependencies=declared,
                            internal_destinations=[*named, "127.0.0.1:5432"])
    result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
    assert result.status == "FAIL" and "internal_destinations" in result.reason
    _write_negative_network(tmp_path, lane, internal_dependencies={**declared, "smtp": "localhost:41025"},
                            internal_destinations=[*named[:2], "127.0.0.1:41025", "::1:41025"])
    assert LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).status == "PASS"


@pytest.mark.parametrize(
    "exits",
    [
        [{"process": "alembic upgrade", "exit_code": 0}],
        [{"process": "uvicorn app.main:app", "exit_code": 0, "stopped_by_lane": True}],
        [{"process": "uvicorn app.main:app", "exit_code": 143, "stopped_by_lane": True}],
        [{"process": "uvicorn app.main:app", "exit_code": -15, "stopped_by_lane": True}],
    ],
)
def test_negative_network_lane_initiated_stops_count_as_success(tmp_path: Path, exits) -> None:
    lane = _lane("custom-docker-required")
    _write_negative_network(tmp_path, lane, process_exits=exits)
    assert LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).status == "PASS"


def test_negative_network_details_carry_the_reviewed_evidence(tmp_path: Path) -> None:
    lane = _lane("custom-docker-optional")
    _write_negative_network(tmp_path, lane)
    details = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).details
    expected = _negative_network_payload(lane)
    for key in ("schema", "candidate_git_sha", "mfa_policy", "exit_code", "observed_events",
                "blocked_hosts", "journeys", "image_ids", "boundary"):
        assert details[key] == expected[key]


@pytest.mark.parametrize(
    ("duplicate", "fragment"),
    [('"status": "FAIL", "status": "PASS"', "'status'"), ('"attempts": [{"violation": "microsoft"}], "attempts": []',
                                                         "'attempts'")],
)
def test_negative_network_result_with_a_repeated_key_fails(tmp_path: Path, duplicate: str, fragment: str) -> None:
    """Seeded bypass (R2P-5): a later duplicate key must not silently override an earlier one."""
    lane = _lane("custom-docker-required")
    text = json.dumps(_negative_network_payload(lane))
    (tmp_path / f"{lane.id}.json").write_text(text[:-1] + ", " + duplicate + "}", encoding="utf-8")
    result = LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA)
    assert result.status == "FAIL"
    assert fragment in result.reason


def test_malformed_negative_network_result_fails(tmp_path: Path) -> None:
    lane = _lane("custom-docker-required")
    (tmp_path / f"{lane.id}.json").write_text("{not json", encoding="utf-8")
    assert LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).status == "FAIL"
    (tmp_path / f"{lane.id}.json").write_text("[]", encoding="utf-8")
    assert LANES.evaluate_negative_network_result(lane, tmp_path, CANDIDATE_SHA).status == "FAIL"


# --- per-lane configuration: own template, own secrets, no foreign inputs ----------


@pytest.mark.parametrize("lane_id", ALL_LANE_IDS)
def test_each_lane_uses_only_its_own_template_and_secret_files(tmp_path: Path, lane_id: str) -> None:
    lane = _lane(lane_id)
    layout = LANES.prepare_lane_layout(lane, repo_root=REPO_ROOT, work_dir=tmp_path)
    own_template = {
        "entra": "scripts/deploy/templates/riskhub.env.example",
        "custom": "scripts/deploy/templates/riskhub-native.env.example",
    }[lane.method]
    assert layout.template == own_template
    template_values = _parse_env(REPO_ROOT / own_template)
    config = _parse_env(layout.config_path)
    expected_overrides = {"LOCAL_MFA_POLICY": lane.mfa_policy} if lane.mfa_policy else {}
    assert config == {**template_values, **expected_overrides}
    assert (config["AUTH_MODE"], config["DIRECTORY_PROVIDER"]) == IDENTITY_PROFILE_CHOICES[lane.method]

    present = set(os.listdir(layout.secret_dir))
    assert present == set(layout.secret_files)
    assert present <= SHARED_SECRET_FILES | set(IDENTITY_METHOD_SECRET_FILES[lane.method])
    assert SHARED_SECRET_FILES <= present
    assert not foreign_identity_method_inputs(lane.method, config, present)
    for name in present:
        mode = (layout.secret_dir / name).stat().st_mode & 0o777
        assert mode & 0o222 == 0 and mode & 0o007 == 0


def test_lane_layouts_never_share_files_between_methods(tmp_path: Path) -> None:
    entra = LANES.prepare_lane_layout(_lane("entra-docker"), repo_root=REPO_ROOT, work_dir=tmp_path / "e")
    native = LANES.prepare_lane_layout(
        _lane("custom-docker-required"), repo_root=REPO_ROOT, work_dir=tmp_path / "n"
    )
    assert entra.secret_dir != native.secret_dir and entra.config_path != native.config_path
    assert not set(entra.secret_files) & set(IDENTITY_METHOD_SECRET_FILES["custom"])
    assert not set(native.secret_files) & set(IDENTITY_METHOD_SECRET_FILES["entra"])


# --- lane execution against the real renderer ----------------------------------------


class _StubbedRegressionRunner:
    """Real renderer/deploy commands; pytest regression runs are stubbed and counted."""

    def __init__(self, logs_dir: Path, *, regression_rc: int = 0) -> None:
        self.logs_dir = logs_dir
        self.regression_rc = regression_rc
        self.real = LANES.subprocess_lane_runner(logs_dir)
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def __call__(self, command_id, argv, *, cwd, env=None, timeout_sec=600):
        self.calls.append((command_id, tuple(argv)))
        if "pytest" in argv:
            return LANES.CommandOutcome(
                rc=self.regression_rc,
                stdout="stubbed",
                stderr="",
                log_path=str(self.logs_dir / command_id),
            )
        return self.real(command_id, argv, cwd=cwd, env=env, timeout_sec=timeout_sec)


def _runner_with_stubbed_regressions(logs_dir: Path, *, regression_rc: int = 0):
    return _StubbedRegressionRunner(logs_dir, regression_rc=regression_rc)


def _context(tmp_path: Path, runner, *, regression_python: str | None = sys.executable):
    return LANES.IdentityLaneContext(
        repo_root=REPO_ROOT,
        work_root=tmp_path / "work",
        candidate_git_sha=CANDIDATE_SHA,
        negative_network_dir=tmp_path / "negative-network",
        run=runner,
        regression_python=regression_python,
    )


def test_lane_matrix_against_real_renderer_records_each_lane_status(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    runner = _runner_with_stubbed_regressions(logs)
    context = _context(tmp_path, runner)
    _write_negative_network(context.negative_network_dir, _lane("custom-docker-required"))

    payload = LANES.run_identity_lanes(context)

    statuses = {lane["id"]: lane["status"] for lane in payload["lanes"]}
    assert set(statuses) == set(ALL_LANE_IDS)
    assert statuses["custom-docker-required"] == "PASS"
    assert statuses["custom-docker-optional"] == "INFRA_BLOCKED"  # no negative-network result
    assert statuses["entra-docker"] == statuses["entra-linux"] == "SKIPPED_BY_OWNER"
    assert statuses["custom-linux-required"] == statuses["custom-linux-optional"] == "SKIPPED_BY_OWNER"
    assert payload["blocking_lanes"] == ["custom-docker-optional"]
    assert payload["release_acceptable"] is False
    assert payload["matrix_complete"] is True

    for lane in payload["lanes"]:
        checks = {check["id"]: check for check in lane["checks"]}
        for check_id in ("method_config", "mixed_method_refused", "runtime_render"):
            assert checks[check_id]["status"] == "PASS", (lane["id"], checks[check_id])
        assert checks["method_config"]["details"]["profile"] == lane["method"]
        assert checks["method_config"]["details"]["foreign_inputs"] == []
        if lane["target"] == "linux":
            assert checks["linux_packaging_static"]["status"] == "PASS", checks["linux_packaging_static"]
            assert checks["linux_runtime"]["status"] == "SKIPPED_BY_OWNER"
        else:
            assert checks["docker_deploy_dry_run"]["status"] == "PASS", checks["docker_deploy_dry_run"]

    # Secret material never reaches release evidence.
    serialized = json.dumps(payload)
    for lane_dir in (context.work_root).iterdir():
        for secret in (lane_dir / "secrets").iterdir():
            value = secret.read_text(encoding="utf-8").strip()
            if len(value) >= 12:
                assert value not in serialized

    # The shared regression run is executed once per method, not once per lane.
    pytest_runs = [command_id for command_id, argv in runner.calls if "pytest" in argv]
    assert len(pytest_runs) == 2


def test_lane_summary_shows_every_lane_check_and_the_native_result_without_secrets(tmp_path: Path) -> None:
    """R1-CI-2: hosted artifacts may be unreadable, so job logs carry the lane evidence."""
    logs = tmp_path / "logs"
    logs.mkdir()
    context = _context(tmp_path, _runner_with_stubbed_regressions(logs))
    lane = _lane("custom-docker-required")
    _write_negative_network(context.negative_network_dir, lane)
    payload = LANES.run_identity_lanes(
        context, lane_ids=["entra-docker", "custom-docker-required", "custom-docker-optional"]
    )

    lines = REPORTING.identity_lane_summary_lines(payload)
    text = "\n".join(lines)

    assert lines[0].startswith(f"Identity lanes (ADR-019 section 5): candidate={CANDIDATE_SHA}")
    for lane_payload in payload["lanes"]:
        assert f"- {lane_payload['id']}: {lane_payload['status']} " in text
        for check in lane_payload["checks"]:
            assert f"    {check['id']}: {check['status']}" in text
    assert "    negative_network: INFRA_BLOCKED - no negative-network result for custom-docker-optional" in text
    expected = _negative_network_payload(lane)
    assert (
        f"      result: schema={LANES.NEGATIVE_NETWORK_SCHEMA} status=PASS candidate_git_sha={CANDIDATE_SHA} "
        "mfa_policy=required microsoft_attempts=0 exit_code=0 observed_events=412"
    ) in lines
    assert "      blocked_hosts: " + ", ".join(expected["blocked_hosts"]) in lines
    assert "      journeys: " + ", ".join(LANES.NEGATIVE_NETWORK_REQUIRED_JOURNEYS) in lines
    image_ids = expected["image_ids"]
    assert f"      image_ids: runtime={image_ids['runtime']}, dbtasks={image_ids['dbtasks']}" in lines
    assert (
        "      boundary: network=riskhub-negnet-internal, dns_sinkhole=True, forward_blocked=True, "
        "input_blocked=True, rules_present_after_run=True, probe_results=external_tcp=blocked, "
        "microsoft_dns=blocked, external_dns_udp=blocked, host_input=blocked, "
        "control=internal_tcp=reachable, probe_stages=before_run, after_run, reject_rule_hits=4, "
        "rules=-A FORWARD -j DOCKER-USER (FORWARD position 1), "
        "-I DOCKER-USER -i rhnn0123abcd -j RISKHUB-NEGNET-0123ABCD (position 1)"
    ) in lines
    assert "Release decision" not in text
    for lane_dir in context.work_root.iterdir():
        for secret in (lane_dir / "secrets").iterdir():
            value = secret.read_text(encoding="utf-8").strip()
            if len(value) >= 12:
                assert value not in text


def test_lane_summary_reasons_are_single_line_and_bounded() -> None:
    payload = _lanes_payload({"custom-docker-required": "FAIL"})
    payload["lanes"][2]["checks"][0]["reason"] = "first line\n" + "x" * 500
    lines = REPORTING.identity_lane_summary_lines(payload)
    reason_line = next(line for line in lines if line.startswith("    method_config: FAIL - first line x"))
    assert len(reason_line) <= len("    method_config: FAIL - ") + 240
    assert reason_line.endswith("...")
    markdown = REPORTING.identity_lane_summary_markdown(["value with ``` fence"])
    assert markdown.count("```") == 2


def test_full_run_summary_names_the_decision_and_blocking_findings() -> None:
    # The decision block is shared with the always-run gate step (R1-CI-4).
    lines = REPORTING.release_decision_summary_lines(
        {"decision": "NO-GO"},
        [
            {"id": "P1-identity-lane-custom-docker-optional-infra-blocked", "severity": "P1"},
            {"id": "P2-cosmetic", "severity": "P2"},
        ],
    )
    assert lines[:3] == [
        "Release parity decision: NO-GO",
        "Blocking findings (P0/P1): 1",
        "- P1-identity-lane-custom-docker-optional-infra-blocked",
    ]
    assert REPORTING.identity_lane_summary_lines(None)[1] == "  no identity lane evidence was recorded"


def test_selected_lane_subset_is_reported_as_incomplete_matrix(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    context = _context(tmp_path, _runner_with_stubbed_regressions(logs))
    _write_negative_network(context.negative_network_dir, _lane("custom-docker-required"))
    payload = LANES.run_identity_lanes(context, lane_ids=["custom-docker-required"])
    assert [lane["id"] for lane in payload["lanes"]] == ["custom-docker-required"]
    assert payload["selected_lanes_acceptable"] is True
    assert payload["matrix_complete"] is False
    assert payload["release_acceptable"] is False


def test_regression_checks_are_infra_blocked_without_a_test_interpreter(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    context = _context(tmp_path, _runner_with_stubbed_regressions(logs), regression_python=None)
    payload = LANES.run_identity_lanes(context, lane_ids=["entra-docker"])
    checks = {check["id"]: check for check in payload["lanes"][0]["checks"]}
    assert checks["entra_stubbed_graph_contracts"]["status"] == "INFRA_BLOCKED"
    assert payload["lanes"][0]["status"] == "INFRA_BLOCKED"


def test_regression_interpreter_probe_without_a_backend_directory_is_infra_blocked(tmp_path: Path) -> None:
    """R1-CI-3: a candidate repo without backend/ must not crash the audit."""
    found = LANES.resolve_regression_python(tmp_path, {"BACKEND_PYTHON": sys.executable})
    assert found.python is None
    assert found.rejected == (f"{tmp_path / 'backend'}: no backend directory to run regressions from",)

    logs = tmp_path / "logs"
    logs.mkdir()
    context = _context(tmp_path, _runner_with_stubbed_regressions(logs), regression_python=None)
    context.regression_python_rejected = found.rejected
    payload = LANES.run_identity_lanes(context, lane_ids=["custom-linux-required"])
    check = next(c for c in payload["lanes"][0]["checks"] if c["id"] == "native_contract_regressions")
    assert check["status"] == "INFRA_BLOCKED"
    assert "no backend directory" in check["reason"]
    assert check["details"]["rejected_interpreters"] == list(found.rejected)


def test_regression_interpreter_probe_rejects_unusable_candidates_without_raising(tmp_path: Path) -> None:
    backend = tmp_path / "backend"
    backend.mkdir()
    not_executable = backend / "not-executable-python"
    not_executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    not_executable.chmod(0o644)
    environ = {
        "RISKHUB_IDENTITY_LANE_PYTHON": str(not_executable),
        "BACKEND_PYTHON": str(tmp_path / "missing-python"),
    }

    found = LANES.resolve_regression_python(tmp_path, environ)

    assert found.python is None
    assert found.rejected == (
        f"{not_executable}: probe could not run (PermissionError)",
        f"{tmp_path / 'missing-python'}: not a file",
    )
    usable = LANES.resolve_regression_python(tmp_path, {**environ, "BACKEND_PYTHON": sys.executable})
    assert usable.python == sys.executable
    assert usable.rejected == found.rejected[:1]


def test_regression_interpreter_defaults_to_the_process_environment(monkeypatch, tmp_path: Path) -> None:
    """The audit facade passes no environment; the phase reads the process's own, same names and order."""
    (tmp_path / "backend").mkdir()
    monkeypatch.setenv("BACKEND_PYTHON", sys.executable)
    monkeypatch.setenv("RISKHUB_IDENTITY_LANE_PYTHON", str(tmp_path / "missing-lane-python"))

    found = LANES.resolve_regression_python(tmp_path)

    assert found.python == sys.executable
    assert found.rejected == (f"{tmp_path / 'missing-lane-python'}: not a file",)


def test_failing_stubbed_graph_regressions_fail_the_entra_lanes(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    context = _context(tmp_path, _runner_with_stubbed_regressions(logs, regression_rc=1))
    payload = LANES.run_identity_lanes(context, lane_ids=["entra-docker", "entra-linux"])
    assert {lane["status"] for lane in payload["lanes"]} == {"FAIL"}


@pytest.mark.parametrize("lane_id", ["entra-docker", "custom-docker-optional"])
def test_mixed_method_check_fails_when_renderer_accepts_foreign_inputs(tmp_path: Path, lane_id: str) -> None:
    def accepting_runner(command_id, argv, *, cwd, env=None, timeout_sec=600):
        stdout = LANES.lane_by_id(lane_id).method + "\n" if "validate-profile" in argv else ""
        return LANES.CommandOutcome(rc=0, stdout=stdout, stderr="", log_path=command_id)

    lane = _lane(lane_id)
    context = _context(tmp_path, accepting_runner)
    layout = LANES.prepare_lane_layout(lane, repo_root=REPO_ROOT, work_dir=tmp_path / lane_id)
    result = LANES.check_mixed_method_refused(lane, layout, context)
    assert result.status == "FAIL"
    assert "accepted" in result.reason


def test_method_config_fails_when_the_profile_on_stdout_is_another_method(tmp_path: Path) -> None:
    def wrong_profile_runner(command_id, argv, *, cwd, env=None, timeout_sec=600):
        return LANES.CommandOutcome(rc=0, stdout="entra\n", stderr="", log_path=command_id)

    lane = _lane("custom-docker-required")
    context = _context(tmp_path, wrong_profile_runner)
    layout = LANES.prepare_lane_layout(lane, repo_root=REPO_ROOT, work_dir=tmp_path / lane.id)
    result = LANES.check_method_config(lane, layout, context)
    assert result.status == "FAIL"
    assert "entra" in result.reason


def test_method_config_refuses_a_layout_carrying_foreign_inputs(tmp_path: Path) -> None:
    lane = _lane("entra-docker")
    logs = tmp_path / "logs"
    logs.mkdir()
    context = _context(tmp_path, LANES.subprocess_lane_runner(logs))
    layout = LANES.prepare_lane_layout(lane, repo_root=REPO_ROOT, work_dir=tmp_path / lane.id)
    with layout.config_path.open("a", encoding="utf-8") as handle:
        handle.write("LOCAL_SMTP_HOST=smtp.example.com\n")
    result = LANES.check_method_config(lane, layout, context)
    assert result.status == "FAIL"
    assert result.details["foreign_inputs"] == ["LOCAL_SMTP_HOST"]


# --- release decision, manifest and report ----------------------------------------------


def _lanes_payload(overrides: dict[str, str] | None = None):
    records = []
    for lane in LANES.IDENTITY_LANES:
        checks = _all_checks(lane)
        if overrides and lane.id in overrides:
            checks = [
                _check(c.check_id, overrides[lane.id]) if c.check_id not in LANES.OWNER_SKIPPED_CHECKS else c
                for c in checks
            ]
        records.append(LANES.LaneRecord(lane=lane, checks=tuple(checks)))
    return LANES.summarize_lanes(
        records, candidate_git_sha=CANDIDATE_SHA, negative_network_dir=Path("/results")
    )


def _decision(tmp_path: Path, identity_lanes):
    return DECISION.evaluate_findings_and_decision(
        run_id="lanes",
        baseline={"git_sha": CANDIDATE_SHA, "is_clean": True},
        runtime_fingerprints=[],
        static_resolution={"ci_runtime_policy": {}, "dev_startup": {}},
        toolchain_fingerprint={},
        dep_diffs={},
        ui_parity={},
        required_failures=0,
        artifact_root=tmp_path,
        deps_dir=tmp_path,
        fingerprints_dir=tmp_path,
        ui_dir=tmp_path,
        iso_now=lambda: "2026-12-14T00:00:00+00:00",
        prod_readiness_required=False,
        identity_lanes=identity_lanes,
    )


def test_identity_lane_findings_block_go_for_non_passing_mandatory_lanes() -> None:
    payload = _lanes_payload({"custom-docker-required": "INFRA_BLOCKED", "entra-linux": "FAIL"})
    findings = DECISION.identity_lane_findings(payload)
    ids = {finding["id"] for finding in findings}
    assert ids == {
        "P1-identity-lane-custom-docker-required-infra-blocked",
        "P1-identity-lane-entra-linux-fail",
    }
    assert all(finding["severity"] == "P1" for finding in findings)
    assert not DECISION.identity_lane_findings(_lanes_payload())


def test_incomplete_lane_matrix_blocks_go() -> None:
    payload = _lanes_payload()
    payload["lanes"] = payload["lanes"][:2]
    payload["matrix_complete"] = False
    ids = {finding["id"] for finding in DECISION.identity_lane_findings(payload)}
    assert "P1-identity-lane-matrix-incomplete" in ids


def test_decision_manifest_records_per_lane_status_and_owner_omissions(tmp_path: Path) -> None:
    findings, decision = _decision(tmp_path, _lanes_payload())
    lanes = decision["identity_lanes"]
    assert lanes["statuses"] == {
        "entra-docker": "SKIPPED_BY_OWNER",
        "entra-linux": "SKIPPED_BY_OWNER",
        "custom-docker-required": "PASS",
        "custom-docker-optional": "PASS",
        "custom-linux-required": "SKIPPED_BY_OWNER",
        "custom-linux-optional": "SKIPPED_BY_OWNER",
    }
    assert lanes["owner_amendment"] == LANES.OWNER_AMENDMENT
    assert lanes["blocking_lanes"] == []
    assert not [f for f in findings if f["id"].startswith("P1-identity-lane")]

    blocked_findings, blocked = _decision(
        tmp_path, _lanes_payload({"custom-docker-optional": "INFRA_BLOCKED"})
    )
    assert blocked["decision"] == "NO-GO"
    assert blocked["identity_lanes"]["blocking_lanes"] == ["custom-docker-optional"]
    assert any(f["id"] == "P1-identity-lane-custom-docker-optional-infra-blocked" for f in blocked_findings)


def test_full_release_run_evaluates_identity_lanes_before_the_decision() -> None:
    facade = importlib.import_module("release_parity_audit.facade")
    audit_module = importlib.import_module("release_parity_audit.audit")

    class Recorder:
        def __getattr__(self, name):
            return lambda: None

    names = [phase.name for phase in facade.release_parity_phases(Recorder())]
    assert names.index("identity_lanes") < names.index("decision") < names.index("report")
    lane_only = [phase.name for phase in facade.release_parity_identity_lane_phases(Recorder())]
    assert lane_only == ["capture_baseline", "identity_lanes", "report"]
    with pytest.raises(ValueError, match="every identity lane"):
        audit_module.ReleaseParityAudit("subset", identity_lane_ids=["entra-docker"])


def test_report_and_run_status_cite_every_lane_status(tmp_path: Path) -> None:
    payload = _lanes_payload({"custom-docker-optional": "INFRA_BLOCKED"})
    report = REPORTING.build_report(
        run_id="lanes",
        decision={"decision": "NO-GO"},
        required_failures=0,
        baseline={"git_branch": "b", "git_sha": CANDIDATE_SHA},
        findings=[],
        artifact_root=tmp_path,
        fingerprints_dir=tmp_path,
        deps_dir=tmp_path,
        ui_dir=tmp_path,
        identity_lanes=payload,
    )
    assert "## Identity Deployment-Method Lanes" in report
    assert "| `custom-docker-optional` | INFRA_BLOCKED |" in report
    assert "| `entra-docker` | SKIPPED_BY_OWNER |" in report
    assert LANES.OWNER_AMENDMENT in report
    status = REPORTING.build_run_status(
        run_id="lanes",
        generated_at_utc="now",
        decision={"decision": "NO-GO"},
        required_failures=0,
        artifact_root=tmp_path,
        matrix_path=tmp_path / "matrix.json",
        identity_lanes=payload,
    )
    assert status["identity_lanes"]["custom-docker-optional"] == "INFRA_BLOCKED"


# --- CLI, env preparation and exposure ------------------------------------------------


def test_cli_accepts_lane_selection_only_for_lane_only_runs(monkeypatch) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["parity", "--identity-lanes-only", "--identity-lane", "custom-docker-required"],
    )
    args = CLI.parse_args()
    assert args.identity_lanes_only is True
    assert args.identity_lane == ["custom-docker-required"]

    for argv in (
        ["parity", "--identity-lane", "custom-docker-required"],
        ["parity", "--identity-lanes-only", "--identity-lane", "hybrid-docker"],
    ):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as exc_info:
            CLI.parse_args()
        assert exc_info.value.code == 2


def test_lane_only_cli_exit_code_follows_selected_lane_statuses(monkeypatch, tmp_path: Path) -> None:
    class LaneAudit:
        def __init__(self, run_id, run_prod_readiness=True, **options):
            self.options = options
            self.artifact_root = tmp_path
            self.decision = {}
            self.identity_lanes = {"selected_lanes_acceptable": options["identity_lane_ids"] == ["ok"]}

        def run(self):
            return None

    monkeypatch.setattr(CLI, "ReleaseParityAudit", LaneAudit)
    for lanes, expected in ((["ok"], 0), (["blocked"], 1)):
        args = argparse.Namespace(
            run_id="lanes",
            skip_prod_readiness=True,
            identity_lanes_only=True,
            identity_lane=lanes,
            negative_network_results=None,
        )
        monkeypatch.setattr(CLI, "parse_args", lambda args=args: args)
        assert CLI.main() == expected


def test_cli_lane_summary_goes_to_stdout_and_the_step_summary_only_when_asked(
    monkeypatch, tmp_path: Path, capsys
) -> None:
    class LaneAudit:
        def __init__(self, run_id, run_prod_readiness=True, **options):
            self.artifact_root = tmp_path / run_id
            self.decision = {}
            self.identity_lanes = _lanes_payload()

        def run(self):
            return None

    monkeypatch.setattr(CLI, "ReleaseParityAudit", LaneAudit)
    argv = ["parity", "--run-id", "lanes", "--identity-lanes-only", "--identity-lane", "custom-docker-required"]
    monkeypatch.setattr(sys, "argv", argv)
    assert CLI.main() == 0
    assert capsys.readouterr().out == f"{tmp_path / 'lanes'}\n"

    step_summary = tmp_path / "step-summary.md"
    step_summary.write_text("earlier step\n", encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", [*argv, "--lane-summary", "--lane-summary-file", str(step_summary)]
    )
    assert CLI.main() == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == str(tmp_path / "lanes")
    assert out[1].startswith("Identity lanes (ADR-019 section 5):")
    assert "- custom-docker-required: PASS (mandatory=True, blocks_release=False)" in out
    written = step_summary.read_text(encoding="utf-8")
    assert written.startswith("earlier step\n### Identity lane evidence\n\n```text\nIdentity lanes")
    assert "- custom-docker-required: PASS" in written


def test_prod_env_preparation_is_parameterized_by_method(tmp_path: Path) -> None:
    secret_dir, runtime_dir = tmp_path / "s", tmp_path / "r"
    entra_env, _ = ENV_PREPARATION.prepare_prod_env_files(
        tmp_path / "entra", secret_dir=secret_dir, runtime_dir=runtime_dir
    )
    entra = _parse_env(entra_env)
    assert (entra["AUTH_MODE"], entra["DIRECTORY_PROVIDER"]) == IDENTITY_PROFILE_CHOICES["entra"]
    assert not foreign_identity_method_inputs("entra", entra)

    native_env, _ = ENV_PREPARATION.prepare_prod_env_files(
        tmp_path / "native",
        secret_dir=secret_dir,
        runtime_dir=runtime_dir,
        method="custom",
        mfa_policy="optional",
    )
    native = _parse_env(native_env)
    assert (native["AUTH_MODE"], native["DIRECTORY_PROVIDER"]) == IDENTITY_PROFILE_CHOICES["custom"]
    assert native["LOCAL_MFA_POLICY"] == "optional"
    assert native["LOCAL_AUTH_KEYRING_FILE"] == str(secret_dir / "local_auth_keyring")
    assert not foreign_identity_method_inputs("custom", native)
    with pytest.raises(ValueError):
        ENV_PREPARATION.prepare_prod_env_files(
            tmp_path / "x", secret_dir=secret_dir, runtime_dir=runtime_dir, method="hybrid"
        )


def test_lane_only_audit_writes_lane_evidence_without_a_release_decision(
    monkeypatch, tmp_path: Path
) -> None:
    # Hermetic: an exported interpreter must not change what this audit run probes.
    for name in ("RISKHUB_IDENTITY_LANE_PYTHON", "BACKEND_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    audit_module = importlib.import_module("release_parity_audit.audit")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q",
         "--allow-empty", "-m", "init"],
        check=True,
    )
    monkeypatch.setattr(audit_module, "ROOT_DIR", tmp_path)

    def fake_run_identity_lanes(context, lane_ids=None):
        assert context.repo_root == tmp_path
        assert context.negative_network_dir == tmp_path / "nn"
        assert lane_ids == ["entra-docker"]
        return _lanes_payload()

    monkeypatch.setattr(audit_module, "run_identity_lanes", fake_run_identity_lanes)
    audit = audit_module.ReleaseParityAudit(
        run_id="lanes-only",
        run_prod_readiness=False,
        identity_lanes_only=True,
        identity_lane_ids=["entra-docker"],
        negative_network_results_dir=tmp_path / "nn",
    )
    audit.run()
    root = audit.artifact_root
    lanes = json.loads((root / "fingerprints" / "identity-lanes.json").read_text(encoding="utf-8"))
    assert {lane["id"] for lane in lanes["lanes"]} == set(ALL_LANE_IDS)
    run_status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
    assert run_status["scope"] == "identity_lanes_only"
    assert run_status["identity_lanes"]["custom-docker-required"] == "PASS"
    assert not (root / "decision.json").exists()
    assert "Identity Deployment-Method Lanes" in (root / "report.md").read_text(encoding="utf-8")


def test_release_parity_lanes_are_exposed_through_make_and_workflows() -> None:
    yaml = pytest.importorskip("yaml")
    makefile = (REPO_ROOT / "scripts" / "Makefile").read_text(encoding="utf-8")
    assert "release-parity-identity-lanes:" in makefile
    assert "--identity-lanes-only" in makefile

    fast = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release-parity-fast.yml").read_text())
    job = fast["jobs"]["identity-lanes"]
    assert job["strategy"]["matrix"]["lane"] == list(ALL_LANE_IDS)
    assert job["strategy"]["fail-fast"] is False
    run_text = "\n".join(step.get("run", "") for step in job["steps"])
    assert "--identity-lanes-only" in run_text and "--identity-lane" in run_text
    # R1-CI-2: lane evidence is printed to the job log and the step summary.
    assert '--lane-summary --lane-summary-file "${GITHUB_STEP_SUMMARY}"' in run_text
    for step in job["steps"]:
        if "uses" in step:
            assert "@" in step["uses"] and len(step["uses"].split("@", 1)[1].split()[0]) == 40

    readiness = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "release-readiness-audit.yml").read_text()
    )
    for trigger in ("pull_request", "push"):
        paths = readiness[True][trigger]["paths"]
        assert "tests/backend/pytest/test_release_parity_audit*.py" in paths


def test_fast_workflow_feeds_each_native_docker_lane_its_own_negative_network_result() -> None:
    """The dispatchable fast workflow produces the evidence its mandatory native lanes read."""
    yaml = pytest.importorskip("yaml")
    workflow_path = REPO_ROOT / ".github" / "workflows" / "release-parity-fast.yml"
    fast = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    assert fast["permissions"] == {"contents": "read"}
    assert set(fast[True]) == {"push", "schedule", "workflow_dispatch"}
    mandatory = sorted(lane.id for lane in LANES.IDENTITY_LANES if lane.mandatory)
    assert mandatory == ["custom-docker-optional", "custom-docker-required"]
    results_dir = LANES.DEFAULT_NEGATIVE_NETWORK_RESULTS.as_posix()

    producer = fast["jobs"]["native-negative-network"]
    assert producer["continue-on-error"] is True
    services = producer["services"]
    assert {name: "@sha256:" in service["image"] for name, service in services.items()} == {
        "negative-network-postgres": True,
        "negative-network-redis": True,
    }
    producer_steps = producer["steps"]
    checkout = producer_steps[0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"]["persist-credentials"] is False
    make_steps = [
        step for step in producer_steps if "make -f scripts/Makefile identity-negative-network" in step.get("run", "")
    ]
    assert len(make_steps) == 1
    env = make_steps[0]["env"]
    assert env["TEST_DATABASE_URL"].startswith("postgresql+asyncpg://") and ":55439/" in env["TEST_DATABASE_URL"]
    assert env["TEST_REDIS_URL"].startswith("redis://localhost:56389/")
    uploads = {
        step["with"]["name"]: step
        for step in producer_steps
        if step.get("uses", "").startswith("actions/upload-artifact@")
    }
    run_suffix = "${{ github.run_id }}-${{ github.run_attempt }}"
    assert sorted(uploads) == [f"identity-negative-network-{lane_id}-{run_suffix}" for lane_id in mandatory]
    for lane_id in mandatory:
        upload = uploads[f"identity-negative-network-{lane_id}-{run_suffix}"]
        assert upload["if"] == "always()"
        assert upload["with"]["path"].strip() == f"{results_dir}/{lane_id}.json"
        assert upload["with"]["if-no-files-found"] == "error"

    lanes_job = fast["jobs"]["identity-lanes"]
    assert lanes_job["needs"] == "native-negative-network"
    # The lanes still record a status when the producer fails: its missing file is INFRA_BLOCKED.
    assert lanes_job["if"] == "${{ !cancelled() }}"
    steps = lanes_job["steps"]
    downloads = [step for step in steps if step.get("uses", "").startswith("actions/download-artifact@")]
    assert len(downloads) == 1
    download = downloads[0]
    # Only the native Docker lanes read native evidence (ADR-019: methods stay separate).
    assert download["if"] == "startsWith(matrix.lane, 'custom-docker-')"
    assert download["with"]["name"] == f"identity-negative-network-${{{{ matrix.lane }}}}-{run_suffix}"
    assert download["with"]["path"] == results_dir
    # A missing artifact must leave the result absent (INFRA_BLOCKED), not abort the lane.
    assert download["continue-on-error"] is True
    run_index = next(index for index, step in enumerate(steps) if "--identity-lanes-only" in step.get("run", ""))
    assert steps.index(download) < run_index

    for job in fast["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                ref = step["uses"].split("@", 1)[1]
                assert len(ref) == 40 and all(char in "0123456789abcdef" for char in ref), step["uses"]


# --- full-audit workflows evaluate the lanes on real evidence (R1-CI-1) ----------------

_PARITY_AUDIT_SCRIPT = "scripts/security/run_release_parity_audit.py"
_LANE_INTERPRETER_RUN = (
    "set -euo pipefail\n"
    "python -m venv backend/.venv\n"
    "backend/.venv/bin/pip install -r backend/requirements-dev.txt\n"
)
_FULL_AUDIT_JOBS = (
    ("release.yml", "release-parity-gate"),
    ("release-readiness-audit.yml", "readiness-audit"),
    ("release-parity-fast.yml", "parity-fast"),
)


def _load_workflow(name: str) -> dict:
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def _full_audit_lane_prerequisite_gaps(job: dict) -> list[str]:
    """Why a job that runs the full parity audit would evaluate its identity lanes without evidence."""
    steps = job.get("steps", [])
    audit_steps = [
        index
        for index, step in enumerate(steps)
        if _PARITY_AUDIT_SCRIPT in step.get("run", "") and "--identity-lanes-only" not in step.get("run", "")
    ]
    if len(audit_steps) != 1:
        return [f"expected one full parity audit step, found {len(audit_steps)}"]
    before = steps[: audit_steps[0]]
    gaps: list[str] = []
    if not any(step.get("run") == _LANE_INTERPRETER_RUN for step in before):
        gaps.append("no backend/.venv regression interpreter from requirements-dev.txt before the audit")
    if any("make -f scripts/Makefile identity-negative-network" in step.get("run", "") for step in before):
        return gaps
    results_dir = LANES.DEFAULT_NEGATIVE_NETWORK_RESULTS.as_posix()
    run_suffix = "${{ github.run_id }}-${{ github.run_attempt }}"
    downloads = {
        step["with"].get("name"): step
        for step in before
        if step.get("uses", "").startswith("actions/download-artifact@")
    }
    for lane in (lane for lane in LANES.IDENTITY_LANES if lane.mandatory):
        download = downloads.get(f"identity-negative-network-{lane.id}-{run_suffix}")
        if download is None:
            gaps.append(f"{lane.id} negative-network result is neither produced nor downloaded")
        elif download["with"].get("path") != results_dir or download.get("continue-on-error") is not True:
            gaps.append(f"{lane.id} negative-network download must land in {results_dir} and tolerate absence")
    needs = job.get("needs")
    needs = [needs] if isinstance(needs, str) else list(needs or [])
    if "native-negative-network" not in needs:
        gaps.append("job does not need native-negative-network")
    if job.get("if") != "${{ !cancelled() }}":
        gaps.append("job must run unless cancelled so a failed producer still yields lane statuses")
    return gaps


@pytest.mark.parametrize(("workflow", "job_id"), _FULL_AUDIT_JOBS)
def test_every_full_parity_audit_job_has_the_identity_lane_prerequisites(workflow: str, job_id: str) -> None:
    assert _full_audit_lane_prerequisite_gaps(_load_workflow(workflow)["jobs"][job_id]) == []


def test_full_audit_lane_prerequisite_check_rejects_seeded_gaps() -> None:
    import copy

    fast = _load_workflow("release-parity-fast.yml")["jobs"]["parity-fast"]

    def without_step(predicate):
        job = copy.deepcopy(fast)
        job["steps"] = [step for step in job["steps"] if not predicate(step)]
        return job

    seeded = {
        "interpreter": without_step(lambda step: step.get("run") == _LANE_INTERPRETER_RUN),
        "required result": without_step(lambda step: "custom-docker-required" in str(step.get("with", {}).get("name"))),
        "optional result": without_step(lambda step: "custom-docker-optional" in str(step.get("with", {}).get("name"))),
    }
    no_needs = copy.deepcopy(fast)
    no_needs.pop("needs")
    seeded["needs"] = no_needs
    always = copy.deepcopy(fast)
    always["if"] = "${{ success() }}"
    seeded["if"] = always
    strict = copy.deepcopy(fast)
    next(step for step in strict["steps"] if "download-artifact" in step.get("uses", "")).pop("continue-on-error")
    seeded["download tolerance"] = strict
    for label, job in seeded.items():
        assert _full_audit_lane_prerequisite_gaps(job), label


def test_fast_parity_audit_prints_its_lane_evidence_and_keeps_least_privilege() -> None:
    fast = _load_workflow("release-parity-fast.yml")
    assert fast["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in fast["jobs"].values())
    job = fast["jobs"]["parity-fast"]
    assert job["continue-on-error"] is True
    run_text = next(step["run"] for step in job["steps"] if _PARITY_AUDIT_SCRIPT in step.get("run", ""))
    assert '--lane-summary --lane-summary-file "${GITHUB_STEP_SUMMARY}"' in run_text
    # backend/venv stays the dependency-parity evidence; the lanes use backend/.venv.
    assert any("pip install -r backend/requirements.txt" in step.get("run", "") for step in job["steps"])
