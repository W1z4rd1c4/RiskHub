"""Native deployments make zero Microsoft identity/Graph connection attempts (#208, ADR-019 §5).

One lane per ``LOCAL_MFA_POLICY`` boots real non-debug processes with the complete
secure native profile and drives the journeys release parity requires: startup
(migrations, installation binding, candidate preflight, a TLS API process with the
full scheduler), onboarding (bootstrap and enrollment), login, refresh, admin,
status, recovery (password reset, key-material verification) and doctor (operator
diagnostics), then an in-place upgrade (the candidate DB-task image re-runs
migrations and preflight over the populated installation and the restarted API
serves the same User) and an identity-safe restore (the DB-task image's
``scripts.identity_restore`` backs the installation up, verifies the backup in a
fresh database and restores it with a new signing authority; the restarted API
serves the same administrator and rejects every pre-restore session).

With ``NATIVE_NEGATIVE_NETWORK_RUNTIME_IMAGE`` and ``NATIVE_NEGATIVE_NETWORK_DBTASKS_IMAGE``
the processes run inside those backend images (``target=docker``, lane
``custom-docker-<policy>``). Egress is then blocked at the environment boundary
(``_native_network_boundary.py``): the containers join a dedicated bridge network
whose DNS is sinkholed and whose packets an iptables chain rejects unless they are
replies or go to the PostgreSQL/Redis relays on the bridge gateway, so no process
in any language can reach Microsoft or any other host. A probe container proves
the boundary before the journeys run; a lane whose boundary cannot be built or
proven never reports PASS. Every application process also runs under
``_native_egress_recorder.py``, a CPython audit hook that counts each resolver
lookup and Python socket connection, flags Microsoft identity/Graph names and
destinations other than the internal dependencies, and refuses them; that
recorded count is the zero-attempts evidence, the boundary is what enforces it.

Without the images the processes run with this interpreter (``target=process``,
lane ``custom-process-<policy>``): recorder only, no boundary, never Docker
evidence and not accepted by release parity for its Docker lanes. The result is
written only after every non-vacuity check ran: PASS needs zero flagged attempts,
recorded traffic to each internal dependency, every journey, exit status 0 from
every lane process and, for Docker, image IDs and a proven boundary; anything
else is written as FAIL with the reasons. Each run writes
``tests/results/identity-negative-network/<lane>.json`` in the interface that
``scripts/security/release_parity_audit/identity_lanes.py`` consumes; see
docs/security/identity-local-credentials.md#negative-network-evidence. Without
PostgreSQL (``TEST_DATABASE_URL``) and Redis (``TEST_REDIS_URL``) the lane records
``INFRA_BLOCKED`` and skips; it never reports PASS without running.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import importlib
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
import pytest
from msal.authority import WELL_KNOWN_AUTHORITY_HOSTS, WELL_KNOWN_B2C_HOSTS

from tests import _postgres_databases
from tests.backend.pytest import _native_network_boundary as boundary_module
from tests.backend.pytest._native_egress_recorder import MICROSOFT_IDENTITY_SUFFIXES, is_microsoft_identity_host
from tests.backend.pytest._native_network_boundary import (
    BLOCKED,
    FORWARD_ENTRY_EVIDENCE,
    FORWARD_ENTRY_RULE,
    REQUIRED_BLOCKED_PROBES,
    BoundaryUnavailable,
    DockerNetworkBoundary,
    TcpRelay,
    boundary_failures,
    preflight,
    remove_containers,
    run_cleanup,
)

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
RECORDER = Path(__file__).with_name("_native_egress_recorder.py")
if str(ROOT / "scripts/security") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts/security"))
LANES = importlib.import_module("release_parity_audit.identity_lanes")
# The exit rule has one home, shared with the release parity evaluator (R3-5).
overall_exit = importlib.import_module("release_parity_audit.negative_network_exits").overall_exit
JOURNEYS: tuple[str, ...] = (
    "startup", "onboarding", "login", "refresh", "admin", "status", "recovery", "doctor", "upgrade", "restore",
)
POLICIES = ("required", "optional")
PASSWORD = "Negative network acceptance passphrase 58!"
RESET_PASSWORD = "Negative network reset passphrase 31!"
# Entra code paths whose outbound URLs define the checked Microsoft hosts.
ENTRA_SOURCES = (
    "app/services/sso_token_service.py",
    "app/services/_graph_directory/auth.py",
    "app/services/_graph_directory/transport.py",
    "app/api/v1/endpoints/auth/config.py",
)
# Browser MSAL and consumer-account endpoints that no backend constant names.
MSAL_BROWSER_HOSTS = ("login.live.com", "aadcdn.msauth.net", "aadcdn.msftauth.net", "graph.windows.net")
RUNTIME_IMAGE = os.environ.get("NATIVE_NEGATIVE_NETWORK_RUNTIME_IMAGE", "")
DBTASKS_IMAGE = os.environ.get("NATIVE_NEGATIVE_NETWORK_DBTASKS_IMAGE", "")
TARGET = "docker" if RUNTIME_IMAGE and DBTASKS_IMAGE else "process"
CONTAINER_RECORDER = "/opt/riskhub-egress/recorder.py"
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
# Every journey release parity requires runs here.
assert set(LANES.NEGATIVE_NETWORK_REQUIRED_JOURNEYS) <= set(JOURNEYS)


def lane_id(policy: str) -> str:
    return f"custom-{TARGET}-{policy}"


def results_dir() -> Path:
    return Path(os.environ.get("NATIVE_NEGATIVE_NETWORK_RESULTS_DIR", ROOT / LANES.DEFAULT_NEGATIVE_NETWORK_RESULTS))


def entra_code_hosts() -> set[str]:
    hosts: set[str] = set()
    for relative in ENTRA_SOURCES:
        hosts.update(re.findall(r"https://([a-z0-9.-]+\.[a-z]{2,})", (BACKEND / relative).read_text()))
    return hosts | set(WELL_KNOWN_AUTHORITY_HOSTS) | set(WELL_KNOWN_B2C_HOSTS)


def blocked_hosts() -> list[str]:
    exact = entra_code_hosts() | set(MSAL_BROWSER_HOSTS)
    return sorted(exact) + [f"*.{suffix}" for suffix in MICROSOFT_IDENTITY_SUFFIXES]


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return os.environ.get("GITHUB_SHA", "unknown")


def build_result(
    policy: str,
    *,
    status: str,
    journeys: list[str],
    attempts: list[dict],
    exit_code: int | None,
    reason: str | None = None,
    **extra: object,
) -> dict:
    """The release-parity negative-network result (``riskhub.identity-negative-network.v1``)."""
    payload = {
        "schema": LANES.NEGATIVE_NETWORK_SCHEMA,
        "lane": lane_id(policy),
        "method": "custom",
        "target": TARGET,
        "mfa_policy": policy,
        "candidate_git_sha": git_sha(),
        "status": status,
        "microsoft_identity_connection_attempts": sum(1 for item in attempts if item["violation"] == "microsoft"),
        "exit_code": exit_code,
        "blocked_hosts": blocked_hosts(),
        "journeys": journeys,
        "command": f"pytest tests/backend/pytest/test_native_negative_network.py -k {policy}",
        "attempts": attempts,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        **extra,
    }
    if reason:
        payload["reason"] = reason
    return payload


def write_result(policy: str, **fields) -> dict:
    payload = build_result(policy, **fields)
    path = results_dir() / f"{payload['lane']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return payload


def destinations(records: list[dict]) -> list[str]:
    return sorted({f"{entry['host']}:{entry['port']}" for entry in records if entry.get("event") == "connect"})


LANE_FAILURE_INPUTS = ("target", "records", "attempts", "journeys", "exits", "internal", "image_ids", "boundary")


def lane_failures(
    *,
    target: str,
    records: list[dict],
    attempts: list[dict],
    journeys: list[str],
    exits: list[dict],
    internal: dict[str, tuple[str, int]],
    image_ids: dict[str, str] | None,
    boundary: dict | None,
) -> list[str]:
    """Every reason this lane run cannot be reported as PASS (empty when it can)."""
    failures: list[str] = []
    if attempts:
        failures.append(f"{len(attempts)} egress attempt(s) outside the internal dependencies were recorded")
    if not records:
        failures.append("the recorder observed no events (vacuous run)")
    seen_ports = {entry.get("port") for entry in records if entry.get("event") == "connect"}
    unreached = [name for name, (_, port) in internal.items() if port not in seen_ports]
    if unreached:
        failures.append("no recorded connection to internal " + ", ".join(unreached))
    if journeys != list(JOURNEYS):
        failures.append(f"journeys {journeys} are not {list(JOURNEYS)}")
    status = overall_exit(exits)
    if status != 0:
        failures.append(f"lane process exit status {status!r}")
    if target == "docker":
        for role in ("runtime", "dbtasks"):
            if not IMAGE_ID.fullmatch(str((image_ids or {}).get(role, ""))):
                failures.append(f"no {role} image ID recorded")
        failures.extend(boundary_failures(boundary))
    return failures


def finalize_result(policy: str, failures: list[str], **fields) -> dict:
    """Write PASS only when no check failed; otherwise write FAIL with the reasons and raise."""
    payload = write_result(policy, status="FAIL" if failures else "PASS", reason="; ".join(failures) or None, **fields)
    if failures:
        raise AssertionError("negative-network lane failed: " + "; ".join(failures))
    return payload


def test_checked_hosts_cover_every_entra_endpoint():
    """The recorder's suffix policy matches every host the Entra code and MSAL can contact."""
    exact = entra_code_hosts() | set(MSAL_BROWSER_HOSTS)
    assert {"login.microsoftonline.com", "graph.microsoft.com"} <= exact
    # MSAL's well-known authority and B2C hosts are always part of the checked set.
    assert {"login.microsoftonline.us", "login.chinacloudapi.cn", "b2clogin.com"} <= set(blocked_hosts())
    assert [host for host in exact if not is_microsoft_identity_host(host)] == []
    assert not is_microsoft_identity_host("localhost")
    assert not is_microsoft_identity_host("notmicrosoft.com")


