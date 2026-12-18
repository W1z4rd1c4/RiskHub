"""Non-authorizing directions. Web and provider proofs stay at their original boundaries."""

from app.models.role import RoleType
from app.services.plugin_access import constrained_actor

from .binding import Unavailable
from .catalog import operations
from .interactive import Invocation
from .reads import READ_HINTS, check_limits

NAME = "riskhub_trusted_screen"
SECURITY = "/auth/local/security"
CONNECTIONS = "/settings?tab=connections"
SCREENS = {
    "connections": ("auth.connected_applications", CONNECTIONS),
    "sign_out_everywhere": ("auth.logout_all_devices", CONNECTIONS),
    "integration": ("admin.get_ai_integration", "/admin"),
    "account": ("auth.account_security", SECURITY),
    "password": ("auth.password_change", SECURITY),
    "email": ("auth.email_change", SECURITY),
    "verify_email": ("auth.email_confirm", "/auth/local/verify-email"),
    "recent_authentication": ("auth.recent_auth", SECURITY),
    "enrollment": ("auth.enrollment_start", "/auth/local/enroll"),
    "multifactor": ("auth.mfa_setup", SECURITY),
    "replace_factor": ("auth.factor_replace", SECURITY),
    "regenerate_codes": ("auth.recovery_codes_regenerate", SECURITY),
    "reset": ("auth.reset_request", "/auth/local/reset-password"),
    "recovery": ("auth.recovery_start", "/auth/local/recover"),
    "assisted_recovery": ("users.request_recovery", "/users"),
    "directory_exception": ("admin.break_glass_enable_directory_user", "/users"),
}
ADMIN = {"assisted_recovery", "directory_exception", "integration"}


def descriptor() -> dict:
    return {
        "name": NAME,
        "title": "Open a trusted RiskHub screen",
        "description": (
            "Get directions only. The person completes the process directly in RiskHub or their identity provider. "
            "Never ask for credentials, codes, proof or links. Never report success from this response."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"task": {"type": "string", "enum": sorted(SCREENS)}},
            "required": ["task"],
            "additionalProperties": False,
        },
        "annotations": READ_HINTS,
    }


def guide(context: Invocation, arguments: dict) -> dict:
    task = arguments.get("task")
    if set(arguments) != {"task"} or not isinstance(task, str) or task not in SCREENS:
        raise Unavailable
    key, path = SCREENS[task]
    check_limits(context, next(op for op in operations() if op.key == key))
    if task in ADMIN:
        actor = constrained_actor(context.actor, context.link.baseline)
        if not actor or actor.role.name != RoleType.ADMIN:
            raise Unavailable
    native = context.settings.auth_mode == "password"
    if (task == "directory_exception" and native) or (task == "assisted_recovery" and not native):
        raise Unavailable
    info = {
        "task": task,
        "state": "requires_person",
        "verified": False,
        "instruction": (
            "Complete identity checks directly on the trusted screen. Never share credentials or recovery links. "
            "No action was taken. Verify the result in RiskHub before reporting success."
        ),
    }
    if path.startswith("/auth/local/") and not native:
        return {**info, "destination": "organization_identity_provider"}
    if task == "assisted_recovery":
        info["requirements"] = [
            "Recent administrator authentication and independent verification for ordinary accounts.",
            "Privileged recovery requires maintenance and two independent offline approvals.",
        ]
    if task == "directory_exception":
        info["requirements"] = ["Eligible directory deprovisioning, local suspension cleared, reason and expiry."]
    return {**info, "destination": "RiskHub", "url": context.registration.issuer + path}
