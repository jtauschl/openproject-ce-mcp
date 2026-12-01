"""Work Package Activities Domain API port.

Get-only, single-anchor domain (a work package's own activity feed), no list
endpoint of its own to diverge from and no separate Detail model: a get-only,
no-list domain has exactly one method and one result shape, no separate
summary/detail split at all.

`ActivityRecord.to_summary` is a LAZY callable (`ActivitySummaryFactory`,
parameterized by `text_limit` and the required `details` decision), not an eager field: the
Service (not the Adapter) takes the requested page of the newest-first history BEFORE any
normalization happens (`normalize_activity` only on the elements of that page) -- an eager
field would force `normalize_activity` (real work: formattable-text extraction, details-array
truncation) to run on every element the Service is about to discard, silently inverting that
order. Services may not import from Adapters (architecture-boundary rule),
so the lazy callable -- not a raw dict the Service would have to normalize
itself -- is how the HAL->model translation stays entirely inside the
Adapter while still letting the Service control WHEN it runs; the same
shape `ReminderRecord.summary` uses.

`to_record` supports comment-posting: `add_work_package_comment` normalizes a just-posted comment's
raw activity payload through this Port/Adapter instead of a duplicated normalizer on `WorkPackageApi`.
`update_comment` (PATCH) and `get_raw` live here too: an activity's comment is addressed by the activity id
alone, not through its work package.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from ...models import ActivitySummary


class ActivitySummaryFactory(Protocol):
    """`details` and `user` have no default: every caller decides whether the change details may be
    returned, and names the user, whom the server links by id only."""

    def __call__(self, text_limit: int | None, *, details: bool, user: str | None) -> ActivitySummary: ...


@dataclass(frozen=True)
class ActivityRecord:
    to_summary: ActivitySummaryFactory
    user_id: int | None


class ActivityApi(Protocol):
    """Narrow, Activities-only Domain API port. ActivityService and
    WorkPackageService both depend on this Protocol, never on
    HttpxActivityApi concretely (enforced by the architecture-boundary
    test).
    """

    async def list_for_work_package(self, work_package_id: int) -> list[ActivityRecord]: ...

    def to_record(self, payload: dict[str, Any]) -> ActivityRecord:
        """Pure, synchronous wrap of an already-fetched raw activity payload
        (e.g. the response of a comment-posting POST) into an `ActivityRecord`
        -- no HTTP call. Exists as a Protocol method (not a bare module-level
        function) so a Service depends only on the `ActivityApi` Protocol,
        never importing the concrete adapter's `normalize_activity` directly.
        """
        ...

    async def get_raw(self, activity_id: int) -> dict[str, Any]:
        """Raw, unnormalized GET `activities/{activity_id}`, read by `update_comment` for the links that
        decide whether and where the edit is allowed. Errors propagate."""
        ...

    async def update_comment(self, activity_id: int, *, comment: str) -> dict[str, Any]:
        """PATCH `activities/{activity_id}` with a new comment text. Returns
        the raw, unnormalized activity payload.
        """
        ...
