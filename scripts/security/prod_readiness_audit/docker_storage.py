"""Protect fixed Docker names and keep the Entra and native fixtures separate."""

from __future__ import annotations

import argparse

from riskhub_tools import process

VOLUMES = {"riskhub-redis-data", "riskhub-backend-logs"}
SERVICES = {"riskhub-backend", "riskhub-backend-scheduler", "riskhub-frontend", "riskhub-redis"}


def _docker(*args: str) -> str:
    return process.run(["docker", *args], text=True, capture_output=True, check=True, timeout=30).stdout.strip()


def _volume_owner(volume: str) -> str:
    return _docker("volume", "inspect", "--format", '{{index .Labels "riskhub.readiness"}}', volume)


def prepare(action: str, run: str) -> None:
    if action not in {"guard", "entra", "native", "cleanup"}:
        raise ValueError("Unknown Docker storage action")
    present = VOLUMES.intersection(_docker("volume", "ls", "--format", "{{.Name}}").splitlines())
    if action == "guard":
        names = SERVICES | {f"riskhub-audit-pg-{run}", f"riskhub-audit-reg-{run}"}
        containers = _docker("container", "ls", "--all", "--format", "{{.Names}}").splitlines()
        networks = _docker("network", "ls", "--format", "{{.Name}}").splitlines()
        if names.intersection(containers) or present or "riskhub-network" in networks:
            raise RuntimeError("RiskHub resources already exist. Use an empty disposable Docker host.")
        return

    if action == "entra" and present:
        raise RuntimeError("Expected empty Docker storage before the Entra rehearsal")
    if action == "native" and present != VOLUMES:
        raise RuntimeError("Incomplete Entra storage at the native transition")
    if present:
        # Check both labels before removing either volume. Docker refuses removal
        # while any container still has one of these volumes attached.
        allowed = {f"{run}/entra"}
        if action == "cleanup":
            allowed.add(f"{run}/native")
        if any(_volume_owner(name) not in allowed for name in present):
            raise RuntimeError("Refusing to remove storage outside this audit run")
        _docker("volume", "rm", *sorted(present))
    if action != "cleanup":
        for name in sorted(VOLUMES):
            label = f"{run}/{action}"
            _docker("volume", "create", "--label", f"riskhub.readiness={label}", name)
            if _volume_owner(name) != label:
                raise RuntimeError("Refusing to reuse an existing Docker volume")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("guard", "entra", "native", "cleanup"))
    parser.add_argument("run")
    args = parser.parse_args()
    prepare(args.action, args.run)
