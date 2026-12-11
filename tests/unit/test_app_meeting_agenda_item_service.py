from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings
from _work_package_target_helpers import resolved_record

from openproject_ce_mcp.app.errors import InvalidInputError, NotFoundError, PermissionDeniedError
from openproject_ce_mcp.app.ports.meeting_agenda_item_api import MeetingAgendaItemRecord
from openproject_ce_mcp.app.ports.meeting_api import MeetingRecord
from openproject_ce_mcp.app.ports.work_package_ref import ResolvedRecord
from openproject_ce_mcp.app.services.meeting_agenda_item_service import MeetingAgendaItemService
from openproject_ce_mcp.models import MeetingAgendaItemSummary, MeetingSummary


def _agenda_summary(item_id: int = 21, **extra) -> MeetingAgendaItemSummary:
    defaults = {
        "id": item_id,
        "title": "Discuss roadmap",
        "notes": None,
        "notes_truncated": False,
        "notes_length": None,
        "position": 1,
        "duration_in_minutes": 10,
        "item_type": "simple",
        "lock_version": 0,
        "meeting_id": 12,
        "author": "Alice",
        "presenter": None,
        "work_package_id": None,
        "meeting_section_id": None,
        "outcome_ids": [],
        "created_at": "2026-08-01T00:00:00Z",
        "updated_at": "2026-08-01T00:00:00Z",
    }
    defaults.update(extra)
    return MeetingAgendaItemSummary(**defaults)


def _meeting_summary(meeting_id: int = 12, **extra) -> MeetingSummary:
    defaults = {
        "id": meeting_id,
        "title": "Sprint Planning",
        "location": None,
        "lock_version": 0,
        "start_time": None,
        "end_time": None,
        "duration": None,
        "state": "open",
        "sharing": "invited",
        "template": False,
        "notify": True,
        "author": "Alice",
        "participants": [],
        "project_id": 6,
        "project": "Demo",
        "recurring_meeting_id": None,
        "created_at": "2026-08-01T00:00:00Z",
        "updated_at": "2026-08-01T00:00:00Z",
    }
    defaults.update(extra)
    return MeetingSummary(**defaults)


class _FakeMeetingApi:
    def __init__(self, project_link=None) -> None:
        self._project_link = project_link or {"href": "/api/v3/projects/6", "title": "Demo"}
        self.get_calls: list[int] = []

    async def get(self, meeting_id: int) -> MeetingRecord:
        self.get_calls.append(meeting_id)
        return MeetingRecord(summary=_meeting_summary(meeting_id), project_link=self._project_link)


class _FakeMeetingAgendaItemApi:
    def __init__(self, records: list[MeetingAgendaItemRecord] | None = None) -> None:
        self._records = records or [
            MeetingAgendaItemRecord(summary=_agenda_summary(), meeting_project_link={"href": "/api/v3/projects/6"})
        ]
        self.list_for_meeting_calls: list[int] = []
        self.list_for_work_package_calls: list[int] = []
        self.list_text_limit_calls: list[int | None] = []
        self.get_calls: list[int] = []
        self.create_calls: list[dict] = []
        self.update_calls: list[tuple[int, dict]] = []
        self.delete_calls: list[int] = []

    async def list_for_meeting(self, meeting_id: int, *, text_limit: int | None = None):
        self.list_for_meeting_calls.append(meeting_id)
        self.list_text_limit_calls.append(text_limit)
        return list(self._records)

    async def list_for_work_package(self, work_package_id: int, *, text_limit: int | None = None):
        self.list_for_work_package_calls.append(work_package_id)
        self.list_text_limit_calls.append(text_limit)
        return list(self._records)

    async def get(self, agenda_item_id: int) -> MeetingAgendaItemRecord:
        self.get_calls.append(agenda_item_id)
        return self._records[0]

    async def create(self, payload: dict) -> MeetingAgendaItemRecord:
        self.create_calls.append(payload)
        return self._records[0]

    async def update(self, agenda_item_id: int, payload: dict) -> MeetingAgendaItemRecord:
        self.update_calls.append((agenda_item_id, payload))
        return MeetingAgendaItemRecord(summary=dataclasses.replace(self._records[0].summary, title="Updated"))

    async def delete(self, agenda_item_id: int) -> None:
        self.delete_calls.append(agenda_item_id)


