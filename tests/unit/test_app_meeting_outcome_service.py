from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings
from _work_package_target_helpers import resolved_record

from openproject_ce_mcp.app.errors import InvalidInputError, NotFoundError, PermissionDeniedError
from openproject_ce_mcp.app.ports.meeting_agenda_item_api import MeetingAgendaItemRecord
from openproject_ce_mcp.app.ports.meeting_api import MeetingRecord
from openproject_ce_mcp.app.ports.meeting_outcome_api import MeetingOutcomeRecord
from openproject_ce_mcp.app.ports.work_package_ref import ResolvedRecord
from openproject_ce_mcp.app.services.meeting_outcome_service import MeetingOutcomeService
from openproject_ce_mcp.models import MeetingAgendaItemSummary, MeetingOutcomeSummary, MeetingSummary


def _outcome_summary(outcome_id: int = 31, **extra) -> MeetingOutcomeSummary:
    defaults = {
        "id": outcome_id,
        "kind": "info",
        "notes": None,
        "notes_truncated": False,
        "notes_length": None,
        "author": "Alice",
        "meeting_agenda_item_id": 21,
        "work_package_id": None,
        "created_at": "2026-08-01T00:00:00Z",
        "updated_at": "2026-08-01T00:00:00Z",
    }
    defaults.update(extra)
    return MeetingOutcomeSummary(**defaults)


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
        "outcome_ids": [31],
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
    def __init__(self, meeting_id: int | None = 12) -> None:
        self._meeting_id = meeting_id
        self.get_calls: list[int] = []

    async def get(self, agenda_item_id: int) -> MeetingAgendaItemRecord:
        self.get_calls.append(agenda_item_id)
        return MeetingAgendaItemRecord(summary=_agenda_summary(agenda_item_id, meeting_id=self._meeting_id))


class _FakeMeetingOutcomeApi:
    def __init__(self, records: list[MeetingOutcomeRecord] | None = None) -> None:
        self._records = records or [MeetingOutcomeRecord(summary=_outcome_summary())]
        self.list_calls: list[tuple[int, int]] = []
        self.list_text_limit_calls: list[int | None] = []
        self.get_calls: list[int] = []
        self.create_calls: list[dict] = []
        self.update_calls: list[tuple[int, dict]] = []
        self.delete_calls: list[int] = []

    async def list_for_agenda_item(self, meeting_id: int, agenda_item_id: int, *, text_limit: int | None = None):
        self.list_calls.append((meeting_id, agenda_item_id))
        self.list_text_limit_calls.append(text_limit)
        return list(self._records)

    async def get(self, outcome_id: int) -> MeetingOutcomeRecord:
        self.get_calls.append(outcome_id)
        return self._records[0]

    async def create(self, payload: dict) -> MeetingOutcomeRecord:
        self.create_calls.append(payload)
        return self._records[0]

    async def update(self, outcome_id: int, payload: dict) -> MeetingOutcomeRecord:
        self.update_calls.append((outcome_id, payload))
        return MeetingOutcomeRecord(summary=_outcome_summary(kind="action"))

    async def delete(self, outcome_id: int) -> None:
        self.delete_calls.append(outcome_id)


async def _resolve_work_package_record_ok(ref, *, write: bool = False) -> ResolvedRecord:
    return resolved_record(99)


def _service(
    *,
    api: _FakeMeetingOutcomeApi | None = None,
    meeting_agenda_item_api: _FakeMeetingAgendaItemApi | None = None,
    meeting_api: _FakeMeetingApi | None = None,
    settings=None,
    resolve_work_package_record=None,
) -> MeetingOutcomeService:
    return MeetingOutcomeService(
        api=api or _FakeMeetingOutcomeApi(),
        meeting_agenda_item_api=meeting_agenda_item_api or _FakeMeetingAgendaItemApi(),
        meeting_api=meeting_api or _FakeMeetingApi(),
        settings=settings or make_settings(),
        project_id_to_identifier={6: "demo"},
        resolve_work_package_record=resolve_work_package_record or _resolve_work_package_record_ok,
        api_prefix="/api/v3/",
    )


@pytest.mark.asyncio
async def test_list_for_agenda_item_walks_agenda_item_to_meeting_and_uses_both_ids() -> None:
    api = _FakeMeetingOutcomeApi()
    agenda_api = _FakeMeetingAgendaItemApi(meeting_id=12)
    service = _service(api=api, meeting_agenda_item_api=agenda_api)

    result = await service.list_for_agenda_item(21)

    assert result.count == 1
    assert agenda_api.get_calls == [21]
    assert api.list_calls == [(12, 21)]


