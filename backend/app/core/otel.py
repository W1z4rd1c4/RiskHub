from __future__ import annotations

import ipaddress
import string
from collections.abc import Callable
from typing import TYPE_CHECKING

from fastapi.telemetry import TelemetryConfig

if TYPE_CHECKING:
    from app.core.config import Settings

OTLP_ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"
OTLP_HTTP_TRACES_PATH = "/v1/traces"
_VALUE_NOT_SHOWN = "The value is not shown because it may contain credentials."
_HOSTNAME_CHARACTERS = frozenset(string.ascii_letters + string.digits + "-._")

# FastAPI's native telemetry would trace every request (raw query strings included)
# once an exporter installs a global provider. Request tracing stays opt-in, so the
# exporter only carries explicitly emitted spans.
NATIVE_TELEMETRY_DISABLED: TelemetryConfig = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


def _first_index(text: str, delimiters: str) -> int:
    return next((index for index, char in enumerate(text) if char in delimiters), len(text))


def _is_ipv6_literal(literal: str) -> bool:
    try:
        ipaddress.IPv6Address(literal.replace("%25", "%", 1))  # RFC 6874 encodes the zone as %25
    except ValueError:
        return False
    return True


def _is_valid_host_and_port(host_port: str) -> bool:
    if host_port.startswith("["):
        literal, closed, after_host = host_port[1:].partition("]")
        if not closed or not _is_ipv6_literal(literal):
            return False
        if after_host and not after_host.startswith(":"):
            return False
        port = after_host[1:]
    else:
        host, _, port = host_port.partition(":")
        if not host or not set(host) <= _HOSTNAME_CHARACTERS:
            return False
    # An empty port ("host:") means the scheme's default, as RFC 3986 and urllib3 read it.
    return not port or (port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535)


def _split_collector_url(endpoint: str) -> tuple[str, str, str] | None:
    """Split an absolute http(s) URL into its scheme and authority, path, and query/fragment.

    The authority ends at the first / \\ ? or #, as urllib3 (which sends the request)
    reads it. Only the host and port after the last @ are checked; the userinfo is kept
    exactly as written, so a password with [ ] or percent-escapes reaches the collector
    unchanged. urlsplit cannot be used: it refuses any [ or ] in the netloc.
    """
    scheme, separator, rest = endpoint.partition("://")
    if not separator or scheme.lower() not in ("http", "https"):
        return None
    authority_end = _first_index(rest, "/\\?#")
    authority, remainder = rest[:authority_end], rest[authority_end:]
    if not _is_valid_host_and_port(authority.rpartition("@")[2]):
        return None
    path_end = _first_index(remainder, "?#")
    return f"{scheme}://{authority}", remainder[:path_end], remainder[path_end:]


def normalize_otlp_traces_endpoint(endpoint: str) -> str:
    """Return the OTLP/HTTP traces URL for a collector base URL or traces endpoint.

    The value must be an absolute http:// or https:// URL with a host and, if given, a
    port from 1 to 65535. The host is a name of ASCII letters, digits, '-', '.' and '_'
    (container service names use '_'; give internationalized names in their xn-- form)
    or an IPv6 literal in brackets. Credentials in it (http://user:password@host) are
    allowed and passed on as written. Anything else could never be exported to, and the
    exporter would log it on every batch, so startup refuses it.

    Only the URL path changes: trailing slashes are dropped and /v1/traces is appended
    unless the path already ends with it. The query string is kept. OTLP paths are
    case-sensitive, so a path ending in another spelling of /v1/traces (/V1/TRACES) is
    neither the traces path nor a plausible base path; it is refused rather than doubled.

    Errors name the variable, never its value, and chain no parser error that could
    quote it. Nothing here logs the endpoint.
    """
    parts = _split_collector_url(endpoint.strip())
    if parts is None:
        raise RuntimeError(
            f"{OTLP_ENDPOINT_ENV} must be an absolute http:// or https:// URL with a valid host and an "
            f"optional port from 1 to 65535, such as http://otel-collector:4318. {_VALUE_NOT_SHOWN}"
        )
    origin, path, query_and_fragment = parts
    path = path.rstrip("/")
    if not path.endswith(OTLP_HTTP_TRACES_PATH):
        if path.lower().endswith(OTLP_HTTP_TRACES_PATH):
            raise RuntimeError(
                f"{OTLP_ENDPOINT_ENV} must end in {OTLP_HTTP_TRACES_PATH} in lower case when it names the "
                f"traces endpoint (OTLP paths are case-sensitive). {_VALUE_NOT_SHOWN}"
            )
        path = f"{path}{OTLP_HTTP_TRACES_PATH}"
    return f"{origin}{path}{query_and_fragment}"


def _configure_otlp_exporter(endpoint: str, service_name: str) -> None:
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            f"OpenTelemetry export requires opentelemetry SDK/exporter dependencies when {OTLP_ENDPOINT_ENV} is set."
        ) from exc

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)


def configure_opentelemetry(
    settings: "Settings",
    *,
    configure_exporter: Callable[[str, str], None] = _configure_otlp_exporter,
) -> bool:
    endpoint = (settings.otel_exporter_otlp_endpoint or "").strip()
    if not endpoint:
        return False
    configure_exporter(normalize_otlp_traces_endpoint(endpoint), settings.otel_service_name)
    return True


def shutdown_opentelemetry() -> None:
    """Flush and shut down the active OpenTelemetry tracer provider if installed."""
    try:
        from opentelemetry import trace
    except ModuleNotFoundError:
        return

    provider = trace.get_tracer_provider()
    shutdown = getattr(provider, "shutdown", None)
    if callable(shutdown):
        shutdown()
