"""A hidden work package field cannot be used to filter, sort or group either.

Every sort and group column (`SORTABLE_FIELDS` and `GROUPABLE_FIELDS`) has an owner, an entry of the registry of open
selectors, or a reason in `COLUMNS_WITHOUT_RESULT_FIELD` that says why no field shows its value or that the column
shows no order the default order does not (ascending or descending).

Stated boundary: the reasons and the owners are read from the policy tables, so a wrong owner reading is outside this
file (the registry's probe covers the open columns only); the dispositions are checked for presence and for the
`no owner:` wording, not for truth.
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest
from _client_test_helpers import make_settings
from _open_selectors import OPEN

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies.stored_query_policy import ensure_stored_query_allowed
from openproject_ce_mcp.app.policies.work_package_query_policy import ensure_query_allowed
from openproject_ce_mcp.app.services.work_package_service import WorkPackageService
from openproject_ce_mcp.app.stored_query import StoredQuery, StoredSort
from openproject_ce_mcp.config import Settings
from openproject_ce_mcp.models import WorkPackageSummary
from openproject_ce_mcp.work_package_columns import (
    COLUMN_RESULT_FIELDS,
    COLUMNS_WITHOUT_RESULT_FIELD,
    FILTER_RESULT_FIELDS,
    GROUPABLE_FIELDS,
    OTHER_ENTITY_OWNERS_OF_COLUMN,
    SORTABLE_FIELDS,
)

NOT_FILTERS = {"self", "sort_by", "group_by", "offset", "limit", "include_sums"}


def _hiding(*fields: str):
    return dataclasses.replace(make_settings(), hidden_fields={"work_package": fields})


def test_every_sort_column_is_classified_as_a_result_field_or_as_without_one() -> None:
    assert set(COLUMN_RESULT_FIELDS) | COLUMNS_WITHOUT_RESULT_FIELD.keys() == SORTABLE_FIELDS
    assert not set(COLUMN_RESULT_FIELDS) & COLUMNS_WITHOUT_RESULT_FIELD.keys()
    assert GROUPABLE_FIELDS <= SORTABLE_FIELDS
    assert [
        name for name, fields in (*COLUMN_RESULT_FIELDS.items(), *FILTER_RESULT_FIELDS.items()) if not fields
    ] == [], "an empty owner tuple names the column and refuses nothing"


def test_every_column_without_a_result_field_is_owned_elsewhere_open_or_says_no_owner() -> None:
    """One disposition per column: another table owns it, the registry lists it as open, or its reason says that
    no field shows the value or that the column is the default order."""
    open_columns = {
        member.partition(":")[2]
        for universe, member, _ in OPEN
        if universe == "column" and member.startswith("work_package:")
    }

    for column, reason in COLUMNS_WITHOUT_RESULT_FIELD.items():
        dispositions = [
            column in OTHER_ENTITY_OWNERS_OF_COLUMN,
            column in open_columns,
            reason.startswith("no owner:"),
            reason.startswith("default order:"),
        ]
        assert reason.strip()
        assert dispositions.count(True) == 1, (column, dispositions)


def test_every_filter_parameter_of_the_list_and_search_tools_is_classified() -> None:
    list_parameters = set(inspect.signature(WorkPackageService.list).parameters) - NOT_FILTERS
    search_parameters = set(inspect.signature(WorkPackageService.search).parameters) - NOT_FILTERS

    assert set(FILTER_RESULT_FIELDS) == list_parameters | search_parameters


def test_every_named_result_field_exists() -> None:
    summary_fields = {field.name for field in dataclasses.fields(WorkPackageSummary)}
    named = {f for fields in (*COLUMN_RESULT_FIELDS.values(), *FILTER_RESULT_FIELDS.values()) for f in fields}

    assert named <= summary_fields


@pytest.mark.parametrize(("column", "fields"), sorted(COLUMN_RESULT_FIELDS.items()))
def test_a_column_of_a_hidden_field_is_refused_for_sorting(column: str, fields: tuple[str, ...]) -> None:
    for field in fields:
        with pytest.raises(InvalidInputError, match=f"'{field}' is hidden.*cannot be used to sort"):
            ensure_query_allowed(settings=_hiding(field), filters=[], sort_fields=[column], group_by=None)

    ensure_query_allowed(settings=_hiding("description"), filters=[], sort_fields=[column], group_by=None)


@pytest.mark.parametrize("column", sorted(GROUPABLE_FIELDS & set(COLUMN_RESULT_FIELDS)))
def test_a_column_of_a_hidden_field_is_refused_for_grouping(column: str) -> None:
    field = COLUMN_RESULT_FIELDS[column][0]

    with pytest.raises(InvalidInputError, match="cannot be used to group"):
        ensure_query_allowed(settings=_hiding(field), filters=[], sort_fields=[], group_by=column)


@pytest.mark.parametrize(("parameter", "fields"), sorted(FILTER_RESULT_FIELDS.items()))
def test_a_filter_on_a_hidden_field_is_refused(parameter: str, fields: tuple[str, ...]) -> None:
    for field in fields:
        with pytest.raises(InvalidInputError, match="cannot be used to filter"):
            ensure_query_allowed(settings=_hiding(field), filters=[parameter], sort_fields=[], group_by=None)


@pytest.mark.parametrize("column", sorted(COLUMNS_WITHOUT_RESULT_FIELD))
def test_a_column_no_work_package_field_carries_is_not_refused_by_the_work_package_setting(column: str) -> None:
    settings = _hiding("*")

    ensure_query_allowed(settings=settings, filters=[], sort_fields=[column], group_by=None)


def test_nothing_is_refused_while_no_field_is_hidden() -> None:
    ensure_query_allowed(
        settings=make_settings(),
        filters=list(FILTER_RESULT_FIELDS),
        sort_fields=list(COLUMN_RESULT_FIELDS),
        group_by="version",
    )


def test_the_hide_setting_is_read_through_the_real_configuration() -> None:
    settings = Settings.from_env(
        {
            "OPENPROJECT_BASE_URL": "https://op.example.com",
            "OPENPROJECT_API_TOKEN": "token",
            "OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS": "assign*",
        }
    )

    with pytest.raises(InvalidInputError, match="'assignee' is hidden"):
        ensure_query_allowed(settings=settings, filters=[], sort_fields=["assigned_to"], group_by=None)


SUMS = {
    "estimatedTime": "P1D",
    "remainingTime": "PT1H",
    "percentageDone": 40,
    "storyPoints": 8,
    "overallCosts": "0.00 EUR",
    "customField5": 3,
}


def test_the_sums_of_a_hidden_field_are_left_out_and_the_others_stay() -> None:
    from openproject_ce_mcp.app.policies.work_package_query_policy import sums_without_hidden_fields

    settings = _hiding("estimated_time", "percentage_done")

    assert sums_without_hidden_fields(SUMS, settings=settings) == {
        "remainingTime": "PT1H",
        "storyPoints": 8,
        "overallCosts": "0.00 EUR",
        "customField5": 3,
    }
    assert sums_without_hidden_fields(None, settings=settings) is None


@pytest.mark.parametrize("field", ["estimated_time", "remaining_time", "percentage_done"])
def test_the_progress_sum_is_left_out_under_each_field_it_is_computed_from(field: str) -> None:
    from openproject_ce_mcp.app.policies.work_package_query_policy import sums_without_hidden_fields

    shown = sums_without_hidden_fields(SUMS, settings=_hiding(field))

    assert shown is not None
    assert "percentageDone" not in shown
    assert shown["storyPoints"] == 8


def test_an_hour_sum_follows_its_own_field_alone_and_an_unrelated_field_hides_no_sum() -> None:
    from openproject_ce_mcp.app.policies.work_package_query_policy import sums_without_hidden_fields

    assert sums_without_hidden_fields(SUMS, settings=_hiding("estimated_time"))["remainingTime"] == "PT1H"  # type: ignore[index]
    assert sums_without_hidden_fields(SUMS, settings=_hiding("remaining_time"))["estimatedTime"] == "P1D"  # type: ignore[index]
    assert sums_without_hidden_fields(SUMS, settings=_hiding("percentage_done"))["estimatedTime"] == "P1D"  # type: ignore[index]
    assert sums_without_hidden_fields(SUMS, settings=_hiding("start_date")) == SUMS


def test_the_progress_sum_and_the_derived_progress_of_a_work_package_share_one_owner_tuple() -> None:
    from openproject_ce_mcp.app.policies import identity_fields, work_package_query_policy

    owners = identity_fields.PERCENTAGE_DONE_OWNERS

    assert work_package_query_policy.SUM_OWNERS["percentageDone"] is owners
    assert identity_fields.READ_IDENTITY_FIELDS["WorkPackageSummary"]["derived_percentage_done"] is owners
    assert identity_fields.READ_IDENTITY_FIELDS["WorkPackageDetail"]["derived_percentage_done"] is owners
    assert set(owners) == {
        ("work_package", "estimated_time"),
        ("work_package", "remaining_time"),
        ("work_package", "percentage_done"),
    }


@pytest.mark.parametrize(
    "settings",
    [
        dataclasses.replace(make_settings(), hide_custom_fields=("customField5",)),
        dataclasses.replace(make_settings(), hidden_fields={"work_package": ("custom_fields",)}),
    ],
)
def test_the_sum_of_a_hidden_custom_field_is_left_out(settings) -> None:
    from openproject_ce_mcp.app.policies.work_package_query_policy import sums_without_hidden_fields

    assert "customField5" not in sums_without_hidden_fields(SUMS, settings=settings)  # type: ignore[operator]
    assert "estimatedTime" in sums_without_hidden_fields(SUMS, settings=settings)  # type: ignore[operator]


@pytest.mark.parametrize("pattern", ["customField4", "cf_4", "customField*"])
@pytest.mark.parametrize(("sort", "group"), [(["cf_4"], None), ([], "cf_4")])
def test_a_hidden_custom_field_closes_its_sort_and_group_column(pattern: str, sort, group) -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=(pattern,))

    with pytest.raises(InvalidInputError, match="custom field 'cf_4' is hidden"):
        ensure_query_allowed(settings=settings, filters=[], sort_fields=sort, group_by=group)


def test_the_custom_fields_hide_setting_of_work_packages_closes_every_custom_field_column() -> None:
    with pytest.raises(InvalidInputError, match="custom field 'cf_9' is hidden"):
        ensure_query_allowed(settings=_hiding("custom_fields"), filters=[], sort_fields=["cf_9"], group_by=None)


@pytest.mark.parametrize("hidden", [("project", "identifier"), ("work_package", "display_id")])
@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_an_id_sort_in_either_direction_stays_open_while_the_semantic_identifier_is_hidden(
    hidden: tuple[str, str], direction: str
) -> None:
    entity, field = hidden
    settings = dataclasses.replace(make_settings(), hidden_fields={entity: (field,)})
    stored = StoredQuery(
        filters=(),
        sort_by=(StoredSort("id", direction),),
        group_by=None,
        include_subprojects=False,
        project_href=None,
    )

    ensure_query_allowed(settings=settings, filters=[], sort_fields=["id"], group_by=None)
    ensure_stored_query_allowed(stored, settings=settings)
