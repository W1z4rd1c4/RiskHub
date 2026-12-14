"""Declared caller surface; implementation modules remain package-private."""

from .outcomes import RefreshSessionOutcome as RefreshSessionOutcome
from .outcomes import RefreshSessionResolution as RefreshSessionResolution
from .outcomes import SessionAuditPlan as SessionAuditPlan
from .outcomes import SessionCookiePlan as SessionCookiePlan
from .outcomes import SsoExchangeResolution as SsoExchangeResolution
from .outcomes import SsoFailure as SsoFailure
from .outcomes import SsoSessionOutcome as SsoSessionOutcome
from .outcomes import SsoStartResolution as SsoStartResolution
from .outcomes import apply_session_cookie_plan as apply_session_cookie_plan
from .outcomes import lock_refresh_rotation_user as lock_refresh_rotation_user
from .outcomes import record_session_audit_plan as record_session_audit_plan
from .outcomes import refresh_session_context_outcome as refresh_session_context_outcome
from .outcomes import resolve_refresh_session as resolve_refresh_session
from .outcomes import resolve_sso_exchange as resolve_sso_exchange
from .outcomes import resolve_sso_start as resolve_sso_start
from .outcomes import sso_session_outcome as sso_session_outcome

# Caller-facing names are declared once; internal implementation files may move.
# The refresh and SSO routes are adapters over the session outcome operations,
# their resolution/outcome types and the cookie plan they apply. Outcome builders
# and audit recording stay service-only.
CALLER_EXPORTS = {
    "RefreshSessionOutcome": ("service", "endpoint"),
    "RefreshSessionResolution": ("service", "endpoint"),
    "SessionAuditPlan": ("service",),
    "SessionCookiePlan": ("service", "endpoint"),
    "SsoExchangeResolution": ("service", "endpoint"),
    "SsoFailure": ("service", "endpoint"),
    "SsoSessionOutcome": ("service", "endpoint"),
    "SsoStartResolution": ("service", "endpoint"),
    "apply_session_cookie_plan": ("service", "endpoint"),
    "lock_refresh_rotation_user": ("service", "endpoint"),
    "record_session_audit_plan": ("service",),
    "refresh_session_context_outcome": ("service",),
    "resolve_refresh_session": ("service", "endpoint"),
    "resolve_sso_exchange": ("service", "endpoint"),
    "resolve_sso_start": ("service", "endpoint"),
    "sso_session_outcome": ("service",),
}

CALLER_ROLES = {}  # type: dict[str, str]

CALLER_FACADES = ()

__all__ = list(CALLER_EXPORTS)
