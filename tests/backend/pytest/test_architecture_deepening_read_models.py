"""Architecture deepening locks for the declared read-model, listing and reporting packages."""

from __future__ import annotations

import ast
import inspect

import pytest

from tests.backend.pytest._architecture_deepening_support import (
    REPO_ROOT,
    _count_function_definitions,
    _declared_listing_planners,
    _declared_read_model_implementation,
    _defined_class_names,
    _defined_function_names,
    _has_varargs_forwarder,
    _operation_path,
    _source,
)

pytestmark = pytest.mark.contract


def test_risk_questionnaire_routes_use_lifecycle_interface() -> None:
    from app.api.v1.endpoints.risk_questionnaires import clarifications, questionnaire
    from tests.backend.pytest.architecture._private_api_boundary import assert_sources

    questionnaire_source = inspect.getsource(questionnaire)
    clarification_source = inspect.getsource(clarifications)
    assert_sources(REPO_ROOT, {
        questionnaire.__name__: questionnaire_source,
        clarifications.__name__: clarification_source,
    })
    route_source = questionnaire_source + clarification_source

    for lifecycle_function in (
        "read_questionnaire_detail",
        "open_questionnaire_detail",
        "save_questionnaire_draft_detail",
        "submit_questionnaire_detail",
        "request_questionnaire_clarification_detail",
        "respond_questionnaire_clarification_detail",
    ):
        assert lifecycle_function in route_source

    for low_level_function in (
        "open_questionnaire_for_user(",
        "save_questionnaire_draft(",
        "submit_questionnaire_for_user(",
        "request_questionnaire_clarification,",
        "respond_to_questionnaire_clarification as",
    ):
        assert low_level_function not in route_source


def test_control_execution_and_link_routes_use_governance_interface() -> None:
    from app.api.v1.endpoints import executions
    from app.api.v1.endpoints.controls import linking as control_linking
    from app.api.v1.endpoints.risks import control_links as risk_control_links
    from tests.backend.pytest.architecture._private_api_boundary import assert_sources

    assert_sources(REPO_ROOT, {
        module.__name__: inspect.getsource(module)
        for module in (executions, control_linking, risk_control_links)
    })

    route_source = (
        inspect.getsource(executions)
        + inspect.getsource(control_linking)
        + inspect.getsource(risk_control_links)
    )

    for governance_function in (
        "list_control_execution_projections",
        "read_control_execution_projection",
        "create_control_execution_projection",
        "list_control_risk_links",
        "create_control_risk_link",
        "delete_control_risk_link",
        "list_risk_control_links",
        "create_risk_control_link",
        "delete_risk_control_link",
    ):
        assert governance_function in route_source

    for leaked_helper in (
        "visible_risk_ids(",
        "load_monitoring_response_context(",
        "linked_risk_names_for_visible_ids(",
    ):
        assert leaked_helper not in route_source


def test_control_execution_governance_uses_split_modules() -> None:
    from app.services._control_execution import access, link_governance, link_policy, projection

    assert hasattr(access, "ControlRiskAccessDecision")
    assert hasattr(projection, "ControlExecutionProjection")
    assert hasattr(link_policy, "ControlRiskLinkPlan")

    governance_source = inspect.getsource(link_governance)
    assert "from app.services._monitoring_response import" in governance_source
    assert "app.api.v1.endpoints" not in governance_source


def test_control_execution_split_modules_own_link_governance() -> None:
    assert {
        "load_control_for_link",
        "load_risk_for_link",
        "assert_control_readable_for_link",
        "assert_control_writable_for_link",
        "risk_link_access_decision",
        "assert_risk_writable_for_link",
    } <= _defined_function_names("backend/app/services/_control_execution/access.py")
    assert {
        "list_control_execution_projections",
        "read_control_execution_projection",
        "create_control_execution_projection",
        "redact_links_for_visible_risks",
        "visible_risk_control_links",
    } <= _defined_function_names("backend/app/services/_control_execution/projection.py")
    assert {
        "load_link",
        "reload_link_for_control_response",
        "reload_link_for_risk_response",
        "create_control_risk_link_outcome",
        "delete_control_risk_link_plan",
    } <= _defined_function_names("backend/app/services/_control_execution/link_policy.py")

    governance_helpers = _defined_function_names("backend/app/services/_control_execution/link_governance.py")
    assert "_load_control" not in governance_helpers
    assert "_projection_for_execution" not in governance_helpers