async def _resolve_work_package_record_ok(ref, *, write: bool = False) -> ResolvedRecord:
    return resolved_record(99)


def _service(
    *,
    api: _FakeMeetingAgendaItemApi | None = None,
    meeting_api: _FakeMeetingApi | None = None,
    settings=None,
    resolve_work_package_record=None,
) -> MeetingAgendaItemService:
    return MeetingAgendaItemService(
        api=api or _FakeMeetingAgendaItemApi(),
        meeting_api=meeting_api or _FakeMeetingApi(),
        settings=settings or make_settings(),
        project_id_to_identifier={6: "demo"},
        resolve_work_package_record=resolve_work_package_record or _resolve_work_package_record_ok,
        api_prefix="/api/v3/",
    )


# --- list_for_meeting -----------------------------------------------------


@pytest.mark.asyncio
async def test_list_for_meeting_returns_stamped_results() -> None:
    api = _FakeMeetingAgendaItemApi()
    meeting_api = _FakeMeetingApi()
    service = _service(api=api, meeting_api=meeting_api)

    result = await service.list_for_meeting(12)

    assert result.count == 1
    assert result.results[0].title == "Discuss roadmap"
    assert meeting_api.get_calls == [12]


@pytest.mark.asyncio
async def test_list_for_meeting_denies_read_when_parent_meeting_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    api = _FakeMeetingAgendaItemApi()
    meeting_api = _FakeMeetingApi()
    service = _service(api=api, meeting_api=meeting_api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.list_for_meeting(12)

    assert api.list_for_meeting_calls == []


@pytest.mark.asyncio
async def test_list_for_meeting_passes_text_limit_through_to_the_adapter() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    await service.list_for_meeting(12, text_limit=10)

    assert api.list_text_limit_calls == [10]


@pytest.mark.asyncio
async def test_list_for_meeting_omits_text_limit_by_default() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    await service.list_for_meeting(12)

    assert api.list_text_limit_calls == [None]


@pytest.mark.asyncio
async def test_list_for_meeting_applies_client_side_pagination() -> None:
    records = [MeetingAgendaItemRecord(summary=_agenda_summary(item_id=i)) for i in range(1, 6)]
    api = _FakeMeetingAgendaItemApi(records)
    service = _service(api=api)

    result = await service.list_for_meeting(12, offset=1, limit=2)

    assert [r.id for r in result.results] == [1, 2]
    assert result.truncated is True
    assert result.next_offset == 2


# --- list_for_work_package -------------------------------------------------


@pytest.mark.asyncio
async def test_list_for_work_package_resolves_work_package_id() -> None:
    api = _FakeMeetingAgendaItemApi()
    resolved: list[tuple] = []

    async def resolve(ref, *, write: bool = False):
        resolved.append((ref, write))
        return resolved_record(99)

    service = _service(api=api, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("99")

    assert result.count == 1
    assert resolved == [("99", False)]
    assert api.list_for_work_package_calls == [99]


@pytest.mark.asyncio
async def test_list_for_work_package_passes_text_limit_through_to_the_adapter() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    await service.list_for_work_package("99", text_limit=10)

    assert api.list_text_limit_calls == [10]


def _items(*pairs: tuple[int, int | None]) -> list[MeetingAgendaItemRecord]:
    """One record per (item id, project id of its embedded meeting; None = nothing embedded)."""
    return [
        MeetingAgendaItemRecord(
            summary=_agenda_summary(item_id),
            meeting_project_link=None if project_id is None else {"href": f"/api/v3/projects/{project_id}"},
        )
        for item_id, project_id in pairs
    ]


def _restricted_service(records, *, read=("demo",)):
    return MeetingAgendaItemService(
        api=_FakeMeetingAgendaItemApi(records),
        meeting_api=_FakeMeetingApi(),
        settings=dataclasses.replace(make_settings(), read_projects=read),
        project_id_to_identifier={6: "demo", 7: "secret"},
        resolve_work_package_record=_resolve_work_package_record_ok,
        api_prefix="/api/v3/",
    )


@pytest.mark.asyncio
async def test_list_for_work_package_drops_items_of_meetings_outside_the_read_scope() -> None:
    service = _restricted_service(_items((1, 6), (2, 7), (3, 6)))

    result = await service.list_for_work_package(99)

    assert [item.id for item in result.results] == [1, 3]
    assert (result.total, result.count) == (2, 2)


@pytest.mark.asyncio
async def test_list_for_work_package_returns_nothing_when_every_meeting_is_outside_the_read_scope() -> None:
    result = await _restricted_service(_items((1, 7))).list_for_work_package(99)

    assert result.results == []
    assert result.total == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [("demo",), ("*",)])
async def test_list_for_work_package_drops_an_item_whose_meeting_project_is_unknown(read) -> None:
    result = await _restricted_service(_items((1, None), (2, 6)), read=read).list_for_work_package(99)

    assert [item.id for item in result.results] == [2]


@pytest.mark.asyncio
async def test_list_for_work_package_under_every_project_admits_each_meeting_project() -> None:
    result = await _restricted_service(_items((1, 6), (2, 7)), read=("*",)).list_for_work_package(99)

    assert [item.id for item in result.results] == [1, 2]


@pytest.mark.asyncio
async def test_list_for_work_package_drops_items_of_a_meeting_with_an_undisclosed_project() -> None:
    records = [
        MeetingAgendaItemRecord(
            summary=_agenda_summary(1), meeting_project_link={"href": "urn:openproject-org:api:v3:undisclosed"}
        )
    ]

    assert (await _restricted_service(records).list_for_work_package(99)).results == []


@pytest.mark.asyncio
async def test_list_for_work_package_asks_for_no_meeting_beyond_the_embedded_one() -> None:
    meeting_api = _FakeMeetingApi()
    service = MeetingAgendaItemService(
        api=_FakeMeetingAgendaItemApi(_items((1, 6), (2, 7))),
        meeting_api=meeting_api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={6: "demo", 7: "secret"},
        resolve_work_package_record=_resolve_work_package_record_ok,
        api_prefix="/api/v3/",
    )

    await service.list_for_work_package(99)

    assert meeting_api.get_calls == []


# --- get -- fetch-then-check bypass regression ------------------------------


@pytest.mark.asyncio
async def test_get_returns_stamped_summary() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    result = await service.get(21)

    assert result.id == 21


@pytest.mark.asyncio
async def test_get_denies_read_when_fetched_agenda_item_meeting_project_is_disallowed() -> None:
    """Security regression: get() must check the ALLOWLIST against the
    fetched agenda item's OWN meeting_id (walked to its project), not trust
    a caller-supplied claim -- a bare agenda_item_id alone reveals nothing
    about its project until fetched and its parent meeting resolved."""
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=12))])
    meeting_api = _FakeMeetingApi(project_link={"href": "/api/v3/projects/6", "title": "Demo"})
    service = _service(api=api, meeting_api=meeting_api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get(21)

    assert meeting_api.get_calls == [12]


@pytest.mark.asyncio
async def test_get_fails_closed_when_agenda_item_has_no_meeting() -> None:
    """meeting_id is a mandatory belongs_to upstream, so a None here should be
    unreachable via the live API -- but must fail closed, not silently skip
    the allowlist check, if it ever occurs."""
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=None))])
    meeting_api = _FakeMeetingApi()
    service = _service(api=api, meeting_api=meeting_api)

    with pytest.raises(NotFoundError):
        await service.get(21)

    assert meeting_api.get_calls == []


