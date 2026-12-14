"""The closed-boundary rule set for the native negative-network Docker lanes (ADR-019 section 5).

This is the single source of what a recorded ``boundary`` must show before a
``custom-docker-*`` negative-network result can be ``PASS``. Both sides use it: the
producer (``tests/backend/pytest/_native_network_boundary.py``) refuses to write
``PASS`` and the release parity evaluator (``identity_lanes.py``) refuses to accept
one unless ``boundary_failures`` is empty. Standard library only, so the producer can
import it without the audit package's backend dependencies.
"""

from __future__ import annotations

BLOCKED = "blocked"
REACHABLE = "reachable"
# Every probe the boundary must make fail, as recorded under ``probe_results``.
REQUIRED_BLOCKED_PROBES: tuple[str, ...] = ("external_tcp", "microsoft_dns", "external_dns_udp", "host_input")
# Flags that must be literally ``true`` (not truthy).
REQUIRED_TRUE_FLAGS: tuple[str, ...] = ("dns_sinkhole", "forward_blocked", "input_blocked", "rules_present_after_run")
# The control probe must reach the internal relay, or the blocked probes prove nothing.
CONTROL_PROBE = "internal_tcp"
# The boundary is probed before the journeys and again after them; the recorded probe
# outcome is the latest one, so a rule opened mid-run cannot hide behind the first probe.
PROBE_STAGES: tuple[str, ...] = ("before_run", "after_run")
# Forwarded traffic reaches the boundary's DOCKER-USER jump only through this rule, which
# Docker installs as FORWARD's first rule. Any rule above it (an ACCEPT for the bridge,
# say) decides forwarded packets before DOCKER-USER is consulted, so the producer requires
# it to be first, at install and after the run, and records that check under ``rules``.
FORWARD_ENTRY_RULE = "-A FORWARD -j DOCKER-USER"
FORWARD_ENTRY_EVIDENCE = f"{FORWARD_ENTRY_RULE} (FORWARD position 1)"


def boundary_failures(boundary: object, *, completed_run: bool = True) -> list[str]:
    """Why a recorded boundary does not prove environment-level blocking (empty = proven).

    ``completed_run=False`` is the producer's gate before the journeys, when only the
    ``before_run`` probe exists; every result file is judged with the default.
    """
    if not isinstance(boundary, dict):
        return ["no network boundary was recorded"]
    failures: list[str] = []
    network = boundary.get("network")
    if not isinstance(network, str) or not network:
        failures.append("boundary names no Docker network")
    for flag in REQUIRED_TRUE_FLAGS:
        if boundary.get(flag) is not True:
            failures.append(f"boundary {flag} is not true: {boundary.get(flag)!r}")
    probes = boundary.get("probe_results")
    probes = probes if isinstance(probes, dict) else {}
    for name in REQUIRED_BLOCKED_PROBES:
        if probes.get(name) != BLOCKED:
            failures.append(f"boundary probe {name} was not blocked: {probes.get(name)!r}")
    control = boundary.get("control")
    if not isinstance(control, dict) or control.get(CONTROL_PROBE) != REACHABLE:
        failures.append("boundary control probe could not reach the internal relay (probe proves nothing)")
    stages = boundary.get("probe_stages")
    expected = list(PROBE_STAGES if completed_run else PROBE_STAGES[:1])
    if stages != expected:
        failures.append(f"boundary probe_stages is {stages!r}, expected {expected}")
    rules = boundary.get("rules")
    if not isinstance(rules, list) or FORWARD_ENTRY_EVIDENCE not in rules:
        failures.append(f"boundary rules do not show {FORWARD_ENTRY_RULE!r} verified as FORWARD's first rule")
    hits = boundary.get("reject_rule_hits")
    if isinstance(hits, bool) or not isinstance(hits, int) or hits <= 0:
        failures.append(f"the boundary reject rule matched no probe packet ({hits!r})")
    return failures
