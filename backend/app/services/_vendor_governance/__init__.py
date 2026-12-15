"""Vendor governance Interfaces for state application, links, and reports."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._vendor_governance.apply import VendorOrphanCompletion as VendorOrphanCompletion
    from app.services._vendor_governance.apply import apply_vendor_archive as apply_vendor_archive
    from app.services._vendor_governance.apply import apply_vendor_child_archive as apply_vendor_child_archive
    from app.services._vendor_governance.apply import apply_vendor_child_create as apply_vendor_child_create
    from app.services._vendor_governance.apply import apply_vendor_child_edit as apply_vendor_child_edit
    from app.services._vendor_governance.apply import apply_vendor_create as apply_vendor_create
    from app.services._vendor_governance.apply import apply_vendor_edit as apply_vendor_edit
    from app.services._vendor_governance.contract_lifecycle import (
        archive_vendor_contract_detail as archive_vendor_contract_detail,
    )
    from app.services._vendor_governance.contract_lifecycle import (
        create_vendor_contract_detail as create_vendor_contract_detail,
    )
    from app.services._vendor_governance.contract_lifecycle import (
        list_vendor_contract_collection as list_vendor_contract_collection,
    )
    from app.services._vendor_governance.contract_lifecycle import (
        restore_vendor_contract_detail as restore_vendor_contract_detail,
    )
    from app.services._vendor_governance.contract_lifecycle import (
        update_vendor_contract_detail as update_vendor_contract_detail,
    )
    from app.services._vendor_governance.lifecycle import archive_vendor_detail as archive_vendor_detail
    from app.services._vendor_governance.lifecycle import create_vendor_detail as create_vendor_detail
    from app.services._vendor_governance.lifecycle import read_vendor_detail as read_vendor_detail
    from app.services._vendor_governance.lifecycle import restore_vendor_detail as restore_vendor_detail
    from app.services._vendor_governance.lifecycle import update_vendor_detail as update_vendor_detail
    from app.services._vendor_governance.links import VendorLinkField as VendorLinkField
    from app.services._vendor_governance.links import VendorLinkModel as VendorLinkModel
    from app.services._vendor_governance.links import create_vendor_link as create_vendor_link
    from app.services._vendor_governance.links import delete_vendor_link as delete_vendor_link
    from app.services._vendor_governance.links import get_existing_link as get_existing_link
    from app.services._vendor_governance.links import require_vendor_access as require_vendor_access
    from app.services._vendor_governance.policy import assert_vendor_archive_allowed as assert_vendor_archive_allowed
    from app.services._vendor_governance.policy import (
        assert_vendor_assignment_lookup_allowed as assert_vendor_assignment_lookup_allowed,
    )
    from app.services._vendor_governance.policy import assert_vendor_create_allowed as assert_vendor_create_allowed
    from app.services._vendor_governance.policy import assert_vendor_export_allowed as assert_vendor_export_allowed
    from app.services._vendor_governance.policy import (
        assert_vendor_governance_update_allowed as assert_vendor_governance_update_allowed,
    )
    from app.services._vendor_governance.policy import assert_vendor_list_allowed as assert_vendor_list_allowed
    from app.services._vendor_governance.policy import (
        assert_vendor_not_pending_governance as assert_vendor_not_pending_governance,
    )
    from app.services._vendor_governance.policy import assert_vendor_update_allowed as assert_vendor_update_allowed
    from app.services._vendor_governance.policy import lock_vendor_ordinary_mutation as lock_vendor_ordinary_mutation
    from app.services._vendor_governance.projection import get_visible_vendor_risk_ids as get_visible_vendor_risk_ids
    from app.services._vendor_governance.projection import load_vendor_derived_blocks as load_vendor_derived_blocks
    from app.services._vendor_governance.projection import serialize_vendor_list_items as serialize_vendor_list_items
    from app.services._vendor_governance.projection import serialize_vendor_reads as serialize_vendor_reads
    from app.services._vendor_governance.reports import annual_report_rows as annual_report_rows
    from app.services._vendor_governance.reports import dora_register_rows as dora_register_rows
    from app.services._vendor_governance.sub_outsourcing_lifecycle import (
        archive_vendor_sub_outsourcing_detail as archive_vendor_sub_outsourcing_detail,
    )
    from app.services._vendor_governance.sub_outsourcing_lifecycle import (
        create_vendor_sub_outsourcing_detail as create_vendor_sub_outsourcing_detail,
    )
    from app.services._vendor_governance.sub_outsourcing_lifecycle import (
        list_vendor_sub_outsourcing_collection as list_vendor_sub_outsourcing_collection,
    )
    from app.services._vendor_governance.sub_outsourcing_lifecycle import (
        restore_vendor_sub_outsourcing_detail as restore_vendor_sub_outsourcing_detail,
    )
    from app.services._vendor_governance.sub_outsourcing_lifecycle import (
        update_vendor_sub_outsourcing_detail as update_vendor_sub_outsourcing_detail,
    )
    from app.services._vendor_governance.sub_outsourcing_policy import (
        acquire_sub_outsourcing_chain_lock as acquire_sub_outsourcing_chain_lock,
    )
    from app.services._vendor_governance.sub_outsourcing_policy import assert_chain_contract as assert_chain_contract
    from app.services._vendor_governance.sub_outsourcing_policy import (
        assert_chain_predecessor as assert_chain_predecessor,
    )

# Caller-facing names are declared once; implementation modules may move.
CALLER_EXPORTS = {
    "VendorOrphanCompletion": ("service",),
    "apply_vendor_archive": ("service",),
    "apply_vendor_child_archive": ("service",),
    "apply_vendor_child_create": ("service",),
    "apply_vendor_child_edit": ("service",),
    "apply_vendor_create": ("service",),
    "apply_vendor_edit": ("service",),
    "archive_vendor_contract_detail": ("service", "endpoint"),
    "create_vendor_contract_detail": ("service", "endpoint"),
    "list_vendor_contract_collection": ("service", "endpoint"),
    "restore_vendor_contract_detail": ("service", "endpoint"),
    "update_vendor_contract_detail": ("service", "endpoint"),
    "archive_vendor_detail": ("service", "endpoint"),
    "create_vendor_detail": ("service", "endpoint"),
    "read_vendor_detail": ("service", "endpoint"),
    "restore_vendor_detail": ("service", "endpoint"),
    "update_vendor_detail": ("service", "endpoint"),
    "VendorLinkField": ("service",),
    "VendorLinkModel": ("service",),
    "create_vendor_link": ("service",),
    "delete_vendor_link": ("service",),
    "get_existing_link": ("service",),
    "require_vendor_access": ("service",),
    "assert_vendor_archive_allowed": ("service",),
    "assert_vendor_assignment_lookup_allowed": ("service", "endpoint"),
    "assert_vendor_create_allowed": ("service",),
    "assert_vendor_export_allowed": ("service", "endpoint"),
    "assert_vendor_governance_update_allowed": ("service",),
    "assert_vendor_list_allowed": ("service", "endpoint"),
    "assert_vendor_not_pending_governance": ("service",),
    "assert_vendor_update_allowed": ("service",),
    "lock_vendor_ordinary_mutation": ("service",),
    "get_visible_vendor_risk_ids": ("service", "endpoint"),
    "load_vendor_derived_blocks": ("service",),
    "serialize_vendor_list_items": ("service",),
    "serialize_vendor_reads": ("service",),
    "annual_report_rows": ("service", "endpoint"),
    "dora_register_rows": ("service", "endpoint"),
    "archive_vendor_sub_outsourcing_detail": ("service", "endpoint"),
    "create_vendor_sub_outsourcing_detail": ("service", "endpoint"),
    "list_vendor_sub_outsourcing_collection": ("service", "endpoint"),
    "restore_vendor_sub_outsourcing_detail": ("service", "endpoint"),
    "update_vendor_sub_outsourcing_detail": ("service", "endpoint"),
    "acquire_sub_outsourcing_chain_lock": ("service",),
    "assert_chain_contract": ("service",),
    "assert_chain_predecessor": ("service",),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "VendorOrphanCompletion": lambda: import_module("app.services._vendor_governance.apply").VendorOrphanCompletion,
    "apply_vendor_archive": lambda: import_module("app.services._vendor_governance.apply").apply_vendor_archive,
    "apply_vendor_child_archive": lambda: import_module(
        "app.services._vendor_governance.apply"
    ).apply_vendor_child_archive,
    "apply_vendor_child_create": lambda: import_module(
        "app.services._vendor_governance.apply"
    ).apply_vendor_child_create,
    "apply_vendor_child_edit": lambda: import_module("app.services._vendor_governance.apply").apply_vendor_child_edit,
    "apply_vendor_create": lambda: import_module("app.services._vendor_governance.apply").apply_vendor_create,
    "apply_vendor_edit": lambda: import_module("app.services._vendor_governance.apply").apply_vendor_edit,
    "archive_vendor_contract_detail": lambda: import_module(
        "app.services._vendor_governance.contract_lifecycle"
    ).archive_vendor_contract_detail,
    "create_vendor_contract_detail": lambda: import_module(
        "app.services._vendor_governance.contract_lifecycle"
    ).create_vendor_contract_detail,
    "list_vendor_contract_collection": lambda: import_module(
        "app.services._vendor_governance.contract_lifecycle"
    ).list_vendor_contract_collection,
    "restore_vendor_contract_detail": lambda: import_module(
        "app.services._vendor_governance.contract_lifecycle"
    ).restore_vendor_contract_detail,
    "update_vendor_contract_detail": lambda: import_module(
        "app.services._vendor_governance.contract_lifecycle"
    ).update_vendor_contract_detail,
    "archive_vendor_detail": lambda: import_module("app.services._vendor_governance.lifecycle").archive_vendor_detail,
    "create_vendor_detail": lambda: import_module("app.services._vendor_governance.lifecycle").create_vendor_detail,
    "read_vendor_detail": lambda: import_module("app.services._vendor_governance.lifecycle").read_vendor_detail,
    "restore_vendor_detail": lambda: import_module("app.services._vendor_governance.lifecycle").restore_vendor_detail,
    "update_vendor_detail": lambda: import_module("app.services._vendor_governance.lifecycle").update_vendor_detail,
    "VendorLinkField": lambda: import_module("app.services._vendor_governance.links").VendorLinkField,
    "VendorLinkModel": lambda: import_module("app.services._vendor_governance.links").VendorLinkModel,
    "create_vendor_link": lambda: import_module("app.services._vendor_governance.links").create_vendor_link,
    "delete_vendor_link": lambda: import_module("app.services._vendor_governance.links").delete_vendor_link,
    "get_existing_link": lambda: import_module("app.services._vendor_governance.links").get_existing_link,
    "require_vendor_access": lambda: import_module("app.services._vendor_governance.links").require_vendor_access,
    "assert_vendor_archive_allowed": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_archive_allowed,
    "assert_vendor_assignment_lookup_allowed": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_assignment_lookup_allowed,
    "assert_vendor_create_allowed": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_create_allowed,
    "assert_vendor_export_allowed": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_export_allowed,
    "assert_vendor_governance_update_allowed": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_governance_update_allowed,
    "assert_vendor_list_allowed": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_list_allowed,
    "assert_vendor_not_pending_governance": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_not_pending_governance,
    "assert_vendor_update_allowed": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).assert_vendor_update_allowed,
    "lock_vendor_ordinary_mutation": lambda: import_module(
        "app.services._vendor_governance.policy"
    ).lock_vendor_ordinary_mutation,
    "get_visible_vendor_risk_ids": lambda: import_module(
        "app.services._vendor_governance.projection"
    ).get_visible_vendor_risk_ids,
    "load_vendor_derived_blocks": lambda: import_module(
        "app.services._vendor_governance.projection"
    ).load_vendor_derived_blocks,
    "serialize_vendor_list_items": lambda: import_module(
        "app.services._vendor_governance.projection"
    ).serialize_vendor_list_items,
    "serialize_vendor_reads": lambda: import_module(
        "app.services._vendor_governance.projection"
    ).serialize_vendor_reads,
    "annual_report_rows": lambda: import_module("app.services._vendor_governance.reports").annual_report_rows,
    "dora_register_rows": lambda: import_module("app.services._vendor_governance.reports").dora_register_rows,
    "archive_vendor_sub_outsourcing_detail": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_lifecycle"
    ).archive_vendor_sub_outsourcing_detail,
    "create_vendor_sub_outsourcing_detail": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_lifecycle"
    ).create_vendor_sub_outsourcing_detail,
    "list_vendor_sub_outsourcing_collection": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_lifecycle"
    ).list_vendor_sub_outsourcing_collection,
    "restore_vendor_sub_outsourcing_detail": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_lifecycle"
    ).restore_vendor_sub_outsourcing_detail,
    "update_vendor_sub_outsourcing_detail": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_lifecycle"
    ).update_vendor_sub_outsourcing_detail,
    "acquire_sub_outsourcing_chain_lock": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_policy"
    ).acquire_sub_outsourcing_chain_lock,
    "assert_chain_contract": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_policy"
    ).assert_chain_contract,
    "assert_chain_predecessor": lambda: import_module(
        "app.services._vendor_governance.sub_outsourcing_policy"
    ).assert_chain_predecessor,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
