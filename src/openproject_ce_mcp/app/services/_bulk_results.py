"""Rows, summary text and cancellation log shared by the bulk write services.

Functions only, in an underscore-prefixed module: every public class under app/services/ must be
named `*Service`/`*Resolver`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol, TypeVar


class _SingleWriteResult(Protocol):
    ready: bool
    message: str


_Row = TypeVar("_Row")


def bulk_item_result(row: Callable[..., _Row], *, index: int, result: _SingleWriteResult) -> _Row:
    """ "success" is defined purely by `result.ready` (i.e. no OpenProject
    validation errors), not by whether the result was already confirmed -- a
    `confirm=False` preview call that validates cleanly is intentionally
    reported as `success=True`."""
    if not result.ready:
        return row(index=index, success=False, error=result.message, result=result)
    return row(index=index, success=True, error=None, result=result)


def bulk_summary_message(
    *,
    confirm: bool,
    succeeded: int,
    failed: int,
    total: int,
    noun: str,
    verb: str,
    past_tense: str,
    checked: str,
    check_failed: str,
    check_note: str = "",
) -> str:
    """`checked` names what a preview did to an item, `check_note` what it could not see."""
    if confirm:
        return (
            f"{succeeded} of {total} {noun} {past_tense} successfully."
            if failed == 0
            else f"{succeeded} {past_tense}, {failed} failed."
        )
    return (
        f"{checked.capitalize()} {succeeded} of {total} {noun}.{check_note} Call again with confirm=true to {verb} them."
        if failed == 0
        else f"{succeeded} {checked}, {failed} {check_failed}."
    )


def log_bulk_cancellation(logger: logging.Logger, operation: str, *, confirm: bool, total: int, completed: int) -> None:
    """Diagnostic logging only -- does not close the gap that the MCP caller
    receives no result on cancellation; must not overclaim whether an
    in-flight request reached OpenProject."""
    completed_range = f"0-{completed - 1}" if completed else "none"
    if completed < total:
        if confirm:
            in_flight_desc = (
                f"item at index {completed} has an unknown outcome (may have been in flight when "
                "cancelled; not necessarily written to OpenProject)"
            )
        else:
            in_flight_desc = (
                f"item at index {completed} has an unknown validation outcome (was in flight when "
                "cancelled); confirm=false means no item in this call could have been written to "
                "OpenProject regardless"
            )
        not_started = max(0, total - completed - 1)
    else:
        in_flight_desc = "no item was in flight (all items already had a known outcome)"
        not_started = 0
    logger.warning(
        "%s cancelled (confirm=%s): %d/%d item(s) completed before cancellation (indices %s); "
        "%s; %d item(s) were not yet attempted.",
        operation,
        confirm,
        completed,
        total,
        completed_range,
        in_flight_desc,
        not_started,
    )
