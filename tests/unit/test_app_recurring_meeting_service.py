from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError, PermissionDeniedError
from openproject_ce_mcp.app.ports.recurring_meeting_api import RecurringMeetingOccurrenceRecord, RecurringMeetingRecord
from openproject_ce_mcp.app.services.recurring_meeting_service import RecurringMeetingService
from openproject_ce_mcp.models import MeetingSummary, RecurringMeetingOccurrenceSummary, RecurringMeetingSummary


def _recurring_summary(recurring_meeting_id: int = 51, **extra) -> RecurringMeetingSummary:
    defaults = {
        "id": recurring_meeting_id,
        "title": "Weekly Standup",
        "frequency": "weekly",
        "monthly_day": None,
        "monthly_ordinal": None,
        "monthly_weekday": None,
        "interval": 1,
        "end_after": "never",
        "end_date": None,
        "iterations": None,
        "time_zone": "UTC",
        "start_time": "2026-09-01T09:00:00Z",
        "location": None,
        "duration": 0.5,
        "notify": True,
        "author": "Alice",
        "project_id": 6,
        "project": "Demo",
        "template_meeting_id": 50,
        "created_at": "2026-08-01T00:00:00Z",
        "updated_at": "2026-08-01T00:00:00Z",
    }
    defaults.update(extra)
    return RecurringMeetingSummary(**defaults)


def _meeting_summary(meeting_id: int = 13, **extra) -> MeetingSummary:
    defaults = {
        "id": meeting_id,
        "title": "Weekly Standup",
        "location": None,
        "lock_version": 0,
        "start_time": "2026-09-08T09:00:00Z",
        "end_time": None,
        "duration": "PT30M",
        "state": "open",
        "sharing": "invited",
        "template": False,
        "notify": True,
        "author": "Alice",
        "participants": [],
        "project_id": 6,
        "project": "Demo",
        "recurring_meeting_id": 51,
        "created_at": "2026-08-01T00:00:00Z",
        "updated_at": "2026-08-01T00:00:00Z",
    }
    defaults.update(extra)
    return MeetingSummary(**defaults)


class _FakeRecurringMeetingApi:
    def __init__(
        self,
        records: list[RecurringMeetingRecord] | None = None,
        *,
        project_link=None,
        occurrences: list[RecurringMeetingOccurrenceSummary] | None = None,
    ) -> None:
        self._occurrences = occurrences or [
            RecurringMeetingOccurrenceSummary(start_time="2026-09-08T09:00:00Z", state="planned", meeting_id=None)
        ]
        self._records = records or [
            RecurringMeetingRecord(
                summary=_recurring_summary(),
                project_link=project_link or {"href": "/api/v3/projects/6", "title": "Demo"},
                raw_title="Weekly Standup",
            )
        ]
        self.list_calls: list[tuple[int, int, int | None]] = []
        self.get_calls: list[int] = []
        self.create_calls: list[dict] = []
        self.update_calls: list[tuple[int, dict]] = []
        self.delete_calls: list[int] = []
        self.end_calls: list[int] = []
        self.list_occurrences_calls: list[tuple[int, str, int | None]] = []
        self.init_occurrence_calls: list[tuple[int, str]] = []
        self.cancel_occurrence_calls: list[tuple[int, str]] = []
        self.cancel_raises: Exception | None = None

    async def list_page(self, *, offset: int, limit: int, project_id: int | None):
        self.list_calls.append((offset, limit, project_id))
        return list(self._records), len(self._records)

    async def get(self, recurring_meeting_id: int) -> RecurringMeetingRecord:
        self.get_calls.append(recurring_meeting_id)
        return self._records[0]

    async def create(self, payload: dict) -> RecurringMeetingRecord:
        self.create_calls.append(payload)
        return self._records[0]

    async def update(self, recurring_meeting_id: int, payload: dict) -> RecurringMeetingRecord:
        self.update_calls.append((recurring_meeting_id, payload))
        return RecurringMeetingRecord(
            summary=_recurring_summary(title="Updated"),
            project_link={"href": "/api/v3/projects/6", "title": "Demo"},
            raw_title="Updated",
        )

    async def delete(self, recurring_meeting_id: int) -> None:
        self.delete_calls.append(recurring_meeting_id)

    async def end(self, recurring_meeting_id: int) -> RecurringMeetingRecord:
        self.end_calls.append(recurring_meeting_id)
        return self._records[0]

    async def list_occurrences(self, recurring_meeting_id: int, *, filter: str, limit: int | None):
        self.list_occurrences_calls.append((recurring_meeting_id, filter, limit))
        return [RecurringMeetingOccurrenceRecord(summary=summary) for summary in self._occurrences]

    async def init_occurrence(self, recurring_meeting_id: int, *, start_time: str) -> MeetingSummary:
        self.init_occurrence_calls.append((recurring_meeting_id, start_time))
        return _meeting_summary()

    async def cancel_occurrence(self, recurring_meeting_id: int, *, start_time: str) -> None:
        self.cancel_occurrence_calls.append((recurring_meeting_id, start_time))
        if self.cancel_raises is not None:
            raise self.cancel_raises