def _proven_boundary(**overrides: object) -> dict:
    boundary = {
        "network": "riskhub-negnet-required-0123abcd",
        "gateway": "172.18.0.1",
        "dns_sinkhole": True,
        "forward_blocked": True,
        "input_blocked": True,
        "probe_results": dict.fromkeys(REQUIRED_BLOCKED_PROBES, BLOCKED),
        "control": {"internal_tcp": "reachable"},
        "probe_stages": ["before_run", "after_run"],
        "reject_rule_hits": 4,
        "rules_present_after_run": True,
        "rules": [FORWARD_ENTRY_EVIDENCE],
    }
    return {**boundary, **overrides}


def _completed_docker_run(**overrides: object) -> dict:
    """Every field a completed docker-target lane records, all satisfied."""
    internal = {"postgres": ("host.docker.internal", 41001), "redis": ("host.docker.internal", 41002),
                "smtp": ("localhost", 41003)}
    run = {
        "target": "docker",
        "records": [
            {"event": "resolve", "host": "host.docker.internal", "port": 41001, "violation": False},
            *({"event": "connect", "host": "172.18.0.1" if name != "smtp" else "127.0.0.1", "port": port,
               "violation": False} for name, (_, port) in internal.items()),
        ],
        "attempts": [],
        "journeys": list(JOURNEYS),
        "exits": [{"process": "alembic upgrade", "exit_code": 0},
                  {"process": "uvicorn app.main:app", "exit_code": -15, "stopped_by_lane": True}],
        "internal": internal,
        "image_ids": {"runtime": "sha256:" + "a" * 64, "dbtasks": "sha256:" + "b" * 64},
        "boundary": _proven_boundary(),
    }
    return {**run, **overrides}


def _result_fields(run: dict) -> dict:
    return {
        "journeys": run["journeys"],
        "attempts": run["attempts"],
        "exit_code": overall_exit(run["exits"]),
        "process_exits": run["exits"],
        "observed_events": len(run["records"]),
        "internal_destinations": destinations(run["records"]),
        "internal_dependencies": {name: f"{host}:{port}" for name, (host, port) in run["internal"].items()},
        "images": {"runtime": "riskhub-negative-network-backend:runtime",
                   "dbtasks": "riskhub-negative-network-backend:dbtasks"},
        "image_ids": run["image_ids"],
        "boundary": run["boundary"],
    }


