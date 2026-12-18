"""Generalized immutable proposal workflow for protected business mutations.

Declared caller surface; implementation modules remain package-private. Root
bindings resolve lazily because governed policies, approval queue projections
and register lifecycles import each other.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._governed_mutations.asset_identity import ASSET_ARCHIVE_KIND as ASSET_ARCHIVE_KIND
    from app.services._governed_mutations.asset_identity import ASSET_EDIT_KIND as ASSET_EDIT_KIND
    from app.services._governed_mutations.asset_identity import ASSET_RELATIONSHIP_KINDS as ASSET_RELATIONSHIP_KINDS
    from app.services._governed_mutations.asset_identity import is_asset_governed_kind as is_asset_governed_kind
    from app.services._governed_mutations.asset_identity import (
        live_asset_resolver_approval_ids as live_asset_resolver_approval_ids,
    )
    from app.services._governed_mutations.asset_identity import valid_asset_approval_ids as valid_asset_approval_ids
    from app.services._governed_mutations.asset_identity import valid_asset_approvals as valid_asset_approvals
    from app.services._governed_mutations.asset_identity import (
        valid_asset_governed_envelope as valid_asset_governed_envelope,
    )
    from app.services._governed_mutations.asset_impact import asset_impact_from_derived as asset_impact_from_derived
    from app.services._governed_mutations.asset_impact import asset_impact_is_protected as asset_impact_is_protected
    from app.services._governed_mutations.asset_mutations import acquire_asset_name_lock as acquire_asset_name_lock
    from app.services._governed_mutations.asset_mutations import (
        assert_no_pending_asset_mutation as assert_no_pending_asset_mutation,
    )
    from app.services._governed_mutations.asset_mutations import (
        duplicate_asset_display_name_exists as duplicate_asset_display_name_exists,
    )
    from app.services._governed_mutations.asset_mutations import (
        submit_asset_archive_if_required as submit_asset_archive_if_required,
    )
    from app.services._governed_mutations.asset_mutations import (
        submit_asset_creation_if_required as submit_asset_creation_if_required,
    )
    from app.services._governed_mutations.asset_mutations import (
        submit_asset_edit_if_required as submit_asset_edit_if_required,
    )
    from app.services._governed_mutations.asset_mutations import (
        submit_asset_link_mutation_if_required as submit_asset_link_mutation_if_required,
    )
    from app.services._governed_mutations.asset_resolution import approve_asset_mutation as approve_asset_mutation
    from app.services._governed_mutations.asset_resolution import cancel_asset_mutation as cancel_asset_mutation
    from app.services._governed_mutations.asset_resolution import reject_asset_mutation as reject_asset_mutation
    from app.services._governed_mutations.composite_policy import role_visible_in_snapshot as role_visible_in_snapshot
    from app.services._governed_mutations.fixed_accountability_policy import (
        ACCOUNTABILITY_ALLOWED_APPROVER_ROLES as ACCOUNTABILITY_ALLOWED_APPROVER_ROLES,
    )
    from app.services._governed_mutations.fixed_accountability_policy import (
        ACCOUNTABILITY_SCENARIO_KEY as ACCOUNTABILITY_SCENARIO_KEY,
    )
    from app.services._governed_mutations.fixed_accountability_policy import (
        FIXED_ACCOUNTABILITY_POLICY as FIXED_ACCOUNTABILITY_POLICY,
    )
    from app.services._governed_mutations.fixed_accountability_policy import (
        FixedAccountabilityPolicyDefinition as FixedAccountabilityPolicyDefinition,
    )
    from app.services._governed_mutations.fixed_accountability_policy import (
        is_live_eligible_accountability_resolver as is_live_eligible_accountability_resolver,
    )
    from app.services._governed_mutations.fixed_accountability_policy import (
        load_fixed_accountability_scenario as load_fixed_accountability_scenario,
    )
    from app.services._governed_mutations.fixed_accountability_policy import (
        load_fixed_accountability_scenario_for_update as load_fixed_accountability_scenario_for_update,
    )
    from app.services._governed_mutations.fixed_asset_policy import (
        ASSET_ALLOWED_APPROVER_ROLES as ASSET_ALLOWED_APPROVER_ROLES,
    )
    from app.services._governed_mutations.fixed_asset_policy import ASSET_SCENARIO_KEY as ASSET_SCENARIO_KEY
    from app.services._governed_mutations.fixed_asset_policy import FIXED_ASSET_POLICY as FIXED_ASSET_POLICY
    from app.services._governed_mutations.fixed_asset_policy import (
        FixedAssetPolicyDefinition as FixedAssetPolicyDefinition,
    )
    from app.services._governed_mutations.fixed_asset_policy import (
        can_live_resolve_asset_proposal as can_live_resolve_asset_proposal,
    )
    from app.services._governed_mutations.fixed_asset_policy import (
        is_live_eligible_asset_resolver as is_live_eligible_asset_resolver,
    )
    from app.services._governed_mutations.fixed_asset_policy import (
        load_asset_visibility_scenarios as load_asset_visibility_scenarios,
    )
    from app.services._governed_mutations.fixed_asset_policy import (
        load_fixed_asset_scenario as load_fixed_asset_scenario,
    )
    from app.services._governed_mutations.fixed_asset_policy import (
        load_fixed_asset_scenario_for_update as load_fixed_asset_scenario_for_update,
    )
    from app.services._governed_mutations.fixed_policy import FIXED_PROCESS_POLICY as FIXED_PROCESS_POLICY
    from app.services._governed_mutations.fixed_policy import (
        PROCESS_ALLOWED_APPROVER_ROLES as PROCESS_ALLOWED_APPROVER_ROLES,
    )
    from app.services._governed_mutations.fixed_policy import SCENARIO_KEY as SCENARIO_KEY
    from app.services._governed_mutations.fixed_policy import (
        FixedProcessPolicyDefinition as FixedProcessPolicyDefinition,
    )
    from app.services._governed_mutations.fixed_policy import load_fixed_process_scenario as load_fixed_process_scenario
    from app.services._governed_mutations.fixed_policy import (
        load_fixed_process_scenario_for_update as load_fixed_process_scenario_for_update,
    )
    from app.services._governed_mutations.fixed_vendor_policy import FIXED_VENDOR_POLICY as FIXED_VENDOR_POLICY
    from app.services._governed_mutations.fixed_vendor_policy import (
        VENDOR_ALLOWED_APPROVER_ROLES as VENDOR_ALLOWED_APPROVER_ROLES,
    )
    from app.services._governed_mutations.fixed_vendor_policy import VENDOR_SCENARIO_KEY as VENDOR_SCENARIO_KEY
    from app.services._governed_mutations.fixed_vendor_policy import (
        FixedVendorPolicyDefinition as FixedVendorPolicyDefinition,
    )
    from app.services._governed_mutations.fixed_vendor_policy import (
        is_live_eligible_vendor_resolver as is_live_eligible_vendor_resolver,
    )
    from app.services._governed_mutations.fixed_vendor_policy import (
        load_fixed_vendor_scenario as load_fixed_vendor_scenario,
    )
    from app.services._governed_mutations.fixed_vendor_policy import (
        load_fixed_vendor_scenario_for_update as load_fixed_vendor_scenario_for_update,
    )
    from app.services._governed_mutations.fixed_vendor_policy import (
        load_vendor_visibility_scenarios as load_vendor_visibility_scenarios,
    )
    from app.services._governed_mutations.notification_identity import (
        InvalidGovernedProcessNotificationIdentity as InvalidGovernedProcessNotificationIdentity,
    )
    from app.services._governed_mutations.notification_identity import (
        strict_governed_process_notification_identity as strict_governed_process_notification_identity,
    )
    from app.services._governed_mutations.process_identity import GovernedProcessIdentity as GovernedProcessIdentity
    from app.services._governed_mutations.process_identity import IdentityTrim as IdentityTrim
    from app.services._governed_mutations.process_identity import (
        InvalidGovernedProcessIdentity as InvalidGovernedProcessIdentity,
    )
    from app.services._governed_mutations.process_identity import JsonFieldArrayLength as JsonFieldArrayLength
    from app.services._governed_mutations.process_identity import JsonFieldArrayText as JsonFieldArrayText
    from app.services._governed_mutations.process_identity import JsonFieldBoolean as JsonFieldBoolean
    from app.services._governed_mutations.process_identity import JsonFieldText as JsonFieldText
    from app.services._governed_mutations.process_identity import JsonFieldType as JsonFieldType
    from app.services._governed_mutations.process_identity import JsonObjectLength as JsonObjectLength
    from app.services._governed_mutations.process_identity import JsonType as JsonType
    from app.services._governed_mutations.process_identity import (
        any_governed_mutation_proposal_exists_clause as any_governed_mutation_proposal_exists_clause,
    )
    from app.services._governed_mutations.process_identity import (
        canonical_process_display_name as canonical_process_display_name,
    )
    from app.services._governed_mutations.process_identity import (
        exact_governed_process_proposal_exists_clause as exact_governed_process_proposal_exists_clause,
    )
    from app.services._governed_mutations.process_identity import (
        governed_process_role_match_clause as governed_process_role_match_clause,
    )
    from app.services._governed_mutations.process_identity import (
        is_exact_governed_process_proposal as is_exact_governed_process_proposal,
    )
    from app.services._governed_mutations.process_identity import (
        strict_governed_process_identity as strict_governed_process_identity,
    )
    from app.services._governed_mutations.process_identity import (
        valid_governed_process_proposal_exists_clause as valid_governed_process_proposal_exists_clause,
    )
    from app.services._governed_mutations.process_mutations import PROCESS_CREATE_KIND as PROCESS_CREATE_KIND
    from app.services._governed_mutations.process_mutations import (
        ExtendedProcessMutationIdentity as ExtendedProcessMutationIdentity,
    )
    from app.services._governed_mutations.process_mutations import is_extended_process_kind as is_extended_process_kind
    from app.services._governed_mutations.process_mutations import (
        strict_extended_process_identity as strict_extended_process_identity,
    )
    from app.services._governed_mutations.process_mutations import (
        submit_process_archive_if_required as submit_process_archive_if_required,
    )
    from app.services._governed_mutations.process_mutations import (
        submit_process_creation_if_required as submit_process_creation_if_required,
    )
    from app.services._governed_mutations.process_mutations import (
        submit_process_relationship_mutation as submit_process_relationship_mutation,
    )
    from app.services._governed_mutations.process_mutations import (
        valid_extended_process_approval_ids as valid_extended_process_approval_ids,
    )
    from app.services._governed_mutations.process_relationships import (
        apply_process_relationship_state as apply_process_relationship_state,
    )
    from app.services._governed_mutations.process_relationships import (
        lock_process_relationship_targets as lock_process_relationship_targets,
    )
    from app.services._governed_mutations.process_relationships import (
        process_impact_resource as process_impact_resource,
    )
    from app.services._governed_mutations.process_updates import (
        active_governed_process_mutation_ids as active_governed_process_mutation_ids,
    )
    from app.services._governed_mutations.process_updates import (
        assert_no_pending_process_mutation as assert_no_pending_process_mutation,
    )
    from app.services._governed_mutations.process_updates import (
        load_process_downstream_assets_for_update as load_process_downstream_assets_for_update,
    )
    from app.services._governed_mutations.process_updates import (
        submit_process_mutation_if_required as submit_process_mutation_if_required,
    )
    from app.services._governed_mutations.projection import actor_safe_pending_changes as actor_safe_pending_changes
    from app.services._governed_mutations.projection import actor_safe_process_snapshots as actor_safe_process_snapshots
    from app.services._governed_mutations.resolution import approve_governed_mutation as approve_governed_mutation
    from app.services._governed_mutations.resolution import cancel_governed_mutation as cancel_governed_mutation
    from app.services._governed_mutations.resolution import (
        governed_proposal_dispatch_kind as governed_proposal_dispatch_kind,
    )
    from app.services._governed_mutations.resolution import reject_governed_mutation as reject_governed_mutation
    from app.services._governed_mutations.resolution_extensions import (
        approve_extended_process_mutation as approve_extended_process_mutation,
    )
    from app.services._governed_mutations.resolution_extensions import (
        cancel_extended_process_mutation as cancel_extended_process_mutation,
    )
    from app.services._governed_mutations.resolution_extensions import (
        reject_extended_process_mutation as reject_extended_process_mutation,
    )
    from app.services._governed_mutations.threat_identity import THREAT_EDIT_KIND as THREAT_EDIT_KIND
    from app.services._governed_mutations.threat_identity import (
        strict_threat_mutation_kind as strict_threat_mutation_kind,
    )
    from app.services._governed_mutations.threat_mutations import (
        assert_no_pending_threat_mutation as assert_no_pending_threat_mutation,
    )
    from app.services._governed_mutations.threat_mutations import (
        submit_threat_steward_edit_if_required as submit_threat_steward_edit_if_required,
    )
    from app.services._governed_mutations.threat_resolution import approve_threat_mutation as approve_threat_mutation
    from app.services._governed_mutations.threat_resolution import cancel_threat_mutation as cancel_threat_mutation
    from app.services._governed_mutations.threat_resolution import reject_threat_mutation as reject_threat_mutation
    from app.services._governed_mutations.vendor_identity import VENDOR_ARCHIVE_KIND as VENDOR_ARCHIVE_KIND
    from app.services._governed_mutations.vendor_identity import VENDOR_CHILD_KINDS as VENDOR_CHILD_KINDS
    from app.services._governed_mutations.vendor_identity import VENDOR_CREATE_KIND as VENDOR_CREATE_KIND
    from app.services._governed_mutations.vendor_identity import VENDOR_EDIT_KIND as VENDOR_EDIT_KIND
    from app.services._governed_mutations.vendor_identity import VENDOR_RELATIONSHIP_KINDS as VENDOR_RELATIONSHIP_KINDS
    from app.services._governed_mutations.vendor_identity import is_vendor_governed_kind as is_vendor_governed_kind
    from app.services._governed_mutations.vendor_identity import (
        strict_vendor_mutation_kind as strict_vendor_mutation_kind,
    )
    from app.services._governed_mutations.vendor_impact import vendor_impact_from_derived as vendor_impact_from_derived
    from app.services._governed_mutations.vendor_impact import vendor_impact_is_protected as vendor_impact_is_protected
    from app.services._governed_mutations.vendor_mutations import (
        acquire_vendor_creation_name_lock as acquire_vendor_creation_name_lock,
    )
    from app.services._governed_mutations.vendor_mutations import (
        assert_no_pending_vendor_mutation as assert_no_pending_vendor_mutation,
    )
    from app.services._governed_mutations.vendor_mutations import (
        protected_vendor_ids_requiring_approval as protected_vendor_ids_requiring_approval,
    )
    from app.services._governed_mutations.vendor_mutations import (
        submit_vendor_archive_if_required as submit_vendor_archive_if_required,
    )
    from app.services._governed_mutations.vendor_mutations import (
        submit_vendor_child_mutation_if_required as submit_vendor_child_mutation_if_required,
    )
    from app.services._governed_mutations.vendor_mutations import (
        submit_vendor_creation_if_required as submit_vendor_creation_if_required,
    )
    from app.services._governed_mutations.vendor_mutations import (
        submit_vendor_edit_if_required as submit_vendor_edit_if_required,
    )
    from app.services._governed_mutations.vendor_mutations import (
        submit_vendor_relationship_mutation_if_required as submit_vendor_relationship_mutation_if_required,
    )
    from app.services._governed_mutations.vendor_resolution import approve_vendor_mutation as approve_vendor_mutation
    from app.services._governed_mutations.vendor_resolution import cancel_vendor_mutation as cancel_vendor_mutation
    from app.services._governed_mutations.vendor_resolution import reject_vendor_mutation as reject_vendor_mutation

CALLER_EXPORTS = {
    "ACCOUNTABILITY_ALLOWED_APPROVER_ROLES": ("service",),
    "ACCOUNTABILITY_SCENARIO_KEY": ("service",),
    "ASSET_ALLOWED_APPROVER_ROLES": ("service",),
    "ASSET_ARCHIVE_KIND": ("service",),
    "ASSET_EDIT_KIND": ("service",),
    "ASSET_RELATIONSHIP_KINDS": ("service",),
    "ASSET_SCENARIO_KEY": ("service",),
    "ExtendedProcessMutationIdentity": ("service",),
    "FIXED_ACCOUNTABILITY_POLICY": ("service",),
    "FIXED_ASSET_POLICY": ("service",),
    "FIXED_PROCESS_POLICY": ("service",),
    "FIXED_VENDOR_POLICY": ("service",),
    "FixedAccountabilityPolicyDefinition": ("service",),
    "FixedAssetPolicyDefinition": ("service",),
    "FixedProcessPolicyDefinition": ("service",),
    "FixedVendorPolicyDefinition": ("service",),
    "GovernedProcessIdentity": ("service",),
    "IdentityTrim": ("service",),
    "InvalidGovernedProcessIdentity": ("service",),
    "InvalidGovernedProcessNotificationIdentity": ("service",),
    "JsonFieldArrayLength": ("service",),
    "JsonFieldArrayText": ("service",),
    "JsonFieldBoolean": ("service",),
    "JsonFieldText": ("service",),
    "JsonFieldType": ("service",),
    "JsonObjectLength": ("service",),
    "JsonType": ("service",),
    "PROCESS_ALLOWED_APPROVER_ROLES": ("service",),
    "PROCESS_CREATE_KIND": ("service",),
    "SCENARIO_KEY": ("service",),
    "THREAT_EDIT_KIND": ("service",),
    "VENDOR_ALLOWED_APPROVER_ROLES": ("service",),
    "VENDOR_ARCHIVE_KIND": ("service",),
    "VENDOR_CHILD_KINDS": ("service",),
    "VENDOR_CREATE_KIND": ("service",),
    "VENDOR_EDIT_KIND": ("service",),
    "VENDOR_RELATIONSHIP_KINDS": ("service",),
    "VENDOR_SCENARIO_KEY": ("service",),
    "acquire_asset_name_lock": ("service",),
    "acquire_vendor_creation_name_lock": ("service",),
    "active_governed_process_mutation_ids": ("service",),
    "actor_safe_pending_changes": ("service",),
    "actor_safe_process_snapshots": ("service",),
    "any_governed_mutation_proposal_exists_clause": ("service",),
    "apply_process_relationship_state": ("service",),
    "approve_asset_mutation": ("service",),
    "approve_extended_process_mutation": ("service",),
    "approve_governed_mutation": ("service",),
    "approve_threat_mutation": ("service",),
    "approve_vendor_mutation": ("service",),
    "assert_no_pending_asset_mutation": ("service",),
    "assert_no_pending_process_mutation": ("service",),
    "assert_no_pending_threat_mutation": ("service",),
    "assert_no_pending_vendor_mutation": ("service",),
    "asset_impact_from_derived": ("service",),
    "asset_impact_is_protected": ("service",),
    "can_live_resolve_asset_proposal": ("service",),
    "cancel_asset_mutation": ("service",),
    "cancel_extended_process_mutation": ("service",),
    "cancel_governed_mutation": ("service",),
    "cancel_threat_mutation": ("service",),
    "cancel_vendor_mutation": ("service",),
    "canonical_process_display_name": ("service",),
    "duplicate_asset_display_name_exists": ("service",),
    "exact_governed_process_proposal_exists_clause": ("service",),
    "governed_process_role_match_clause": ("service",),
    "governed_proposal_dispatch_kind": ("service",),
    "is_asset_governed_kind": ("service",),
    "is_exact_governed_process_proposal": ("service",),
    "is_extended_process_kind": ("service",),
    "is_live_eligible_accountability_resolver": ("service",),
    "is_live_eligible_asset_resolver": ("service",),
    "is_live_eligible_vendor_resolver": ("service",),
    "is_vendor_governed_kind": ("service",),
    "live_asset_resolver_approval_ids": ("service",),
    "load_asset_visibility_scenarios": ("service",),
    "load_fixed_accountability_scenario": ("service",),
    "load_fixed_accountability_scenario_for_update": ("service",),
    "load_fixed_asset_scenario": ("service",),
    "load_fixed_asset_scenario_for_update": ("service",),
    "load_fixed_process_scenario": ("service",),
    "load_fixed_process_scenario_for_update": ("service",),
    "load_fixed_vendor_scenario": ("service",),
    "load_fixed_vendor_scenario_for_update": ("service",),
    "load_process_downstream_assets_for_update": ("service",),
    "load_vendor_visibility_scenarios": ("service",),
    "lock_process_relationship_targets": ("service",),
    "process_impact_resource": ("service",),
    "protected_vendor_ids_requiring_approval": ("service",),
    "reject_asset_mutation": ("service",),
    "reject_extended_process_mutation": ("service",),
    "reject_governed_mutation": ("service",),
    "reject_threat_mutation": ("service",),
    "reject_vendor_mutation": ("service",),
    "role_visible_in_snapshot": ("service",),
    "strict_extended_process_identity": ("service",),
    "strict_governed_process_identity": ("service",),
    "strict_governed_process_notification_identity": ("service",),
    "strict_threat_mutation_kind": ("service",),
    "strict_vendor_mutation_kind": ("service",),
    "submit_asset_archive_if_required": ("service",),
    "submit_asset_creation_if_required": ("service",),
    "submit_asset_edit_if_required": ("service",),
    "submit_asset_link_mutation_if_required": ("service",),
    "submit_process_archive_if_required": ("service",),
    "submit_process_creation_if_required": ("service",),
    "submit_process_mutation_if_required": ("service",),
    "submit_process_relationship_mutation": ("service",),
    "submit_threat_steward_edit_if_required": ("service",),
    "submit_vendor_archive_if_required": ("service",),
    "submit_vendor_child_mutation_if_required": ("service",),
    "submit_vendor_creation_if_required": ("service",),
    "submit_vendor_edit_if_required": ("service",),
    "submit_vendor_relationship_mutation_if_required": ("service",),
    "valid_asset_approval_ids": ("service",),
    "valid_asset_approvals": ("service",),
    "valid_asset_governed_envelope": ("service",),
    "valid_extended_process_approval_ids": ("service",),
    "valid_governed_process_proposal_exists_clause": ("service",),
    "vendor_impact_from_derived": ("service",),
    "vendor_impact_is_protected": ("service",),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "ACCOUNTABILITY_ALLOWED_APPROVER_ROLES": lambda: import_module(
        "app.services._governed_mutations.fixed_accountability_policy"
    ).ACCOUNTABILITY_ALLOWED_APPROVER_ROLES,
    "ACCOUNTABILITY_SCENARIO_KEY": lambda: import_module(
        "app.services._governed_mutations.fixed_accountability_policy"
    ).ACCOUNTABILITY_SCENARIO_KEY,
    "ASSET_ALLOWED_APPROVER_ROLES": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).ASSET_ALLOWED_APPROVER_ROLES,
    "ASSET_ARCHIVE_KIND": lambda: import_module("app.services._governed_mutations.asset_identity").ASSET_ARCHIVE_KIND,
    "ASSET_EDIT_KIND": lambda: import_module("app.services._governed_mutations.asset_identity").ASSET_EDIT_KIND,
    "ASSET_RELATIONSHIP_KINDS": lambda: import_module(
        "app.services._governed_mutations.asset_identity"
    ).ASSET_RELATIONSHIP_KINDS,
    "ASSET_SCENARIO_KEY": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).ASSET_SCENARIO_KEY,
    "ExtendedProcessMutationIdentity": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).ExtendedProcessMutationIdentity,
    "FIXED_ACCOUNTABILITY_POLICY": lambda: import_module(
        "app.services._governed_mutations.fixed_accountability_policy"
    ).FIXED_ACCOUNTABILITY_POLICY,
    "FIXED_ASSET_POLICY": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).FIXED_ASSET_POLICY,
    "FIXED_PROCESS_POLICY": lambda: import_module("app.services._governed_mutations.fixed_policy").FIXED_PROCESS_POLICY,
    "FIXED_VENDOR_POLICY": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).FIXED_VENDOR_POLICY,
    "FixedAccountabilityPolicyDefinition": lambda: import_module(
        "app.services._governed_mutations.fixed_accountability_policy"
    ).FixedAccountabilityPolicyDefinition,
    "FixedAssetPolicyDefinition": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).FixedAssetPolicyDefinition,
    "FixedProcessPolicyDefinition": lambda: import_module(
        "app.services._governed_mutations.fixed_policy"
    ).FixedProcessPolicyDefinition,
    "FixedVendorPolicyDefinition": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).FixedVendorPolicyDefinition,
    "GovernedProcessIdentity": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).GovernedProcessIdentity,
    "IdentityTrim": lambda: import_module("app.services._governed_mutations.process_identity").IdentityTrim,
    "InvalidGovernedProcessIdentity": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).InvalidGovernedProcessIdentity,
    "InvalidGovernedProcessNotificationIdentity": lambda: import_module(
        "app.services._governed_mutations.notification_identity"
    ).InvalidGovernedProcessNotificationIdentity,
    "JsonFieldArrayLength": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).JsonFieldArrayLength,
    "JsonFieldArrayText": lambda: import_module("app.services._governed_mutations.process_identity").JsonFieldArrayText,
    "JsonFieldBoolean": lambda: import_module("app.services._governed_mutations.process_identity").JsonFieldBoolean,
    "JsonFieldText": lambda: import_module("app.services._governed_mutations.process_identity").JsonFieldText,
    "JsonFieldType": lambda: import_module("app.services._governed_mutations.process_identity").JsonFieldType,
    "JsonObjectLength": lambda: import_module("app.services._governed_mutations.process_identity").JsonObjectLength,
    "JsonType": lambda: import_module("app.services._governed_mutations.process_identity").JsonType,
    "PROCESS_ALLOWED_APPROVER_ROLES": lambda: import_module(
        "app.services._governed_mutations.fixed_policy"
    ).PROCESS_ALLOWED_APPROVER_ROLES,
    "PROCESS_CREATE_KIND": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).PROCESS_CREATE_KIND,
    "SCENARIO_KEY": lambda: import_module("app.services._governed_mutations.fixed_policy").SCENARIO_KEY,
    "THREAT_EDIT_KIND": lambda: import_module("app.services._governed_mutations.threat_identity").THREAT_EDIT_KIND,
    "VENDOR_ALLOWED_APPROVER_ROLES": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).VENDOR_ALLOWED_APPROVER_ROLES,
    "VENDOR_ARCHIVE_KIND": lambda: import_module(
        "app.services._governed_mutations.vendor_identity"
    ).VENDOR_ARCHIVE_KIND,
    "VENDOR_CHILD_KINDS": lambda: import_module("app.services._governed_mutations.vendor_identity").VENDOR_CHILD_KINDS,
    "VENDOR_CREATE_KIND": lambda: import_module("app.services._governed_mutations.vendor_identity").VENDOR_CREATE_KIND,
    "VENDOR_EDIT_KIND": lambda: import_module("app.services._governed_mutations.vendor_identity").VENDOR_EDIT_KIND,
    "VENDOR_RELATIONSHIP_KINDS": lambda: import_module(
        "app.services._governed_mutations.vendor_identity"
    ).VENDOR_RELATIONSHIP_KINDS,
    "VENDOR_SCENARIO_KEY": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).VENDOR_SCENARIO_KEY,
    "acquire_asset_name_lock": lambda: import_module(
        "app.services._governed_mutations.asset_mutations"
    ).acquire_asset_name_lock,
    "acquire_vendor_creation_name_lock": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).acquire_vendor_creation_name_lock,
    "active_governed_process_mutation_ids": lambda: import_module(
        "app.services._governed_mutations.process_updates"
    ).active_governed_process_mutation_ids,
    "actor_safe_pending_changes": lambda: import_module(
        "app.services._governed_mutations.projection"
    ).actor_safe_pending_changes,
    "actor_safe_process_snapshots": lambda: import_module(
        "app.services._governed_mutations.projection"
    ).actor_safe_process_snapshots,
    "any_governed_mutation_proposal_exists_clause": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).any_governed_mutation_proposal_exists_clause,
    "apply_process_relationship_state": lambda: import_module(
        "app.services._governed_mutations.process_relationships"
    ).apply_process_relationship_state,
    "approve_asset_mutation": lambda: import_module(
        "app.services._governed_mutations.asset_resolution"
    ).approve_asset_mutation,
    "approve_extended_process_mutation": lambda: import_module(
        "app.services._governed_mutations.resolution_extensions"
    ).approve_extended_process_mutation,
    "approve_governed_mutation": lambda: import_module(
        "app.services._governed_mutations.resolution"
    ).approve_governed_mutation,
    "approve_threat_mutation": lambda: import_module(
        "app.services._governed_mutations.threat_resolution"
    ).approve_threat_mutation,
    "approve_vendor_mutation": lambda: import_module(
        "app.services._governed_mutations.vendor_resolution"
    ).approve_vendor_mutation,
    "assert_no_pending_asset_mutation": lambda: import_module(
        "app.services._governed_mutations.asset_mutations"
    ).assert_no_pending_asset_mutation,
    "assert_no_pending_process_mutation": lambda: import_module(
        "app.services._governed_mutations.process_updates"
    ).assert_no_pending_process_mutation,
    "assert_no_pending_threat_mutation": lambda: import_module(
        "app.services._governed_mutations.threat_mutations"
    ).assert_no_pending_threat_mutation,
    "assert_no_pending_vendor_mutation": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).assert_no_pending_vendor_mutation,
    "asset_impact_from_derived": lambda: import_module(
        "app.services._governed_mutations.asset_impact"
    ).asset_impact_from_derived,
    "asset_impact_is_protected": lambda: import_module(
        "app.services._governed_mutations.asset_impact"
    ).asset_impact_is_protected,
    "can_live_resolve_asset_proposal": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).can_live_resolve_asset_proposal,
    "cancel_asset_mutation": lambda: import_module(
        "app.services._governed_mutations.asset_resolution"
    ).cancel_asset_mutation,
    "cancel_extended_process_mutation": lambda: import_module(
        "app.services._governed_mutations.resolution_extensions"
    ).cancel_extended_process_mutation,
    "cancel_governed_mutation": lambda: import_module(
        "app.services._governed_mutations.resolution"
    ).cancel_governed_mutation,
    "cancel_threat_mutation": lambda: import_module(
        "app.services._governed_mutations.threat_resolution"
    ).cancel_threat_mutation,
    "cancel_vendor_mutation": lambda: import_module(
        "app.services._governed_mutations.vendor_resolution"
    ).cancel_vendor_mutation,
    "canonical_process_display_name": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).canonical_process_display_name,
    "duplicate_asset_display_name_exists": lambda: import_module(
        "app.services._governed_mutations.asset_mutations"
    ).duplicate_asset_display_name_exists,
    "exact_governed_process_proposal_exists_clause": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).exact_governed_process_proposal_exists_clause,
    "governed_process_role_match_clause": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).governed_process_role_match_clause,
    "governed_proposal_dispatch_kind": lambda: import_module(
        "app.services._governed_mutations.resolution"
    ).governed_proposal_dispatch_kind,
    "is_asset_governed_kind": lambda: import_module(
        "app.services._governed_mutations.asset_identity"
    ).is_asset_governed_kind,
    "is_exact_governed_process_proposal": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).is_exact_governed_process_proposal,
    "is_extended_process_kind": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).is_extended_process_kind,
    "is_live_eligible_accountability_resolver": lambda: import_module(
        "app.services._governed_mutations.fixed_accountability_policy"
    ).is_live_eligible_accountability_resolver,
    "is_live_eligible_asset_resolver": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).is_live_eligible_asset_resolver,
    "is_live_eligible_vendor_resolver": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).is_live_eligible_vendor_resolver,
    "is_vendor_governed_kind": lambda: import_module(
        "app.services._governed_mutations.vendor_identity"
    ).is_vendor_governed_kind,
    "live_asset_resolver_approval_ids": lambda: import_module(
        "app.services._governed_mutations.asset_identity"
    ).live_asset_resolver_approval_ids,
    "load_asset_visibility_scenarios": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).load_asset_visibility_scenarios,
    "load_fixed_accountability_scenario": lambda: import_module(
        "app.services._governed_mutations.fixed_accountability_policy"
    ).load_fixed_accountability_scenario,
    "load_fixed_accountability_scenario_for_update": lambda: import_module(
        "app.services._governed_mutations.fixed_accountability_policy"
    ).load_fixed_accountability_scenario_for_update,
    "load_fixed_asset_scenario": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).load_fixed_asset_scenario,
    "load_fixed_asset_scenario_for_update": lambda: import_module(
        "app.services._governed_mutations.fixed_asset_policy"
    ).load_fixed_asset_scenario_for_update,
    "load_fixed_process_scenario": lambda: import_module(
        "app.services._governed_mutations.fixed_policy"
    ).load_fixed_process_scenario,
    "load_fixed_process_scenario_for_update": lambda: import_module(
        "app.services._governed_mutations.fixed_policy"
    ).load_fixed_process_scenario_for_update,
    "load_fixed_vendor_scenario": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).load_fixed_vendor_scenario,
    "load_fixed_vendor_scenario_for_update": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).load_fixed_vendor_scenario_for_update,
    "load_process_downstream_assets_for_update": lambda: import_module(
        "app.services._governed_mutations.process_updates"
    ).load_process_downstream_assets_for_update,
    "load_vendor_visibility_scenarios": lambda: import_module(
        "app.services._governed_mutations.fixed_vendor_policy"
    ).load_vendor_visibility_scenarios,
    "lock_process_relationship_targets": lambda: import_module(
        "app.services._governed_mutations.process_relationships"
    ).lock_process_relationship_targets,
    "process_impact_resource": lambda: import_module(
        "app.services._governed_mutations.process_relationships"
    ).process_impact_resource,
    "protected_vendor_ids_requiring_approval": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).protected_vendor_ids_requiring_approval,
    "reject_asset_mutation": lambda: import_module(
        "app.services._governed_mutations.asset_resolution"
    ).reject_asset_mutation,
    "reject_extended_process_mutation": lambda: import_module(
        "app.services._governed_mutations.resolution_extensions"
    ).reject_extended_process_mutation,
    "reject_governed_mutation": lambda: import_module(
        "app.services._governed_mutations.resolution"
    ).reject_governed_mutation,
    "reject_threat_mutation": lambda: import_module(
        "app.services._governed_mutations.threat_resolution"
    ).reject_threat_mutation,
    "reject_vendor_mutation": lambda: import_module(
        "app.services._governed_mutations.vendor_resolution"
    ).reject_vendor_mutation,
    "role_visible_in_snapshot": lambda: import_module(
        "app.services._governed_mutations.composite_policy"
    ).role_visible_in_snapshot,
    "strict_extended_process_identity": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).strict_extended_process_identity,
    "strict_governed_process_identity": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).strict_governed_process_identity,
    "strict_governed_process_notification_identity": lambda: import_module(
        "app.services._governed_mutations.notification_identity"
    ).strict_governed_process_notification_identity,
    "strict_threat_mutation_kind": lambda: import_module(
        "app.services._governed_mutations.threat_identity"
    ).strict_threat_mutation_kind,
    "strict_vendor_mutation_kind": lambda: import_module(
        "app.services._governed_mutations.vendor_identity"
    ).strict_vendor_mutation_kind,
    "submit_asset_archive_if_required": lambda: import_module(
        "app.services._governed_mutations.asset_mutations"
    ).submit_asset_archive_if_required,
    "submit_asset_creation_if_required": lambda: import_module(
        "app.services._governed_mutations.asset_mutations"
    ).submit_asset_creation_if_required,
    "submit_asset_edit_if_required": lambda: import_module(
        "app.services._governed_mutations.asset_mutations"
    ).submit_asset_edit_if_required,
    "submit_asset_link_mutation_if_required": lambda: import_module(
        "app.services._governed_mutations.asset_mutations"
    ).submit_asset_link_mutation_if_required,
    "submit_process_archive_if_required": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).submit_process_archive_if_required,
    "submit_process_creation_if_required": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).submit_process_creation_if_required,
    "submit_process_mutation_if_required": lambda: import_module(
        "app.services._governed_mutations.process_updates"
    ).submit_process_mutation_if_required,
    "submit_process_relationship_mutation": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).submit_process_relationship_mutation,
    "submit_threat_steward_edit_if_required": lambda: import_module(
        "app.services._governed_mutations.threat_mutations"
    ).submit_threat_steward_edit_if_required,
    "submit_vendor_archive_if_required": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).submit_vendor_archive_if_required,
    "submit_vendor_child_mutation_if_required": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).submit_vendor_child_mutation_if_required,
    "submit_vendor_creation_if_required": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).submit_vendor_creation_if_required,
    "submit_vendor_edit_if_required": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).submit_vendor_edit_if_required,
    "submit_vendor_relationship_mutation_if_required": lambda: import_module(
        "app.services._governed_mutations.vendor_mutations"
    ).submit_vendor_relationship_mutation_if_required,
    "valid_asset_approval_ids": lambda: import_module(
        "app.services._governed_mutations.asset_identity"
    ).valid_asset_approval_ids,
    "valid_asset_approvals": lambda: import_module(
        "app.services._governed_mutations.asset_identity"
    ).valid_asset_approvals,
    "valid_asset_governed_envelope": lambda: import_module(
        "app.services._governed_mutations.asset_identity"
    ).valid_asset_governed_envelope,
    "valid_extended_process_approval_ids": lambda: import_module(
        "app.services._governed_mutations.process_mutations"
    ).valid_extended_process_approval_ids,
    "valid_governed_process_proposal_exists_clause": lambda: import_module(
        "app.services._governed_mutations.process_identity"
    ).valid_governed_process_proposal_exists_clause,
    "vendor_impact_from_derived": lambda: import_module(
        "app.services._governed_mutations.vendor_impact"
    ).vendor_impact_from_derived,
    "vendor_impact_is_protected": lambda: import_module(
        "app.services._governed_mutations.vendor_impact"
    ).vendor_impact_is_protected,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
