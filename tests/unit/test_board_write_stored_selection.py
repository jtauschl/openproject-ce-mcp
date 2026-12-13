"""A board write is refused when the selection the server would store uses a hidden field.

The board is a saved query: `execute_query` refuses a stored selection that filters, sorts or groups by a hidden field
(`stored_query_policy`), and a write must not store what the run refuses. The service judges the definition the form
echoes: the server's own additions and, on an update, the merge with what is stored are in it. The shape of a real echo
is pinned by `test_app_httpx_board_api.py`; the fakes here are the service's port.
"""

from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings
from test_app_board_service import PLAIN_DEFINITION, _FakeBoardApi, _record, _service
from test_app_query_execution_service import _FakeQueryExecutionApi
from test_app_query_execution_service import _service as _execution_service

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies import stored_query_policy
from openproject_ce_mcp.app.stored_query import LinkValue, StoredFilter, StoredQuery, StoredSort, UnidentifiedValue

BY_ASSIGNEE = dataclasses.replace(PLAIN_DEFINITION, filters=(StoredFilter("assignee", "*"),))
ASSIGNEE_HIDDEN = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("assignee",)})
ASSIGNEE_MESSAGE = (
    "OpenProject work package field 'assignee' is hidden by OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS "
    "and cannot be used by the saved query (filter 'assignee')."
)


def _api(*, stored: StoredQuery | None = PLAIN_DEFINITION, echo: StoredQuery | None = PLAIN_DEFINITION):
    api = _FakeBoardApi(records=[_record(board_id=1, definition=stored)])
    api.form_definition = echo
    return api


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_create_with_a_filter_on_a_hidden_field_is_refused_in_preview_and_confirm(confirm: bool) -> None:
    api = _api(echo=BY_ASSIGNEE)
    service = _service(api, settings=ASSIGNEE_HIDDEN)

    with pytest.raises(InvalidInputError) as refusal:
        await service.create(name="Board", project="demo", confirm=confirm)

    assert str(refusal.value) == ASSIGNEE_MESSAGE
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_the_same_create_is_accepted_while_the_field_is_visible() -> None:
    api = _api(echo=BY_ASSIGNEE)
    other_hidden = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("description",)})

    for settings in (make_settings(), other_hidden):
        result = await _service(api, settings=settings).create(name="Board", project="demo", confirm=True)
        assert result.state == "confirmed"
    assert len(api.commit_create_calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("hidden", "default_filter"),
    [
        ({"work_package": ("status",)}, StoredFilter("status", "o")),
        ({"status": ("is_closed",)}, StoredFilter("status", "o")),
    ],
)
async def test_a_create_without_filters_is_refused_when_the_server_default_selects_by_a_hidden_field(
    hidden: dict, default_filter: StoredFilter
) -> None:
    echo = dataclasses.replace(PLAIN_DEFINITION, filters=(default_filter,), sort_by=(StoredSort("id", "asc"),))
    api = _api(echo=echo)
    service = _service(api, settings=dataclasses.replace(make_settings(), hidden_fields=hidden))

    with pytest.raises(InvalidInputError, match="cannot be used by the saved query"):
        await service.create(name="Board", project="demo")
    assert api.create_form_calls[0].get("filters") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("echo", "subject"),
    [
        (dataclasses.replace(PLAIN_DEFINITION, sort_by=(StoredSort("assignee", "asc"),)), "sort 'assignee'"),
        (dataclasses.replace(PLAIN_DEFINITION, group_by="assignee"), "group 'assignee'"),
    ],
)
async def test_a_sort_or_group_by_on_a_hidden_field_is_refused(echo: StoredQuery, subject: str) -> None:
    service = _service(_api(echo=echo), settings=ASSIGNEE_HIDDEN)

    with pytest.raises(InvalidInputError, match=rf"saved query \({subject}\)"):
        await service.create(name="Board", project="demo")


@pytest.mark.asyncio
async def test_an_update_that_leaves_the_stored_selection_is_not_judged_again() -> None:
    api = _api(stored=BY_ASSIGNEE, echo=BY_ASSIGNEE)
    service = _service(api, settings=ASSIGNEE_HIDDEN)

    result = await service.update(board_id=1, name="Renamed", confirm=True)

    assert result.state == "confirmed"
    assert api.commit_update_calls == [(1, {"name": "Renamed"})]