@pytest.mark.parametrize("policy", POLICIES)
def test_result_file_matches_the_release_parity_interface(tmp_path, monkeypatch, policy):
    """A completed docker-target run is accepted by the release-parity lane evaluator."""
    monkeypatch.setenv("NATIVE_NEGATIVE_NETWORK_RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "TARGET", "docker")
    run = _completed_docker_run()
    assert lane_failures(**{key: run[key] for key in LANE_FAILURE_INPUTS}) == []
    write_result(policy, status="PASS", **_result_fields(run))
    lane = LANES.lane_by_id(f"custom-docker-{policy}")
    assert LANES.evaluate_negative_network_result(lane, tmp_path, git_sha()).status == "PASS"
    blocked = [{"violation": "microsoft", "host": "login.microsoftonline.com"}]
    write_result(policy, status="FAIL", **{**_result_fields(run), "attempts": blocked})
    assert LANES.evaluate_negative_network_result(lane, tmp_path, git_sha()).status == "FAIL"


SEEDED_LANE_FAILURES = {
    "flagged attempt": ({"attempts": [{"violation": "microsoft", "host": "login.microsoftonline.com"}]},
                        "egress attempt"),
    "vacuous recording": ({"records": []}, "observed no events"),
    "internal dependency never reached": (
        {"records": [{"event": "connect", "host": "127.0.0.1", "port": 41003, "violation": False}]},
        "postgres, redis"),
    "journey missing": ({"journeys": [name for name in JOURNEYS if name != "doctor"]}, "journeys"),
    "non-zero exit": ({"exits": [{"process": "alembic upgrade", "exit_code": 1}]}, "exit status 1"),
    "API exited on its own": ({"exits": [{"process": "uvicorn app.main:app", "exit_code": -15,
                                          "stopped_by_lane": False}]}, "exit status -15"),
    "API killed after stop": ({"exits": [{"process": "uvicorn app.main:app", "exit_code": 137,
                                          "stopped_by_lane": True}]}, "exit status 137"),
    "no process ran": ({"exits": []}, "exit status None"),
    "image id missing": ({"image_ids": {"runtime": "riskhub:runtime"}}, "image ID"),
    "boundary missing": ({"boundary": None}, "no network boundary"),
    "external connect not blocked": (
        {"boundary": _proven_boundary(probe_results={**dict.fromkeys(REQUIRED_BLOCKED_PROBES, BLOCKED),
                                                     "external_tcp": "reachable"})},
        "external_tcp was not blocked"),
    "Microsoft name resolved": (
        {"boundary": _proven_boundary(probe_results={
            **dict.fromkeys(REQUIRED_BLOCKED_PROBES, BLOCKED),
            "microsoft_dns": 'reachable:[["login.microsoftonline.com", ["20.190.155.16"]]]'})},
        "microsoft_dns was not blocked"),
    "host service reachable": (
        {"boundary": _proven_boundary(probe_results={**dict.fromkeys(REQUIRED_BLOCKED_PROBES, BLOCKED),
                                                     "host_input": "reachable"})},
        "host_input was not blocked"),
    "control probe failed": ({"boundary": _proven_boundary(control={"internal_tcp": "blocked"})},
                             "control probe"),
    "reject rule never matched": ({"boundary": _proven_boundary(reject_rule_hits=0)}, "matched no probe packet"),
    "rules removed mid-run": ({"boundary": _proven_boundary(rules_present_after_run=False)},
                              "rules_present_after_run is not true"),
    "dns not sinkholed": ({"boundary": _proven_boundary(dns_sinkhole=False)}, "dns_sinkhole is not true"),
    "host input not blocked": ({"boundary": _proven_boundary(input_blocked=False)}, "input_blocked is not true"),
    "public resolver answered": (
        {"boundary": _proven_boundary(probe_results={**dict.fromkeys(REQUIRED_BLOCKED_PROBES, BLOCKED),
                                                     "external_dns_udp": "reachable:48-byte answer"})},
        "external_dns_udp was not blocked"),
    "probe outcome not exactly blocked": (
        {"boundary": _proven_boundary(probe_results={**dict.fromkeys(REQUIRED_BLOCKED_PROBES, BLOCKED),
                                                     "external_tcp": "Blocked"})},
        "external_tcp was not blocked"),
    "control probe missing": ({"boundary": {key: value for key, value in _proven_boundary().items()
                                            if key != "control"}}, "control probe"),
    "reject hits is a bool": ({"boundary": _proven_boundary(reject_rule_hits=True)}, "matched no probe packet"),
    "not probed after the journeys": ({"boundary": _proven_boundary(probe_stages=["before_run"])},
                                      "probe_stages"),
    "FORWARD entry rule not verified": ({"boundary": _proven_boundary(rules=["-I DOCKER-USER -j X (position 1)"])},
                                        "FORWARD"),
}


@pytest.mark.parametrize("seed", sorted(SEEDED_LANE_FAILURES))
def test_lane_result_is_fail_for_every_seeded_violation(tmp_path, monkeypatch, seed):
    """Seeded bypasses: each broken invariant turns a docker run into a written FAIL that raises."""
    monkeypatch.setenv("NATIVE_NEGATIVE_NETWORK_RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "TARGET", "docker")
    overrides, expected = SEEDED_LANE_FAILURES[seed]
    run = _completed_docker_run(**overrides)
    failures = lane_failures(**{key: run[key] for key in LANE_FAILURE_INPUTS})
    assert any(expected in failure for failure in failures), failures
    with pytest.raises(AssertionError, match="negative-network lane failed"):
        finalize_result("required", failures, **_result_fields(run))
    written = json.loads((tmp_path / "custom-docker-required.json").read_text())
    assert written["status"] == "FAIL" and expected in written["reason"], written
    lane = LANES.lane_by_id("custom-docker-required")
    assert LANES.evaluate_negative_network_result(lane, tmp_path, git_sha()).status == "FAIL"


def test_completed_run_writes_pass_only_after_every_check(tmp_path, monkeypatch):
    monkeypatch.setenv("NATIVE_NEGATIVE_NETWORK_RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "TARGET", "docker")
    run = _completed_docker_run()
    payload = finalize_result("optional", lane_failures(**{key: run[key] for key in LANE_FAILURE_INPUTS}),
                              **_result_fields(run))
    assert payload["status"] == "PASS" and "reason" not in payload and payload["exit_code"] == 0
    assert payload["image_ids"]["runtime"].startswith("sha256:") and payload["boundary"]["network"]
    assert sorted(payload["internal_dependencies"]) == ["postgres", "redis", "smtp"]


def test_process_target_is_never_docker_evidence(tmp_path, monkeypatch):
    """A recorder-only process run is labelled as such and cannot stand in for a Docker lane."""
    monkeypatch.setenv("NATIVE_NEGATIVE_NETWORK_RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "TARGET", "process")
    run = _completed_docker_run(target="process", image_ids=None, boundary=None)
    fields = {**_result_fields(run), "images": None, "image_ids": None, "boundary": None}
    payload = finalize_result("required", lane_failures(**{key: run[key] for key in LANE_FAILURE_INPUTS}), **fields)
    assert payload["lane"] == "custom-process-required" and payload["target"] == "process"
    docker_lane = LANES.lane_by_id("custom-docker-required")
    assert LANES.evaluate_negative_network_result(docker_lane, tmp_path, git_sha()).status == "INFRA_BLOCKED"
    (tmp_path / "custom-docker-required.json").write_text((tmp_path / "custom-process-required.json").read_text())
    assert LANES.evaluate_negative_network_result(docker_lane, tmp_path, git_sha()).status == "FAIL"


def test_boundary_proves_itself_and_detects_a_removed_rule():
    """Live seeded bypass: with its INPUT jump deleted, the boundary's own probe reports the leak."""
    if not RUNTIME_IMAGE or preflight():
        pytest.skip("needs NATIVE_NEGATIVE_NETWORK_RUNTIME_IMAGE, Docker and iptables (the Docker lane prerequisites)")
    boundary = DockerNetworkBoundary("selftest")
    with socket.create_server(("127.0.0.1", 0)) as internal:
        try:
            boundary.establish({"control": internal.getsockname()})
            boundary.probe(RUNTIME_IMAGE, stage="before_run")
            proven = dict(boundary.probe(RUNTIME_IMAGE, stage="after_run"),
                          rules_present_after_run=boundary.rules_present())
            assert boundary_failures(proven) == [], proven
            assert FORWARD_ENTRY_EVIDENCE in proven["rules"]
            for parent in ("FORWARD", "DOCKER-USER", "INPUT"):
                shadow = (parent, "-i", boundary.bridge, "-j", "ACCEPT")
                boundary._ipt("-I", parent, "1", *shadow[1:])  # seeded bypass: shadows the jump, keeps it
                shadowed = boundary.rules_present()
                boundary._ipt("-D", *shadow)
                assert shadowed is False, parent
                assert boundary.rules_present() is True
            boundary._ipt("-D", "INPUT", "-i", boundary.bridge, "-j", boundary.chain)  # seeded bypass
            leaked = dict(boundary.probe(RUNTIME_IMAGE, stage="after_run"),
                          rules_present_after_run=boundary.rules_present())
        finally:
            assert boundary.teardown() == []
    assert leaked["probe_results"]["host_input"] != BLOCKED, leaked
    assert any("host_input" in failure for failure in boundary_failures(leaked))
    assert any("rules_present_after_run is not true" in failure for failure in boundary_failures(leaked))


# --- harness robustness (no Docker needed) ----------------------------------------------


def test_cleanup_runs_every_step_even_after_one_fails():
    ran: list[str] = []

    def failing() -> None:
        ran.append("probe")
        raise subprocess.TimeoutExpired(["docker", "run"], 120)

    errors = run_cleanup([("stop API", lambda: ran.append("stop")), ("re-probe", failing),
                          ("tear down boundary", lambda: ran.append("teardown")),
                          ("drop database", lambda: ran.append("drop"))])
    assert ran == ["stop", "probe", "teardown", "drop"]
    assert len(errors) == 1 and errors[0].startswith("re-probe: TimeoutExpired"), errors


def _echo_server() -> socket.socket:
    server = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            with client:
                client.sendall(client.recv(64))

    threading.Thread(target=serve, daemon=True).start()
    return server


def test_relay_forwards_until_closed_and_refuses_connections_after_close():
    with _echo_server() as upstream:
        relay = TcpRelay("127.0.0.1", upstream.getsockname())
        with socket.create_connection(("127.0.0.1", relay.port), timeout=5) as client:
            client.sendall(b"ping")
            assert client.recv(64) == b"ping"
        relay.close()
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", relay.port), timeout=5).close()
        assert relay.connections == 1


def _fake_iptables(monkeypatch, outputs: dict[tuple[str, ...], str], *, fail: type[BaseException] | None = None,
                   calls: list[list[str]] | None = None):
    """Stand in for the iptables/docker binaries at the subprocess boundary (``_run``)."""

    def run(argv, *, timeout=60):
        argv = list(argv)
        if calls is not None:
            calls.append(argv)
        if fail is not None and argv[0] == "iptables":
            raise fail(argv, timeout)
        key = tuple(argv[1:]) if argv[0] == "iptables" else tuple(argv)
        return subprocess.CompletedProcess(argv, 0 if key in outputs else 1, outputs.get(key, ""), "")

    monkeypatch.setattr(boundary_module, "_run", run)


def _installed_boundary() -> DockerNetworkBoundary:
    boundary = DockerNetworkBoundary("unit")
    boundary._iptables = ["iptables"]
    boundary._jumps = [(parent, "-i", boundary.bridge, "-j", boundary.chain) for parent in ("DOCKER-USER", "INPUT")]
    boundary._chain_rules = [f"-A {boundary.chain} -j REJECT --reject-with icmp-port-unreachable"]
    return boundary


def _iptables_state(boundary: DockerNetworkBoundary, *, shadow: str | None = None) -> dict[tuple[str, ...], str]:
    # FORWARD as Docker 29 installs it: the DOCKER-USER jump first, then DOCKER-FORWARD.
    forward = ["-P FORWARD DROP", FORWARD_ENTRY_RULE, "-A FORWARD -j DOCKER-FORWARD"]
    if shadow == "FORWARD":
        forward.insert(1, f"-A FORWARD -i {boundary.bridge} -j ACCEPT")
    state = {("-w", "-S", "FORWARD"): "\n".join(forward) + "\n"}
    for parent, *rule in boundary._jumps:
        lines = [f"-P {parent} ACCEPT", " ".join(["-A", parent, *rule]), f"-A {parent} -j RETURN"]
        if shadow == parent:
            lines.insert(1, f"-A {parent} -i {boundary.bridge} -j ACCEPT")
        state[("-w", "-S", parent)] = "\n".join(lines) + "\n"
    state[("-w", "-S", boundary.chain)] = f"-N {boundary.chain}\n" + "\n".join(boundary._chain_rules) + "\n"
    return state


@pytest.mark.parametrize("shadowed", ["FORWARD", "DOCKER-USER", "INPUT"])
def test_rules_present_detects_an_accept_inserted_above_a_jump(monkeypatch, shadowed):
    """Seeded bypass (R2P-3, R3-2): a shadowing ACCEPT leaves the jump in place but no longer first.

    FORWARD counts too: an ACCEPT above ``-A FORWARD -j DOCKER-USER`` forwards the bridge's
    traffic before DOCKER-USER (and so the boundary jump) is ever consulted.
    """
    boundary = _installed_boundary()
    _fake_iptables(monkeypatch, _iptables_state(boundary))
    assert boundary.rules_present() is True
    _fake_iptables(monkeypatch, _iptables_state(boundary, shadow=shadowed))
    assert boundary.rules_present() is False


def _install_outputs(boundary: DockerNetworkBoundary, forward_rules: list[str]) -> dict[tuple[str, ...], str]:
    """Every iptables call ``_install_rules`` makes succeeds; FORWARD lists ``forward_rules``."""
    chain_rules = [f"-A {boundary.chain} -j REJECT --reject-with icmp-port-unreachable"]
    outputs: dict[tuple[str, ...], str] = {
        ("-w", "-N", boundary.chain): "",
        ("-w", "-A", boundary.chain, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"): "",
        ("-w", "-A", boundary.chain, "-j", "REJECT"): "",
        ("-w", "-S", boundary.chain): f"-N {boundary.chain}\n" + "\n".join(chain_rules) + "\n",
        ("-w", "-S", "FORWARD"): "-P FORWARD DROP\n" + "\n".join(forward_rules) + "\n",
    }
    for parent in ("DOCKER-USER", "INPUT"):
        outputs[("-w", "-I", parent, "1", "-i", boundary.bridge, "-j", boundary.chain)] = ""
    return outputs


def test_install_records_that_forward_enters_docker_user_first(monkeypatch):
    boundary = DockerNetworkBoundary("unit")
    boundary._iptables = ["iptables"]
    _fake_iptables(monkeypatch, _install_outputs(boundary, [FORWARD_ENTRY_RULE, "-A FORWARD -j DOCKER-FORWARD"]))
    boundary._install_rules()
    assert boundary.record["rules"][0] == FORWARD_ENTRY_EVIDENCE
    assert boundary_failures({**_proven_boundary(), "rules": boundary.record["rules"]}) == []


@pytest.mark.parametrize(
    "forward_rules",
    [
        ["-A FORWARD -i rhnnseeded -j ACCEPT", FORWARD_ENTRY_RULE],  # an ACCEPT above the DOCKER-USER jump
        ["-A FORWARD -j DOCKER-FORWARD", FORWARD_ENTRY_RULE],
        ["-A FORWARD -j DOCKER-FORWARD"],  # no DOCKER-USER jump at all
        [],
    ],
)
def test_install_refuses_a_forward_chain_that_bypasses_docker_user(monkeypatch, forward_rules):
    """Seeded bypass (R3-2): forwarded traffic must enter DOCKER-USER before any other FORWARD rule."""
    boundary = DockerNetworkBoundary("unit")
    boundary._iptables = ["iptables"]
    _fake_iptables(monkeypatch, _install_outputs(boundary, forward_rules))
    with pytest.raises(BoundaryUnavailable, match="FORWARD"):
        boundary._install_rules()
    assert boundary.record["forward_blocked"] is False


def test_rules_present_detects_a_changed_boundary_chain(monkeypatch):
    boundary = _installed_boundary()
    state = _iptables_state(boundary)
    state[("-w", "-S", boundary.chain)] = f"-N {boundary.chain}\n-A {boundary.chain} -j ACCEPT\n"
    _fake_iptables(monkeypatch, state)
    assert boundary.rules_present() is False


def test_teardown_closes_relays_and_removes_the_network_even_when_iptables_times_out(monkeypatch):
    calls: list[list[str]] = []
    boundary = _installed_boundary()
    _fake_iptables(monkeypatch, {("docker", "network", "rm", boundary.network): ""},
                   fail=subprocess.TimeoutExpired, calls=calls)
    with _echo_server() as upstream:
        boundary.relays["postgres"] = TcpRelay("127.0.0.1", upstream.getsockname())
        leftovers = boundary.teardown()
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", boundary.relays["postgres"].port), timeout=5).close()
    assert ["docker", "network", "rm", boundary.network] in calls
    assert len(leftovers) == 3 and all("TimeoutExpired" in item for item in leftovers), leftovers


def test_remove_containers_force_removes_each_named_container(monkeypatch):
    calls: list[list[str]] = []

    def run(argv, *, timeout=60):
        calls.append(list(argv))
        stderr = "Error response from daemon: No such container: gone" if argv[-1] == "gone" else "busy"
        return subprocess.CompletedProcess(argv, 0 if argv[-1] == "ok" else 1, "", stderr)

    monkeypatch.setattr(boundary_module, "_run", run)
    assert remove_containers(["ok", "gone", "stuck"]) == ["stuck"]
    assert calls == [["docker", "rm", "-f", name] for name in ("ok", "gone", "stuck")]


def _run_probe(tmp_path: Path, script: str) -> tuple[subprocess.CompletedProcess, list[dict]]:
    probe, log = tmp_path / "probe.py", tmp_path / "probe.jsonl"
    probe.write_text(script)
    result = subprocess.run(
        [sys.executable, str(RECORDER), "--log", str(log), "--", "-s", str(probe)],
        cwd=BACKEND,
        env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result, [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_recorder_detects_and_blocks_microsoft_resolution_and_external_connections(tmp_path):
    """Self-test: an injected Microsoft call or raw external connect is recorded and refused."""
    result, events = _run_probe(
        tmp_path,
        "import socket, urllib.request\n"
        "outcomes = []\n"
        "for call in (\n"
        "    lambda: socket.create_connection(('login.microsoftonline.com', 443), timeout=2),\n"
        "    lambda: urllib.request.urlopen('https://graph.microsoft.com/v1.0/me', timeout=2),\n"
        "    lambda: socket.create_connection(('192.0.2.10', 443), timeout=2),\n"
        "):\n"
        "    try:\n"
        "        call()\n"
        "        outcomes.append('connected')\n"
        "    except OSError:\n"
        "        outcomes.append('refused')\n"
        "print(','.join(outcomes))\n",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "refused,refused,refused"
    violations = [(event["host"], event["violation"]) for event in events if event["violation"]]
    assert ("login.microsoftonline.com", "microsoft") in violations
    assert ("graph.microsoft.com", "microsoft") in violations
    assert ("192.0.2.10", "external") in violations


def test_recorder_allows_literal_internal_addresses_only(tmp_path):
    from tests.backend.pytest._native_egress_recorder import EgressRecorder

    recorder = EgressRecorder(str(tmp_path / "log.jsonl"), ["192.0.2.10", "db.internal"], "probe")
    recorder.connect("connect", ("192.0.2.10", 5432))
    with pytest.raises(ConnectionRefusedError):
        recorder.connect("connect", ("192.0.2.11", 5432))
    flagged = [json.loads(line)["violation"] for line in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert flagged == [False, "external"]


# --- full native lane -------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _write_private(path: Path, payload: str | bytes) -> str:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload.encode() if isinstance(payload, str) else payload)
    return str(path)


def _native_files(directory: Path) -> dict[str, str]:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    directory.mkdir(mode=0o700)
    keyring = {
        "version": 1,
        "purposes": {
            purpose: {"active": "v1", "keys": {"v1": base64.b64encode(secrets.token_bytes(32)).decode()}}
            for purpose in ("delivery", "totp", "action")
        },
    }
    approvers = {
        "version": 1,
        "approvers": [
            {
                "id": f"approver-{index}",
                "name": f"Negative-network approver {index}",
                "public_key": base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw()).decode(),
            }
            for index in (1, 2)
        ],
    }
    # The installed, file-backed JWT signing authority (owner-readable like a managed
    # install's 0440 key): identity restore replaces this file and writes its cutover
    # marker beside it.
    signing_key = _write_private(directory / "secret_key", secrets.token_urlsafe(48))
    os.chmod(signing_key, 0o440)
    return {
        "signing_key": signing_key,
        "keyring": _write_private(directory / "local_auth_keyring", json.dumps(keyring)),
        "approvers": _write_private(directory / "local_recovery_approvers", json.dumps(approvers)),
        "smtp_password": _write_private(directory / "local_smtp_password", "negative-network-mail-secret\n"),
    }


def _tls_files(directory: Path) -> tuple[str, str]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=2))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_path = _write_private(
        directory / "tls.key",
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
    )
    cert_path = directory / "tls.crt"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return key_path, str(cert_path)


def dependency_endpoints(database_url: str, redis_url: str) -> dict[str, tuple[str, int]]:
    """Host-side PostgreSQL and Redis addresses (the Docker boundary relays to these)."""
    database, redis = urlsplit(database_url), urlsplit(redis_url)
    return {
        "postgres": (database.hostname or "localhost", database.port or 5432),
        "redis": (redis.hostname or "localhost", redis.port or 6379),
    }


def with_endpoint(url: str, endpoint: tuple[str, int]) -> str:
    parts = urlsplit(url)
    userinfo, _, _ = parts.netloc.rpartition("@")
    address = f"{endpoint[0]}:{endpoint[1]}"
    return urlunsplit(parts._replace(netloc=f"{userinfo}@{address}" if userinfo else address))


def image_id(tag: str) -> str:
    if not tag or tag.startswith("-") or any(char.isspace() for char in tag):
        return ""
    inspected = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "--", tag], capture_output=True, text=True, timeout=60
    )
    return inspected.stdout.strip() if inspected.returncode == 0 else ""


class NativeLane:
    """One non-debug native installation whose processes all run under the egress recorder.

    With a ``boundary`` (``target=docker``) every container joins the boundary network and
    reaches PostgreSQL and Redis only through its gateway relays.
    """

    def __init__(
        self, root: Path, policy: str, database_url: str, redis_url: str,
        boundary: DockerNetworkBoundary | None = None,
    ) -> None:
        self.root, self.policy, self.boundary = root, policy, boundary
        # Pin the runtime image once per lane so a tag cannot change between restarts.
        self.runtime_image = image_id(RUNTIME_IMAGE) if TARGET == "docker" else ""
        if TARGET == "docker" and not re.fullmatch(r"sha256:[0-9a-f]{64}", self.runtime_image):
            raise ValueError("The runtime image must resolve to a local Docker image ID")
        self.log = root / "egress.jsonl"
        self.log.touch(mode=0o600)
        self.port = _free_port()
        self.origin = f"https://localhost:{self.port}"
        files = _native_files(root / "secrets")
        self.tls_key, self.tls_cert = _tls_files(root)
        (root / "handoff").mkdir(mode=0o700)
        self.database_url = database_url  # host-side, for the test's own mailbox reads
        if boundary is None:
            dependencies = dependency_endpoints(database_url, redis_url)
        else:
            dependencies = {name: boundary.endpoint(name) for name in ("postgres", "redis")}
        self.internal = {
            **dependencies,
            "smtp": ("localhost", _free_port()),  # closed: delivery is attempted, never connected
        }
        self.exits: list[dict] = []
        self._server_process = ""
        self.settings = {
            "DATABASE_URL": with_endpoint(database_url, self.internal["postgres"]),
            "REDIS_URL": with_endpoint(redis_url, self.internal["redis"]),
            "SECRET_KEY_FILE": files["signing_key"],
            "DEBUG": "false",
            "MOCK_AUTH_ENABLED": "false",
            "AUTH_MODE": "password",
            "DIRECTORY_PROVIDER": "none",
            "LOCAL_MFA_POLICY": policy,
            "PUBLIC_URL": self.origin,
            "CORS_ORIGINS": json.dumps([self.origin]),
            "ALLOWED_HOSTS": json.dumps(["localhost"]),
            "LOCAL_AUTH_KEYRING_FILE": files["keyring"],
            "LOCAL_RECOVERY_APPROVERS_FILE": files["approvers"],
            "LOCAL_SMTP_HOST": self.internal["smtp"][0],
            "LOCAL_SMTP_PORT": str(self.internal["smtp"][1]),
            "LOCAL_SMTP_SECURITY": "starttls",
            "LOCAL_SMTP_SENDER": "riskhub@example.com",
            "LOCAL_SMTP_USERNAME": "riskhub",
            "LOCAL_SMTP_PASSWORD_FILE": files["smtp_password"],
            "LOCAL_SMTP_TIMEOUT_SECONDS": "2",
            "REFRESH_TOKEN_MIGRATION_GRACE": "false",
            "ACCESS_TOKEN_EXPIRE_MINUTES": "30",
            "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES": "15",
            "ENABLE_SCHEDULER": "true",
            "API_WORKERS": "1",
            "WEB_CONCURRENCY": "1",
        }
        self.server: subprocess.Popen | None = None
        self.container = ""
        # Every container this lane names, so cleanup can ``docker rm -f`` whatever survived.
        self.containers: list[str] = []
        self.journeys: list[str] = []
        # Disposable databases the restore journey creates beside the lane database.
        self.scratch_databases: list[str] = []

    def phase(self, name: str) -> None:
        with self.log.open("a") as stream:
            stream.write(json.dumps({"phase": name, "at": time.time()}) + "\n")
        self.journeys.append(name)

    def container_name(self) -> str:
        name = f"riskhub-negnet-{self.policy}-{uuid4().hex[:8]}"
        self.containers.append(name)
        return name

    def command(self, image: str, *args: str, name: str | None = None, publish: bool = False
                ) -> tuple[list[str], dict]:
        """argv and environment for one recorded process; secrets travel only in the environment."""
        allow = [option for host, _ in self.internal.values() for option in ("--allow", host)]
        recorded = ["--log", str(self.log), *allow, "--", "-m", *args]
        if TARGET == "process":
            env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root), "LANG": "C.UTF-8",
                   "PYTHONDONTWRITEBYTECODE": "1", **self.settings}
            return [sys.executable, str(RECORDER), *recorded], env
        assert self.boundary is not None, "docker target runs only inside the network boundary"
        docker = ["docker", "run", "--rm", *self.boundary.docker_options(),
                  "--user", f"{os.getuid()}:{os.getgid()}",
                  "--entrypoint", "python", "--tmpfs", "/app/logs:rw,mode=1777",
                  "-v", f"{RECORDER}:{CONTAINER_RECORDER}:ro", "-v", f"{self.root}:{self.root}",
                  "-e", "HOME=/tmp", "-e", "PYTHONUSERBASE=/home/riskhub/.local",
                  "--name", name or self.container_name()]
        if publish:
            docker += ["-p", f"127.0.0.1:{self.port}:{self.port}"]
        for name in self.settings:
            docker += ["-e", name]
        env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"), **self.settings}
        return [*docker, image, CONTAINER_RECORDER, *recorded], env

    def run(self, image: str, *args: str) -> str:
        argv, env = self.command(image, *args)
        try:
            result = subprocess.run(argv, cwd=BACKEND, env=env, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            # The timeout kills only the ``docker run`` client; the container keeps running.
            self.exits.append({"process": " ".join(args[:2]), "exit_code": None, "timed_out": True})
            if TARGET == "docker":
                remove_containers(self.containers[-1:])
            raise
        self.exits.append({"process": " ".join(args[:2]), "exit_code": result.returncode})
        assert result.returncode == 0, f"{args[0]} failed: {result.stderr[-2000:]}"
        return result.stdout

    def start(self) -> None:
        self.container = self.container_name()
        # Inside the boundary the API listens on the container interface behind a loopback-only publish.
        bind = "0.0.0.0" if TARGET == "docker" else "127.0.0.1"
        argv, env = self.command(
            self.runtime_image,
            "uvicorn", "app.main:app", "--host", bind, "--port", str(self.port), "--workers", "1", "--loop", "asyncio",
            "--ssl-keyfile", self.tls_key, "--ssl-certfile", self.tls_cert,
            name=self.container,
            publish=True,
        )
        self._server_process = "uvicorn app.main:app"
        with (self.root / "server.log").open("a") as output:
            self.server = subprocess.Popen(argv, cwd=BACKEND, env=env, stdout=output, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 120
        with self.client() as client:
            while time.monotonic() < deadline:
                assert self.server.poll() is None, (self.root / "server.log").read_text()[-3000:]
                try:
                    if client.get("/api/v1/readyz").status_code == 200:
                        return
                except httpx.TransportError:
                    pass
                time.sleep(0.5)
        raise AssertionError("native API did not become ready: " + (self.root / "server.log").read_text()[-3000:])

    def stop(self) -> None:
        """Stop the API (if running) and record its real exit status."""
        if self.server is None:
            return
        stopped_by_lane = self.server.poll() is None
        if stopped_by_lane:
            if TARGET == "docker":
                subprocess.run(["docker", "stop", "-t", "30", self.container], capture_output=True, timeout=60)
            else:
                self.server.terminate()
            try:
                self.server.wait(timeout=45)
            except subprocess.TimeoutExpired:
                stopped_by_lane = False  # killed: not a graceful stop
                self.server.kill()  # the docker run client only; the container is removed next
                self.server.wait(timeout=10)
                if TARGET == "docker":
                    remove_containers([self.container])
        self.exits.append(
            {"process": self._server_process, "exit_code": self.server.returncode, "stopped_by_lane": stopped_by_lane}
        )
        self.server = None

    def private_dir(self, name: str) -> Path:
        """A new owner-only (0700) operator directory under the lane root."""
        directory = self.root / name
        directory.mkdir(mode=0o700)
        return directory

    def scratch_database(self, label: str) -> str:
        """Create an empty database beside the lane's; return its URL as the lane processes reach it."""
        from sqlalchemy.engine import make_url

        lane_url = make_url(self.database_url)
        name = f"{lane_url.database}_{label}"
        admin_url = lane_url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
        asyncio.run(_database(admin_url, name))
        self.scratch_databases.append(name)
        return make_url(self.settings["DATABASE_URL"]).set(database=name).render_as_string(hide_password=False)

    def drop_scratch_databases(self) -> None:
        from sqlalchemy.engine import make_url

        admin_url = make_url(self.database_url).set(drivername="postgresql", database="postgres")
        for name in self.scratch_databases:
            asyncio.run(_database(admin_url.render_as_string(hide_password=False), name, drop=True))
        self.scratch_databases.clear()

    def remove_containers(self) -> None:
        """``docker rm -f`` every container this lane named (none are left running)."""
        if TARGET == "docker":
            leftovers = remove_containers(self.containers)
            if leftovers:
                raise RuntimeError(f"containers not removed: {leftovers}")

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.origin,
            verify=ssl.create_default_context(cafile=self.tls_cert),
            trust_env=False,
            headers={"Origin": self.origin, "Referer": self.origin + "/"},
            timeout=30,
        )

    def events(self) -> tuple[list[dict], list[dict]]:
        phase, records = "startup", []
        for line in self.log.read_text().splitlines():
            entry = json.loads(line)
            if "phase" in entry:
                phase = entry["phase"]
                continue
            records.append({**entry, "phase": phase})
        violations = [
            {key: entry.get(key) for key in ("phase", "event", "host", "port", "violation", "process")}
            for entry in records
            if entry["violation"]
        ]
        return records, violations

    def wait_for_connect(self, port: int, *, process: str, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            records, _ = self.events()
            if any(entry["event"] == "connect" and entry["port"] == port and entry["process"] == process
                   for entry in records):
                return
            time.sleep(0.5)
        raise AssertionError(f"{process} made no connection to internal port {port}")

    def scheduler_jobs(self) -> list[str]:
        for line in (self.root / "server.log").read_text().splitlines():
            if '"scheduler_started"' in line:
                return list(json.loads(line[line.index("{"):])["registered_job_ids"])
        raise AssertionError("scheduler did not start in the API process")

    async def reset_link(self, email: str) -> str:
        """Read the queued reset link as the mail relay would receive it (test-only mailbox)."""
        import asyncpg

        from app.services._local_auth.keys import LocalKeyring

        connection = await asyncpg.connect(self.database_url.replace("postgresql+asyncpg://", "postgresql://", 1))
        try:
            row = await connection.fetchrow(
                "SELECT d.* FROM local_auth_deliveries d JOIN local_auth_grants g ON g.id=d.grant_id "
                "JOIN users u ON u.id=d.user_id WHERE lower(u.email)=lower($1) AND g.purpose='reset' "
                "AND g.consumed_at IS NULL AND d.ciphertext IS NOT NULL ORDER BY d.created_at DESC LIMIT 1",
                email,
            )
        finally:
            await connection.close()
        assert row is not None, "no queued reset delivery"
        payload = json.loads(
            LocalKeyring.load(self.settings["LOCAL_AUTH_KEYRING_FILE"]).decrypt(
                "delivery", row["key_id"], row["ciphertext"],
                [row["installation_id"], str(row["user_id"]), row["id"], row["grant_id"]],
            )
        )
        assert payload["kind"] == "reset"
        return payload["credential"]


def _csrf(client: httpx.Client) -> None:
    assert client.get("/api/v1/auth/csrf").status_code in {200, 204}
    client.headers["X-CSRF-Token"] = client.cookies.get("riskhub_csrf_token")


def _password_step(client: httpx.Client, email: str, password: str) -> httpx.Response:
    client.headers.pop("Authorization", None)
    _csrf(client)
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    if login.status_code == 429:  # shared per-source window (5/min); wait it out once
        time.sleep(min(int(login.json().get("retry_after", 60)), 61) + 1)
        _csrf(client)
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return login


def _mfa_step(lane: NativeLane, client: httpx.Client, email: str, password: str, code: str | None,
              method: str) -> httpx.Response:
    login = _password_step(client, email, password)
    if lane.policy == "required":
        assert login.status_code == 202 and login.json()["status"] == "mfa_required", login.text
        login = client.post(
            "/api/v1/auth/local/mfa/verify",
            json={"challenge": login.json()["challenge"], "code": code, "method": method},
        )
    return login


def _login(lane: NativeLane, client: httpx.Client, email: str, password: str, code: str | None,
           *, method: str = "recovery_code") -> dict:
    login = _mfa_step(lane, client, email, password, code, method)
    assert login.status_code == 200, login.text
    client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
    client.headers["X-CSRF-Token"] = client.cookies.get("riskhub_csrf_token")
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["email"] == email, me.text
    return me.json()


def _enroll(lane: NativeLane, client: httpx.Client, credential: str) -> tuple[list[str], str | None]:
    """Complete enrollment; return the recovery codes and the TOTP secret (none under optional MFA)."""
    import pyotp

    _csrf(client)
    started = client.post("/api/v1/auth/local/enrollment/start", json={"grant": credential, "password": PASSWORD})
    assert started.status_code == 202, started.text
    if lane.policy == "optional":
        assert started.json()["status"] == "completed", started.text
        return [], None
    setup = client.post("/api/v1/auth/local/mfa/setup", json={"challenge": started.json()["challenge"]})
    assert setup.status_code == 200, setup.text
    totp = pyotp.parse_uri(setup.json()["provisioning_uri"])
    confirmed = client.post(
        "/api/v1/auth/local/mfa/confirm", json={"challenge": setup.json()["challenge"], "code": totp.now()}
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()["recovery_codes"], totp.secret


def _drive_native_journey(lane: NativeLane) -> dict:
    from app.services._identity_restore.admission import RESTORE_CONTRACT_VERSION

    admin = "native-admin@example.com"
    lane.phase("startup")
    lane.run(DBTASKS_IMAGE, "alembic", "upgrade", "head")
    lane.run(DBTASKS_IMAGE, "scripts.identity_installation", "initialize", "--maintenance-confirmed",
             "--source", "negative-network")
    lane.run(DBTASKS_IMAGE, "scripts.identity_preflight", "--restore-contract", str(RESTORE_CONTRACT_VERSION))
    lane.start()
    with lane.client() as client:
        config = client.get("/api/v1/auth/config").json()
        assert config["identity"]["mode"] == "native" and config["sso"]["enabled"] is False, config
        assert config["local_mfa_policy"] == lane.policy

        lane.phase("onboarding")
        lane.run(
            DBTASKS_IMAGE, "scripts.bootstrap_local_users", "--maintenance-confirmed", "start",
            "--admin-email", admin, "--cro-email", "native-cro@example.com",
            "--admin-file", str(lane.root / "handoff/admin.json"), "--cro-file", str(lane.root / "handoff/cro.json"),
        )
        codes, totp_secret = _enroll(
            lane, client, json.loads((lane.root / "handoff/admin.json").read_text())["credential"]
        )

        lane.phase("login")
        admin_id = _login(lane, client, admin, PASSWORD, codes[0] if codes else None)["id"]

        lane.phase("refresh")
        refreshed = client.post("/api/v1/auth/refresh")
        assert refreshed.status_code == 200, refreshed.text
        client.headers["Authorization"] = "Bearer " + refreshed.json()["access_token"]
        assert client.get("/api/v1/auth/me").status_code == 200

        lane.phase("admin")
        _csrf(client)
        invited = client.post(
            "/api/v1/users/invitations", json={"email": "native-colleague@example.com", "name": "Native colleague"}
        )
        assert invited.status_code == 202, invited.text
        colleague = invited.json()["user_id"]
        resent = client.post(
            f"/api/v1/users/{colleague}/invitations/resend", json={"reason": "INC-208: negative-network check"}
        )
        assert resent.status_code == 202, resent.text
        assert client.get("/api/v1/users").status_code == 200
        assert client.get("/api/v1/admin/sessions").status_code == 200

        lane.phase("status")
        for path in ("/api/v1/livez", "/api/v1/readyz", "/api/v1/health", "/api/v1/auth/local/account",
                     f"/api/v1/users/{colleague}/local-auth/status", "/api/v1/admin/health"):
            response = client.get(path)
            assert response.status_code == 200, f"{path}: {response.text}"
        # Unrelated scheduler/outbox work stays functional: the invitation delivery
        # reaches the internal SMTP relay (closed here) from the API process.
        lane.wait_for_connect(lane.internal["smtp"][1], process="uvicorn")

        lane.phase("recovery")
        _csrf(client)
        requested = client.post("/api/v1/auth/local/password/reset/request", json={"email": admin})
        assert requested.status_code == 202, requested.text
        completed = client.post(
            "/api/v1/auth/local/password/reset/complete",
            json={"grant": asyncio.run(lane.reset_link(admin)), "password": RESET_PASSWORD},
        )
        assert completed.status_code == 200, completed.text
        assert client.get("/api/v1/auth/me").status_code == 401  # the reset revoked the old session
        _login(lane, client, admin, RESET_PASSWORD, codes[1] if codes else None)  # MFA retained
    lane.stop()
    lane.run(DBTASKS_IMAGE, "scripts.local_auth_keys", "--maintenance-confirmed", "verify")
    jobs = lane.scheduler_jobs()
    assert "outbox_dispatch" in jobs and not {"ad_deprovision_check", "sso_jwks_refresh"} & set(jobs), jobs

    lane.phase("doctor")
    doctor = json.loads(lane.run(RUNTIME_IMAGE, "app.services.identity_diagnostics").strip().splitlines()[-1])
    probed = json.loads(
        lane.run(RUNTIME_IMAGE, "app.services.identity_diagnostics", "--probe-mail").strip().splitlines()[-1]
    )
    assert doctor["auth_mode"] == "password" and doctor["external_directory"] == "not_applicable", doctor
    assert doctor["release_admission"] == "available", doctor
    assert doctor["security"] == "available", doctor

    # In-place upgrade of the populated installation with the candidate images (no
    # previous-release image is involved): under maintenance the DB-task image re-runs
    # migrations and preflight, the runtime image restarts, and the same User signs in.
    lane.phase("upgrade")
    lane.run(DBTASKS_IMAGE, "alembic", "upgrade", "head")
    lane.run(DBTASKS_IMAGE, "scripts.identity_preflight", "--restore-contract", str(RESTORE_CONTRACT_VERSION))
    lane.start()
    with lane.client() as client:
        upgraded = _login(lane, client, admin, RESET_PASSWORD, codes[2] if codes else None)
        assert upgraded["id"] == admin_id, (upgraded, admin_id)
        assert client.get(f"/api/v1/users/{colleague}/local-auth/status").status_code == 200
    lane.stop()
    restore = _drive_restore_journey(lane, admin=admin, admin_id=admin_id, codes=codes, totp_secret=totp_secret)
    return {"release_admission": doctor["release_admission"], "doctor_delivery": probed.get("delivery"),
            "scheduler_jobs": jobs,
            "upgrade": {"kind": "in-place: candidate images over the populated installation",
                        "user_id_stable": True},
            "restore": restore}


RESTORE_SOURCE = "INC-208-negative-network-restore"
POST_BACKUP_EMAIL = "native-post-backup@example.com"
CSRF_COOKIE, REFRESH_COOKIE = "riskhub_csrf_token", "riskhub_refresh_token"


def _last_json(stdout: str) -> dict:
    return json.loads(stdout.strip().splitlines()[-1])


def _drive_restore_journey(lane: NativeLane, *, admin: str, admin_id: int, codes: list[str],
                           totp_secret: str | None) -> dict:
    """Planned identity-safe restore with the DB-task image's operator tool (docs/security/identity-restore.md).

    The CRO completes enrollment (a restorable native backup needs it) and the admin holds
    a session; under maintenance ``scripts.identity_restore`` backs the installation up.
    A later change follows (a new invitation and, under required MFA, a recovery code
    consumed after the backup). The backup is verified in a fresh empty database, then
    restored (another fresh validation database, new operation directory, new signing
    authority), the cutover verified and the candidate preflight re-run. The restarted
    API serves the same administrator after a fresh factor proof, rejects the pre-restore
    access token, refresh token and recovery codes, and no longer knows the post-backup
    invitation.
    """
    import pyotp

    from app.services._identity_restore.admission import RESTORE_CONTRACT_VERSION

    def restore_cli(*args: str) -> dict:
        return _last_json(lane.run(DBTASKS_IMAGE, "scripts.identity_restore", *args))

    lane.phase("restore")
    lane.start()
    with lane.client() as cro:
        _enroll(lane, cro, json.loads((lane.root / "handoff/cro.json").read_text())["credential"])
    with lane.client() as client:
        _login(lane, client, admin, RESET_PASSWORD, codes[3] if codes else None)
        stale_access, stale_refresh = client.headers["Authorization"], client.cookies.get(REFRESH_COOKIE)
        assert stale_refresh and client.get("/api/v1/auth/me").status_code == 200
    lane.stop()

    evidence, backups = lane.private_dir("restore-evidence"), lane.private_dir("restore-backups")
    key = str(evidence / "evidence-key")
    assert restore_cli("init-evidence-key", "--output", key) == {"status": "evidence-key-created"}
    application = _write_private(evidence / "application.json", json.dumps({"source_commit": git_sha()}))
    artifacts = ("--dump", str(backups / "installation.dump"), "--manifest", str(backups / "installation.json"),
                 "--evidence-key-file", key)
    backup = restore_cli("--maintenance-confirmed", "backup", *artifacts, "--application-identity", application)
    assert backup["status"] == "backup-created", backup
    installation = ("--installation-id", backup["installation_id"])

    lane.start()
    with lane.client() as client:
        _login(lane, client, admin, RESET_PASSWORD, codes[4] if codes else None)
        _csrf(client)
        later = client.post("/api/v1/users/invitations", json={"email": POST_BACKUP_EMAIL, "name": "Post-backup"})
        assert later.status_code == 202, later.text
    lane.stop()

    verify_url = _write_private(evidence / "verify-database-url", lane.scratch_database("verify"))
    verified = restore_cli("--maintenance-confirmed", "verify-backup", *artifacts, *installation,
                           "--validation-database-url-file", verify_url)
    assert verified["status"] == "backup-verified" and verified["dump_sha256"] == backup["dump_sha256"], verified
    restore_url = _write_private(evidence / "restore-database-url", lane.scratch_database("restore"))
    restored = restore_cli("--maintenance-confirmed", "restore", *artifacts, *installation,
                           "--validation-database-url-file", restore_url,
                           "--operation-dir", str(lane.private_dir("restore-operation")), "--source", RESTORE_SOURCE)
    assert restored["status"] == "cutover-complete", restored
    cutover_step = int(time.time()) // 30
    cutover = restore_cli("verify-cutover")
    assert cutover["status"] == "verified" and cutover["epoch"] == restored["epoch"], cutover
    assert cutover["administrator_recovery_required"] is False, cutover
    review = restore_cli("review-status", "--user-id", str(admin_id))
    assert review["restore_quarantined"] is False and review["credential_recovery_pending"] is False, review
    lane.run(DBTASKS_IMAGE, "scripts.identity_preflight", "--restore-contract", str(RESTORE_CONTRACT_VERSION))

    lane.start()
    with lane.client() as client:
        assert client.get("/api/v1/auth/me", headers={"Authorization": stale_access}).status_code == 401
        _csrf(client)
        replayed = client.post("/api/v1/auth/refresh", headers={
            "Cookie": f"{CSRF_COOKIE}={client.cookies.get(CSRF_COOKIE)}; {REFRESH_COOKIE}={stale_refresh}"})
        assert replayed.status_code == 401, replayed.text
        rejected_codes = 0
        if totp_secret is not None:
            # The cutover consumes every recovery code: one the backup holds unused although
            # it was consumed after the backup, and one never used at all.
            for code in (codes[4], codes[5]):
                rejected = _mfa_step(lane, client, admin, RESET_PASSWORD, code, "recovery_code")
                assert rejected.status_code == 401, rejected.text
                rejected_codes += 1
            while int(time.time()) // 30 <= cutover_step:  # the cutover advanced the factor to its step
                time.sleep(1)
            me = _login(lane, client, admin, RESET_PASSWORD, pyotp.TOTP(totp_secret).now(), method="totp")
        else:
            me = _login(lane, client, admin, RESET_PASSWORD, None)
        assert me["id"] == admin_id, (me, admin_id)
        listed = client.get("/api/v1/users", params={"limit": 1000})
        assert listed.status_code == 200, listed.text
        emails = {user["email"] for user in listed.json()}
        assert "native-colleague@example.com" in emails and POST_BACKUP_EMAIL not in emails, emails
    lane.stop()
    return {"kind": "planned identity-safe restore: scripts.identity_restore backup, verify-backup (fresh database), "
                    "restore (fresh validation database), verify-cutover, review-status and preflight",
            "epoch": restored["epoch"], "users": restored.get("users"), "quarantined": restored.get("quarantined"),
            "user_id_stable": True, "administrator_recovery_required": False,
            "pre_restore_access_token_rejected": True, "pre_restore_refresh_token_rejected": True,
            "recovery_codes_rejected": rejected_codes, "post_backup_invitation_absent": True}


async def _database(admin_url: str, name: str, *, drop: bool = False) -> None:
    import asyncpg

    connection = await asyncpg.connect(admin_url)
    try:
        if drop:
            await _postgres_databases.drop_database(connection, name, missing_ok=True)
        else:
            await _postgres_databases.create_database(connection, name)
    finally:
        await connection.close()


def _establish_boundary(policy: str, database_url: str, redis_url: str) -> tuple[DockerNetworkBoundary, dict]:
    """Build and prove the Docker lane's network boundary, or record why it cannot be.

    Writes INFRA_BLOCKED (boundary impossible here) or FAIL (built but not proven) and
    fails the test, so a Docker lane never runs, let alone passes, without it.
    """
    images = {"runtime": RUNTIME_IMAGE, "dbtasks": DBTASKS_IMAGE}
    image_ids = {role: image_id(tag) for role, tag in images.items()}
    boundary = DockerNetworkBoundary(policy)
    fields = {"journeys": [], "attempts": [], "exit_code": None, "images": images, "image_ids": image_ids,
              "boundary": boundary.record}
    try:
        boundary.establish(dependency_endpoints(database_url, redis_url))
        boundary.probe(RUNTIME_IMAGE, stage="before_run")
        boundary.record["rules_present_after_run"] = boundary.rules_present()
    except BoundaryUnavailable as exc:
        leftovers = boundary.teardown()
        reason = f"network boundary unavailable: {exc}" + (f"; not removed: {leftovers}" if leftovers else "")
        write_result(policy, status="INFRA_BLOCKED", reason=reason, **fields)
        pytest.fail(reason)
    except BaseException:
        boundary.teardown()
        raise
    failures = boundary_failures(boundary.record, completed_run=False)
    if failures:
        boundary.teardown()
        finalize_result(policy, ["network boundary not proven: " + "; ".join(failures)], **fields)
    return boundary, image_ids


def _lane_cleanup_steps(lane: NativeLane | None, boundary: DockerNetworkBoundary | None,
                        drop_database: Callable[[], object] | None) -> list[tuple[str, Callable[[], object]]]:
    """Every teardown step of a lane run, in order; ``run_cleanup`` runs each even if one fails.

    After the journeys the boundary is probed again and its rules re-checked, so PASS needs
    the boundary still closed at the end of the run, not only at its start.
    """
    steps: list[tuple[str, Callable[[], object]]] = []
    if lane is not None:
        steps += [("stop API", lane.stop), ("remove lane containers", lane.remove_containers),
                  ("drop restore scratch databases", lane.drop_scratch_databases)]
    if boundary is not None:
        def recheck() -> None:
            boundary.probe(RUNTIME_IMAGE, stage="after_run")
            boundary.record["rules_present_after_run"] = boundary.rules_present()
            boundary.record["relay_connections"] = {key: relay.connections for key, relay in boundary.relays.items()}

        def teardown() -> None:
            leftovers = boundary.teardown()
            if leftovers:
                raise RuntimeError(f"boundary teardown left {leftovers}")

        steps += [("re-probe boundary after the journeys", recheck), ("tear down boundary", teardown)]
    if drop_database is not None:
        steps.append(("drop lane database", drop_database))
    return steps


@pytest.mark.postgres
@pytest.mark.parametrize("policy", POLICIES)
def test_native_lane_makes_zero_microsoft_identity_connection_attempts(tmp_path, policy):
    # A result from an earlier run of this candidate must never outlive this one.
    (results_dir() / f"{lane_id(policy)}.json").unlink(missing_ok=True)
    database_url, redis_url = os.environ.get("TEST_DATABASE_URL", ""), os.environ.get("TEST_REDIS_URL", "")
    if not database_url.startswith("postgresql") or not redis_url:
        reason = "TEST_DATABASE_URL (PostgreSQL) and TEST_REDIS_URL are required"
        write_result(policy, status="INFRA_BLOCKED", journeys=[], attempts=[], exit_code=None, reason=reason)
        pytest.skip(reason)
    from sqlalchemy.engine import make_url

    seed = make_url(database_url)
    name = f"{seed.database}_negnet_{policy}_{uuid4().hex[:8]}"
    admin_url = seed.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    lane_url = seed.set(drivername="postgresql+asyncpg", database=name).render_as_string(hide_password=False)
    root = tmp_path.resolve() / "lane"
    root.mkdir(mode=0o700)
    boundary, image_ids = _establish_boundary(policy, lane_url, redis_url) if TARGET == "docker" else (None, None)
    summary: dict = {}
    error: BaseException | None = None
    lane: NativeLane | None = None
    # Always tear down the boundary. Only remove a database this run created.
    database_created = False
    try:
        asyncio.run(_database(admin_url, name))
        database_created = True
        lane = NativeLane(root, policy, lane_url, redis_url, boundary)
        summary = _drive_native_journey(lane)
    except BaseException as exc:
        error = exc
    finally:
        def drop_owned_database() -> None:
            asyncio.run(_database(admin_url, name, drop=True))

        cleanup_errors = run_cleanup(
            _lane_cleanup_steps(lane, boundary, drop_owned_database if database_created else None)
        )
    if lane is None:
        reason = f"lane setup failed: {type(error).__name__}: {error}" + (
            f"; cleanup: {cleanup_errors}" if cleanup_errors else "")
        write_result(policy, status="FAIL", journeys=[], attempts=[], exit_code=None, reason=reason)
        raise AssertionError(reason) from error
    records, attempts = lane.events()
    run = {"target": TARGET, "records": records, "attempts": attempts, "journeys": lane.journeys,
           "exits": lane.exits, "internal": lane.internal, "image_ids": image_ids,
           "boundary": boundary.record if boundary is not None else None}
    failures = lane_failures(**{key: run[key] for key in LANE_FAILURE_INPUTS})
    if error is not None:
        failures.insert(0, f"journey did not complete: {type(error).__name__}")
    failures.extend(f"cleanup failed: {item}" for item in cleanup_errors)
    docker_fields = (
        {"images": {"runtime": RUNTIME_IMAGE, "dbtasks": DBTASKS_IMAGE}, "image_ids": image_ids,
         "boundary": run["boundary"]}
        if TARGET == "docker" else {"images": None}
    )
    try:
        finalize_result(
            policy,
            failures,
            journeys=lane.journeys,
            attempts=attempts,
            exit_code=overall_exit(lane.exits),
            process_exits=lane.exits,
            internal_destinations=destinations(records),
            internal_dependencies={key: f"{host}:{port}" for key, (host, port) in lane.internal.items()},
            observed_events=len(records),
            recorder="CPython audit hook (resolver, connect, sendto) counting Python-socket attempts; "
            + ("enforced by the Docker network boundary" if TARGET == "docker" else "no network boundary"),
            **docker_fields,
            **summary,
        )
    except AssertionError:
        if error is not None:
            raise error from None
        raise
