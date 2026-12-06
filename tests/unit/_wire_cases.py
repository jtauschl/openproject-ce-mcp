"""All wire cases, merged from the per-family modules."""

from __future__ import annotations

from _wire_cases_admin import WIRE_CASES as _ADMIN
from _wire_cases_meeting import WIRE_CASES as _MEETING
from _wire_cases_project import WIRE_CASES as _PROJECT
from _wire_cases_user_schedule import WIRE_CASES as _USER_SCHEDULE
from _wire_cases_work_package import WIRE_CASES as _WORK_PACKAGE
from _wire_cases_work_package_records import WIRE_CASES as _WORK_PACKAGE_RECORDS
from _wire_types import WireCase

WIRE_CASES: tuple[WireCase, ...] = (
    *_ADMIN,
    *_MEETING,
    *_PROJECT,
    *_USER_SCHEDULE,
    *_WORK_PACKAGE,
    *_WORK_PACKAGE_RECORDS,
)

__all__ = ["WIRE_CASES"]
