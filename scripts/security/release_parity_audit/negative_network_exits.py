"""When a native negative-network lane's processes count as having succeeded (ADR-019 section 5).

The single home of the exit rule: the producer
(``tests/backend/pytest/test_native_negative_network.py``) derives the result's
``exit_code`` from its ``process_exits`` with ``overall_exit``, and the release parity
evaluator (``identity_lanes.py``), which already requires ``exit_code`` 0, judges every
recorded process with ``process_exit_failures``, so a PASS whose own process list shows a
failure is refused (R3-5). Standard library only, like ``negative_network_boundary``.
"""

from __future__ import annotations

import signal
from collections.abc import Mapping, Sequence

# The API exits with the SIGTERM the lane sends it once its graceful shutdown is done
# (uvicorn re-raises the signal; as a container's PID 1 the re-raise is ignored and it
# exits 0). Only that lane-initiated stop may end with these statuses; a kill is a failure.
LANE_STOP_STATUSES = frozenset({0, -signal.SIGTERM, 128 + signal.SIGTERM})


def exit_succeeded(item: Mapping[str, object]) -> bool:
    if item.get("stopped_by_lane"):
        return item["exit_code"] in LANE_STOP_STATUSES
    return item["exit_code"] == 0


def overall_exit(exits: Sequence[Mapping[str, object]]) -> object:
    """The lane's exit status: the first failing process status, 0 if all succeeded, None if none ran."""
    if not exits:
        return None
    return next((item["exit_code"] for item in exits if not exit_succeeded(item)), 0)


def process_exit_failures(process_exits: object) -> list[str]:
    """Why recorded ``process_exits`` do not show every lane process succeeding (empty = they do).

    With every process succeeding, ``overall_exit`` is 0, the only ``exit_code`` a PASS carries.
    """
    if not isinstance(process_exits, list) or not process_exits:
        return ["negative-network result records no process_exits"]
    if not all(
        isinstance(item, dict)
        and type(item.get("exit_code")) is int
        and type(item.get("stopped_by_lane", False)) is bool
        for item in process_exits
    ):
        return ["negative-network result process_exits entries need an integer exit_code "
                "and a boolean stopped_by_lane"]
    return [
        f"process_exits: {item.get('process', '?')} exited {item['exit_code']}"
        + (" after the lane stopped it" if item.get("stopped_by_lane") else "")
        + " but exit_code is 0"
        for item in process_exits
        if not exit_succeeded(item)
    ]
