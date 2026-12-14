"""Count (and refuse) identity-provider egress attempts from a native RiskHub process (#208, ADR-019).

Usage (from ``backend/``)::

    python ../tests/backend/pytest/_native_egress_recorder.py --log FILE [--allow HOST ...] -- -m MODULE [ARGS...]

The launcher installs a CPython audit hook before importing anything from the
application, then runs ``MODULE`` as ``__main__``. Audit events are emitted by the
interpreter's own socket implementation, so every resolver lookup
(``socket.getaddrinfo``/``gethostbyname*``) and every socket ``connect``/``sendto``
made *through Python's socket module in this interpreter* is observed, even when a
library rebinds Python-level helpers. Run asyncio servers with ``--loop asyncio``:
uvloop resolves and connects inside libuv, outside the hook.

This is a counting layer, not the enforcing one. It does not see a native
extension or ``ctypes`` calling libc ``connect`` directly, a child process
(``subprocess``/``os.system``/``curl``), or a ``multiprocessing`` spawn child that
does not install the hook. The environment boundary is what blocks those: the
Docker lanes run inside ``_native_network_boundary.py`` (dedicated bridge network,
DNS sinkhole, iptables reject of everything but replies and the internal relays).

Each lookup or connection is appended to ``FILE`` as one JSON line. A lookup of a
Microsoft identity/Graph name, or a connection to an address that is neither
loopback nor an ``--allow``-listed internal dependency (database, Redis, SMTP;
given as a name and learned from its resolution, or as a literal address), is a
*violation*: it is recorded and then refused with the error a blocked network
would raise, so the in-process attempt fails fast and is counted.
"""

from __future__ import annotations

import ipaddress
import json
import os
import runpy
import socket
import sys
import threading
import time
from collections.abc import Iterable

# Microsoft identity, Graph and MSAL hosts named by the Entra code paths, plus the
# registrable suffixes they live under. ``hosts_checked`` in the result file is
# derived from the code at test time; this static floor keeps the recorder useful
# when the optional MSAL package is absent.
MICROSOFT_IDENTITY_SUFFIXES: tuple[str, ...] = (
    "microsoftonline.com",
    "microsoftonline.us",
    "microsoftonline.de",
    "microsoftonline.cn",
    "microsoft.com",
    "microsoft.us",
    "windows.net",
    "live.com",
    "msauth.net",
    "msftauth.net",
    "msidentity.com",
    "onmicrosoft.com",
    "chinacloudapi.cn",
    "usgovcloudapi.net",
    "b2clogin.com",
    "b2clogin.cn",
    "b2clogin.us",
    "b2clogin.de",
    "ciamlogin.com",
    "sovcloud-identity.fr",
    "sovcloud-identity.de",
    "sovcloud-identity.sg",
)


def is_microsoft_identity_host(host: object, suffixes: Iterable[str] = MICROSOFT_IDENTITY_SUFFIXES) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    name = host.strip().rstrip(".").lower()
    return any(name == suffix or name.endswith("." + suffix) for suffix in suffixes)


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address.split("%", 1)[0]).is_loopback
    except ValueError:
        return address == "localhost"


def _is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


class EgressRecorder:
    def __init__(self, log_path: str, allowed_hosts: Iterable[str], process: str) -> None:
        self._fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        self._lock = threading.Lock()
        self._local = threading.local()
        self._allowed_names = {host.lower() for host in allowed_hosts} | {"localhost"}
        self._allowed_addresses: set[str] = {host for host in self._allowed_names if _is_address(host)}
        self._process = process

    def _write(self, record: dict) -> None:
        record.update(pid=os.getpid(), at=time.time(), process=self._process)
        line = (json.dumps(record, sort_keys=True) + "\n").encode()
        with self._lock:
            os.write(self._fd, line)

    def _remember(self, results: object) -> None:
        for entry in results if isinstance(results, list) else ():
            try:
                self._allowed_addresses.add(str(entry[4][0]))
            except (IndexError, TypeError):
                continue

    def resolve(self, host: object, port: object) -> None:
        if host is None:
            return
        name = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
        microsoft = is_microsoft_identity_host(name)
        self._write({"event": "resolve", "host": name, "port": port, "violation": microsoft and "microsoft"})
        if microsoft:
            raise socket.gaierror(socket.EAI_NONAME, "identity-provider egress blocked by native boundary")
        if name.lower() in self._allowed_names and not getattr(self._local, "resolving", False):
            # Learn the addresses of allowed internal dependencies without re-entering the hook.
            self._local.resolving = True
            try:
                self._remember(socket.getaddrinfo(name, port))
            except OSError:
                pass
            finally:
                self._local.resolving = False

    def connect(self, event: str, address: object) -> None:
        if not isinstance(address, tuple) or not address:
            return  # AF_UNIX paths and other local transports
        host, port = str(address[0]), address[1] if len(address) > 1 else None
        violation: str | bool = False
        if is_microsoft_identity_host(host):
            violation = "microsoft"
        elif not _is_loopback(host) and host not in self._allowed_addresses:
            violation = "external"
        self._write({"event": event, "host": host, "port": port, "violation": violation})
        if violation:
            raise ConnectionRefusedError(111, "egress blocked by native boundary")

    def hook(self, event: str, args: tuple) -> None:
        if event == "socket.getaddrinfo":
            self.resolve(args[0], args[1])
        elif event in {"socket.gethostbyname", "socket.gethostbyname_ex"}:
            self.resolve(args[0], None)
        elif event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
            address = args[1] if len(args) > 1 else None
            self.connect(event.removeprefix("socket."), address)


def install(log_path: str, allowed_hosts: Iterable[str], process: str = "") -> EgressRecorder:
    recorder = EgressRecorder(log_path, allowed_hosts, process)
    sys.addaudithook(recorder.hook)
    return recorder


def main(argv: list[str]) -> None:
    if "--" not in argv:
        raise SystemExit("usage: _native_egress_recorder.py --log FILE [--allow HOST ...] -- -m MODULE [ARGS...]")
    split = argv.index("--")
    options, command = argv[:split], argv[split + 1 :]
    log_path, allowed = None, []
    iterator = iter(options)
    for option in iterator:
        if option == "--log":
            log_path = next(iterator)
        elif option == "--allow":
            allowed.append(next(iterator))
        else:
            raise SystemExit(f"unknown option {option}")
    if log_path is None or len(command) < 2 or command[0] not in {"-m", "-s"}:
        raise SystemExit("--log FILE and '-- -m MODULE' or '-- -s SCRIPT' are required")
    sys.path.insert(0, os.getcwd())
    install(log_path, allowed, process=command[1].rsplit("/", 1)[-1])
    sys.argv = [command[1], *command[2:]]
    if command[0] == "-m":
        runpy.run_module(command[1], run_name="__main__", alter_sys=True)
    else:
        runpy.run_path(command[1], run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1:])