async def _resolve_project_ref_ok(project_ref, *, write: bool = False, context=None):
    return {"id": 6, "name": "Demo", "identifier": "demo"}


async def _resolve_project_ref_denied(project_ref, *, write: bool = False, context=None):
    raise PermissionDeniedError("OpenProject writes to this project are disabled.")


def _service(
    *,
    api: _FakeRecurringMeetingApi | None = None,
    settings=None,
    resolve_project_ref=None,
) -> RecurringMeetingService:
    return RecurringMeetingService(
        api=api or _FakeRecurringMeetingApi(),
        settings=settings or make_settings(),
        project_id_to_identifier={6: "demo"},
        resolve_project_ref=resolve_project_ref or _resolve_project_ref_ok,
        api_prefix="/api/v3/",
    )


# --- list_all ------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_all_returns_stamped_results() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).list_all()
    assert result.count == 1
    assert result.results[0].title == "Weekly Standup"


@pytest.mark.asyncio
async def test_list_all_filters_disallowed_project_under_client_side_scan() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api, settings=settings).list_all()
    assert result.count == 0


# --- get -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_returns_stamped_summary() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).get(51)
    assert result.id == 51


@pytest.mark.asyncio
async def test_get_denies_read_outside_read_allowlist() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).get(51)


# --- create ------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_preview_without_confirm_does_not_call_api_create() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).create(
        project="demo", title="Weekly Standup", frequency="weekly", start_time="2026-09-01T09:00:00Z", confirm=False
    )
    assert result.state == "preview"
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_commit_with_confirm_calls_api_create() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).create(
        project="demo", title="Weekly Standup", frequency="weekly", start_time="2026-09-01T09:00:00Z", confirm=True
    )
    assert result.state == "confirmed"
    assert api.create_calls


@pytest.mark.asyncio
async def test_create_denies_write_outside_write_allowlist() -> None:
    api = _FakeRecurringMeetingApi()
    service = _service(api=api, resolve_project_ref=_resolve_project_ref_denied)
    with pytest.raises(PermissionDeniedError):
        await service.create(
            project="demo", title="Weekly Standup", frequency="weekly", start_time="2026-09-01T09:00:00Z", confirm=True
        )
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_denies_write_even_without_confirm() -> None:
    api = _FakeRecurringMeetingApi()
    service = _service(api=api, resolve_project_ref=_resolve_project_ref_denied)
    with pytest.raises(PermissionDeniedError):
        await service.create(
            project="demo", title="Weekly Standup", frequency="weekly", start_time="2026-09-01T09:00:00Z", confirm=False
        )
    assert api.create_calls == []


# --- update / delete -----------------------------------------------------


@pytest.mark.asyncio
async def test_update_denies_write_outside_write_allowlist() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).update(recurring_meeting_id=51, title="Updated", confirm=True)
    assert api.update_calls == []


def _api_with_raw_title(raw_title: str) -> _FakeRecurringMeetingApi:
    return _FakeRecurringMeetingApi(
        [
            RecurringMeetingRecord(
                summary=_recurring_summary(),
                project_link={"href": "/api/v3/projects/6", "title": "Demo"},
                raw_title=raw_title,
            )
        ]
    )


@pytest.mark.asyncio
async def test_update_without_title_sends_the_current_untrimmed_series_title() -> None:
    raw_title = "Weekly  Standup " + "x" * 300
    api = _api_with_raw_title(raw_title)
    result = await _service(api=api).update(recurring_meeting_id=51, iterations=8, confirm=True)
    assert result.state == "confirmed"
    assert api.update_calls == [(51, {"iterations": 8, "title": raw_title})]
    assert result.payload == {"iterations": 8}


