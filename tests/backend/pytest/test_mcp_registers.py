"""Public web/MCP parity across ICT ownership, relationships and governed changes."""

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models import ApprovalRequest, Asset, Process, Role, Threat, User, Vendor
from app.models.user import AccessScope
from tests.backend.pytest import mcp_support
from tests.backend.pytest.test_mcp_business import action, apply_once
from tests.backend.pytest.test_mcp_plans import execute, prepare
from tests.backend.pytest.test_mcp_reads import read

deployment = mcp_support.deployment
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def cro(db_session, deployment, test_user_cro):
    await deployment.approve(db_session)
    return mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_cro))


@pytest_asyncio.fixture
async def ciso(db_session):
    role = Role(name="ciso", display_name="Chief Information Security Officer")
    db_session.add(role)
    await db_session.flush()
    user = User(
        name="Synthetic steward",
        email="steward@example.invalid",
        role_id=role.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(user)
    await db_session.commit()
    return user


def body(kind, owner, ciso=None, **extra):
    if kind == "threat":
        return {"name": "Supply interruption", "threat_steward_user_id": ciso.id, **extra}
    if kind == "vendor":
        return {
            "name": "Synthetic provider",
            "process": "Operations",
            "outsourcing_owner_user_id": owner.id,
            "department_id": owner.department_id,
            **extra,
        }
    if kind == "process":
        return {
            "l0_area": "Provoz a služby klientům",
            "l1_process": "Správa pojistných smluv",
            "process_owner_user_id": owner.id,
            "owning_department_id": owner.department_id,
            **extra,
        }
    assert kind == "asset"
    return {
        "name": "Synthetic core",
        "business_owner_user_id": owner.id,
        "ict_owner_user_id": owner.id,
        "owning_department_id": owner.department_id,
        **extra,
    }


ENTITIES = {
    "asset": ("assets", Asset),
    "process": ("processes", Process),
    "vendor": ("vendors", Vendor),
    "threat": ("threats", Threat),
}


async def create(client, auth, kind, ciso=None, **extra):
    response = await client.post(
        "/api/v1/" + ENTITIES[kind][0], headers=auth.headers, json=body(kind, auth.user, ciso, **extra)
    )
    assert response.status_code == 201, (kind, response.status_code)
    return response.json()


@pytest.mark.parametrize("kind", list(ENTITIES))
async def test_registered_authorized_lifecycle(client_factory, deployment, cro, ciso, db_session, kind):
    module, model = ENTITIES[kind]
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        create_step = action(f"{module}.create_{kind}", body(kind, cro.user, ciso))
        plan = await prepare(client, cro, tokens, create_step)
        assert plan["state"] == "waiting"
        assert not await db_session.scalar(select(model))
        preview, receipt = await apply_once(client, cro, tokens, create_step)
        assert (ciso.name if kind == "threat" else cro.user.name) in str(preview["changes"])
        row = await db_session.scalar(select(model))
        key = {kind + "_id": row.id}
        assert receipt["citations"][0]["url"].endswith(f"/{module}/{row.id}")
        patch = {"notes": "Quality check"} if kind != "vendor" else {"name": "Revised provider"}
        for verb, values in [("update", patch), ("archive", None), ("restore", None)]:
            step = action(f"{module}.{verb}_{kind}", values, **key)
            await apply_once(client, cro, tokens, step, surface="chatgpt")
            await db_session.refresh(row)
            assert row.is_archived == (verb == "archive")
            web = await client.get(f"/api/v1/{module}/{row.id}", headers=cro.headers)
            assert web.status_code == 200
            for surface in ("chatgpt", "codex"):
                response = await read(client, cro, tokens, f"{module}.get_{kind}", key, surface=surface)
                assert response["structuredContent"]["evidence"] == web.json()
        assert not await db_session.scalar(select(ApprovalRequest))


async def scenarios(db):
    from app.models import ApprovalScenario

    for kind in ("asset", "process", "vendor"):
        db.add(
            ApprovalScenario(
                key=f"protected_{kind}_edit",
                display_name=f"Protected {kind}",
                description=f"Independent review of {kind}",
                requires_approval=True,
                approver_roles=["risk_manager", "cro"],
            )
        )
    await db.commit()


PROTECTED = {
    "process": {"cif_override": "yes"},
    "asset": {"preliminary_criticality": "critical"},
    "vendor": {"replaceability": "not_substitutable"},
}


@pytest.mark.parametrize("kind", list(PROTECTED))
@pytest.mark.parametrize("decision", ["approve", "reject", "cancel"])
async def test_protected_creation_has_only_a_proposal_until_a_separate_decision(
    client_factory, deployment, cro, db_session, test_user_risk_manager, kind, decision
):
    from tests.backend.pytest.test_mcp_plans import approval

    resolver = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_risk_manager))
    await scenarios(db_session)
    module, model = ENTITIES[kind]
    async with client_factory(settings=deployment.settings) as client:
        requester = await cro.link(client)
        reviewer = await resolver.link(client)
        step = action(f"{module}.create_{kind}", body(kind, cro.user, **PROTECTED[kind]))
        assert (await prepare(client, cro, requester, step))["state"] == "blocked"
        step["values"]["request_reason"] = "Protected creation for independent review"
        preview, receipt = await apply_once(client, cro, requester, step, outcome="pending")
        assert preview["proposal"]["mutation_kind"] == kind + ".create"
        assert preview["proposal"]["derived_impact"]
        assert not await db_session.scalar(select(model))
        request = await db_session.scalar(select(ApprovalRequest))
        assert request.resource_id is None and f"approvalId={request.id}" in receipt["citations"][0]["url"]
        official = await client.get("/api/v1/" + module, headers=cro.headers)
        assert official.json()["total"] == 0
        self_approval = approval("approve", request.id, resolution_notes="Own proposal")
        assert (await prepare(client, cro, requester, self_approval))["state"] == "blocked"
        auth, access = (cro, requester) if decision == "cancel" else (resolver, reviewer)
        notes = {} if decision == "cancel" else {"resolution_notes": "Independently reviewed"}
        outcome = {"approve": "approved", "cancel": "cancelled", "reject": "rejected"}[decision]
        await apply_once(
            client, auth, access, approval(decision, request.id, **notes), outcome=outcome, surface="chatgpt"
        )
        assert len(list(await db_session.scalars(select(model)))) == (1 if decision == "approve" else 0)