# --- create ------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_preview_without_confirm_does_not_call_api_create() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    result = await service.create(meeting_id=12, title="Discuss roadmap", confirm=False)

    assert result.state == "preview"
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_commit_with_confirm_calls_api_create() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    result = await service.create(meeting_id=12, title="Discuss roadmap", confirm=True)

    assert result.state == "confirmed"
    assert api.create_calls


@pytest.mark.asyncio
async def test_create_resolves_linked_work_package_id_with_write_scope() -> None:
    """Regression: create() previously resolved a supplied work_package_id
    with write=False (a READ-scope check), even though linking a work
    package into an agenda item is a WRITE target reference -- a caller
    with write access to the meeting but only READ access to the work
    package's own project could link that work package into a meeting they
    can write to. Must use write=True, same as wiki_page_link_service.
    create's own work_package_id resolution."""
    api = _FakeMeetingAgendaItemApi()
    resolved: list[tuple] = []

    async def resolve(ref, *, write: bool = False):
        resolved.append((ref, write))
        return resolved_record(99)

    service = _service(api=api, resolve_work_package_record=resolve)

    await service.create(meeting_id=12, title="Discuss roadmap", work_package_id="99", confirm=True)

    assert resolved == [("99", True)]


@pytest.mark.asyncio
async def test_create_denies_write_when_parent_meeting_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create(meeting_id=12, title="Discuss roadmap", confirm=True)

    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_denies_write_even_without_confirm() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create(meeting_id=12, title="Discuss roadmap", confirm=False)

    assert api.create_calls == []