@pytest.mark.asyncio
async def test_an_update_that_changes_only_a_filter_value_of_a_hidden_field_is_refused() -> None:
    stored = dataclasses.replace(BY_ASSIGNEE, filters=(StoredFilter("assignee", "=", (LinkValue("/api/v3/users/5"),)),))
    api = _api(stored=stored)
    api.update_form_follows_stored = False
    api.form_definition = dataclasses.replace(
        stored, filters=(StoredFilter("assignee", "=", (LinkValue("/api/v3/users/7"),)),)
    )

    with pytest.raises(InvalidInputError) as refusal:
        await _service(api, settings=ASSIGNEE_HIDDEN).update(board_id=1, filters=[{"_links": {}}], confirm=True)

    assert str(refusal.value) == ASSIGNEE_MESSAGE
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_an_update_that_binds_the_board_to_another_project_is_refused_while_the_project_is_hidden() -> None:
    stored = dataclasses.replace(PLAIN_DEFINITION, project_href="/api/v3/projects/6")
    api = _api(stored=stored)
    api.update_form_follows_stored = False
    api.form_definition = dataclasses.replace(stored, project_href="/api/v3/projects/9")
    project_hidden = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("project",)})

    with pytest.raises(InvalidInputError, match="cannot be used by the saved query"):
        await _service(api, settings=project_hidden).update(board_id=1, project="other", confirm=True)
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_an_update_that_stores_a_selection_by_a_hidden_field_is_refused() -> None:
    api = _api(stored=PLAIN_DEFINITION)
    api.update_form_follows_stored = False
    api.form_definition = BY_ASSIGNEE
    service = _service(api, settings=ASSIGNEE_HIDDEN)

    with pytest.raises(InvalidInputError) as refusal:
        await service.update(board_id=1, filters=[{"_links": {}}], confirm=True)

    assert str(refusal.value) == ASSIGNEE_MESSAGE
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_an_update_is_judged_on_the_merge_with_what_is_stored() -> None:
    bound = dataclasses.replace(PLAIN_DEFINITION, filters=(StoredFilter("project", "="),))
    api = _api(stored=bound)
    api.update_form_follows_stored = False
    api.form_definition = dataclasses.replace(bound, include_subprojects=True)
    hierarchy_hidden = dataclasses.replace(make_settings(), hidden_fields={"project": ("parent_id",)})

    with pytest.raises(InvalidInputError, match="it includes subprojects"):
        await _service(api, settings=hierarchy_hidden).update(board_id=1, include_subprojects=True)


@pytest.mark.asyncio
async def test_an_update_may_replace_a_stored_selection_by_a_hidden_field_with_a_plain_one() -> None:
    api = _api(stored=BY_ASSIGNEE)
    api.update_form_follows_stored = False
    api.form_definition = PLAIN_DEFINITION

    result = await _service(api, settings=ASSIGNEE_HIDDEN).update(board_id=1, filters=[], confirm=True)

    assert result.state == "confirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [PLAIN_DEFINITION, None])
async def test_an_echo_the_reader_could_not_read_is_refused_while_a_setting_is_active(
    stored: StoredQuery | None,
) -> None:
    for action in ("create", "update"):
        api = _api(stored=stored, echo=None)
        api.update_form_follows_stored = False
        service = _service(api, settings=ASSIGNEE_HIDDEN)
        call = (
            service.create(name="Board", project="demo")
            if action == "create"
            else service.update(board_id=1, name="Renamed")
        )
        with pytest.raises(InvalidInputError, match="could not be read"):
            await call
        plain = _service(api, settings=make_settings())
        if action == "create":
            assert (await plain.create(name="Board", project="demo")).state == "preview"
        else:
            assert (await plain.update(board_id=1, name="Renamed")).state == "preview"


@pytest.mark.asyncio
async def test_a_rejected_form_with_a_hidden_selection_is_refused_not_echoed() -> None:
    api = _api(echo=BY_ASSIGNEE)
    api.validation_errors = {"name": "Name can't be blank."}

    with pytest.raises(InvalidInputError):
        await _service(api, settings=ASSIGNEE_HIDDEN).create(name="Board", project="demo")