async def test_children_require_a_visible_vendor_and_the_correct_parent(client_factory, deployment, cro, db_session):
    from app.models import VendorContract, VendorSubOutsourcing

    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        first = await create(client, cro, "vendor")
        second = await create(client, cro, "vendor", name="Other provider")
        keys = {"vendor_id": first["id"]}
        create_contract = action("vendor_contracts.create_vendor_contract", {"contract_reference": "SYN-001"}, **keys)
        preview, _ = await apply_once(client, cro, tokens, create_contract)
        assert "SYN-001" in preview["target"]
        assert "tier" not in preview["changes"]
        assert preview["changes"]["contract_count"] == {"before": 0, "after": 1}
        contract = await db_session.scalar(select(VendorContract))
        create_sub = action(
            "vendor_sub_outsourcing.create_vendor_sub_outsourcing",
            {"contract_id": contract.id, "sub_provider_name": "Synthetic subprovider"},
            **keys,
        )
        preview, _ = await apply_once(client, cro, tokens, create_sub)
        assert preview["changes"]["contract_id"]["after"] == contract.contract_reference
        entry = await db_session.scalar(select(VendorSubOutsourcing))
        for kind, parameter, record, patch, endpoint in [
            ("vendor_sub_outsourcing", "entry_id", entry, {"note": "Independent assessment"}, "sub-outsourcing"),
            ("vendor_contract", "contract_id", contract, {"description": "Annual test"}, "contracts"),
        ]:
            module = "vendor_contracts" if kind == "vendor_contract" else kind
            name = f"{module}.list_{module}"
            params = {parameter: record.id}
            hidden = action(f"{module}.update_{kind}", patch, vendor_id=second["id"], **params)
            assert (await prepare(client, cro, tokens, hidden))["state"] == "blocked"
            for verb, values in [("update", patch), ("archive", None), ("restore", None)]:
                await apply_once(client, cro, tokens, action(f"{module}.{verb}_{kind}", values, **keys, **params))
                await db_session.refresh(record)
                assert record.is_archived == (verb == "archive")
                direct = await client.get(
                    f"/api/v1/vendors/{first['id']}/{endpoint}", headers=cro.headers, params={"include_archived": True}
                )
                listed = await read(client, cro, tokens, name, {**keys, "include_archived": True})
                assert listed["structuredContent"]["evidence"] == direct.json()