@pytest.mark.asyncio
async def test_update_without_title_echoes_a_hidden_title_without_exposing_it() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"recurring_meeting": ("title",)})
    api = _api_with_raw_title("Secret Series")
    preview = await _service(api=api, settings=settings).update(recurring_meeting_id=51, interval=2, confirm=False)
    assert preview.payload == {"interval": 2}
    result = await _service(api=api, settings=settings).update(recurring_meeting_id=51, interval=2, confirm=True)
    assert api.update_calls == [(51, {"interval": 2, "title": "Secret Series"})]
    assert result.payload == {"interval": 2}


@pytest.mark.asyncio
async def test_update_with_title_sends_the_caller_title() -> None:
    api = _api_with_raw_title("Weekly Standup")
    await _service(api=api).update(recurring_meeting_id=51, title="Renamed", interval=2, confirm=True)
    assert api.update_calls == [(51, {"title": "Renamed", "interval": 2})]


@pytest.mark.asyncio
async def test_update_with_hidden_title_is_still_rejected() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"recurring_meeting": ("title",)})
    api = _api_with_raw_title("Weekly Standup")
    with pytest.raises(InvalidInputError):
        await _service(api=api, settings=settings).update(recurring_meeting_id=51, title="Renamed", confirm=True)
    assert api.update_calls == []


@pytest.mark.asyncio
async def test_delete_preview_without_confirm_does_not_call_api_delete() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).delete(recurring_meeting_id=51, confirm=False)
    assert result.state == "preview"
    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_commit_with_confirm_calls_api_delete() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).delete(recurring_meeting_id=51, confirm=True)
    assert result.state == "confirmed"
    assert api.delete_calls == [51]


# --- end --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_end_preview_without_confirm_does_not_call_api_end() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).end(recurring_meeting_id=51)
    assert result.state == "preview"
    assert result.action == "end"
    assert result.payload == {"id": 51, "title": "Weekly Standup"}
    assert api.end_calls == []


@pytest.mark.asyncio
async def test_end_commit_with_confirm_calls_api_end() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).end(recurring_meeting_id=51, confirm=True)
    assert result.state == "confirmed"
    assert result.recurring_meeting_id == 51
    assert api.end_calls == [51]


@pytest.mark.asyncio
async def test_end_denies_write_when_parent_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).end(recurring_meeting_id=51, confirm=True)
    assert api.end_calls == []


# --- list_occurrences -------------------------------------------------------


@pytest.mark.asyncio
async def test_list_occurrences_checks_parent_recurring_meeting_allowlist() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).list_occurrences(51, filter="upcoming", limit=5)
    assert result.count == 1
    assert api.get_calls == [51]
    assert api.list_occurrences_calls == [(51, "upcoming", 5)]


def _occurrence(state: str, meeting_id: int | None, day: int = 8) -> RecurringMeetingOccurrenceSummary:
    return RecurringMeetingOccurrenceSummary(
        start_time=f"2026-09-{day:02d}T09:00:00Z", state=state, meeting_id=meeting_id
    )


def _planned(count: int) -> list[RecurringMeetingOccurrenceSummary]:
    return [_occurrence("planned", None, day=day) for day in range(1, count + 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("occurrences", "filter_", "limit", "limit_reached"),
    [
        pytest.param(_planned(2), "upcoming", 2, True, id="computed fill the limit"),
        pytest.param(_planned(2), "upcoming", 3, False, id="computed stay under the limit"),
        pytest.param(
            [_occurrence("open", 7), _occurrence("open", 8), *_planned(1)],
            "upcoming",
            2,
            False,
            id="opened ones do not count as computed",
        ),
        *(
            pytest.param(
                [_occurrence(state, 7), *_planned(1)],
                "upcoming",
                2,
                False,
                id=f"{state} is an opened meeting, not a computed slot",
            )
            for state in ("draft", "in_progress", "closed")
        ),
        pytest.param(
            [_occurrence("cancelled", 7), *_planned(1)],
            "upcoming",
            2,
            True,
            id="a cancelled one is a computed slot",
        ),
        pytest.param(_planned(20), "upcoming", None, True, id="the server default limit is 20"),
        pytest.param(_planned(19), "upcoming", None, False, id="under the server default limit"),
        pytest.param(_planned(5), "past", 2, False, id="past returns its full set"),
        pytest.param(_planned(5), "cancelled", 2, False, id="cancelled returns its full set"),
    ],
)
async def test_list_occurrences_says_when_the_limit_was_reached_by_the_computed_upcoming_ones(
    occurrences: list[RecurringMeetingOccurrenceSummary], filter_: str, limit: int | None, limit_reached: bool
) -> None:
    result = await _service(api=_FakeRecurringMeetingApi(occurrences=occurrences)).list_occurrences(
        51, filter=filter_, limit=limit
    )

    assert result.limit_reached is limit_reached


@pytest.mark.asyncio
async def test_list_occurrences_denies_read_when_parent_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).list_occurrences(51)
    assert api.list_occurrences_calls == []


