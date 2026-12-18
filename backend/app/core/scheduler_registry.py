from __future__ import annotations

SCHEDULER_RUNTIME_JOB_NAME = "__scheduler_runtime__"
SCHEDULER_JOB_PROFILE_ENV = "SCHEDULER_JOB_PROFILE"
DEFAULT_SCHEDULER_JOB_PROFILE = "full"
OUTBOX_ONLY_SCHEDULER_JOB_IDS = ("outbox_retention_cleanup", "outbox_dispatch")