async def test_bidirectional_links_and_dependency_direction(
    client_factory, deployment, cro, ciso, db_session, seed_risk_types
):
    from tests.backend.pytest.factories import create_test_risk

    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        risk = await create_test_risk(db_session, owner_id=cro.user.id, department_id=cro.user.department_id)
        threat = await create(client, cro, "threat", ciso)
        vendor = await create(client, cro, "vendor")
        asset = await create(client, cro, "asset")
        support = await create(client, cro, "asset", name="Secondary asset")
        process = await create(client, cro, "process")
        for family, owner, other, values, listing in [
            (
                "assets",
                "asset",
                "asset",
                {"dependent_asset_id": asset["id"], "supporting_asset_id": support["id"]},
                "list_asset_asset_links_route",
            ),
            (
                "assets",
                "asset",
                "vendor",
                {"vendor_id": vendor["id"], "ict_service_code": "S02"},
                "list_asset_vendor_links_route",
            ),
            ("processes", "process", "vendor", {"vendor_id": vendor["id"]}, "list_process_vendor_links_route"),
            ("threats", "threat", "risk", {"risk_id": risk.id}, "list_threat_risk_links_route"),
            ("risks", "risk", "threat", {"threat_id": threat["id"]}, "list_risk_threat_links_route"),
        ]:
            identifier = {"asset": asset["id"], "process": process["id"], "threat": threat["id"], "risk": risk.id}[
                owner
            ]
            params = {owner + "_id": identifier}
            key = f"{owner}_{other}_link"
            step = action(f"{family}.create_{key}", values, **params)
            preview, _ = await apply_once(client, cro, tokens, step)
            if other == "asset":
                assert preview["changes"]["primary_is_dependent"]["after"] is True
                assert support["name"] in preview["changes"]["related_records"]["after"]
            result = await read(client, cro, tokens, f"{family}.{listing}", params)
            link = result["structuredContent"]["evidence"][0]
            await apply_once(client, cro, tokens, action(f"{family}.delete_{key}", link_id=link["id"], **params))
            assert (await read(client, cro, tokens, f"{family}.{listing}", params))["structuredContent"][
                "evidence"
            ] == []
        link = action("assets.create_asset_process_link", {"process_id": process["id"]}, asset_id=asset["id"])
        link_review, _ = await apply_once(client, cro, tokens, link)
        impact = link_review["changes"]["related_classification"]
        assert impact["before"][0]["linked_asset_count"] == 0
        assert impact["after"][0]["linked_asset_count"] == 1
        params = {"asset_id": asset["id"], "process_id": process["id"]}
        await apply_once(
            client, cro, tokens, action("assets.update_asset_process_link_route", {"is_primary": True}, **params)
        )
        await apply_once(client, cro, tokens, action("assets.delete_asset_process_link", **params))