# --- update ------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_preview_without_confirm_does_not_call_api_update() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    result = await service.update(agenda_item_id=21, title="Updated", confirm=False)

    assert result.state == "preview"
    assert api.update_calls == []


@pytest.mark.asyncio
async def test_update_resolves_linked_work_package_id_with_write_scope() -> None:
    """Regression: same as create()'s own version of this test above."""
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=12))])
    resolved: list[tuple] = []

    async def resolve(ref, *, write: bool = False):
        resolved.append((ref, write))
        return resolved_record(99)

    service = _service(api=api, resolve_work_package_record=resolve)

    await service.update(agenda_item_id=21, work_package_id="99", confirm=True)

    assert resolved == [("99", True)]


@pytest.mark.asyncio
async def test_update_denies_write_when_fetched_parent_meeting_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=12))])
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(agenda_item_id=21, title="Updated", confirm=True)

    assert api.update_calls == []


@pytest.mark.asyncio
async def test_update_fails_closed_when_agenda_item_has_no_meeting() -> None:
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=None))])
    service = _service(api=api)

    with pytest.raises(NotFoundError):
        await service.update(agenda_item_id=21, title="Updated", confirm=True)

    assert api.update_calls == []


# --- delete ------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_preview_without_confirm_does_not_call_api_delete() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    result = await service.delete(agenda_item_id=21, confirm=False)

    assert result.state == "preview"
    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_commit_with_confirm_calls_api_delete() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api)

    result = await service.delete(agenda_item_id=21, confirm=True)

    assert result.state == "confirmed"
    assert api.delete_calls == [21]


@pytest.mark.asyncio
async def test_delete_denies_write_when_fetched_parent_meeting_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=12))])
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.delete(agenda_item_id=21, confirm=True)

    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_fails_closed_when_agenda_item_has_no_meeting() -> None:
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=None))])
    service = _service(api=api)

    with pytest.raises(NotFoundError):
        await service.delete(agenda_item_id=21, confirm=True)

    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_denies_write_even_without_confirm() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingAgendaItemApi([MeetingAgendaItemRecord(summary=_agenda_summary(meeting_id=12))])
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.delete(agenda_item_id=21, confirm=False)

    assert api.delete_calls == []