# --- init_occurrence -------------------------------------------------------


@pytest.mark.asyncio
async def test_init_occurrence_preview_without_confirm_does_not_call_api() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).init_occurrence(
        recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=False
    )
    assert result.state == "preview"
    assert api.init_occurrence_calls == []


@pytest.mark.asyncio
async def test_init_occurrence_commit_returns_full_meeting_summary() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).init_occurrence(
        recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=True
    )
    assert result.state == "confirmed"
    assert result.result is not None
    assert result.result.id == 13
    assert api.init_occurrence_calls == [(51, "2026-09-08T09:00:00Z")]


@pytest.mark.asyncio
async def test_init_occurrence_denies_write_when_parent_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).init_occurrence(
            recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=True
        )
    assert api.init_occurrence_calls == []


@pytest.mark.asyncio
async def test_init_occurrence_denies_write_even_without_confirm() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).init_occurrence(
            recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=False
        )
    assert api.init_occurrence_calls == []


# --- cancel_occurrence -------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_occurrence_preview_without_confirm_does_not_call_api() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).cancel_occurrence(
        recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=False
    )
    assert result.state == "preview"
    assert api.cancel_occurrence_calls == []


@pytest.mark.asyncio
async def test_cancel_occurrence_commit_with_confirm_calls_api() -> None:
    api = _FakeRecurringMeetingApi()
    result = await _service(api=api).cancel_occurrence(
        recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=True
    )
    assert result.state == "confirmed"
    assert result.result is None
    assert api.cancel_occurrence_calls == [(51, "2026-09-08T09:00:00Z")]


@pytest.mark.asyncio
async def test_cancel_occurrence_surfaces_409_as_invalid_input_error_with_no_special_casing() -> None:
    """When the occurrence is already materialized and not cancelled,
    OpenProject 409s -- this surfaces as a normal InvalidInputError through
    the transport's existing error mapping, no special-casing needed in the
    Service."""
    api = _FakeRecurringMeetingApi()
    api.cancel_raises = InvalidInputError("Cannot cancel an already instantiated occurrence.")
    service = _service(api=api)

    with pytest.raises(InvalidInputError):
        await service.cancel_occurrence(recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=True)


@pytest.mark.asyncio
async def test_cancel_occurrence_denies_write_when_parent_project_disallowed() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).cancel_occurrence(
            recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=True
        )
    assert api.cancel_occurrence_calls == []


@pytest.mark.asyncio
async def test_cancel_occurrence_denies_write_even_without_confirm() -> None:
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))
    api = _FakeRecurringMeetingApi()
    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).cancel_occurrence(
            recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=False
        )
    assert api.cancel_occurrence_calls == []


# --- hidden write keys ---------------------------------------------------