async def test_personal_ownership_permits_only_one_active_vendor(
    client_factory, deployment, cro, db_session, test_user_platform_admin
):
    from tests.backend.pytest.factories import create_test_vendor

    owner = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_platform_admin))
    mine = await create_test_vendor(
        db_session, owner_id=owner.user.id, department_id=cro.user.department_id, name="My provider"
    )
    unrelated = await create_test_vendor(
        db_session, owner_id=cro.user.id, department_id=cro.user.department_id, name="Unrelated provider"
    )
    async with client_factory(settings=deployment.settings) as client:
        tokens = await owner.link(client)
        for surface in ("chatgpt", "codex"):
            listing = await read(client, owner, tokens, "vendors.list_vendors", surface=surface)
            assert [x["name"] for x in listing["structuredContent"]["evidence"]["items"]] == [mine.name]
            record = await read(client, owner, tokens, "vendors.get_vendor", {"vendor_id": mine.id}, surface=surface)
            assert record["structuredContent"]["evidence"]["derived"] is None
            for key, parameters in [
                ("vendor_contracts.list_vendor_contracts", {"vendor_id": mine.id}),
                ("vendor_sub_outsourcing.list_vendor_sub_outsourcing", {"vendor_id": mine.id}),
                ("vendor_links.list_vendor_linked_risks_route", {"vendor_id": mine.id}),
                ("vendors.get_vendor", {"vendor_id": unrelated.id}),
                ("users.lookup_vendor_owners", {}),
            ]:
                result = await read(client, owner, tokens, key, parameters, surface=surface)
                assert result["isError"] and "structuredContent" not in result, key
        for request in [
            action("vendors.archive_vendor", vendor_id=mine.id),
            action("vendors.update_vendor", {"outsourcing_owner_user_id": cro.user.id}, vendor_id=mine.id),
            action(
                "vendor_contracts.create_vendor_contract", {"contract_reference": "No authority"}, vendor_id=mine.id
            ),
        ]:
            assert (await prepare(client, owner, tokens, request))["state"] == "blocked"
        await apply_once(
            client, owner, tokens, action("vendors.update_vendor", {"name": "Edited name"}, vendor_id=mine.id)
        )
        await db_session.refresh(mine)
        assert mine.name == "Edited name" and mine.outsourcing_owner_user_id == owner.user.id


async def test_link_vendor_to_risk_indicator_and_control(client_factory, cro, deployment, db_session, seed_risk_types):
    from tests.backend.pytest.factories import create_test_control, create_test_kri, create_test_risk

    keys = {"department_id": cro.user.department_id, "owner_id": cro.user.id}
    risk = await create_test_risk(db_session, **keys)
    control = await create_test_control(db_session, **keys)
    metric = await create_test_kri(db_session, risk_id=risk.id)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        vendor = await create(client, cro, "vendor")
        params = {"vendor_id": vendor["id"]}
        rows = [("risk", risk.id), ("kri", metric.id), ("control", control.id)]
        for kind, key in rows:
            step = action(f"vendor_links.link_vendor_to_{kind}", {kind + "_id": key}, **params)
            await apply_once(client, cro, tokens, step)
            listed = await read(client, cro, tokens, f"vendor_links.list_vendor_linked_{kind}s_route", params)
            assert len(listed["structuredContent"]["evidence"]) == 1
        for kind, key in reversed(rows):
            step = action(f"vendor_links.unlink_vendor_from_{kind}", **{kind + "_id": key}, **params)
            await apply_once(client, cro, tokens, step)
            listed = await read(client, cro, tokens, f"vendor_links.list_vendor_linked_{kind}s_route", params)
            assert listed["structuredContent"]["evidence"] == []


async def test_accountability_assignment_requires_a_still_eligible_person(
    client_factory, deployment, cro, db_session, test_user_employee, test_user_risk_manager
):
    person = test_user_employee
    from app.models import ApprovalScenario

    await scenarios(db_session)
    db_session.add(
        ApprovalScenario(
            key="accountability_reassignment",
            display_name="Reassign",
            description="Responsibility",
            requires_approval=True,
            approver_roles=["risk_manager", "cro"],
        )
    )
    await db_session.commit()
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        asset = await create(client, cro, "asset")
        params = {"asset_id": asset["id"]}
        step = action(
            "assets.update_asset", {"ict_owner_user_id": person.id, "request_reason": "Responsibility change"}, **params
        )
        plan = await prepare(client, cro, tokens, step)
        assert plan["state"] == "waiting"
        pair = plan["steps"][0]["changes"]["ict_owner_user_id"]
        assert pair == {"before": cro.user.name, "after": person.name}
        person.is_active = False
        await db_session.commit()
        status = await execute(client, cro, tokens, plan, confirmed=True)
        assert status["structuredContent"]["state"] == "stale"
        assert (await db_session.get(Asset, asset["id"])).ict_owner_user_id == cro.user.id
        assert not await db_session.scalar(select(ApprovalRequest))
        for values in (
            {"ict_owner_user_id": person.id},
            {"derived": {"h_rank": 4}},
            {"resulting_criticality": "critical"},
        ):
            forbidden = action("assets.update_asset", values, **params)
            assert (await prepare(client, cro, tokens, forbidden))["state"] == "blocked"


