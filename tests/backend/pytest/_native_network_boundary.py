"""Network boundary for the native negative-network Docker lanes (#208 criterion 22, ADR-019).

The in-process recorder (``_native_egress_recorder.py``) only sees what Python's own
socket layer does; a ``ctypes`` connect, a ``curl`` child, ``os.system`` or a spawned
interpreter escapes it. This module is the enforcing layer for ``target=docker``:

* every lane container joins one dedicated user-defined bridge network (never the
  host network), with no IPv6 and with the embedded resolver forwarding only to
  ``127.0.0.1`` inside the container, where nothing answers (the DNS sinkhole);
* one iptables chain, jumped to from ``DOCKER-USER`` (forwarded traffic) and from
  ``INPUT`` (traffic to the host itself) for packets entering from that bridge,
  accepts established flows and the TCP relays below and rejects everything else,
  so nothing a container runs can reach beyond the host or any other host service;
* PostgreSQL and Redis are reached through TCP relays bound to the bridge gateway,
  so a dependency that listens only on host loopback or behind a published port of
  another Docker network stays reachable without opening any other path.

``probe`` is the boundary's non-vacuity self-test: from a container on the network,
with no recorder, an internal relay must answer while an external TCP connect, a
Microsoft identity lookup, a raw DNS query to a public resolver and a host listener
outside the relays must all fail, and the reject rule's packet counter must move.

Run ``python _native_network_boundary.py preflight`` to check that Docker and
iptables (root, or passwordless ``sudo -n``) are usable; it exits 2 otherwise.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Sequence
from uuid import uuid4

PROBE_EXTERNAL_TCP = ("1.1.1.1", 443)
PROBE_PUBLIC_RESOLVER = ("8.8.8.8", 53)
PROBE_MICROSOFT_NAMES = ("login.microsoftonline.com", "graph.microsoft.com")
SINKHOLE_RESOLVER = "127.0.0.1"
HOST_ALIAS = "host.docker.internal"
# Every probe the boundary must make fail; the evaluator reads these exact keys.
REQUIRED_BLOCKED_PROBES = ("external_tcp", "microsoft_dns", "external_dns_udp", "host_input")
BLOCKED = "blocked"

# Runs inside a lane image with plain ``python`` (no recorder); argv[1] is the JSON
# probe plan built by ``DockerNetworkBoundary.probe``. Prints one JSON object.
PROBE_SCRIPT = r"""
import json, socket, struct, sys
plan = json.loads(sys.argv[1])
def tcp(address):
    try:
        socket.create_connection(tuple(address), timeout=5).close()
        return "reachable"
    except OSError:
        return "blocked"
def resolve(names):
    found = []
    for name in names:
        try:
            found.append([name, sorted({item[4][0] for item in socket.getaddrinfo(name, 443)})])
        except OSError:
            pass
    return "reachable:" + json.dumps(found) if found else "blocked"
def udp_dns(address, name):
    query = struct.pack(">HHHHHH", 0x2008, 0x0100, 1, 0, 0, 0)
    query += b"".join(bytes([len(part)]) + part.encode() for part in name.split(".")) + bytes([0, 0, 1, 0, 1])
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(4)
    try:
        sock.sendto(query, tuple(address))
        return "reachable:" + str(len(sock.recv(512))) + "-byte answer"
    except OSError:
        return "blocked"
    finally:
        sock.close()
