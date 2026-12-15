"""Success evidence shared by the operator, MC-13 and copied artifact validation."""

from __future__ import annotations

from collections.abc import Iterable

NATIVE_PROXY_STAGES = {f"p3_native_proxy_after_{stage}": stage for stage in ("deploy", "upgrade", "rollback")}


def native_proxy_receipt(stage: str) -> str:
    return f"Native HTTPS proxy passed after {stage} (images, Redis, client, auth, host, cookie, origin, CSRF)"


def has_native_proxy_receipt(lines: Iterable[str], stage: str) -> bool:
    expected = native_proxy_receipt(stage)
    return any(line.rstrip("\r\n") == expected for line in lines)