@pytest.mark.parametrize("surface", ["chatgpt", "codex"])
async def test_ict_reference_and_visible_findings_match_web_without_changing_the_source(
    client_factory, deployment, cro, surface
):
    from app.integrations.mcp.catalog import operations

    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        await create(client, cro, "vendor")
        values = {"list_name": "StavAktiva", "map_name": "MapSubst", "check_id": "DQ-01"}
        for op in (item for item in operations() if item.ticket == "382"):
            params = {name: value for name, value in values.items() if "{" + name + "}" in op.path}
            query = {}
            if op.action == "get_roi_translation":
                query = {"value": "Nenahraditelný"}
            if op.action == "get_data_quality_violations":
                query = {"offset": 0, "limit": 1}
            web = await client.get("/api/v1" + op.path.format(**params), headers=cro.headers, params=query)
            assert web.status_code == 200, op.key
            response = await read(client, cro, tokens, op.key, {**params, **query}, surface=surface)
            assert not response["isError"], op.key
            assert response["structuredContent"]["evidence"] == web.json(), op.key
        for language in ("cs", "en"):
            response = await mcp_support.invoke(
                client,
                cro,
                tokens,
                name="riskhub_ict_register",
                surface=surface,
                arguments={
                    "action": "get_roi_translation",
                    "parameters": {"map_name": "MapSubst", "value": "Mimo číselník"},
                    "language": language,
                },
            )
            translation = response.json()["result"]["structuredContent"]["evidence"]
            assert translation == {
                "map": "MapSubst",
                "source": "Mimo číselník",
                "value": "Mimo číselník",
                "mapped": False,
            }
        missing = await read(
            client, cro, tokens, "ict_register.get_closed_list", {"list_name": "UnknownList"}, surface=surface
        )
        assert missing["isError"] and "structuredContent" not in missing


async def test_ict_quality_never_uses_global_oversight_counts_for_restricted_readers(
    client_factory, db_session, deployment, test_user_employee, cro
):
    auth = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_employee))
    async with client_factory(settings=deployment.settings) as client:
        process = await create(client, cro, "process")
        vendor = await create(client, cro, "vendor", name="Unrelated supplier", department_id=None)
        linked = await client.post(
            f"/api/v1/processes/{process['id']}/vendor-links", headers=cro.headers, json={"vendor_id": vendor["id"]}
        )
        assert linked.status_code == 201
        tokens = await auth.link(client)
        web = (await client.get("/api/v1/ict-register/dq", headers=auth.headers)).json()
        assert any(row["count"] > row["visible_count"] for row in web["checks"])
        data = (await read(client, auth, tokens, "ict_register.get_data_quality_checks"))["structuredContent"]
        assert "Visible rows only" in data["scope"]
        assert "Unrelated supplier" not in str(data)
        checks = data["evidence"]["checks"]
        assert all(row["count"] == row["visible_count"] for row in checks)
        assert all(row["status"] == "OK" for row in checks if not row["count"])
        assert data["evidence"]["finding_count"] == sum(row["count"] > 0 for row in checks)


