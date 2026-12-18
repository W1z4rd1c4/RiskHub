"""Public scenario names for independent, private web and managed-client runs."""

from __future__ import annotations

from dataclasses import dataclass

from app.integrations.mcp.catalog import Operation, operations
from app.integrations.mcp.exports import actions
from app.integrations.mcp.reads import available_reads
from app.integrations.mcp.steps import CHANGES
from scripts.mcp_coverage import inventory_errors, journeys

PROFILES = ("entra", "native-required", "native-optional")
PLATFORMS = ("docker", "linux")
STAGES = ("clean", "upgrade")

# Every exception is explicit. Moving an operation to "internal" is not a
# substitute for satisfying the comparison on the current release.
INTERNAL = {
    "auth.get_auth_config": "Public browser sign-in bootstrap",
    "auth.issue_csrf_cookie": "Browser anti-forgery transport",
    "auth.demo_login_by_email": "Development identity switch",
    "auth.demo_login": "Development identity switch",
    "auth.login": "Browser credential exchange",
    "auth.refresh_session": "Browser session transport",
    "auth.sso_exchange": "Browser identity provider callback",
    "auth.sso_start": "Browser identity provider redirect",
    "health.health_check": "Service probe",
    "health.liveness_check": "Service probe",
    "health.readiness_check": "Service probe",
    "users.mock_login": "Development identity switch",
}

# The case name identifies the branch, not the result of an observation.
# Business-state and identity variants here complement individual operations.
BRANCHES = {
    1: "private-install unsupported-client malformed-registration",
    2: "clean-setup disabled-upgrade explicit-reactivation",
    3: "outside-workspace stale-approval workspace-swap callback-mismatch",
    4: "private-route-only exact-discovery failed-renewal invalid-audience",
    5: "explicit-consent wrong-account cancellation stale-proof",
    6: "tenant-binding denied-assignment disabled-upstream",
    7: "required-factor optional-enrolled optional-unenrolled recovery-in-progress",
    8: "ordinary-logout opaque-rotation refresh-replay concurrent-refresh",
    9: "visible-announcement background-denied forged-intent proof-replay",
    10: "owned department global inaccessible-id concealed-count",
    11: "field-filtering nested-sensitive-field prompt-injection",
    12: "reference-only unauthorized-link arbitrary-url-refusal",
    13: "mixed-scope absent-vs-zero cross-module-citations",
    14: "overdue measurement-due breach missing-reading timezone",
    15: "restricted-component no-snapshot withheld-committee",
    16: "suggestion-vs-fact no-implicit-action",
    17: "ambiguous-match hidden-match stable-reference",
    18: "english czech localized-dates",
    19: "inline-answer native-export unsupported-file",
    20: "authorized-recipient hidden-recipient unsupported-channel",
    21: "owner non-owner linked-control invalid-scale",
    22: "overdue-execution duplicate-issue evidence-reference",
    23: "patch put overdue missed-measurement",
    24: "assign close reopen invalid-transition",
    25: "request approve revoke self-decision",
    26: "draft clarification batch-send mixed-ineligible duplicate-send",
    27: "department-head manager employee global withheld-totals",
    28: "archive restore change-owner hidden-related-record reversed-edge",
    29: "owner-only contract-list sub-outsourcing contract-archive",
    30: "steward unauthorized-steward protected-relationship",
    31: "restricted-quality-count reference-data stale-period",
    32: "own-preferences other-user mark-all-read duplicate-delivery",
    33: "own-history restricted-export expired-download replayed-download",
    34: "visible-preview host-denied browser-review cancelled-review",
    35: "confirmed unconfirmed wrong-digest expired-plan",
    36: "computed-score pending-change invalid-score concurrent-edit",
    37: "eligible-owner invalid-owner hidden-assignee withdrawn-scope",
    38: "direct-authority independent-approval pending-no-application",
    39: "own-request reviewer-queue withdrawn stale-version",
    40: "review-only different-proposal-same-target forged-decision",
    41: "independent-approve reject self-cross-client revoked-approver",
    42: "ordered-steps invalid-dependency changed-recipient",
    43: "mixed-permissions partial-withdrawal no-unconfirmed-step",
    44: "commit-before-interruption revoke-during-run reconcile",
    45: "lost-response retry-concurrently duplicate-notification",
    46: "global-roster department-head personal-inactive cross-dept hidden-admin hidden-manager directory-picker",
    47: "cro-combined role-only mixed-fields wrong-role self-grant",
    48: "platform-identity suspension reactivation session-revoke last-admin directory-owned",
    49: "native-invite native-resend native-cancel entra-import disabled-provider failed-bulk",
    50: "create edit retire restore protected-role stale-membership same-second-regrant",
    51: "risk-type department config approval-scenario pending-retains-policy",
    52: "safe-log-view raw-log-refused log-rotation-failure quarterly-snapshot",
    53: "scan repair-mapping scoped-list authorized-proposal rejected-proposal",
    54: "password factor email identity-recovery emergency-reenable trusted-handoff",
    55: "narrowing tightening-aliases disable reopening-web-only",
    56: "indirect-role self-assignment delayed-approval fallback-approver",
    57: "admin-only expired-connection administrative-revocation",
    58: "same-account-both-clients other-users-link cross-account-review",
    59: "disconnect-one ordinary-logout revoke-everywhere",
    60: "password-reset suspension upstream-loss refresh-after-revoke",
    61: "reduction partial-retention no-refresh-gain fresh-login",
    62: "revoke-before-commit commit-before-revoke disabled-core-available",
    63: "actor-attribution redacted-denial audit-failure",
    64: "private-delivery held-package normal-core-release",
}