# --- position -----------------------------------------------------------


def _stored_at(position: int) -> list[MeetingAgendaItemRecord]:
    return [MeetingAgendaItemRecord(summary=_agenda_summary(position=position))]


@pytest.mark.asyncio
async def test_create_sends_the_position_and_reports_the_stored_one() -> None:
    api = _FakeMeetingAgendaItemApi(_stored_at(3))

    result = await _service(api=api).create(meeting_id=12, title="Item", position=3, confirm=True)

    assert api.create_calls[0]["position"] == 3
    assert result.position == 3


@pytest.mark.asyncio
async def test_create_without_position_sends_none() -> None:
    api = _FakeMeetingAgendaItemApi()

    await _service(api=api).create(meeting_id=12, title="Item", confirm=True)

    assert "position" not in api.create_calls[0]


@pytest.mark.asyncio
async def test_create_preview_echoes_the_position_and_reports_none_stored() -> None:
    result = await _service().create(meeting_id=12, title="Item", position=2, confirm=False)

    assert result.payload["position"] == 2
    assert result.position is None


@pytest.mark.asyncio
async def test_update_with_a_position_alone_sends_it_and_reports_the_stored_one() -> None:
    api = _FakeMeetingAgendaItemApi(_stored_at(4))

    result = await _service(api=api).update(agenda_item_id=21, position=4, confirm=True)

    assert api.update_calls == [(21, {"position": 4})]
    assert result.position == 4


@pytest.mark.asyncio
async def test_update_preview_reports_no_stored_position() -> None:
    result = await _service().update(agenda_item_id=21, position=2, confirm=False)

    assert result.payload == {"position": 2}
    assert result.position is None


@pytest.mark.asyncio
async def test_delete_reports_the_position_read_before_the_delete() -> None:
    api = _FakeMeetingAgendaItemApi(_stored_at(5))

    preview = await _service(api=api).delete(agenda_item_id=21, confirm=False)
    confirmed = await _service(api=api).delete(agenda_item_id=21, confirm=True)

    assert preview.position == 5
    assert confirmed.position == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["create", "update"])
async def test_a_hidden_position_cannot_be_written(operation) -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"meeting_agenda_item": ("position",)})
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api, settings=settings)

    with pytest.raises(InvalidInputError, match="position"):
        if operation == "create":
            await service.create(meeting_id=12, title="Item", position=2, confirm=True)
        else:
            await service.update(agenda_item_id=21, position=2, confirm=True)

    assert api.create_calls == [] and api.update_calls == []


@pytest.mark.asyncio
async def test_a_single_write_reports_the_position_of_the_servers_answer_not_the_requested_one() -> None:
    class _Api(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict) -> MeetingAgendaItemRecord:
            return MeetingAgendaItemRecord(summary=_agenda_summary(position=41))

        async def update(self, agenda_item_id: int, payload: dict) -> MeetingAgendaItemRecord:
            return MeetingAgendaItemRecord(summary=_agenda_summary(position=42))

    service = _service(api=_Api())

    created = await service.create(meeting_id=12, title="A", position=3, confirm=True)
    updated = await service.update(agenda_item_id=21, position=3, confirm=True)

    assert (created.position, updated.position) == (41, 42)


def _hiding(*names: str):
    return dataclasses.replace(make_settings(), hidden_fields={"meeting_agenda_item": names})


# (parameter the caller names, public name in the refusal, hide names that must refuse it): the field name that
# the result carries is the new refusal, the guard name of earlier releases stays an alias.
_LINK_REFUSALS = [
    ("meeting_id", "meeting_id", ("meeting_id", "meeting")),
    ("work_package_id", "work_package_id", ("work_package_id", "work_package")),
    ("meeting_section_id", "meeting_section_id", ("meeting_section_id", "meeting_section")),
]