@pytest.mark.parametrize("kind", ["relationship", "contract", "reassignment"])
async def test_protected_graph_and_child_actions_only_apply_after_independent_resolution(
    client_factory, deployment, cro, db_session, test_user_risk_manager, test_user_employee, kind
):
    from app.models import ApprovalScenario, ProcessAssetLink, VendorContract
    from tests.backend.pytest.test_mcp_plans import approval

    resolver = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_risk_manager))
    async with client_factory(settings=deployment.settings) as client:
        requester = await cro.link(client)
        reviewer = await resolver.link(client)
        await scenarios(db_session)
        rules = list(await db_session.scalars(select(ApprovalScenario)))
        for rule in rules:
            rule.requires_approval = False
        await db_session.commit()
        params = {"request_reason": "Independent review of affected systems"}
        if kind == "relationship":
            asset = await create(client, cro, "asset", **PROTECTED["asset"])
            process = await create(client, cro, "process", **PROTECTED["process"])
            params.update(process_id=process["id"], is_primary=True, significance="Kritická podpora procesu")
            step = action("assets.create_asset_process_link", params, asset_id=asset["id"])
        elif kind == "contract":
            vendor = await create(client, cro, "vendor", **PROTECTED["vendor"])
            params.update(contract_reference="Test agreement")
            step = action("vendor_contracts.create_vendor_contract", params, vendor_id=vendor["id"])
        else:
            asset = await create(client, cro, "asset")
            db_session.add(
                ApprovalScenario(
                    key="accountability_reassignment",
                    display_name="Reassign",
                    description="Responsibility",
                    requires_approval=True,
                    approver_roles=["risk_manager", "cro"],
                )
            )
            params.update(ict_owner_user_id=test_user_employee.id)
            step = action("assets.update_asset", params, asset_id=asset["id"])
        for rule in rules:
            rule.requires_approval = True
        await db_session.commit()
        preview, _ = await apply_once(client, cro, requester, step, outcome="pending")
        assert preview["proposal"]
        request = (await db_session.scalars(select(ApprovalRequest))).one()
        if kind == "relationship":
            assert not await db_session.scalar(select(ProcessAssetLink))
            assert set(preview["proposal"]["derived_impact"]) == {"assets", "processes"}
            assert (await prepare(client, cro, requester, step))["state"] == "blocked"
        elif kind == "contract":
            assert not await db_session.scalar(select(VendorContract))
        else:
            current = (await client.get(f"/api/v1/assets/{asset['id']}", headers=cro.headers)).json()
            assert current["ict_owner_user_id"] == cro.user.id
        verdict = approval("approve", request.id, resolution_notes="Verified proposal")
        await apply_once(client, resolver, reviewer, verdict, outcome="approved", surface="chatgpt")
        if kind == "relationship":
            link = (await db_session.scalars(select(ProcessAssetLink))).one()
            assert link.is_primary and link.process_id == process["id"] and link.asset_id == asset["id"]
        elif kind == "contract":
            contract = (await db_session.scalars(select(VendorContract))).one()
            assert contract.contract_reference == "Test agreement" and contract.vendor_id == vendor["id"]
        else:
            current = (await client.get(f"/api/v1/assets/{asset['id']}", headers=cro.headers)).json()
            assert current["ict_owner_user_id"] == test_user_employee.id


async def test_specific_child_restriction_also_blocks_approving_an_existing_web_proposal(
    client_factory, deployment, cro, db_session, test_user_risk_manager, test_user
):
    from app.models import ApprovalScenario, VendorContract
    from tests.backend.pytest.test_mcp_plans import approval
    from tests.backend.pytest.test_mcp_reads import ADMIN

    admin = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user))
    resolver = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_risk_manager))
    await scenarios(db_session)
    vendor_rule = await db_session.scalar(
        select(ApprovalScenario).where(ApprovalScenario.key == "protected_vendor_edit")
    )
    vendor_rule.requires_approval = False
    await db_session.commit()
    async with client_factory(settings=deployment.settings) as client:
        vendor = await create(client, cro, "vendor", **PROTECTED["vendor"])
        vendor_rule.requires_approval = True
        await db_session.commit()
        path = f"/api/v1/vendors/{vendor['id']}/contracts"
        result = await client.post(
            path, headers=cro.headers, json={"contract_reference": "Review me", "request_reason": "Customer review"}
        )
        assert result.status_code == 202
        verdict = approval("approve", result.json()["approval_id"], resolution_notes="Verified proposal")
        reviewer = await resolver.link(client)
        initial = await prepare(client, resolver, reviewer, verdict)
        assert initial["state"] == "waiting"
        revision = (await client.get(ADMIN + "/limits", headers=admin.headers)).json()["revision"]
        block = {"revision": revision, "blocked": ["vendor_contracts.create_vendor_contract"]}
        assert (await client.post(ADMIN + "/limits", json=block, headers=admin.headers)).status_code == 200
        assert (await prepare(client, resolver, reviewer, verdict))["state"] == "blocked"
        result = await execute(client, resolver, reviewer, initial, confirmed=True)
        assert result["isError"] or result["structuredContent"]["state"] == "stale"
        assert not await db_session.scalar(select(VendorContract))