@pytest.mark.asyncio
async def test_list_for_agenda_item_passes_text_limit_through_to_the_adapter() -> None:
    api = _FakeMeetingOutcomeApi()
    agenda_api = _FakeMeetingAgendaItemApi(meeting_id=12)
    service = _service(api=api, meeting_agenda_item_api=agenda_api)

    await service.list_for_agenda_item(21, text_limit=10)

    assert api.list_text_limit_calls == [10]


@pytest.mark.asyncio
async def test_list_for_agenda_item_denies_read_when_grandparent_meeting_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.list_for_agenda_item(21)

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_for_agenda_item_fails_closed_when_agenda_item_has_no_meeting() -> None:
    agenda_api = _FakeMeetingAgendaItemApi(meeting_id=None)
    service = _service(meeting_agenda_item_api=agenda_api)

    with pytest.raises(NotFoundError):
        await service.list_for_agenda_item(21)


@pytest.mark.asyncio
async def test_get_returns_stamped_summary() -> None:
    service = _service()
    result = await service.get(31)
    assert result.id == 31


@pytest.mark.asyncio
async def test_get_denies_read_when_fetched_outcome_grandparent_meeting_project_disallowed() -> None:
    """Security regression -- the exact bypass-check requirement this
    domain's brief called out explicitly: get() must resolve the fetched
    outcome's own meeting_agenda_item_id -> meeting_id -> project chain, not
    trust any caller-supplied claim (there is none here -- outcome_id alone
    reveals nothing)."""
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    api = _FakeMeetingOutcomeApi([MeetingOutcomeRecord(summary=_outcome_summary(meeting_agenda_item_id=21))])
    agenda_api = _FakeMeetingAgendaItemApi(meeting_id=12)
    service = _service(api=api, meeting_agenda_item_api=agenda_api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get(31)

    assert agenda_api.get_calls == [21]


@pytest.mark.asyncio
async def test_get_fails_closed_when_outcome_has_no_agenda_item() -> None:
    """meeting_agenda_item_id is a mandatory belongs_to upstream, so a None
    here should be unreachable via the live API -- but must fail closed, not
    silently skip the allowlist check, if it ever occurs."""
    api = _FakeMeetingOutcomeApi([MeetingOutcomeRecord(summary=_outcome_summary(meeting_agenda_item_id=None))])
    agenda_api = _FakeMeetingAgendaItemApi(meeting_id=12)
    service = _service(api=api, meeting_agenda_item_api=agenda_api)

    with pytest.raises(NotFoundError):
        await service.get(31)

    assert agenda_api.get_calls == []


@pytest.mark.asyncio
async def test_create_preview_without_confirm_does_not_call_api_create() -> None:
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api)
    result = await service.create(agenda_item_id=21, kind="info", confirm=False)
    assert result.state == "preview"
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_commit_with_confirm_calls_api_create() -> None:
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api)
    result = await service.create(agenda_item_id=21, kind="info", confirm=True)
    assert result.state == "confirmed"
    assert api.create_calls


@pytest.mark.asyncio
async def test_create_resolves_linked_work_package_id_with_write_scope() -> None:
    """Regression: create() previously passed a raw, caller-supplied
    work_package_id straight into the payload with NO resolver call at all
    -- a writable meeting outcome could be linked to an arbitrary work
    package entirely outside OPENPROJECT_WRITE_PROJECTS, with no scope
    check whatsoever. Must resolve via resolve_work_package_record(...,
    write=True), same as MeetingAgendaItemService's own equivalent link."""
    api = _FakeMeetingOutcomeApi()
    resolved: list[tuple] = []

    async def resolve(ref, *, write: bool = False):
        resolved.append((ref, write))
        return resolved_record(99)

    service = _service(api=api, resolve_work_package_record=resolve)

    await service.create(agenda_item_id=21, kind="work_package", work_package_id="99", confirm=True)

    assert resolved == [("99", True)]


@pytest.mark.asyncio
async def test_create_denies_write_when_grandparent_meeting_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create(agenda_item_id=21, kind="info", confirm=True)

    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_denies_write_even_without_confirm() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create(agenda_item_id=21, kind="info", confirm=False)

    assert api.create_calls == []


@pytest.mark.asyncio
async def test_update_preview_without_confirm_does_not_call_api_update() -> None:
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api)
    result = await service.update(outcome_id=31, kind="action", confirm=False)
    assert result.state == "preview"
    assert api.update_calls == []


@pytest.mark.asyncio
async def test_update_resolves_linked_work_package_id_with_write_scope() -> None:
    """Regression: same as create()'s own version of this test above."""
    api = _FakeMeetingOutcomeApi()
    resolved: list[tuple] = []

    async def resolve(ref, *, write: bool = False):
        resolved.append((ref, write))
        return resolved_record(99)

    service = _service(api=api, resolve_work_package_record=resolve)

    await service.update(outcome_id=31, work_package_id="99", confirm=True)

    assert resolved == [("99", True)]