def _owner_pairs() -> list[tuple[str, tuple[str, str]]]:
    return sorted((key, owner) for key, owners in stored_query_policy.STORED_FILTER_OWNERS.items() for owner in owners)


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "owner"), _owner_pairs())
async def test_a_board_create_and_execute_query_agree_for_every_filter_and_owner(
    key: str, owner: tuple[str, str]
) -> None:
    """The oracle is the run of a saved query, not the owner table: whatever `execute_query` does with a query whose
    stored definition has this filter while this owner is hidden, the board write does the same with that echo."""
    definition = dataclasses.replace(PLAIN_DEFINITION, filters=(StoredFilter(key, "="),))
    settings = dataclasses.replace(make_settings(), hidden_fields={owner[0]: (owner[1],)})

    class _Api(_FakeQueryExecutionApi):
        async def execute(self, query_id: int, *, offset: int, page_size: int):
            return dataclasses.replace(
                await super().execute(query_id, offset=offset, page_size=page_size), definition=definition
            )

    with pytest.raises(InvalidInputError) as run_refusal:
        await _execution_service(api=_Api([[]]), settings=settings).execute(7, offset=1, limit=20)
    with pytest.raises(InvalidInputError) as write_refusal:
        await _service(_api(echo=definition), settings=settings).create(name="Board", project="demo")

    assert str(write_refusal.value) == str(run_refusal.value)


# --- a change of one part of the selection is judged on its own; an unchanged selection is not ----------------------
#
# Each case changes exactly one member of the stored definition, and the part it changes to is the hidden one. The
# paired case stores that part already and changes nothing: the same settings, no refusal.


def _stored_with(**changes) -> StoredQuery:
    return dataclasses.replace(PLAIN_DEFINITION, **changes)


ONE_PART_CASES = {
    "the direction of a sort": (
        _stored_with(sort_by=(StoredSort("assignee", "asc"),)),
        _stored_with(sort_by=(StoredSort("assignee", "desc"),)),
        ASSIGNEE_HIDDEN,
        "sort 'assignee'",
    ),
    "the column of a sort": (
        _stored_with(sort_by=(StoredSort("status", "asc"),)),
        _stored_with(sort_by=(StoredSort("assignee", "asc"),)),
        ASSIGNEE_HIDDEN,
        "sort 'assignee'",
    ),
    "the group-by": (
        _stored_with(group_by="status"),
        _stored_with(group_by="assignee"),
        ASSIGNEE_HIDDEN,
        "group 'assignee'",
    ),
    "the operator of a filter": (
        _stored_with(filters=(StoredFilter("status", "="),)),
        _stored_with(filters=(StoredFilter("status", "o"),)),
        dataclasses.replace(make_settings(), hidden_fields={"status": ("is_closed",)}),
        "filter 'status'",
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("part", ONE_PART_CASES)
async def test_an_update_that_changes_only_one_part_to_a_hidden_one_is_refused(part: str) -> None:
    stored, changed, settings, subject = ONE_PART_CASES[part]
    api = _api(stored=stored)
    api.update_form_follows_stored = False
    api.form_definition = changed

    with pytest.raises(InvalidInputError, match=rf"saved query \({subject}\)"):
        await _service(api, settings=settings).update(board_id=1, name="Renamed", confirm=True)
    assert api.commit_update_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("part", ONE_PART_CASES)
async def test_an_update_that_leaves_that_part_as_stored_is_not_judged(part: str) -> None:
    _, stored, settings, _ = ONE_PART_CASES[part]
    api = _api(stored=stored, echo=dataclasses.replace(stored))

    result = await _service(api, settings=settings).update(board_id=1, name="Renamed", confirm=True)

    assert result.state == "confirmed"


@pytest.mark.asyncio
async def test_a_stored_value_without_an_identity_is_never_unchanged_so_the_update_is_judged() -> None:
    """A deleted user renders no href; two such values of one title may be two users, so no two reads are equal."""
    unidentified = StoredFilter("assignee", "=", (UnidentifiedValue("Deleted user"),))
    linked = StoredFilter("assignee", "=", (LinkValue("/api/v3/users/5"),))
    judged = _api(stored=dataclasses.replace(BY_ASSIGNEE, filters=(unidentified,)))
    judged.update_form_follows_stored = False
    judged.form_definition = dataclasses.replace(
        BY_ASSIGNEE, filters=(StoredFilter("assignee", "=", (UnidentifiedValue("Deleted user"),)),)
    )
    kept = _api(stored=dataclasses.replace(BY_ASSIGNEE, filters=(linked,)))
    kept.update_form_follows_stored = False
    kept.form_definition = dataclasses.replace(
        BY_ASSIGNEE, filters=(StoredFilter("assignee", "=", (LinkValue("/api/v3/users/5"),)),)
    )

    with pytest.raises(InvalidInputError) as refusal:
        await _service(judged, settings=ASSIGNEE_HIDDEN).update(board_id=1, name="Renamed", confirm=True)
    result = await _service(kept, settings=ASSIGNEE_HIDDEN).update(board_id=1, name="Renamed", confirm=True)

    assert str(refusal.value) == ASSIGNEE_MESSAGE
    assert result.state == "confirmed"