def _hiding(*names: str, entity: str = "recurring_meeting"):
    return dataclasses.replace(make_settings(), hidden_fields={entity: names})


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("hidden", ["project_id", "project"])
async def test_a_hidden_project_field_or_its_old_guard_name_refuses_the_create(hidden: str, confirm: bool) -> None:
    api = _FakeRecurringMeetingApi()
    resolved: list[tuple[str, bool]] = []

    async def resolve(project_ref, *, write: bool = False, context=None):
        resolved.append((project_ref, write))
        return {"id": 6, "name": "Demo", "identifier": "demo"}

    with pytest.raises(InvalidInputError, match="'project'"):
        await _service(api=api, settings=_hiding(hidden), resolve_project_ref=resolve).create(
            project="demo", title="T", frequency="weekly", start_time="2026-09-01T09:00:00Z", confirm=confirm
        )

    assert api.create_calls == []
    assert resolved == [("demo", True)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "kwargs"),
    [
        ("title", {}),
        ("frequency", {}),
        ("start_time", {}),
        ("interval", {"interval": 2}),
        ("end_after", {"end_after": "date"}),
        ("end_date", {"end_date": "2026-12-31"}),
        ("iterations", {"iterations": 5}),
        ("monthly_day", {"monthly_day": 3}),
        ("monthly_ordinal", {"monthly_ordinal": "first"}),
        ("monthly_weekday", {"monthly_weekday": "monday"}),
    ],
)
async def test_each_hidden_plain_field_refuses_the_create_already_in_the_preview(field: str, kwargs: dict) -> None:
    api = _FakeRecurringMeetingApi()

    with pytest.raises(InvalidInputError, match=f"'{field}'"):
        await _service(api=api, settings=_hiding(field)).create(
            project="demo", title="T", frequency="monthly", start_time="2026-09-01T09:00:00Z", confirm=False, **kwargs
        )

    assert api.create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "kwargs"),
    [
        ("frequency", {"frequency": "daily"}),
        ("start_time", {"start_time": "2026-09-01T09:00:00Z"}),
        ("interval", {"interval": 2}),
        ("end_after", {"end_after": "date"}),
        ("end_date", {"end_date": "2026-12-31"}),
        ("iterations", {"iterations": 5}),
    ],
)
async def test_each_hidden_plain_field_refuses_the_update_already_in_the_preview(field: str, kwargs: dict) -> None:
    api = _FakeRecurringMeetingApi()

    with pytest.raises(InvalidInputError, match=f"'{field}'"):
        await _service(api=api, settings=_hiding(field)).update(recurring_meeting_id=51, confirm=False, **kwargs)

    assert api.update_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["init_occurrence", "cancel_occurrence"])
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("hidden", ["recurring_meeting_id", "start_time", "state"])
async def test_a_hidden_meeting_field_refuses_an_occurrence_write_before_any_request(
    operation: str, hidden: str, confirm: bool
) -> None:
    api = _FakeRecurringMeetingApi()

    with pytest.raises(InvalidInputError, match="is hidden"):
        await getattr(_service(api=api, settings=_hiding(hidden, entity="meeting")), operation)(
            recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=confirm
        )

    assert (api.get_calls, api.init_occurrence_calls, api.cancel_occurrence_calls) == ([], [], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["init_occurrence", "cancel_occurrence"])
async def test_a_hidden_series_field_does_not_refuse_an_occurrence_write(operation: str) -> None:
    api = _FakeRecurringMeetingApi()

    result = await getattr(_service(api=api, settings=_hiding("start_time", "project_id")), operation)(
        recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=True
    )

    assert result.state == "confirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "public"),
    [
        ("init_occurrence", "init_recurring_meeting_occurrence"),
        ("cancel_occurrence", "cancel_recurring_meeting_occurrence"),
    ],
)
async def test_the_refusal_of_an_occurrence_write_names_the_tool_and_not_the_wire_key(
    operation: str, public: str
) -> None:
    api = _FakeRecurringMeetingApi()

    with pytest.raises(InvalidInputError) as refusal:
        await getattr(_service(api=api, settings=_hiding("state", entity="meeting")), operation)(
            recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=False
        )

    assert f"'{public}'" in str(refusal.value)
    assert "'state'" not in str(refusal.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "server_outcome", [None, InvalidInputError("Cannot cancel an already instantiated occurrence.")]
)
@pytest.mark.parametrize("hidden", ["recurring_meeting_id", "start_time", "state"])
async def test_a_hidden_meeting_field_decides_a_cancel_the_same_for_every_server_outcome(
    hidden: str, server_outcome: Exception | None
) -> None:
    # Cancelling an occurrence that is not opened yet creates a cancelled meeting, one that is opened and not
    # cancelled answers 409: the client sends one request shape for all of them, so the decision cannot depend on it.
    api = _FakeRecurringMeetingApi()
    api.cancel_raises = server_outcome

    with pytest.raises(InvalidInputError, match="is hidden"):
        await _service(api=api, settings=_hiding(hidden, entity="meeting")).cancel_occurrence(
            recurring_meeting_id=51, start_time="2026-09-08T09:00:00Z", confirm=True
        )

    assert (api.get_calls, api.cancel_occurrence_calls) == ([], [])