def test_corrective_architecture_gate_rejects_shallow_split_modules_read_models() -> None:
    from app.services import _register_listings

    issue_planner_source = inspect.getsource(_register_listings.plan_issue_listing)
    assert "**kwargs" not in issue_planner_source
    assert "load_sql_groups" in issue_planner_source
    assert "build_sql_group_filter" in issue_planner_source
    assert "select(Issue)" in inspect.getsource(inspect.getmodule(_register_listings.plan_issue_listing))

    grouped_helper_defs = sum(
        _count_function_definitions(path, "build_grouped_collection_response")
        + _count_function_definitions(path, "build_grouped_collection_page")
        for path in (
            "backend/app/services/_collection_contracts.py",
            "backend/app/api/v1/endpoints/_collection.py",
        )
    )
    assert grouped_helper_defs == 2


def test_quarterly_comparison_service_is_composition_facade() -> None:
    from dataclasses import is_dataclass

    from app.services import quarterly_comparison_service

    canonical = _declared_read_model_implementation("app.services._quarterly_comparison", "build_quarterly_comparison")
    assert quarterly_comparison_service.build_quarterly_comparison is canonical
    for name in ("QuarterMetricComposition", "SnapshotSourceDecision"):
        model = canonical.__globals__[name]
        assert is_dataclass(model)
        assert model.__module__ == canonical.__module__
        owner = REPO_ROOT / "backend/app/services/_quarterly_comparison"
        definitions = [
            node
            for path in owner.rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.ClassDef) and node.name == name
        ]
        assert len(definitions) == 1


def test_register_list_routes_use_listing_planners() -> None:
    from app.api.v1.endpoints.controls.crud import list as control_list
    from app.api.v1.endpoints.issues.crud import list as issue_list
    from app.api.v1.endpoints.kris.crud import list as kri_list
    from app.api.v1.endpoints.risks.crud import list as risk_list
    from app.api.v1.endpoints.vendors import crud as vendor_list
    from app.services._register_listings import lifecycle

    assert hasattr(lifecycle, "RegisterListingPlan")

    route_source = (
        inspect.getsource(risk_list)
        + inspect.getsource(control_list)
        + inspect.getsource(kri_list)
        + inspect.getsource(issue_list)
    )

    for planner in (
        "plan_risk_listing",
        "build_control_listing_plan",
        "build_kri_listing_plan",
        "plan_issue_listing",
    ):
        assert planner in route_source

    assert "list_vendor_governance" in inspect.getsource(vendor_list)

    assert "execute_register_listing_plan" in route_source
    assert "CollectionListingDefinition(" not in route_source


def test_register_list_routes_execute_listing_plans_through_module() -> None:
    from app.api.v1.endpoints.controls.crud import list as control_list
    from app.api.v1.endpoints.issues.crud import list as issue_list
    from app.api.v1.endpoints.kris.crud import list as kri_list
    from app.api.v1.endpoints.risks.crud import list as risk_list
    from app.api.v1.endpoints.vendors import crud as vendor_list
    from app.services._register_listings import lifecycle

    assert hasattr(lifecycle, "execute_register_listing_plan")

    route_source = (
        inspect.getsource(risk_list)
        + inspect.getsource(control_list)
        + inspect.getsource(kri_list)
        + inspect.getsource(issue_list)
        + inspect.getsource(vendor_list)
    )

    assert "execute_register_listing_plan" in route_source
    assert "execute_collection_listing_with_definition" not in route_source


def test_register_listings_use_entity_definition_modules() -> None:
    from app.api.v1.endpoints.controls.crud import list as control_list
    from app.api.v1.endpoints.issues.crud import list as issue_list
    from app.api.v1.endpoints.kris.crud import list as kri_list
    from app.api.v1.endpoints.risks.crud import list as risk_list
    from app.api.v1.endpoints.vendors import crud as vendor_list
    for planner in _declared_listing_planners():
        assert callable(planner)

    route_source = (
        inspect.getsource(risk_list)
        + inspect.getsource(control_list)
        + inspect.getsource(kri_list)
        + inspect.getsource(issue_list)
        + inspect.getsource(vendor_list)
    )

    for local_definition in (
        "def _load_risk_sql_groups",
        "def _load_control_sql_groups",
        "def _load_kri_sql_groups",
        "def _load_vendor_sql_groups",
        "def _risk_group_value_filter",
        "def _control_group_filter",
        "def _kri_group_filter",
        "def _vendor_group_value_filter",
    ):
        assert local_definition not in route_source


