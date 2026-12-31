"""Branches, structural diff, rollback and environments."""

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowcore.core.errors import ConflictError
from flowcore.models import User, Workflow, Workspace, WorkspaceRole
from flowcore.modules.executions.router import get_dispatcher
from flowcore.modules.triggers.events import listeners
from flowcore.modules.triggers.service import runnable_version
from flowcore.modules.workflows import service
from flowcore.modules.workflows.models import WorkflowEnv
from flowcore.modules.workspaces.service import Access
from tests.engine import Sessions
from tests.factories import make_member, make_user, make_workflow, make_workspace
from tests.integration.conftest import wait_until_blocked
from tests.workflow_definitions import cyclic_definition, simple_definition

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


class Api:
    """Requests about one workflow, as its owner unless other headers are given."""

    def __init__(self, client: AsyncClient, url: str, headers: dict[str, str]) -> None:
        self.client, self.url, self.headers = client, url, headers

    async def __call__(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> Any:
        response = await self.client.request(
            method, self.url + path, json=body, headers=self.headers | (headers or {})
        )
        assert response.status_code == status, response.text
        if status == 204:
            return None
        payload = response.json()
        return payload["error"]["code"] if status >= 400 else payload["data"]

    async def save(self, value: int, branch: str = "main") -> Any:
        body = {"definition": simple_definition(value), "branch": branch}
        return await self("POST", "/versions", body, status=201)

    async def branch(self, name: str) -> Any:
        return (await self("POST", "/branches", {"name": name}, status=201))["head"]

    async def active_id(self) -> str:
        return str((await self("GET", ""))["active_version_id"])


@pytest.fixture
async def api(
    api_client: AsyncClient, workspace: Workspace, owner: User, auth_headers: AuthHeaders
) -> Api:
    """A workflow whose version 1 sets x to 1."""
    headers = auth_headers(owner)
    url = f"/api/v1/workspaces/{workspace.id}/workflows"
    created = await api_client.post(
        url, json={"name": "Orders", "definition": simple_definition(1)}, headers=headers
    )
    return Api(api_client, f"{url}/{created.json()['data']['id']}", headers)


# --- Branches --------------------------------------------------------------------------


async def test_a_branch_starts_as_a_copy_and_leaves_main_alone(api: Api) -> None:
    active = await api.active_id()

    first = await api.branch("dev")
    second = await api.save(2, "dev")

    assert (first["branch"], first["number"]) == ("dev", 1)
    assert first["parent_version_id"] == active
    assert first["message"] == "Branched from main #1"
    assert (second["number"], second["parent_version_id"]) == (2, first["id"])
    assert await api.active_id() == active
    branches = await api("GET", "/branches")
    assert [(b["name"], b["head"]["number"]) for b in branches] == [("main", 1), ("dev", 2)]
    history = await api("GET", "/versions?branch=dev")
    assert [v["number"] for v in history] == [2, 1]


async def test_main_is_listed_first(api: Api) -> None:
    await api.branch("zeta")
    await api.branch("alpha")

    assert [b["name"] for b in await api("GET", "/branches")] == ["main", "alpha", "zeta"]


async def test_a_branch_can_start_from_an_old_version(api: Api) -> None:
    old = await api.active_id()
    await api.save(2)

    body = {"name": "fix", "from_version_id": old}
    created = await api("POST", "/branches", body, status=201)

    assert created["head"]["parent_version_id"] == old
    version = await api("GET", f"/versions/{created['head']['id']}")
    assert version["definition"]["nodes"][1]["config"] == {"set": {"x": 1}}


async def test_branch_names_are_unique_and_simple(api: Api) -> None:
    await api.branch("dev")

    for taken in ("dev", "main"):
        code = await api("POST", "/branches", {"name": taken}, status=409)
        assert code == "workflow_branch.exists"
    for name in ("", "Dev", "a b", "a/b", "-a", "x" * 51):
        await api("POST", "/branches", {"name": name}, status=422)
    unknown = {"name": "new", "from_version_id": str(uuid.uuid4())}
    assert await api("POST", "/branches", unknown, status=404) == "workflow_version.not_found"


async def test_saving_checks_the_branch_the_definition_and_the_base(api: Api) -> None:
    first = await api.branch("dev")
    await api.save(2, "dev")
    body = {"definition": simple_definition(3), "branch": "dev", "base_version_id": first["id"]}

    assert await api("POST", "/versions", body, status=409) == "workflow.version_conflict"
    body = {"definition": simple_definition(3), "branch": "nope"}
    assert await api("POST", "/versions", body, status=404) == "workflow_branch.not_found"
    body = {"definition": cyclic_definition(), "branch": "dev"}
    assert await api("POST", "/versions", body, status=422) == "workflow.invalid_definition"


async def test_saving_the_same_definition_adds_no_version(api: Api) -> None:
    head = await api.branch("dev")

    same = await api(
        "POST", "/versions", {"definition": simple_definition(1), "branch": "dev"}, status=200
    )

    assert same["id"] == head["id"]


async def test_saving_on_main_activates_the_version(api: Api) -> None:
    saved = await api.save(2)

    assert await api.active_id() == saved["id"]


# --- Diff ------------------------------------------------------------------------------


async def test_diff_between_branches(api: Api) -> None:
    main = await api.active_id()
    await api.branch("dev")
    changed = simple_definition(2)
    changed["nodes"].append({"id": "end", "type": "data.transform", "config": {"remove": ["x"]}})
    changed["edges"].append({"from": "shape", "to": "end"})
    dev = await api("POST", "/versions", {"definition": changed, "branch": "dev"}, status=201)

    diff = await api("GET", f"/versions/{main}/diff/{dev['id']}")

    assert (diff["left"]["branch"], diff["right"]["branch"]) == ("main", "dev")
    shape, end = diff["nodes"]
    assert (shape["node_id"], shape["change"], shape["changed"]) == ("shape", "changed", ["config"])
    assert shape["before"]["config"] == {"set": {"x": 1}}
    assert shape["after"]["config"] == {"set": {"x": 2}}
    assert (end["node_id"], end["change"], end["before"]) == ("end", "added", None)
    assert diff["edges"] == [
        {
            "change": "added",
            "source": "shape",
            "source_port": "main",
            "target": "end",
            "target_port": "main",
        }
    ]
    assert diff["layout_changed"] is False
    path = f"/versions/{main}/diff/{uuid.uuid4()}"
    assert await api("GET", path, status=404) == "workflow_version.not_found"


# --- Rollback --------------------------------------------------------------------------


async def test_rollback_adds_a_version_and_keeps_the_history(api: Api) -> None:
    old = await api.active_id()
    newest = await api.save(2)

    restored = await api("POST", "/rollback", {"version_id": old}, status=201)

    assert (restored["number"], restored["parent_version_id"]) == (3, newest["id"])
    assert restored["message"] == "Restored from main #1"
    active = (await api("GET", ""))["active_version"]
    assert active["id"] == restored["id"]
    assert active["definition"]["nodes"][1]["config"] == {"set": {"x": 1}}
    assert [v["number"] for v in await api("GET", "/versions")] == [3, 2, 1]


async def test_rolling_back_to_what_is_active_changes_nothing(api: Api) -> None:
    active = await api.active_id()

    same = await api("POST", "/rollback", {"version_id": active}, status=200)

    assert same["id"] == active


async def test_a_branch_version_is_brought_to_main(api: Api) -> None:
    known = await api.active_id()
    await api.branch("dev")
    tested = await api.save(5, "dev")
    body = {"version_id": tested["id"], "message": "tested", "base_version_id": known}

    merged = await api("POST", "/rollback", body, status=201)

    assert (merged["branch"], merged["number"], merged["message"]) == ("main", 2, "tested")
    assert merged["checksum"] == tested["checksum"]
    # main has moved on, so what the caller compared with is no longer its newest version.
    assert await api("POST", "/rollback", body, status=409) == "workflow.version_conflict"


async def test_rollback_needs_an_existing_version_and_branch(api: Api) -> None:
    active = await api.active_id()

    unknown = {"version_id": str(uuid.uuid4())}
    assert await api("POST", "/rollback", unknown, status=404) == "workflow_version.not_found"
    body = {"version_id": active, "branch": "nope"}
    assert await api("POST", "/rollback", body, status=404) == "workflow_branch.not_found"


# --- Environments ----------------------------------------------------------------------


async def test_environments_are_assigned_moved_and_cleared(api: Api, owner: User) -> None:
    active = await api.active_id()
    empty = await api("GET", "/environments")
    assert [(e["env"], e["version"]) for e in empty] == [
        ("development", None),
        ("staging", None),
        ("production", None),
    ]

    await api("PUT", "/environments/staging", {"version_id": active})
    await api.branch("dev")
    tested = await api.save(2, "dev")
    moved = await api("PUT", "/environments/staging", {"version_id": tested["id"]})

    assert moved["version"]["id"] == tested["id"]
    assert moved["updated_by"] == str(owner.id)
    assert (await api("GET", "/environments"))[1] == moved
    await api("DELETE", "/environments/staging", status=204)
    await api("DELETE", "/environments/staging", status=204)
    assert await api("GET", "/environments") == empty


async def test_only_versions_of_the_workflow_and_known_environments(
    api: Api, session: AsyncSession, workspace: Workspace
) -> None:
    _, foreign = await make_workflow(session, workspace)

    body = {"version_id": str(foreign.id)}
    code = await api("PUT", "/environments/staging", body, status=404)
    assert code == "workflow_version.not_found"
    await api("PUT", "/environments/qa", {"version_id": await api.active_id()}, status=422)


@pytest.mark.parametrize(
    ("role", "staging", "production"),
    [
        (WorkspaceRole.ADMIN, 200, 200),
        (WorkspaceRole.EDITOR, 200, 403),
        (WorkspaceRole.APPROVER, 403, 403),
        (WorkspaceRole.VIEWER, 403, 403),
    ],
)
async def test_production_needs_an_admin(
    api: Api,
    session: AsyncSession,
    workspace: Workspace,
    auth_headers: AuthHeaders,
    role: WorkspaceRole,
    staging: int,
    production: int,
) -> None:
    member = auth_headers(await make_member(session, workspace, role))
    body = {"version_id": await api.active_id()}

    await api("PUT", "/environments/staging", body, status=staging, headers=member)
    await api("PUT", "/environments/production", body, status=production, headers=member)
    cleared = 204 if production == 200 else 403
    await api("DELETE", "/environments/production", status=cleared, headers=member)
    await api("GET", "/environments", headers=member)


# --- What runs -------------------------------------------------------------------------


class RecordingDispatcher:
    async def submit(self, execution_id: uuid.UUID) -> None:
        pass


async def test_a_run_chooses_its_version(api: Api, db_app: FastAPI) -> None:
    db_app.dependency_overrides[get_dispatcher] = RecordingDispatcher
    active = await api.active_id()
    await api.branch("dev")
    tested = await api.save(2, "dev")

    async def run(body: Any = None, status: int = 202, key: str | None = None) -> Any:
        headers = {"Idempotency-Key": key} if key else None
        return await api("POST", "/execute", body, status=status, headers=headers)

    assert await run({"env": "staging"}, 409) == "workflow_environment.not_assigned"
    await api("PUT", "/environments/staging", {"version_id": tested["id"]})
    assert (await run())["workflow_version_id"] == active
    assert (await run({"env": "staging"}))["workflow_version_id"] == tested["id"]
    assert (await run({"version_id": tested["id"]}))["workflow_version_id"] == tested["id"]
    await run({"env": "staging", "version_id": active}, 422)
    assert await run({"version_id": str(uuid.uuid4())}, 404) == "workflow_version.not_found"

    await run({"version_id": active}, key="k")
    await run({"version_id": active}, 200, key="k")
    assert await run({"version_id": tested["id"]}, 409, key="k") == "conflict.idempotency"


async def test_triggers_run_production_once_it_is_assigned(
    session: AsyncSession, workspace: Workspace, owner: User
) -> None:
    access = Access(workspace=workspace, role=WorkspaceRole.OWNER, user=owner)

    def listening(value: int) -> dict[str, Any]:
        definition = simple_definition(value)
        definition["nodes"][0] = {
            "id": "start",
            "type": "trigger.event",
            "config": {"event": "order.created"},
        }
        return definition

    workflow, first = await service.create_workflow(
        session, access, name="Orders", description="", definition=listening(1), message=""
    )

    async def live() -> list[uuid.UUID]:
        by_event = [v.id for v in await listeners(session, workspace.id, "order.created")]
        by_workflow = await runnable_version(session, workflow.id)
        assert by_event == ([by_workflow.id] if by_workflow else [])
        return by_event

    assert await live() == []  # not active yet
    await service.update_workflow(session, access, workflow.id, is_active=True)
    assert await live() == [first.id]

    production = WorkflowEnv.PRODUCTION
    await service.assign_environment(session, access, workflow.id, production, first.id)
    staging = WorkflowEnv.STAGING
    _, second = await service.update_workflow(session, access, workflow.id, definition=listening(2))
    assert second is not None
    await service.assign_environment(session, access, workflow.id, staging, second.id)
    assert await live() == [first.id]  # saving no longer changes what is live

    await service.assign_environment(session, access, workflow.id, production, second.id)
    assert await live() == [second.id]
    await service.assign_environment(session, access, workflow.id, production, first.id)
    await service.clear_environment(session, access, workflow.id, production)
    assert await live() == [second.id]
    await service.delete_workflow(session, access, workflow.id)
    assert await live() == []


# --- Concurrency -----------------------------------------------------------------------


async def test_the_same_branch_created_twice_at_once(
    committing_sessions: Sessions, engine: AsyncEngine
) -> None:
    async with committing_sessions() as setup, setup.begin():
        owner = await make_user(setup)
        workspace = await make_workspace(setup, owner=owner)
        workflow, _ = await make_workflow(setup, workspace, definition=simple_definition())
    access = Access(workspace=workspace, role=WorkspaceRole.OWNER, user=owner)

    async def create() -> str:
        async with committing_sessions() as session:
            head = await service.create_branch(
                session, access, workflow.id, name="dev", from_version_id=None
            )
            return head.branch

    async with committing_sessions() as blocker, blocker.begin():
        await blocker.get(Workflow, workflow.id, with_for_update=True)
        tasks = [asyncio.create_task(create()) for _ in range(2)]
        await wait_until_blocked(engine, 2)
    results = await asyncio.gather(*tasks, return_exceptions=True)

    assert [r for r in results if isinstance(r, str)] == ["dev"]
    [refused] = [r for r in results if isinstance(r, ConflictError)]
    assert refused.code == "workflow_branch.exists"
