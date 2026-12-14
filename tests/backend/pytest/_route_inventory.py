"""Effective FastAPI route inventory for tests.

FastAPI keeps included routers as a tree (``router.routes`` holds
``_IncludedRouter`` nodes), so tests that inspect mounted paths, methods or
dependency chains walk the effective routes in matching order instead.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from starlette.routing import BaseRoute


def iter_api_routes(routes: Sequence[BaseRoute]) -> Iterator[RouteContext]:
    """Yield every effective ``APIRoute`` (prefixes and dependencies applied)."""
    for context in iter_route_contexts(routes):
        if isinstance(context.original_route, APIRoute):
            yield context


def find_api_route(routes: Sequence[BaseRoute], *, path: str, method: str) -> RouteContext:
    matches = [route for route in iter_api_routes(routes) if route.path == path and method in (route.methods or set())]
    assert len(matches) == 1, f"expected one {method} {path} route, found {len(matches)}"
    return matches[0]
