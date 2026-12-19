#!/usr/bin/env python3
"""Canonical reliability database probe shared by Docker and Linux deployment checks."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REQUIRED_TABLES = frozenset({"scheduler_job_runs", "app_outbox_events"})
EX_TEMPFAIL = 75


def resolve_database_url() -> str:
    return Path(os.environ["DATABASE_URL_FILE"]).read_text(encoding="utf-8").strip()


def classify_smoke_payload(
    *,
    missing_tables: list[str],
    scheduler_runtime_rows: int,
    dead_letter_count: int,
) -> tuple[dict[str, object], int]:
    payload: dict[str, object] = {
        "missing_tables": missing_tables,
        "scheduler_runtime_rows": scheduler_runtime_rows,
        "dead_letter_count": dead_letter_count,
    }
    if missing_tables or dead_letter_count != 0:
        return payload, 1
    if scheduler_runtime_rows == 0:
        return payload, EX_TEMPFAIL
    if scheduler_runtime_rows != 1:
        return payload, 1
    return payload, 0


def job_json(row: Mapping[str, Any]) -> dict[str, Any]:
    from app.core.datetime_utils import coerce_utc

    record = dict(row)
    started_at = coerce_utc(record["started_at"])
    record["started_at"] = started_at.isoformat() if started_at is not None else None
    return record


async def run_smoke_probe() -> int:
    engine = create_async_engine(resolve_database_url())
    try:
        async with engine.connect() as conn:
            table_names = set(
                (
                    await conn.execute(
                        text(
                            "SELECT tablename FROM pg_tables "
                            "WHERE schemaname = 'public' "
                            "AND tablename IN ('scheduler_job_runs', 'app_outbox_events')"
                        )
                    )
                ).scalars()
            )
            missing_tables = sorted(REQUIRED_TABLES - table_names)
            scheduler_runtime_rows = 0
            dead_letter_count = 0
            if not missing_tables:
                scheduler_runtime_rows = int(
                    (
                        await conn.execute(
                            text(
                                "SELECT COUNT(*) FROM scheduler_job_runs "
                                "WHERE job_name = '__scheduler_runtime__' AND status = 'running'"
                            )
                        )
                    ).scalar_one()
                )
                dead_letter_count = int(
                    (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM app_outbox_events WHERE status = 'dead_letter'")
                        )
                    ).scalar_one()
                )
    finally:
        await engine.dispose()

    payload, exit_code = classify_smoke_payload(
        missing_tables=missing_tables,
        scheduler_runtime_rows=scheduler_runtime_rows,
        dead_letter_count=dead_letter_count,
    )
    print(json.dumps(payload, sort_keys=True))
    return exit_code


async def run_verify_probe() -> int:
    engine = create_async_engine(resolve_database_url())
    try:
        async with engine.connect() as conn:
            scheduler_runtime_rows = int(
                (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM scheduler_job_runs "
                            "WHERE job_name = '__scheduler_runtime__' AND status = 'running'"
                        )
                    )
                ).scalar_one()
            )
            dead_letter_count = int(
                (
                    await conn.execute(
                        text("SELECT COUNT(*) FROM app_outbox_events WHERE status = 'dead_letter'")
                    )
                ).scalar_one()
            )
            latest_jobs = list(
                (
                    await conn.execute(
                        text(
                            "SELECT job_name, status, started_at "
                            "FROM scheduler_job_runs "
                            "WHERE job_name <> '__scheduler_runtime__' "
                            "ORDER BY started_at DESC LIMIT 5"
                        )
                    )
                ).mappings()
            )
    finally:
        await engine.dispose()

    print(
        json.dumps(
            {
                "scheduler_runtime_rows": scheduler_runtime_rows,
                "dead_letter_count": dead_letter_count,
                "latest_jobs": [job_json(row) for row in latest_jobs],
            },
            sort_keys=True,
        )
    )
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("smoke", "verify"),
        default="verify",
        help="Probe mode: 'smoke' enforces runtime health exit codes, 'verify' reports diagnostics.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.mode == "smoke":
        return asyncio.run(run_smoke_probe())
    return asyncio.run(run_verify_probe())


if __name__ == "__main__":
    code = main(sys.argv[1:])
    if code != 0:
        raise SystemExit(code)