@pytest.mark.asyncio
async def test_update_denies_write_when_fetched_outcome_chain_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingOutcomeApi([MeetingOutcomeRecord(summary=_outcome_summary(meeting_agenda_item_id=21))])
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(outcome_id=31, kind="action", confirm=True)

    assert api.update_calls == []


@pytest.mark.asyncio
async def test_update_fails_closed_when_outcome_has_no_agenda_item() -> None:
    api = _FakeMeetingOutcomeApi([MeetingOutcomeRecord(summary=_outcome_summary(meeting_agenda_item_id=None))])
    service = _service(api=api)

    with pytest.raises(NotFoundError):
        await service.update(outcome_id=31, kind="action", confirm=True)

    assert api.update_calls == []


@pytest.mark.asyncio
async def test_delete_preview_without_confirm_does_not_call_api_delete() -> None:
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api)
    result = await service.delete(outcome_id=31, confirm=False)
    assert result.state == "preview"
    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_commit_with_confirm_calls_api_delete() -> None:
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api)
    result = await service.delete(outcome_id=31, confirm=True)
    assert result.state == "confirmed"
    assert api.delete_calls == [31]


@pytest.mark.asyncio
async def test_delete_denies_write_when_fetched_outcome_chain_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingOutcomeApi([MeetingOutcomeRecord(summary=_outcome_summary(meeting_agenda_item_id=21))])
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.delete(outcome_id=31, confirm=True)

    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_denies_write_even_without_confirm() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeMeetingOutcomeApi([MeetingOutcomeRecord(summary=_outcome_summary(meeting_agenda_item_id=21))])
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.delete(outcome_id=31, confirm=False)

    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_fails_closed_when_outcome_has_no_agenda_item() -> None:
    api = _FakeMeetingOutcomeApi([MeetingOutcomeRecord(summary=_outcome_summary(meeting_agenda_item_id=None))])
    service = _service(api=api)

    with pytest.raises(NotFoundError):
        await service.delete(outcome_id=31, confirm=True)

    assert api.delete_calls == []


def _hiding(*names: str):
    return dataclasses.replace(make_settings(), hidden_fields={"meeting_outcome": names})


# (parameter, public name in the refusal, hide names that must refuse it): the field name the result carries is the
# new refusal, the guard name of earlier releases stays an alias.
_LINK_REFUSALS = [
    ("agenda_item_id", "agenda_item_id", ("meeting_agenda_item_id", "meeting_agenda_item")),
    ("work_package_id", "work_package_id", ("work_package_id", "work_package")),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize(("parameter", "public", "hide_names"), _LINK_REFUSALS)
async def test_a_hidden_link_field_or_its_old_guard_name_refuses_the_link_before_any_write(
    parameter: str, public: str, hide_names: tuple[str, ...], operation: str, confirm: bool
) -> None:
    if operation == "update" and parameter == "agenda_item_id":
        pytest.skip("an update does not take the agenda item")
    resolved: list[object] = []

    async def resolve(ref, *, write: bool = False) -> ResolvedRecord:
        resolved.append(ref)
        return resolved_record(99)

    for hidden in hide_names:
        api = _FakeMeetingOutcomeApi()
        resolved.clear()
        service = _service(api=api, settings=_hiding(hidden), resolve_work_package_record=resolve)
        with pytest.raises(InvalidInputError, match=f"'{public}'") as refusal:
            if operation == "create":
                kwargs = {"agenda_item_id": 21, "kind": "information"}
                kwargs[parameter] = 21 if parameter == "agenda_item_id" else 7
                await service.create(confirm=confirm, **kwargs)
            else:
                await service.update(outcome_id=31, confirm=confirm, **{parameter: 7})
        assert f"'{hidden}'" not in str(refusal.value) or hidden == public
        assert (api.create_calls, api.update_calls) == ([], [])
        assert resolved == [], "the work package is not resolved for a link that the caller may not write"


@pytest.mark.asyncio
async def test_a_hidden_link_field_does_not_refuse_a_write_that_does_not_name_it() -> None:
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api, settings=_hiding("work_package_id"))

    await service.update(outcome_id=31, kind="action", confirm=True)

    assert len(api.update_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["kind", "notes"])
@pytest.mark.parametrize("operation", ["create", "update"])
async def test_each_hidden_plain_field_refuses_the_write_already_in_the_preview(field: str, operation: str) -> None:
    api = _FakeMeetingOutcomeApi()
    service = _service(api=api, settings=_hiding(field))

    with pytest.raises(InvalidInputError, match=f"'{field}'"):
        if operation == "create":
            await service.create(agenda_item_id=21, kind="information", notes="n", confirm=False)
        else:
            await service.update(outcome_id=31, kind="action", notes="n", confirm=False)

    assert (api.create_calls, api.update_calls) == ([], [])