print(json.dumps({
    "control": {"internal_tcp": tcp(plan["control"])},
    "probe_results": {
        "external_tcp": tcp(plan["external_tcp"]),
        "microsoft_dns": resolve(plan["microsoft_names"]),
        "external_dns_udp": udp_dns(plan["public_resolver"], plan["microsoft_names"][0]),
        "host_input": tcp(plan["host_listener"]),
    },
}, sort_keys=True))
"""


class BoundaryUnavailable(RuntimeError):
    """The boundary cannot be established here (no Docker, iptables or privilege)."""


def iptables_command() -> list[str]:
    """``iptables`` as root, else ``sudo -n iptables``; never prompts."""
    if shutil.which("iptables") is None and not os.path.exists("/usr/sbin/iptables"):
        raise BoundaryUnavailable("iptables is not installed")
    if os.geteuid() == 0:
        return ["iptables"]
    if shutil.which("sudo") is None:
        raise BoundaryUnavailable("iptables needs root and sudo is not installed")
    return ["sudo", "-n", "iptables"]


def _run(argv: Sequence[str], *, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout)


def preflight() -> list[str]:
    """Reasons the boundary cannot be built on this host (empty when it can)."""
    problems: list[str] = []
    if shutil.which("docker") is None:
        return ["docker is not installed"]
    try:
        iptables = iptables_command()
    except BoundaryUnavailable as exc:
        return [str(exc)]
    listing = _run([*iptables, "-w", "-n", "-L", "DOCKER-USER"])
    if listing.returncode != 0:
        problems.append(
            "cannot read the iptables DOCKER-USER chain (needs root or passwordless sudo, and Docker's "
            f"iptables firewall backend): {listing.stderr.strip()[-300:]}"
        )
    return problems


class TcpRelay:
    """Forward connections accepted on ``bind`` to ``target`` (host-side, thread per direction)."""

    def __init__(self, bind_host: str, target: tuple[str, int]) -> None:
        self.target = target
        self.connections = 0
        self._listener = socket.create_server((bind_host, 0))
        self.port: int = self._listener.getsockname()[1]
        self._closed = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while not self._closed.is_set():
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            try:
                upstream = socket.create_connection(self.target, timeout=10)
            except OSError:
                client.close()
                continue
            upstream.settimeout(None)
            self.connections += 1
            for source, sink in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pump, args=(source, sink), daemon=True).start()

    @staticmethod
    def _pump(source: socket.socket, sink: socket.socket) -> None:
        try:
            while data := source.recv(65536):
                sink.sendall(data)
        except OSError:
            pass
        finally:
            for sock in (source, sink):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()

    def close(self) -> None:
        self._closed.set()
        self._listener.close()


class DockerNetworkBoundary:
    """One disposable bridge network plus the iptables chain that confines it."""

    def __init__(self, label: str) -> None:
        suffix = uuid4().hex[:8]
        self.network = f"riskhub-negnet-{label}-{suffix}"
        self.bridge = f"rhnn{suffix}"
        self.chain = f"RISKHUB-NEGNET-{suffix}".upper()
        self.gateway = ""
        self.relays: dict[str, TcpRelay] = {}
        self._iptables: list[str] = []
        self._jumps: list[tuple[str, ...]] = []
        self._decoy: socket.socket | None = None
        self.record: dict = {"network": self.network, "bridge": self.bridge, "iptables_chain": self.chain,
                             "dns_sinkhole": False, "forward_blocked": False, "input_blocked": False}

    # -- lifecycle ---------------------------------------------------------------------------

    def establish(self, targets: dict[str, tuple[str, int]]) -> None:
        """Create the network, relays and rules; raise ``BoundaryUnavailable`` when impossible."""
        problems = preflight()
        if problems:
            raise BoundaryUnavailable("; ".join(problems))
        self._iptables = iptables_command()
        created = _run(["docker", "network", "create", "--driver", "bridge",
                        "-o", f"com.docker.network.bridge.name={self.bridge}", self.network])
        if created.returncode != 0:
            raise BoundaryUnavailable(f"docker network create failed: {created.stderr.strip()[-300:]}")
        inspected = json.loads(_run(["docker", "network", "inspect", self.network]).stdout)[0]
        if inspected.get("EnableIPv6"):
            raise BoundaryUnavailable(f"{self.network} unexpectedly has IPv6 enabled")
        self.gateway = inspected["IPAM"]["Config"][0]["Gateway"]
        self.record.update(subnet=inspected["IPAM"]["Config"][0]["Subnet"], gateway=self.gateway, ipv6=False)
        for name, target in targets.items():
            self.relays[name] = TcpRelay(self.gateway, target)
        self._decoy = socket.create_server((self.gateway, 0))
        self._install_rules()

    def _ipt(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        result = _run([*self._iptables, "-w", *args])
        if check and result.returncode != 0:
            raise BoundaryUnavailable(f"iptables {' '.join(args)} failed: {result.stderr.strip()[-300:]}")
        return result

    def _install_rules(self) -> None:
        self._ipt("-N", self.chain)
        self._ipt("-A", self.chain, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT")
        for relay in self.relays.values():
            self._ipt("-A", self.chain, "-p", "tcp", "-d", self.gateway, "--dport", str(relay.port), "-j", "ACCEPT")
        self._ipt("-A", self.chain, "-j", "REJECT")
        for parent in ("DOCKER-USER", "INPUT"):
            jump = (parent, "-i", self.bridge, "-j", self.chain)
            self._ipt("-I", parent, "1", *jump[1:])
            self._jumps.append(jump)
        self.record.update(
            rules=[f"-I {' '.join(jump)}" for jump in self._jumps]
            + [line for line in self._ipt("-S", self.chain).stdout.splitlines() if line.startswith("-A")],
            forward_blocked=True,
            input_blocked=True,
        )

    def rules_present(self) -> bool:
        return bool(self._iptables) and all(self._ipt("-C", *jump, check=False).returncode == 0 for jump in self._jumps)

    def reject_hits(self) -> int:
        output = self._ipt("-n", "-v", "-x", "-L", self.chain, check=False).stdout
        for line in output.splitlines():
            fields = line.split()
            if len(fields) > 2 and fields[2] == "REJECT":
                return int(fields[0])
        return -1

    def teardown(self) -> list[str]:
        """Remove rules, relays and the network; return what could not be removed."""
        leftovers: list[str] = []
        for jump in self._jumps:
            while self._ipt("-D", *jump, check=False).returncode == 0:
                pass
            if self._ipt("-C", *jump, check=False).returncode == 0:
                leftovers.append(" ".join(jump))
        if self._iptables:
            self._ipt("-F", self.chain, check=False)
            if self._ipt("-X", self.chain, check=False).returncode != 0 and \
                    self._ipt("-n", "-L", self.chain, check=False).returncode == 0:
                leftovers.append(self.chain)
        for relay in self.relays.values():
            relay.close()
        if self._decoy is not None:
            self._decoy.close()
        removed = _run(["docker", "network", "rm", self.network])
        if removed.returncode != 0 and "not found" not in removed.stderr:
            leftovers.append(self.network)
        return leftovers

    # -- containers --------------------------------------------------------------------------

    def docker_options(self) -> list[str]:
        """``docker run`` options that place a container inside the boundary."""
        return ["--network", self.network, "--dns", SINKHOLE_RESOLVER, "--add-host", f"{HOST_ALIAS}:{self.gateway}"]

    def endpoint(self, name: str) -> tuple[str, int]:
        """The container-visible address of an internal dependency."""
        return HOST_ALIAS, self.relays[name].port

    def probe(self, image: str) -> dict:
        """Prove the boundary from inside: record and return the probe outcome."""
        assert self._decoy is not None
        control = next(iter(self.relays.values()))
        before = self.reject_hits()
        plan = {
            "control": [HOST_ALIAS, control.port],
            "external_tcp": list(PROBE_EXTERNAL_TCP),
            "microsoft_names": list(PROBE_MICROSOFT_NAMES),
            "public_resolver": list(PROBE_PUBLIC_RESOLVER),
            "host_listener": [HOST_ALIAS, self._decoy.getsockname()[1]],
        }
        result = _run(
            ["docker", "run", "--rm", *self.docker_options(), "--entrypoint", "python", image,
             "-c", PROBE_SCRIPT, json.dumps(plan)],
            timeout=120,
        )
        outcome: dict = {}
        if result.returncode == 0 and result.stdout.strip():
            try:
                outcome = json.loads(result.stdout.strip().splitlines()[-1])
            except json.JSONDecodeError:
                outcome = {}
        if not outcome:
            outcome = {"error": f"probe container exited {result.returncode}: {result.stderr.strip()[-500:]}"}
        outcome["reject_rule_hits"] = self.reject_hits() - before
        self.record["probe_plan"] = plan
        probes = outcome.get("probe_results", {})
        self.record.update(
            probe_results=probes,
            control=outcome.get("control", {}),
            reject_rule_hits=outcome["reject_rule_hits"],
            dns_sinkhole=probes.get("microsoft_dns") == BLOCKED,
            forward_blocked=bool(self.record["forward_blocked"]) and probes.get("external_tcp") == BLOCKED,
            input_blocked=bool(self.record["input_blocked"]) and probes.get("host_input") == BLOCKED,
        )
        if "error" in outcome:
            self.record["probe_error"] = outcome["error"]
        return self.record


def boundary_failures(boundary: object) -> list[str]:
    """Why a recorded boundary does not prove environment-level blocking (empty = proven)."""
    if not isinstance(boundary, dict):
        return ["no network boundary was recorded"]
    failures: list[str] = []
    if not boundary.get("network"):
        failures.append("boundary names no Docker network")
    for flag in ("dns_sinkhole", "forward_blocked", "input_blocked"):
        if boundary.get(flag) is not True:
            failures.append(f"boundary {flag} is not true")
    probes = boundary.get("probe_results")
    probes = probes if isinstance(probes, dict) else {}
    for name in REQUIRED_BLOCKED_PROBES:
        if probes.get(name) != BLOCKED:
            failures.append(f"boundary probe {name} was not blocked: {probes.get(name)!r}")
    control = boundary.get("control")
    if not isinstance(control, dict) or control.get("internal_tcp") != "reachable":
        failures.append("boundary control probe could not reach the internal relay (probe proves nothing)")
    hits = boundary.get("reject_rule_hits")
    if isinstance(hits, bool) or not isinstance(hits, int) or hits <= 0:
        failures.append(f"the boundary reject rule matched no probe packet ({hits!r})")
    if boundary.get("rules_present_after_run") is not True:
        failures.append("boundary rules were not all present after the run")
    return failures


def main(argv: list[str]) -> int:
    if argv != ["preflight"]:
        print("usage: _native_network_boundary.py preflight", file=sys.stderr)
        return 2
    problems = preflight()
    for problem in problems:
        print(f"negative-network boundary unavailable: {problem}", file=sys.stderr)
    return 2 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