def test_collection_contracts_have_one_canonical_definition() -> None:
    duplicate_contracts = []
    for relative_path in (
        "backend/app/api/v1/endpoints/_collection.py",
        "backend/app/services/_collection_contracts.py",
    ):
        class_names = _defined_class_names(relative_path)
        for contract_name in ("CollectionQuery", "CollectionListingDefinition"):
            if contract_name in class_names:
                duplicate_contracts.append((relative_path, contract_name))

    assert duplicate_contracts == [
        ("backend/app/services/_collection_contracts.py", "CollectionQuery"),
        ("backend/app/services/_collection_contracts.py", "CollectionListingDefinition"),
    ]


def test_register_listing_entity_modules_own_planners() -> None:
    for planner in _declared_listing_planners():
        relative_path, planner_name = _operation_path(planner), planner.__name__
        assert planner_name in _defined_function_names(relative_path)
        assert not _has_varargs_forwarder(relative_path)
        assert "from .lifecycle import RegisterListingPlan, plan_" not in _source(relative_path)

    lifecycle_functions = _defined_function_names("backend/app/services/_register_listings/lifecycle.py")
    for old_generic_planner in (
        "plan_risk_listing",
        "plan_control_listing",
        "plan_kri_listing",
        "plan_issue_listing",
        "plan_vendor_listing",
    ):
        assert old_generic_planner not in lifecycle_functions

    route_sources = "\n".join(
        _source(path)
        for path in (
            "backend/app/api/v1/endpoints/risks/crud/list.py",
            "backend/app/api/v1/endpoints/controls/crud/list.py",
            "backend/app/api/v1/endpoints/kris/crud/list.py",
            "backend/app/api/v1/endpoints/issues/crud/list.py",
            "backend/app/api/v1/endpoints/vendors/crud.py",
        )
    )
    for leaked_detail in (
        "_load_risk_sql_groups",
        "_risk_listing_group_value_filter",
        "_load_control_sql_groups",
        "_control_listing_group_filter",
        "_load_kri_sql_groups",
        "_kri_listing_group_filter",
        "_load_issue_sql_groups",
        "_issue_listing_group_filter",
        "_load_vendor_sql_groups",
        "_vendor_listing_group_value_filter",
    ):
        assert leaked_detail not in route_sources


def test_register_listing_entity_modules_use_public_plan_builder() -> None:
    from app.services._register_listings import lifecycle

    assert hasattr(lifecycle, "build_register_listing_plan")
    assert "_plan_register_listing" not in _defined_function_names(
        "backend/app/services/_register_listings/lifecycle.py"
    )

    for planner in _declared_listing_planners():
        relative_path = _operation_path(planner)
        source = _source(relative_path)
        assert "_plan_register_listing" not in source
        assert "build_register_listing_plan(" in source


def test_report_exporters_use_reporting_export_definitions() -> None:
    from app.services._reporting.exports import lifecycle
    from app.services._reporting.exports.pipeline import ExportPipelineDefinition

    assert hasattr(lifecycle, "ReportExportDefinition")
    assert "ReportExportDefinition" in _defined_class_names("backend/app/services/_reporting/exports/lifecycle.py")
    assert lifecycle.ReportExportDefinition is not ExportPipelineDefinition

    exporter_source = "\n".join(
        _source(path)
        for path in (
            "backend/app/services/_reporting/exports/risks.py",
            "backend/app/services/_reporting/exports/controls.py",
            "backend/app/services/_reporting/exports/kris.py",
            "backend/app/services/_reporting/exports/issues.py",
            "backend/app/services/_reporting/exports/vendors.py",
        )
    )

    assert "ReportExportDefinition(" in exporter_source
    assert "render_report_export_definition(" in exporter_source
    assert "ExportPipelineDefinition(" not in exporter_source


def test_report_export_routes_use_service_export_definitions() -> None:
    for relative_path, exporter in (
        ("backend/app/services/_reporting/exports/risks.py", "_export_risks"),
        ("backend/app/services/_reporting/exports/controls.py", "_export_controls"),
        ("backend/app/services/_reporting/exports/kris.py", "_export_kris"),
        ("backend/app/services/_reporting/exports/vendors.py", "_export_vendors"),
        ("backend/app/services/_reporting/exports/issues.py", "_export_issues"),
    ):
        assert exporter in _defined_function_names(relative_path)
        source = _source(relative_path)
        assert "ReportExportDefinition(" in source
        assert "render_report_export_definition(" in source

    endpoint_source = _source("backend/app/api/v1/endpoints/reports/unified_exports/routes.py")
    for leaked_export_detail in (
        "_fetch_risks_for_export",
        "_filter_rows_by_final_scope",
        "_risk_to_row",
        "ReportExportDefinition(",
    ):
        assert leaked_export_detail not in endpoint_source


