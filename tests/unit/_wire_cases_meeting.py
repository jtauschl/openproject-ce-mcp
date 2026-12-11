"""Wire cases of the meeting tools: meetings, agenda items, outcomes, sections, recurring meetings, occurrences."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import httpx
from _wire_types import Action, Const, Lands, Param, WireCase
from _write_contract_cases_meeting import _settings

_API = "/api/v3"
_TEMPLATE_ID = 60

_PATH = re.compile(
    rf"{_API}/(?P<kind>projects|work_packages|meetings|meeting_agenda_items|meeting_outcomes|meeting_sections"
    r"|recurring_meetings)(?:/(?P<id>\d+))?(?P<rest>/.+)?"
)


def _href(resource: str, record_id: int | str) -> dict[str, str]:
    return {"href": f"{_API}/{resource}/{record_id}"}


def _merged(base: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    return {**base, **body, "_links": {**base.get("_links", {}), **body.get("_links", {})}}


def _meeting(meeting_id: int, *, state: str = "open") -> dict[str, Any]:
    return {
        "id": meeting_id,
        "title": "Stored meeting",
        "lockVersion": 4,
        "state": state,
        "template": False,
        "notify": False,
        "_links": {"project": _href("projects", 6), "author": {"href": f"{_API}/users/1", "title": "Alice"}},
        "_embedded": {"participants": []},
    }


def _meeting_reply(meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    reply = _merged(_meeting(meeting_id), body)
    participants = reply["_links"].get("participants", [])
    reply["_embedded"] = {
        "participants": [{"id": int(item["href"].rsplit("/", 1)[1]), "name": "Guest"} for item in participants]
    }
    return reply


def _agenda_item(item_id: int) -> dict[str, Any]:
    return {
        "id": item_id,
        "title": "Stored item",
        "position": 1,
        "lockVersion": 0,
        "_links": {"meeting": _href("meetings", 12)},
        "_embedded": {"outcomes": []},
    }


def _outcome(outcome_id: int) -> dict[str, Any]:
    return {"id": outcome_id, "kind": "information", "_links": {"agendaItem": _href("meeting_agenda_items", 21)}}


def _section(section_id: int) -> dict[str, Any]:
    return {
        "id": section_id,
        "title": "Stored section",
        "position": 1,
        "backlog": False,
        "_links": {"meeting": _href("meetings", 12)},
    }


def _recurring(series_id: int) -> dict[str, Any]:
    return {
        "id": series_id,
        "title": "Stored series",
        "frequency": "weekly",
        "interval": 1,
        "timeZone": "UTC",
        "_links": {"project": _href("projects", 6), "template": _href("meetings", _TEMPLATE_ID)},
    }


def _handler(*, template_state: str = "open") -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        match = _PATH.fullmatch(request.url.path)
        if match is None:
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")
        kind, record_id, rest = match.group("kind"), match.group("id"), match.group("rest")
        number = int(record_id) if record_id else None
        method = request.method
        body: dict[str, Any] = json.loads(request.content) if request.content else {}

        def reply(status: int, payload: dict[str, Any] | None = None) -> httpx.Response:
            return httpx.Response(status, json=payload, request=request) if payload else httpx.Response(status)

        if method == "GET":
            if kind == "projects":
                return reply(200, {"_type": "Project", "id": number, "name": f"Project {number}", "identifier": "p"})
            if kind == "work_packages":
                return reply(200, {"id": number, "subject": "Linked", "_links": {"project": _href("projects", 6)}})
            if kind == "meetings":
                return reply(200, _meeting(number, state=template_state if number == _TEMPLATE_ID else "open"))
            if kind == "meeting_agenda_items":
                return reply(200, _agenda_item(number))
            if kind == "meeting_outcomes":
                return reply(200, _outcome(number))
            if kind == "meeting_sections":
                return reply(200, _section(number))
            return reply(200, _recurring(number))
        if kind == "meetings":
            if rest == "/form":
                return reply(200, {"_embedded": {"payload": body, "validationErrors": {}}})
            if method == "POST":
                return reply(201, _meeting_reply(9, body))
            if method == "PATCH":
                return reply(200, _meeting_reply(number, body))
            return reply(204)
        if kind == "meeting_agenda_items":
            if method == "POST":
                return reply(201, _merged(_agenda_item(9), body))
            if method == "PATCH":
                return reply(200, _merged(_agenda_item(number), body))
            return reply(204)
        if kind == "meeting_outcomes":
            if method == "POST":
                return reply(201, _merged(_outcome(9), body))
            if method == "PATCH":
                return reply(200, _merged(_outcome(number), body))
            return reply(204)
        if kind == "meeting_sections":
            if method == "POST":
                return reply(201, _merged(_section(9), body))
            if method == "PATCH":
                return reply(200, _merged(_section(number), body))
            return reply(204)
        if rest and rest.endswith("/init"):
            start_time = rest.removeprefix("/occurrences/").removesuffix("/init")
            occurrence = _meeting(13) | {"startTime": start_time}
            occurrence["_links"] = {**occurrence["_links"], "recurringMeeting": _href("recurring_meetings", number)}
            return reply(201, occurrence)
        if rest == "/end":
            return reply(200, _recurring(number))
        if rest:
            return reply(204)
        if method == "POST":
            return reply(201, _merged(_recurring(9), body))
        if method == "PATCH":
            return reply(200, _merged(_recurring(number), body))
        return reply(204)

    return handle


_M = "meeting"
_FORM = f"{_API}/meetings/form"
_FORM_12 = f"{_API}/meetings/12/form"
_UPDATE_BASE = {"meeting_id": 12, "title": "Base title", "location": "Base room"}


def _l(
    method: str,
    route: str,
    key: str,
    entity: str,
    field: str | None = None,
    *,
    send: str = "caller",
    instance: int = 0,
    no_echo: str = "",
    value_path: str = "",
    owner: str = "",
    owner_entity: str = "",
    expected: tuple[Any, Any] | None = None,
) -> Lands:
    return Lands(method, route, key, entity, send, instance, field, no_echo, value_path, owner, owner_entity, expected)


def _both(
    routes: tuple[tuple[str, str], ...], key: str, entity: str, field: str, expected: tuple[Any, Any] | None = None
) -> tuple[Lands, ...]:
    return tuple(_l(method, route, key, entity, field, expected=expected) for method, route in routes)


_DELETE_NO_ECHO = "delete result carries no written value"
_AI = "meeting_agenda_item"
_ITEMS = f"{_API}/meeting_agenda_items"

_AGENDA_VALUES = {
    "title": Param("Title A", "Title B"),
    "notes": Param("Notes A", "Notes B"),
    "duration_in_minutes": Param(10, 15),
    "item_type": Param("work_package", "simple"),
    "work_package_id": Param(7, 8),
    "meeting_section_id": Param(5, 6),
    "position": Param(2, 3),
}


def _agenda_lands(method: str, route: str) -> dict[str, tuple[Lands, ...]]:
    return {
        "title": (_l(method, route, "title", _AI, "title"),),
        "notes": (_l(method, route, "notes", _AI, "notes"),),
        "duration_in_minutes": (_l(method, route, "durationInMinutes", _AI, "duration_in_minutes"),),
        "item_type": (_l(method, route, "itemType", _AI, "item_type"),),
        "work_package_id": (_l(method, route, "_links.workPackage", _AI, "work_package_id"),),
        "meeting_section_id": (_l(method, route, "_links.section", _AI, "meeting_section_id"),),
        "position": (_l(method, route, "position", _AI, "position"),),
    }


def _bulk_field(index: int, field: str) -> str:
    return f"items.{index}.result.result.{field}"


def _full_item(tag: str, *, section: int, work_package: int, position: int) -> dict[str, Any]:
    return {
        "title": f"Title {tag}",
        "notes": f"Notes {tag}",
        "duration_in_minutes": 10 + position,
        "item_type": f"type {tag}",
        "work_package_id": work_package,
        "meeting_section_id": section,
        "position": position,
    }


def _bulk_item_lands(instance: int) -> dict[str, Lands]:
    keys = {
        "title": ("title", "title"),
        "notes": ("notes", "notes"),
        "duration_in_minutes": ("durationInMinutes", "duration_in_minutes"),
        "item_type": ("itemType", "item_type"),
        "work_package_id": ("_links.workPackage", "work_package_id"),
        "meeting_section_id": ("_links.section", "meeting_section_id"),
        "position": ("position", "position"),
    }
    return {
        name: _l(
            "POST", _ITEMS, key, _AI, _bulk_field(instance, field), instance=instance, value_path=f"{instance}.{name}"
        )
        for name, (key, field) in keys.items()
    }


def _bulk_cases() -> tuple[WireCase, ...]:
    shapes = (
        ("default", [{"title": "Base title"}], 1),
        ("two_items", [{"title": "First", "meeting_section_id": 4}, {"title": "Second"}], 2),
    )
    cases = []
    for branch, base_items, count in shapes:
        items_a = [_full_item("A" + str(i), section=5 + i, work_package=7 + i, position=2 + i) for i in range(count)]
        items_b = [_full_item("B" + str(i), section=15 + i, work_package=17 + i, position=12 + i) for i in range(count)]
        item_rows = tuple(row for i in range(count) for row in _bulk_item_lands(i).values())
        fallback_instance = count - 1
        cases.append(
            WireCase(
                tool="bulk_create_meeting_agenda_items",
                branch=branch,
                kwargs={"meeting_id": 12, "items": base_items},
                settings=_settings(),
                handler=_handler(),
                params={
                    "meeting_id": Param(12, 13),
                    "items": Param(items_a, items_b),
                    "meeting_section_id": Param(5, 6),
                },
                lands={
                    "meeting_id": tuple(
                        _l("POST", _ITEMS, "_links.meeting", _AI, _bulk_field(i, "meeting_id"), instance=i)
                        for i in range(count)
                    ),
                    "items": item_rows,
                    "meeting_section_id": (
                        _l(
                            "POST",
                            _ITEMS,
                            "_links.section",
                            _AI,
                            _bulk_field(fallback_instance, "meeting_section_id"),
                            instance=fallback_instance,
                        ),
                    ),
                },
            )
        )
    return tuple(cases)


_MO = "meeting_outcome"
_OUTCOMES = f"{_API}/meeting_outcomes"
_MS = "meeting_section"
_SECTIONS = f"{_API}/meeting_sections"

_OUTCOME_VALUES = {
    "kind": Param("decision", "work_package"),
    "notes": Param("Notes A", "Notes B"),
    "work_package_id": Param(7, 8),
}
_SECTION_VALUES = {"title": Param("Title A", "Title B"), "position": Param(2, 3)}
_SECTION_CREATE_VALUES = {**_SECTION_VALUES, "backlog": Param(True, False)}


def _outcome_lands(method: str, route: str) -> dict[str, tuple[Lands, ...]]:
    return {
        "kind": (_l(method, route, "kind", _MO, "kind"),),
        "notes": (_l(method, route, "notes", _MO, "notes"),),
        "work_package_id": (_l(method, route, "_links.workPackage", _MO, "work_package_id"),),
    }


def _section_lands(method: str, route: str) -> dict[str, tuple[Lands, ...]]:
    return {
        "title": (_l(method, route, "title", _MS, "title"),),
        "position": (_l(method, route, "position", _MS, "position"),),
    }


_RM = "recurring_meeting"
_SERIES = f"{_API}/recurring_meetings"
_START_A, _START_B = "2026-09-08T09:00:00Z", "2026-09-15T09:00:00Z"

_SERIES_VALUES = {
    "title": Param("Title A", "Title B"),
    "frequency": Param("daily", "working_days"),
    "start_time": Param("2026-09-01T09:00:00Z", "2026-09-02T09:00:00Z"),
    "interval": Param(3, 4),
    "end_after": Param("specific_date", "iterations"),
    "end_date": Param("2026-12-31", "2027-01-31"),
    "iterations": Param(10, 20),
}


def _series_lands(method: str, route: str) -> dict[str, tuple[Lands, ...]]:
    keys = {
        "title": ("title", "title"),
        "frequency": ("frequency", "frequency"),
        "start_time": ("startTime", "start_time"),
        "interval": ("interval", "interval"),
        "end_after": ("endAfter", "end_after"),
        "end_date": ("endDate", "end_date"),
        "iterations": ("iterations", "iterations"),
    }
    return {name: (_l(method, route, key, _RM, field),) for name, (key, field) in keys.items()}


def _occurrence_cases() -> tuple[WireCase, ...]:
    base_start = "2026-09-08T09:00:00Z"
    values = {
        "recurring_meeting_id": Param(51, 52),
        "start_time": Param("2026-09-15T09:00:00Z", "2026-09-22T09:00:00Z"),
    }
    template = f"{_API}/meetings/{_TEMPLATE_ID}"
    no_cancel_echo = "cancel result carries no meeting and no written value"

    def lands(method: str, suffix: str, *, field: bool) -> dict[str, tuple[Lands, ...]]:
        def row(route: str, key: str, name: str) -> Lands:
            return _l(
                method,
                route,
                key,
                _RM,
                name if field else None,
                no_echo="" if field else no_cancel_echo,
                owner_entity=_M,
                owner="" if field else name,
            )

        return {
            "recurring_meeting_id": (
                row(
                    f"{_SERIES}/{{}}/occurrences/{base_start}{suffix}", "path.recurring_meeting", "recurring_meeting_id"
                ),
            ),
            "start_time": (row(f"{_SERIES}/51/occurrences/{{}}{suffix}", "path.start_time", "start_time"),),
        }

    cases = [
        WireCase(
            tool="init_recurring_meeting_occurrence",
            branch=branch,
            kwargs={"recurring_meeting_id": 51, "start_time": base_start},
            settings=_settings(),
            handler=_handler(template_state=state),
            params=values,
            lands=lands("POST", "/init", field=True),
            consts=consts,
            actions=(
                Action(
                    "POST",
                    f"{_SERIES}/{{}}/occurrences/{{}}/init",
                    _RM,
                    "action.init",
                    "caller",
                    owner="state",
                    owner_entity=_M,
                ),
            ),
        )
        for branch, state, consts in (
            ("open_template", "open", ()),
            (
                "draft_template",
                "draft",
                (
                    Const("PATCH", template, "state", _M, "constant", value="open", owner="state"),
                    Const("PATCH", template, "lockVersion", _M, "preserving", value=4),
                ),
            ),
        )
    ]
    cases.append(
        WireCase(
            tool="cancel_recurring_meeting_occurrence",
            branch="default",
            kwargs={"recurring_meeting_id": 51, "start_time": base_start},
            settings=_settings(),
            handler=_handler(),
            params=values,
            lands=lands("DELETE", "", field=False),
            actions=(
                Action(
                    "DELETE",
                    f"{_SERIES}/{{}}/occurrences/{{}}",
                    _RM,
                    "action.cancel",
                    "caller",
                    owner="state",
                    owner_entity=_M,
                ),
            ),
        )
    )
    cases.append(
        WireCase(
            tool="end_recurring_meeting",
            branch="default",
            kwargs={"recurring_meeting_id": 51},
            settings=_settings(),
            handler=_handler(),
            params={"recurring_meeting_id": Param(51, 52)},
            lands={"recurring_meeting_id": (Lands("POST", f"{_SERIES}/{{}}/end", "path.id", _RM, "target"),)},
            actions=(Action("POST", f"{_SERIES}/{{}}/end", _RM, "action.end", "caller", owner="end_after"),),
        )
    )
    return tuple(cases)


_MEETING_CREATE = (("POST", _FORM), ("POST", f"{_API}/meetings"))
_MEETING_UPDATE = (("POST", _FORM_12), ("PATCH", f"{_API}/meetings/12"))


def _meeting_fields(routes: tuple[tuple[str, str], ...]) -> dict[str, tuple[Lands, ...]]:
    return {
        "title": _both(routes, "title", _M, "title"),
        "location": _both(routes, "location", _M, "location"),
        "start_time": _both(routes, "startTime", _M, "start_time"),
        "duration": _both(routes, "duration", _M, "duration"),
        "sharing": _both(routes, "sharing", _M, "sharing"),
    }


_MEETING_VALUES = {
    "title": Param("Title A", "Title B"),
    "location": Param("Room A", "Room B"),
    "start_time": Param("2026-09-01T09:00:00Z", "2026-09-02T09:00:00Z"),
    "duration": Param("PT1H", "PT2H"),
    "sharing": Param("invited", "open"),
}

WIRE_CASES: tuple[WireCase, ...] = (
    WireCase(
        tool="create_meeting",
        branch="default",
        kwargs={"project": "6", "title": "Base title"},
        settings=_settings(),
        handler=_handler(),
        params={
            **_MEETING_VALUES,
            "project": Param("6", "7"),
            "participant_user_refs": Param(["5", "6"], ["7", "8"]),
        },
        lands={
            **_meeting_fields(_MEETING_CREATE),
            "project": _both(_MEETING_CREATE, "_links.project", _M, "project_id", (6, 7)),
            "participant_user_refs": tuple(
                _l(
                    method,
                    route,
                    "_links.participants",
                    _M,
                    f"participants.{index}.id",
                    owner="participants",
                    expected=expected,
                )
                for method, route in _MEETING_CREATE
                for index, expected in enumerate(((5, 7), (6, 8)))
            ),
        },
        refused={
            "state": ("open", "does not apply state or notify"),
            "notify": (True, "does not apply state or notify"),
        },
    ),
    WireCase(
        tool="update_meeting",
        branch="default",
        kwargs=_UPDATE_BASE,
        settings=_settings(),
        handler=_handler(),
        params={
            **_MEETING_VALUES,
            "meeting_id": Param(12, 13),
            "state": Param("closed", "open"),
            "notify": Param(True, False),
            "lock_version": Param(3, 4),
        },
        lands={
            **_meeting_fields(_MEETING_UPDATE),
            "meeting_id": (
                _l("POST", f"{_API}/meetings/{{}}/form", "path.id", _M, send="target"),
                _l("PATCH", f"{_API}/meetings/{{}}", "path.id", _M, send="target"),
            ),
            "state": _both(_MEETING_UPDATE, "state", _M, "state"),
            "notify": _both(_MEETING_UPDATE, "notify", _M, "notify"),
            "lock_version": _both(_MEETING_UPDATE, "lockVersion", _M, "lock_version"),
        },
        refused={"participant_user_refs": (["5"], "cannot change participants")},
    ),
    WireCase(
        tool="delete_meeting",
        branch="default",
        kwargs={"meeting_id": 12},
        settings=_settings(),
        handler=_handler(),
        params={"meeting_id": Param(12, 13)},
        lands={
            "meeting_id": (
                _l(
                    "DELETE",
                    f"{_API}/meetings/{{}}",
                    "path.id",
                    _M,
                    send="target",
                    no_echo="delete result carries no written value",
                ),
            )
        },
    ),
    WireCase(
        tool="create_meeting_agenda_item",
        branch="default",
        kwargs={"meeting_id": 12, "title": "Base title"},
        settings=_settings(),
        handler=_handler(),
        params={"meeting_id": Param(12, 13), **_AGENDA_VALUES},
        lands={
            "meeting_id": (_l("POST", _ITEMS, "_links.meeting", _AI, "meeting_id"),),
            **_agenda_lands("POST", _ITEMS),
        },
    ),
    WireCase(
        tool="update_meeting_agenda_item",
        branch="default",
        kwargs={"agenda_item_id": 21, "title": "Base title", "notes": "Base notes"},
        settings=_settings(),
        handler=_handler(),
        params={"agenda_item_id": Param(21, 22), **_AGENDA_VALUES},
        lands={
            "agenda_item_id": (_l("PATCH", f"{_ITEMS}/{{}}", "path.id", _AI, send="target"),),
            **_agenda_lands("PATCH", f"{_ITEMS}/21"),
        },
    ),
    WireCase(
        tool="delete_meeting_agenda_item",
        branch="default",
        kwargs={"agenda_item_id": 21},
        settings=_settings(),
        handler=_handler(),
        params={"agenda_item_id": Param(21, 22)},
        lands={
            "agenda_item_id": (_l("DELETE", f"{_ITEMS}/{{}}", "path.id", _AI, send="target", no_echo=_DELETE_NO_ECHO),)
        },
    ),
    *_bulk_cases(),
    WireCase(
        tool="create_meeting_outcome",
        branch="default",
        kwargs={"agenda_item_id": 21, "kind": "information"},
        settings=_settings(),
        handler=_handler(),
        params={"agenda_item_id": Param(21, 22), **_OUTCOME_VALUES},
        lands={
            "agenda_item_id": (_l("POST", _OUTCOMES, "_links.agendaItem", _MO, "meeting_agenda_item_id"),),
            **_outcome_lands("POST", _OUTCOMES),
        },
    ),
    WireCase(
        tool="update_meeting_outcome",
        branch="default",
        kwargs={"outcome_id": 31, "kind": "information", "notes": "Base notes"},
        settings=_settings(),
        handler=_handler(),
        params={"outcome_id": Param(31, 32), **_OUTCOME_VALUES},
        lands={
            "outcome_id": (_l("PATCH", f"{_OUTCOMES}/{{}}", "path.id", _MO, send="target"),),
            **_outcome_lands("PATCH", f"{_OUTCOMES}/31"),
        },
    ),
    WireCase(
        tool="delete_meeting_outcome",
        branch="default",
        kwargs={"outcome_id": 31},
        settings=_settings(),
        handler=_handler(),
        params={"outcome_id": Param(31, 32)},
        lands={
            "outcome_id": (_l("DELETE", f"{_OUTCOMES}/{{}}", "path.id", _MO, send="target", no_echo=_DELETE_NO_ECHO),)
        },
    ),
    WireCase(
        tool="create_meeting_section",
        branch="default",
        kwargs={"meeting_id": 12, "title": "Base title"},
        settings=_settings(),
        handler=_handler(),
        params={"meeting_id": Param(12, 13), **_SECTION_CREATE_VALUES},
        lands={
            "meeting_id": (_l("POST", _SECTIONS, "_links.meeting", _MS, "meeting_id"),),
            **_section_lands("POST", _SECTIONS),
            "backlog": (_l("POST", _SECTIONS, "backlog", _MS, "backlog"),),
        },
    ),
    WireCase(
        tool="update_meeting_section",
        branch="default",
        kwargs={"section_id": 41, "title": "Base title", "position": 1},
        settings=_settings(),
        handler=_handler(),
        params={"section_id": Param(41, 42), **_SECTION_VALUES},
        lands={
            "section_id": (_l("PATCH", f"{_SECTIONS}/{{}}", "path.id", _MS, send="target"),),
            **_section_lands("PATCH", f"{_SECTIONS}/41"),
        },
    ),
    WireCase(
        tool="delete_meeting_section",
        branch="default",
        kwargs={"section_id": 41},
        settings=_settings(),
        handler=_handler(),
        params={"section_id": Param(41, 42)},
        lands={
            "section_id": (_l("DELETE", f"{_SECTIONS}/{{}}", "path.id", _MS, send="target", no_echo=_DELETE_NO_ECHO),)
        },
    ),
    WireCase(
        tool="create_recurring_meeting",
        branch="default",
        kwargs={"project": "6", "title": "Base title", "frequency": "weekly", "start_time": "2026-09-01T09:00:00Z"},
        settings=_settings(),
        handler=_handler(),
        params={
            "project": Param("6", "7"),
            **_SERIES_VALUES,
            "monthly_day": Param(5, 6),
            "monthly_ordinal": Param("1", "2"),
            "monthly_weekday": Param("monday", "tuesday"),
        },
        lands={
            "project": (_l("POST", _SERIES, "_links.project", _RM, "project_id", expected=(6, 7)),),
            **_series_lands("POST", _SERIES),
            "monthly_day": (_l("POST", _SERIES, "monthlyDay", _RM, "monthly_day"),),
            "monthly_ordinal": (_l("POST", _SERIES, "monthlyOrdinal", _RM, "monthly_ordinal"),),
            "monthly_weekday": (_l("POST", _SERIES, "monthlyWeekday", _RM, "monthly_weekday"),),
        },
    ),
    WireCase(
        tool="update_recurring_meeting",
        branch="default",
        kwargs={"recurring_meeting_id": 51, "frequency": "weekly", "interval": 2},
        settings=_settings(),
        handler=_handler(),
        params={"recurring_meeting_id": Param(51, 52), **_SERIES_VALUES},
        lands={
            "recurring_meeting_id": (_l("PATCH", f"{_SERIES}/{{}}", "path.id", _RM, send="target"),),
            **_series_lands("PATCH", f"{_SERIES}/51"),
        },
        consts=(Const("PATCH", f"{_SERIES}/51", "title", _RM, "preserving", value="Stored series"),),
    ),
    WireCase(
        tool="delete_recurring_meeting",
        branch="default",
        kwargs={"recurring_meeting_id": 51},
        settings=_settings(),
        handler=_handler(),
        params={"recurring_meeting_id": Param(51, 52)},
        lands={
            "recurring_meeting_id": (
                _l("DELETE", f"{_SERIES}/{{}}", "path.id", _RM, send="target", no_echo=_DELETE_NO_ECHO),
            )
        },
    ),
    *_occurrence_cases(),
)
