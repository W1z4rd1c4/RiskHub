"""Notification inbox lifecycle: one declared caller surface, lazily bound to its modules."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._notification_inbox.lifecycle import NotificationInboxOptions as NotificationInboxOptions
    from app.services._notification_inbox.lifecycle import (
        count_notification_inbox_unread as count_notification_inbox_unread,
    )
    from app.services._notification_inbox.lifecycle import list_notification_inbox as list_notification_inbox
    from app.services._notification_inbox.lifecycle import mark_all_notifications_read as mark_all_notifications_read
    from app.services._notification_inbox.lifecycle import mark_notification_read as mark_notification_read
    from app.services._notification_inbox.lifecycle import mark_notification_unread as mark_notification_unread
    from app.services._notification_inbox.lifecycle import (
        read_notification_preferences as read_notification_preferences,
    )
    from app.services._notification_inbox.lifecycle import (
        update_notification_preferences as update_notification_preferences,
    )

_BINDINGS = {
    "NotificationInboxOptions": ("app.services._notification_inbox.lifecycle", "NotificationInboxOptions"),
    "count_notification_inbox_unread": (
        "app.services._notification_inbox.lifecycle",
        "count_notification_inbox_unread",
    ),
    "list_notification_inbox": ("app.services._notification_inbox.lifecycle", "list_notification_inbox"),
    "mark_all_notifications_read": ("app.services._notification_inbox.lifecycle", "mark_all_notifications_read"),
    "mark_notification_read": ("app.services._notification_inbox.lifecycle", "mark_notification_read"),
    "mark_notification_unread": ("app.services._notification_inbox.lifecycle", "mark_notification_unread"),
    "read_notification_preferences": ("app.services._notification_inbox.lifecycle", "read_notification_preferences"),
    "update_notification_preferences": (
        "app.services._notification_inbox.lifecycle",
        "update_notification_preferences",
    ),
}
__all__ = list(_BINDINGS)


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = _BINDINGS[name]
    return getattr(import_module(module_name), attribute_name)
