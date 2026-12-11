"""Wire cases of the user schedule tools (non-working times, working hours)."""

from __future__ import annotations

import json
import re

import httpx
from _wire_types import Const, Lands, Param, WireCase
from _write_contract_cases_user_schedule import _settings

_NWT = "user_non_working_time"
_WH = "user_working_hours"
_USERS = "/api/v3/users/{}"


def _record(kind: str, record_id: int, user: str = "3") -> dict:
    user_id = "3" if user == "me" else user
    base: dict = {"id": record_id, "_links": {"user": {"href": f"/api/v3/users/{user_id}", "title": "Alice"}}}
    if kind == "non_working_times":
        base.update({"startDate": "2026-08-01", "endDate": "2026-08-10"})
    else:
        base.update(
            {"validFrom": "2026-08-01", "mondayHours": 8, "availabilityFactor": 100}
            | {f"{day}Hours": None for day in ("tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}
        )
    return base


def _handler(kind: str):
    pattern = re.compile(rf"/api/v3/users/([^/]+)/{kind}(?:/(\d+))?")

    def handle(request: httpx.Request) -> httpx.Response:
        match = pattern.fullmatch(request.url.path)
        if match is None:
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")
        record_id = int(match.group(2) or 9)
        user = match.group(1)
        if request.method == "GET" and match.group(2):
            return httpx.Response(200, json=_record(kind, record_id, user), request=request)
        if request.method == "GET":
            return httpx.Response(
                200, json={"_embedded": {"elements": [_record(kind, 5), _record(kind, 6)]}, "total": 2}, request=request
            )
        if request.method == "POST":
            return httpx.Response(201, json=_record(kind, 9, user) | json.loads(request.content), request=request)
        if request.method == "PATCH":
            return httpx.Response(
                200, json=_record(kind, record_id, user) | json.loads(request.content), request=request
            )
        return httpx.Response(204, request=request)

    return handle


_USER = Param("5", "7")
_DATE_A, _DATE_B = Param("2026-08-02", "2026-08-03"), Param("2026-09-02", "2026-09-03")
_HOURS = Param(4.0, 5.0)


def _user_landing(entity: str, method: str, route: str, send: str = "caller") -> Lands:
    if send != "caller":
        return Lands(method, route, "path.user", entity, send)
    return Lands(method, route, "path.user", entity, send, result_field="user_id", expected=(5, 7))


_NWT_ROUTE = "/api/v3/users/{}/non_working_times"
_WH_ROUTE = "/api/v3/users/{}/working_hours"
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _hours_lands(method: str, route: str) -> dict[str, tuple[Lands, ...]]:
    return {f"{day}_hours": (Lands(method, route, f"{day}Hours", _WH, result_field=f"{day}_hours"),) for day in _DAYS}


WIRE_CASES: tuple[WireCase, ...] = (
    WireCase(
        tool="create_user_non_working_time",
        branch="default",
        kwargs={"user_ref": "me", "start_date": "2026-08-01", "end_date": "2026-08-10"},
        settings=_settings(),
        handler=_handler("non_working_times"),
        params={"user_ref": _USER, "start_date": _DATE_A, "end_date": _DATE_B},
        lands={
            "user_ref": (_user_landing(_NWT, "POST", _NWT_ROUTE),),
            "start_date": (
                Lands("POST", "/api/v3/users/me/non_working_times", "startDate", _NWT, result_field="start_date"),
            ),
            "end_date": (
                Lands("POST", "/api/v3/users/me/non_working_times", "endDate", _NWT, result_field="end_date"),
            ),
        },
    ),
    WireCase(
        tool="update_user_non_working_time",
        branch="default",
        kwargs={"user_ref": "me", "non_working_time_id": 5, "end_date": "2026-08-15"},
        settings=_settings(),
        handler=_handler("non_working_times"),
        params={
            "user_ref": _USER,
            "non_working_time_id": Param(5, 6),
            "start_date": _DATE_A,
            "end_date": _DATE_B,
        },
        lands={
            "user_ref": (_user_landing(_NWT, "PATCH", _NWT_ROUTE + "/5", "locator"),),
            "non_working_time_id": (
                Lands("PATCH", "/api/v3/users/me/non_working_times/{}", "path.id", _NWT, "target"),
            ),
            "start_date": (
                Lands("PATCH", "/api/v3/users/me/non_working_times/5", "startDate", _NWT, result_field="start_date"),
            ),
            "end_date": (
                Lands("PATCH", "/api/v3/users/me/non_working_times/5", "endDate", _NWT, result_field="end_date"),
            ),
        },
    ),
    WireCase(
        tool="delete_user_non_working_time",
        branch="default",
        kwargs={"user_ref": "me", "non_working_time_id": 5},
        settings=_settings(),
        handler=_handler("non_working_times"),
        params={"user_ref": _USER, "non_working_time_id": Param(5, 6)},
        lands={
            "user_ref": (_user_landing(_NWT, "DELETE", _NWT_ROUTE + "/5", "locator"),),
            "non_working_time_id": (
                Lands("DELETE", "/api/v3/users/me/non_working_times/{}", "path.id", _NWT, "target"),
            ),
        },
    ),
    WireCase(
        tool="create_user_working_hours",
        branch="default",
        kwargs={"user_ref": "me", "valid_from": "2026-08-01", "monday_hours": 8.0},
        settings=_settings(),
        handler=_handler("working_hours"),
        params={
            "user_ref": _USER,
            "valid_from": _DATE_A,
            "availability_factor": Param(50, 60),
            **{f"{day}_hours": _HOURS for day in _DAYS},
        },
        lands={
            "user_ref": (_user_landing(_WH, "POST", _WH_ROUTE),),
            "valid_from": (
                Lands("POST", "/api/v3/users/me/working_hours", "validFrom", _WH, result_field="valid_from"),
            ),
            "availability_factor": (
                Lands(
                    "POST",
                    "/api/v3/users/me/working_hours",
                    "availabilityFactor",
                    _WH,
                    result_field="availability_factor",
                ),
            ),
            **_hours_lands("POST", "/api/v3/users/me/working_hours"),
        },
    ),
    WireCase(
        tool="create_user_working_hours",
        branch="fills_defaults",
        kwargs={"user_ref": "me", "valid_from": "2026-08-01"},
        settings=_settings(),
        handler=_handler("working_hours"),
        params={"valid_from": _DATE_A},
        lands={
            "valid_from": (
                Lands("POST", "/api/v3/users/me/working_hours", "validFrom", _WH, result_field="valid_from"),
            ),
        },
        consts=tuple(
            Const(
                "POST",
                "/api/v3/users/me/working_hours",
                f"{day}Hours",
                _WH,
                "constant",
                value=0.0,
                owner=f"{day}_hours",
            )
            for day in _DAYS
        ),
    ),
    WireCase(
        tool="update_user_working_hours",
        branch="default",
        kwargs={"user_ref": "me", "working_hours_id": 5, "monday_hours": 6.0},
        settings=_settings(),
        handler=_handler("working_hours"),
        params={
            "user_ref": _USER,
            "working_hours_id": Param(5, 6),
            "valid_from": _DATE_A,
            "availability_factor": Param(50, 60),
            **{f"{day}_hours": _HOURS for day in _DAYS},
        },
        lands={
            "user_ref": (_user_landing(_WH, "PATCH", _WH_ROUTE + "/5", "locator"),),
            "working_hours_id": (Lands("PATCH", "/api/v3/users/me/working_hours/{}", "path.id", _WH, "target"),),
            "valid_from": (
                Lands("PATCH", "/api/v3/users/me/working_hours/5", "validFrom", _WH, result_field="valid_from"),
            ),
            "availability_factor": (
                Lands(
                    "PATCH",
                    "/api/v3/users/me/working_hours/5",
                    "availabilityFactor",
                    _WH,
                    result_field="availability_factor",
                ),
            ),
            **_hours_lands("PATCH", "/api/v3/users/me/working_hours/5"),
        },
    ),
    WireCase(
        tool="delete_user_working_hours",
        branch="default",
        kwargs={"user_ref": "me", "working_hours_id": 5},
        settings=_settings(),
        handler=_handler("working_hours"),
        params={"user_ref": _USER, "working_hours_id": Param(5, 6)},
        lands={
            "user_ref": (_user_landing(_WH, "DELETE", _WH_ROUTE + "/5", "locator"),),
            "working_hours_id": (Lands("DELETE", "/api/v3/users/me/working_hours/{}", "path.id", _WH, "target"),),
        },
    ),
)

_UNUSED = (_USERS,)