DEPLOYMENT_CHECKS = (
    "setup",
    "private-transport",
    "discovery",
    "workspace-binding",
    "exact-callback",
    "interactive-proof",
    "consent",
    "personal-link",
    "rotation",
    "logout-renewal",
    "scoped-access",
    "review",
    "cancel",
    "privileged-proof",
    "revoke",
    "revoke-vs-commit",
    "safe-logs",
    "rollback",
    "core-web",
)
CORE_CHECKS = (
    "lint",
    "frontend",
    "browser",
    "sqlite",
    "postgres",
    "migrations",
    "packaging",
    "release-parity",
    "gitleaks",
    "semgrep",
    "bandit",
    "dependencies",
    "trivy",
    "zap",
    "security-headers",
    "private-distribution",
    "operator-guide",
    "support-guide",
    "sanitized-evidence",
    "scenario-review",
)


@dataclass(frozen=True)
class Case:
    name: str
    mode: str
    profile: str = ""
    environment: str = ""
    role: str = ""
    outcome: str = ""


def validate_inventory() -> list[str]:
    catalog = operations()
    stories = journeys()
    errors = inventory_errors(catalog, stories)
    for mode, keys in (
        ("internal", set(INTERNAL)),
        ("read", set(available_reads())),
        ("change", CHANGES),
        ("export", set(actions())),
    ):
        if {op.key for op in catalog if op.mode == mode} != keys:
            errors.append(f"Reconcile the {mode} implementation with the inventory")
    if set(BRANCHES) != {int(story.story) for story in stories}:
        errors.append("Reconcile additional branches for every journey")
    return errors


def route_cases(op: Operation) -> list[Case]:
    if op.mode == "internal":
        return []
    # Keep the original operation names as one applicable baseline, then
    # require the other identity profiles as their own fully compared cases.
    native = op.path.startswith("/auth/local/") or op.key in {
        "users.invite",
        "users.cancel",
        "users.resend",
        "users.status",
        "users.request_reset",
        "users.request_recovery",
    }
    external = (
        op.module == "directory" or op.path.startswith("/admin/directory/") or op.key == "users.list_directory_users"
    )
    enabled = [p for p in PROFILES if (not native or p != "entra") and (not external or p == "entra")]
    result = []
    for profile in PROFILES:
        if profile not in enabled:
            result.append(Case(f"{op.key}/{profile}/unavailable", op.mode, profile, outcome="denied"))
            continue
        root = op.key if profile == enabled[0] else f"{op.key}/{profile}"
        result.extend(
            (Case(f"{root}/expected", op.mode, profile), Case(f"{root}/boundary", op.mode, profile, outcome="denied"))
        )
    return result


# Additional named decisions keep a generic "access denied" result from
# standing in for every field or role in a combined administration action.
ACCESS_BRANCHES = {
    "cro": {
        "applied": "business-role department manager scope combined-business",
        "denied": "admin-assignment identity-edit suspension mixed-fields hidden-target concealed-manager self-grant",
    },
    "admin": {
        "applied": "name administrator-role suspend resume",
        "denied": "business-role department manager scope mixed-fields self-suspension last-admin",
    },
    "employee": {"denied": "other-user self-grant"},
    "department_head": {"denied": "within-department outside-department"},
}


def scenarios() -> dict[str, Case]:
    cases = [case for op in operations() for case in route_cases(op)]
    for role, results in ACCESS_BRANCHES.items():
        for outcome, fields in results.items():
            for field in fields.split():
                name = f"access.update_access_user/{role}/{field}"
                cases.append(Case(name, "change", role=role, outcome=outcome))
    for story in journeys():
        variants = BRANCHES[int(story.story)].split()
        for branch in ["expected", "boundary", *variants]:
            profile = ""
            if story.story == "6" or branch in {"entra-import", "disabled-upstream", "directory-owned"}:
                profile = "entra"
            elif story.story == "7" or branch.startswith("native-"):
                profile = "native-optional" if branch.startswith("optional-") else "native-required"
            cases.append(Case(f"story-{story.story}/{branch}", "journey", profile))
    for platform in PLATFORMS:
        for profile in PROFILES:
            for stage in STAGES:
                for check in (*DEPLOYMENT_CHECKS, "disabled-upgrade" if stage == "upgrade" else "default-enabled"):
                    cases.append(Case(f"{platform}/{profile}/{stage}/{check}", "installation", profile, platform))
    index = {case.name: case for case in cases}
    if len(index) != len(cases):
        raise ValueError("Duplicate comparison name")
    return index