def test_monitoring_export_rows_are_owned_by_monitoring_status_module() -> None:
    from app.services import _reporting

    for resource, name in (("controls", "apply_control_monitoring_rows"), ("kris", "apply_kri_monitoring_rows")):
        canonical = _declared_read_model_implementation("app.services._monitoring_status", name)
        builder = _reporting.get_export_builder(resource)
        assert builder.__globals__[name] is canonical
        # Reporting delegates facts/time to monitoring; it must not own duplicate derivation.
        tree = ast.parse(inspect.getsource(inspect.getmodule(builder)))
        forbidden = {
            "derive_control_monitoring_snapshot",
            "derive_kri_monitoring_snapshot",
            "ControlMonitoringFacts",
            "KRIMonitoringFacts",
            "_datetime_or_none",
            "_date_or_none",
            "_str_or_none",
            "_int_value",
            "_float_value",
        }
        assert not (
            {
                node.name
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            }
            & forbidden
        )
        assert not ({node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} & forbidden)


def test_dashboard_routes_use_metric_composition_module() -> None:
    from app.api.v1.endpoints.dashboard import committee, quarterly, summary

    for module, name in (
        (summary, "build_dashboard_summary_metrics"),
        (quarterly, "build_available_periods"),
        (committee, "build_committee_summary_metrics"),
    ):
        assert getattr(module, name) is _declared_read_model_implementation("app.services._dashboard_metrics", name)

    # These are policy-ownership bans, independent of implementation file placement.
    assert "select(func.count(Control.id))" not in inspect.getsource(summary)
    assert "QuarterlyMetricSnapshot" not in inspect.getsource(quarterly)


def test_dashboard_issue_metric_routes_delegate_to_metric_module() -> None:
    from app.api.v1.endpoints.dashboard import issues_metrics

    for name in ("build_issue_summary_metrics", "build_issue_aging_metrics", "build_issue_severity_metrics"):
        assert getattr(issues_metrics, name) is _declared_read_model_implementation(
            "app.services._dashboard_metrics", name
        )

    route_source = inspect.getsource(issues_metrics)
    for route_owned_metric_detail in (
        "select(Issue)",
        "get_issue_scope_clause",
        "issue_has_active_approved_exception",
        "def _load_scoped_issues",
        "def _open_unsuppressed_issues",
        "def _issue_age_days",
    ):
        assert route_owned_metric_detail not in route_source


def test_risk_report_criteria_share_sql_owner_after_replay_and_scope():
    listing = _source("backend/app/services/_register_listings/risks.py")
    predicates = _source("backend/app/services/risk_row_criteria.py")
    replay = _source("backend/app/services/_reporting/exports/risk_rows.py")
    report = _source("backend/app/services/_reporting/exports/risks.py")
    assert "risk_row_predicates(Risk, row_criteria)" in listing
    assert "risk_row_predicates(facts.c, criteria)" in replay
    assert 'RISK_SEARCH_FIELDS = ("risk_id_code", "name", "description", "process")' in predicates
    assert ".ilike(pattern)" in predicates
    assert "archived_clause(archive_source" in predicates
    assert "_filter_rows_by_risk_criteria" not in _source("backend/app/services/_reporting/exports/filters.py")
    stages = report[report.index("        stages=(") : report.index("        row_values=")]
    assert (
        stages.index("apply_as_of_snapshot")
        < stages.index("apply_final_scope")
        < stages.index("filter_replayed_risk_rows")
    )
    assert "ReportExportDefinition(" in report
    assert "_fetch_risks_for_export(db" in report
    assert "from app.models" not in replay
    assert "literal(row.get(field)" in replay


def test_dashboard_cell_filter_reuses_configured_range_owner():
    from app.api.v1.endpoints.dashboard import risks
    from app.core.permissions import risk_visibility_clause
    from app.services import risk_levels

    for name in ("load_risk_distribution", "load_risks_by_cell"):
        canonical = _declared_read_model_implementation("app.services._dashboard_metrics", name)
        assert getattr(risks, name) is canonical
        assert canonical.__globals__["get_configured_risk_level_ranges"] is risk_levels.get_configured_risk_level_ranges
        assert (
            canonical.__globals__["build_risk_level_condition_from_ranges"]
            is risk_levels.build_risk_level_condition_from_ranges
        )
        assert canonical.__globals__["risk_visibility_clause"] is risk_visibility_clause
