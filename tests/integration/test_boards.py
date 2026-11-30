"""Integration tests for board CRUD operations."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from openproject_ce_mcp.client import InvalidInputError, OpenProjectClient, PermissionDeniedError

from .conftest import disposable_project_identifier

pytestmark = pytest.mark.integration


async def test_list_boards(client: OpenProjectClient, test_project: str, board_ids: list[int]) -> None:
    # Creates its own board rather than relying on another test's leftover --
    # test execution order within a file is incidental pytest behavior, not
    # a documented guarantee to depend on.
    name = f"[integration-test] list {uuid.uuid4().hex[:8]}"
    create_result = await client.board.create(name=name, project=test_project, public=False, confirm=True)
    assert create_result.ready, create_result.validation_errors
    board_ids.append(create_result.board_id)

    result = await client.board.list(project=test_project)
    assert result is not None
    assert result.count > 0
    assert any(b.name == name for b in result.results)


async def test_get_board(client: OpenProjectClient, test_project: str, board_ids: list[int]) -> None:
    name = f"[integration-test] get {uuid.uuid4().hex[:8]}"
    create_result = await client.board.create(name=name, project=test_project, public=False, confirm=True)
    assert create_result.ready, create_result.validation_errors
    board_id = create_result.board_id
    board_ids.append(board_id)

    board = await client.board.get(board_id)
    assert board.id == board_id
    assert board.name == name
    assert board.project  # project name (e.g. "TST Test"), not the identifier


async def test_create_get_update_delete_board(
    client: OpenProjectClient, test_project: str, board_ids: list[int]
) -> None:
    # Create
    result = await client.board.create(
        name="[integration-test] board",
        project=test_project,
        public=False,
        confirm=True,
    )
    assert result.ready, result.validation_errors
    board_id = result.board_id
    assert board_id is not None and board_id > 0
    board_ids.append(board_id)

    # Read
    board = await client.board.get(board_id)
    assert board.id == board_id
    assert board.project is not None

    # Update
    update_result = await client.board.update(
        board_id=board_id,
        public=True,
        confirm=True,
    )
    assert update_result.ready, update_result.validation_errors

    updated = await client.board.get(board_id)
    assert updated.public is True

    # Delete
    delete_result = await client.board.delete(board_id=board_id, confirm=True)
    assert delete_result.ready and delete_result.state == "confirmed"
    board_ids.remove(board_id)


async def test_board_sort_by_forms_apply(client: OpenProjectClient, test_project: str, board_ids: list[int]) -> None:
    """OpenProject drops a sortBy link that is not "<field>-<direction>"
    without an error, so the colon form must reach it translated. Comparing
    against the sort-by's own name keeps this independent of the user's locale."""
    created = await client.board.create(
        name=f"[integration-test] sort {uuid.uuid4().hex[:8]}",
        project=test_project,
        public=False,
        sort_by=["id:desc"],
        confirm=True,
    )
    assert created.ready, created.validation_errors
    board_id = created.board_id
    assert board_id is not None
    board_ids.append(board_id)

    expected = await client.query_metadata.get_sort_by("id:desc")
    assert (await client.board.get(board_id)).sort_by == [expected.name]

    cleared = await client.board.update(board_id=board_id, sort_by=[], confirm=True)
    assert cleared.ready, cleared.validation_errors
    assert (await client.board.get(board_id)).sort_by == []


async def test_update_board_denies_reparent_into_write_restricted_project(
    client: OpenProjectClient, test_project: str, project_refs: list[str]
) -> None:
    """Regression: update_board's own current-project check only proved the
    BOARD's existing project was write-allowed -- the reparent target (a
    DIFFERENT project, passed via `project=`) was resolved for href-building
    only, with no write-allowlist check of its own, letting a caller move a
    board into a project outside OPENPROJECT_WRITE_PROJECTS."""
    unrestricted_settings = dataclasses.replace(
        client.settings,
        read_projects=("*",),
        write_projects=("*",),
    )
    unrestricted_client = OpenProjectClient(unrestricted_settings)
    await unrestricted_client.initialize()

    target_identifier = disposable_project_identifier()
    create_project_result = await unrestricted_client.create_project(
        name=f"[integration-test] {target_identifier}", identifier=target_identifier, confirm=True
    )
    assert create_project_result.ready, create_project_result.validation_errors
    project_refs.append(target_identifier)

    create_board_result = await client.board.create(
        name=f"[integration-test] {uuid.uuid4().hex[:8]}", project=test_project, confirm=True
    )
    assert create_board_result.ready, create_board_result.validation_errors
    board_id = create_board_result.board_id
    assert board_id is not None

    try:
        with pytest.raises(PermissionDeniedError):
            await client.board.update(board_id=board_id, project=target_identifier, confirm=True)
    finally:
        await client.board.delete(board_id=board_id, confirm=True)


async def test_a_board_that_filters_by_a_hidden_field_is_refused_in_the_preview(
    client: OpenProjectClient, test_project: str
) -> None:
    """The form echo of the live instance, read by the adapter, is judged by the stored-query policy: a filter on a
    hidden `assignee` is refused before anything is saved, and the same preview is ready while the field is visible."""
    by_assignee = [
        {
            "_links": {
                "filter": {"href": "/api/v3/queries/filters/assignee"},
                "operator": {"href": "/api/v3/queries/operators/*"},
            },
            "values": [],
        }
    ]
    name = f"[integration-test] hidden filter {uuid.uuid4().hex[:8]}"
    visible = await client.board.create(name=name, project=test_project, filters=by_assignee, confirm=False)
    assert visible.ready, visible.validation_errors

    hidden_client = OpenProjectClient(
        dataclasses.replace(client.settings, hidden_fields={"work_package": ("assignee",)})
    )
    await hidden_client.initialize()
    with pytest.raises(InvalidInputError, match="cannot be used by the saved query"):
        await hidden_client.board.create(name=name, project=test_project, filters=by_assignee, confirm=False)


async def test_a_rename_of_a_board_stored_before_the_field_was_hidden_is_not_refused(
    client: OpenProjectClient, test_project: str, board_ids: list[int]
) -> None:
    """The stored definition and the form echo of a rename are read by the same reader from two different responses;
    this pins that they compare equal on the live instance, so the update skips the judgement, while a change of the
    selection is judged."""
    by_assignee = [
        {
            "_links": {
                "filter": {"href": "/api/v3/queries/filters/assignee"},
                "operator": {"href": "/api/v3/queries/operators/*"},
            },
            "values": [],
        }
    ]
    created = await client.board.create(
        name=f"[integration-test] stored before hiding {uuid.uuid4().hex[:8]}",
        project=test_project,
        public=False,
        filters=by_assignee,
        confirm=True,
    )
    assert created.ready, created.validation_errors
    board_ids.append(created.board_id)

    hidden_client = OpenProjectClient(
        dataclasses.replace(client.settings, hidden_fields={"work_package": ("assignee",)})
    )
    await hidden_client.initialize()

    renamed = await hidden_client.board.update(
        board_id=created.board_id, name="[integration-test] renamed", confirm=False
    )
    assert renamed.ready, renamed.validation_errors

    by_status = {
        "_links": {
            "filter": {"href": "/api/v3/queries/filters/status"},
            "operator": {"href": "/api/v3/queries/operators/o"},
        },
        "values": [],
    }
    with pytest.raises(InvalidInputError, match="cannot be used by the saved query"):
        await hidden_client.board.update(board_id=created.board_id, filters=[*by_assignee, by_status], confirm=False)