def _write_with(operation: str, service: MeetingAgendaItemService, parameter: str, *, confirm: bool):
    if operation == "create":
        kwargs: dict = {"meeting_id": 12, "title": "Item"}
        kwargs[parameter] = 7 if parameter != "meeting_id" else 12
        return service.create(confirm=confirm, **kwargs)
    return service.update(agenda_item_id=21, confirm=confirm, **{parameter: 7})


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize(("parameter", "public", "hide_names"), _LINK_REFUSALS)
async def test_a_hidden_link_field_or_its_old_guard_name_refuses_the_link_before_any_write(
    parameter: str, public: str, hide_names: tuple[str, ...], operation: str, confirm: bool
) -> None:
    if operation == "update" and parameter == "meeting_id":
        pytest.skip("an update does not take the meeting")
    resolved: list[object] = []

    async def resolve(ref, *, write: bool = False) -> ResolvedRecord:
        resolved.append(ref)
        return resolved_record(99)

    for hidden in hide_names:
        api = _FakeMeetingAgendaItemApi()
        resolved.clear()
        service = _service(api=api, settings=_hiding(hidden), resolve_work_package_record=resolve)
        with pytest.raises(InvalidInputError, match=f"'{public}'") as refusal:
            await _write_with(operation, service, parameter, confirm=confirm)
        assert f"'{hidden}'" not in str(refusal.value) or hidden == public
        assert (api.create_calls, api.update_calls) == ([], [])
        assert resolved == [], "the work package is not resolved for a link that the caller may not write"


@pytest.mark.asyncio
async def test_a_hidden_link_field_does_not_refuse_a_write_that_does_not_name_it() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api, settings=_hiding("meeting_section_id", "work_package_id"))

    await service.create(meeting_id=12, title="Item", notes="n", confirm=True)

    assert len(api.create_calls) == 1


@pytest.mark.asyncio
async def test_a_bulk_refuses_each_item_that_names_a_hidden_link_and_keeps_the_others() -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api, settings=_hiding("meeting_section_id"))

    result = await service.bulk_create(
        meeting_id=12, items=[{"title": "A", "meeting_section_id": 3}, {"title": "B"}], confirm=True
    )

    assert [row.success for row in result.items] == [False, True]
    assert "meeting_section_id" in (result.items[0].error or "")
    assert len(api.create_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "parameter"),
    [
        ("title", "title"),
        ("notes", "notes"),
        ("duration_in_minutes", "duration_in_minutes"),
        ("item_type", "item_type"),
        ("position", "position"),
    ],
)
@pytest.mark.parametrize("operation", ["create", "update"])
async def test_each_hidden_plain_field_refuses_the_write_already_in_the_preview(
    field: str, parameter: str, operation: str
) -> None:
    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api, settings=_hiding(field))
    value: object = "text" if parameter in {"title", "notes", "item_type"} else 3

    with pytest.raises(InvalidInputError, match=f"'{field}'"):
        if operation == "create":
            await service.create(meeting_id=12, **{"title": "Item", parameter: value}, confirm=False)
        else:
            await service.update(agenda_item_id=21, **{parameter: value}, confirm=False)

    assert (api.create_calls, api.update_calls) == ([], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_a_bulk_row_with_a_hidden_link_and_a_work_package_resolves_nothing_and_the_next_row_goes_on(
    confirm: bool,
) -> None:
    resolved: list[object] = []

    async def resolve(ref, *, write: bool = False) -> ResolvedRecord:
        resolved.append(ref)
        return resolved_record(99)

    api = _FakeMeetingAgendaItemApi()
    service = _service(api=api, settings=_hiding("meeting_section_id"), resolve_work_package_record=resolve)

    result = await service.bulk_create(
        meeting_id=12,
        items=[{"title": "A", "meeting_section_id": 3, "work_package_id": 7}, {"title": "B"}],
        confirm=confirm,
    )

    assert [row.success for row in result.items] == [False, True]
    assert resolved == []
    assert len(api.create_calls) == (1 if confirm else 0)
