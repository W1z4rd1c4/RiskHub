"""Show actual identity and eligibility changes without copying directory error text."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.role import RoleType
from app.schemas.directory import DirectoryUserRead
from app.services._directory_identity import resolve_directory_email

from .binding import Unavailable
from .interactive import Invocation
from .managed import ROSTER, Review, display, selection, view
from .material import digest
from .reads import check_limits
from .records import Target
from .steps import Step, change_actions

IMPORT = "directory.import_directory_user"
ONE = "admin.check_directory_user_status"
BATCH = "admin.check_all_directory_users"
ACTIONS = {IMPORT, ONE, BATCH}
FIELDS = (
    "email",
    "name",
    "job_title",
    "entra_business_role",
    "role_id",
    "department_id",
    "manager_id",
    "is_active",
    "local_suspended",
    "access_scope",
    "effective_permissions",
    "directory_sync_status",
    "deprovision_reason",
)


async def prepare(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    if actor.role.name != RoleType.ADMIN or context.settings.auth_mode != "microsoft_sso":
        raise Unavailable
    people = await view(db, context, actor, Target(ROSTER, {}))
    if step.operation == IMPORT:
        provider = await view(db, context, actor, Target("directory.get_directory_user", step.parameters))
        remote = DirectoryUserRead.model_validate(provider)
        email = resolve_directory_email(remote)
        if not email or remote.external_id != step.parameters["oid"]:
            raise Unavailable
        selected = [
            p for p in people if p["external_id"] == remote.external_id or p["email"].casefold() == email.casefold()
        ]
        if not selected:
            return Review(
                Target(ROSTER, {"new": digest(provider)}), remote.display_name or email, {}, {"profile": provider}
            )
        if len(selected) != 1 or selected[0]["id"] == actor.id:
            raise Unavailable
        check_limits(context, change_actions()[ONE])
        existing = selected[0]
        if not isinstance(step.values, dict) or step.values.get("role_id") not in (None, existing["role_id"]):
            # Do not use a directory refresh to bypass the business access decision.
            raise Unavailable
        return Review(selection(ROSTER, "id", existing["id"]), existing["name"], existing, {"profile": provider})

    users = sorted((p for p in people if p.get("external_id")), key=lambda u: u["id"])
    if step.operation == ONE:
        users = [p for p in users if p["id"] == step.parameters["user_id"]]
    if not users:
        raise Unavailable
    ids = [p["id"] for p in users]
    versions = await db.execute(
        select(User.id, User.updated_at, User.token_version).where(User.id.in_(ids)).order_by(User.id)
    )
    target = Target(ROSTER, {"selected": "directory", "value": ids})
    label = users[0]["name"] if step.operation == ONE else "Directory"
    return Review(target, label, {"people": users}, {"users": [[str(v) for v in row] for row in versions]})


def changes(actor: User, step: Step, review: Review, current: dict, response: dict) -> dict:
    if step.operation == IMPORT:
        if current["id"] != response["user_id"] or current["external_id"] != step.parameters["oid"]:
            raise Unavailable
        if current["id"] == actor.id or ("new" in review.target.parameters) != (response["status"] == "created"):
            raise Unavailable
        delta = _fields(review.before, current)
        delta["directory_import"] = {"before": None, "after": response["status"]}
        return delta
    results = response["results"] if step.operation == BATCH else [response]
    linked = {item["user_id"]: item for item in results}
    if sorted(linked) != review.target.parameters["value"] or len(linked) != len(results):
        raise Unavailable
    changes = []
    for before, after in zip(review.before["people"], current["people"], strict=True):
        uid = before["id"]
        result = linked[uid]
        status = result["status"]
        if after["id"] != uid or status not in {"active", "suspended", "inactive", "deprovisioned"}:
            raise Unavailable
        difference = _fields(before, after)
        if uid == actor.id and (
            status != "active"
            or result["revoked_sessions"]
            or set(difference) - {"directory_sync_status", "job_title", "entra_business_role"}
        ):
            raise Unavailable
        changes.append(
            {
                "name": before["name"],
                "email": before["email"],
                "status": status,
                "changes": difference,
                "revoked_sessions": result["revoked_sessions"],
                "orphaned_items_flagged": result["orphaned_items_flagged"],
            }
        )
    return {"directory_check": {"before": None, "after": changes}}


def _fields(before: dict, after: dict) -> dict:
    return {
        k: {"before": display(before, k), "after": display(after, k)}
        for k in FIELDS
        if display(before, k) != display(after, k)
    }
