"""The filters a saved query can carry (`tools/api-check/query_filter_keys.json`) against the policy tables.

`query_filter_keys.py` reads the pinned OpenProject sources and writes a snapshot of every work package filter a
`Query` registers, by the API name the server stores in a saved query, with the operators of each filter and of each
custom field format. `stored_query_policy` judges a stored filter by that name and operator, so each name of the
snapshot is owned, listed as not hideable with a reason, or the dynamic custom field pattern, each (name, operator) pair
is judged by the key's field or has a row, each operator class is judged by what it reads, and each custom field format
has an owner row; the tools' own docstrings state what they do not read. The snapshot is compared with the sources only
where they are checked out (`op-sources/`, `tools/api-check/fetch-sources.sh`); the proof against a running instance is
`tests/integration/test_stored_query_filter_names.py`.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import op_sources
import pytest

from openproject_ce_mcp.app.policies import stored_filter_names, stored_filter_operators
from openproject_ce_mcp.app.policies.hidden_fields import CUSTOM_FIELD_FORMAT_OWNERS
from openproject_ce_mcp.app.policies.stored_filter_operator_reads import (
    KEY_DEPENDENT_OPERATORS,
    KEY_VALUE_OPERATORS,
    OPERATOR_CLASS_READS,
)
from openproject_ce_mcp.app.policies.stored_query_policy import (
    NOT_HIDEABLE_FILTERS,
    OPERATORS_OF_THE_KEY,
    OPERATORS_WITHOUT_OWNERS,
    STATE_OPERATOR_OWNERS,
    STORED_FILTER_OWNERS,
)

_PATH = Path(__file__).resolve().parents[1] / "tools" / "api-check" / "query_filter_keys.py"
_spec = importlib.util.spec_from_file_location("query_filter_keys", _PATH)
qfk = importlib.util.module_from_spec(_spec)
sys.modules["query_filter_keys"] = qfk
_spec.loader.exec_module(qfk)

import value_models as vm  # noqa: E402  (importable once `query_filter_keys` has put `tools/api-check` on the path)

SNAPSHOT = json.loads(qfk.SNAPSHOT.read_text())
FILTERS = SNAPSHOT["filters"]
PAIR_ROWS = set(STATE_OPERATOR_OWNERS) | set(OPERATORS_OF_THE_KEY) | set(OPERATORS_WITHOUT_OWNERS)


def test_every_filter_of_the_snapshot_is_owned_or_not_hideable() -> None:
    classified = set(STORED_FILTER_OWNERS) | set(NOT_HIDEABLE_FILTERS) | {qfk.CUSTOM_FIELD_PATTERN}

    assert sorted(set(FILTERS) - classified) == []


def test_no_row_of_the_tables_names_a_filter_the_sources_do_not_have() -> None:
    assert sorted((set(STORED_FILTER_OWNERS) | set(NOT_HIDEABLE_FILTERS)) - set(FILTERS)) == []


def test_the_custom_field_filter_is_the_only_pattern() -> None:
    assert [name for name in FILTERS if "<" in name] == [qfk.CUSTOM_FIELD_PATTERN]
    assert FILTERS[qfk.CUSTOM_FIELD_PATTERN]["ar_key"] is None


def test_the_snapshot_resolved_every_registered_class() -> None:
    assert SNAPSHOT["unresolved"] == {}
    assert SNAPSHOT["unresolved_ancestors"] == {}
    assert all(entry["class"] and entry["versions"] for entry in FILTERS.values())


def _pairs(snapshot: dict) -> set[tuple[str, str]]:
    return {(name, operator) for name, entry in snapshot["filters"].items() for operator in entry["operators"]}


def _unjudged_pairs(snapshot: dict) -> list[tuple[str, str]]:
    """The (key, operator) pairs of a snapshot that neither a symbol the key's field decides nor a pair row judges."""
    return sorted(pair for pair in _pairs(snapshot) if pair[1] not in KEY_VALUE_OPERATORS and pair not in PAIR_ROWS)


def _formats_without_row(snapshot: dict) -> list[str]:
    return sorted(set(snapshot["custom_field_formats"]) - set(CUSTOM_FIELD_FORMAT_OWNERS))


def test_the_operators_were_read_without_a_form_the_reader_does_not_know() -> None:
    assert SNAPSHOT["unresolved_operators"] == {}
    assert all(entry["operators"] for entry in FILTERS.values())


def test_every_operator_of_every_filter_is_judged_by_the_key_or_by_a_pair_row() -> None:
    assert _unjudged_pairs(SNAPSHOT) == []


def test_a_pair_row_names_a_pair_the_sources_have_and_the_key_does_not_decide_alone() -> None:
    pairs = _pairs(SNAPSHOT)
    exceptions = set(OPERATORS_WITHOUT_OWNERS)

    assert sorted(PAIR_ROWS - pairs) == []
    assert sorted(pair for pair in PAIR_ROWS - exceptions if pair[1] not in KEY_DEPENDENT_OPERATORS) == []
    assert sorted(exceptions - {pair for pair in pairs if pair[1] in KEY_VALUE_OPERATORS}) == []


def test_every_operator_the_key_does_not_decide_alone_has_a_pair_row() -> None:
    rows = {operator for _, operator in PAIR_ROWS}

    assert sorted(KEY_DEPENDENT_OPERATORS - rows) == []


def test_every_operator_class_a_filter_reaches_is_judged_by_what_it_reads_and_no_other() -> None:
    reached = {name for classes in SNAPSHOT["operator_classes_by_symbol"].values() for name in classes}

    assert sorted(reached - set(OPERATOR_CLASS_READS)) == []
    assert sorted(set(OPERATOR_CLASS_READS) - reached) == []
    assert all(
        read in {"own_field", "other_record", "filter_evaluated"} and reason
        for read, reason in OPERATOR_CLASS_READS.values()
    )


def test_the_operator_classes_no_work_package_key_reaches_are_not_judged() -> None:
    """`Past`, `Upcoming`, `StartsWith` (no strategy list a work package filter uses names their symbols) and the strict
    boolean (only the members and notifications queries use it)."""
    for name in ("Past", "Upcoming", "StartsWith", "BooleanEqualsStrict"):
        assert f"Queries::Operators::{name}" not in OPERATOR_CLASS_READS


def test_every_custom_field_format_has_an_owner_row() -> None:
    assert _formats_without_row(SNAPSHOT) == []
    assert sorted(set(CUSTOM_FIELD_FORMAT_OWNERS) - set(SNAPSHOT["custom_field_formats"])) == []


def test_a_filter_added_to_the_snapshot_with_an_operator_nobody_judged_is_caught() -> None:
    mutated = json.loads(json.dumps(SNAPSHOT))
    mutated["filters"]["newFilter"] = {**FILTERS["assignee"], "operators": ["=", "o"]}

    assert _unjudged_pairs(mutated) == [("newFilter", "o")]


def test_a_format_added_to_the_snapshot_without_an_owner_row_is_caught() -> None:
    mutated = json.loads(json.dumps(SNAPSHOT))
    mutated["custom_field_formats"]["newFormat"] = mutated["custom_field_formats"]["string"]

    assert _formats_without_row(mutated) == ["newFormat"]


def test_the_shipped_operator_module_is_the_snapshot() -> None:
    assert qfk.OPERATOR_MODULE.read_text() == qfk.render_operator_module(SNAPSHOT)
    assert {key: sorted(operators) for key, operators in stored_filter_operators.STORED_FILTER_OPERATORS.items()} == {
        name: entry["operators"] for name, entry in FILTERS.items()
    }
    assert {
        symbol: sorted(classes) for symbol, classes in stored_filter_operators.OPERATOR_CLASSES_BY_SYMBOL.items()
    } == SNAPSHOT["operator_classes_by_symbol"]


def test_a_filter_whose_operators_differ_by_release_lists_each_set_once() -> None:
    differing = {name: entry for name, entry in FILTERS.items() if "operators_by_version" in entry}

    assert sorted(differing) == ["customField<N>", "version"]
    for entry in differing.values():
        groups = entry["operators_by_version"]
        assert len(groups) > 1
        assert sorted({operator for group in groups for operator in group["operators"]}) == entry["operators"]
        assert sorted(version for group in groups for version in group["versions"]) == sorted(entry["versions"])


def _conversion_keys_of_filters(added: set[str], ar_keys: set[str]) -> set[str]:
    """The runtime conversion keys that name a filter, with or without the `_id` the converter drops first."""
    return added & (ar_keys | {key.removesuffix("_id") for key in ar_keys})


def test_the_runtime_additions_to_the_conversion_table_touch_no_filter_key() -> None:
    added = {key for per_version in SNAPSHOT["runtime_conversions"].values() for key in per_version}
    ar_keys = {entry["ar_key"] for entry in FILTERS.values() if entry["ar_key"]}

    assert added and not _conversion_keys_of_filters(added, ar_keys)


def test_a_conversion_key_without_the_id_suffix_still_names_the_filter_of_that_key() -> None:
    assert _conversion_keys_of_filters({"assigned_to", "grids"}, {"assigned_to_id"}) == {"assigned_to"}
    assert _conversion_keys_of_filters({"assigned_to_id"}, {"assigned_to_id"}) == {"assigned_to_id"}
    assert not _conversion_keys_of_filters({"grids"}, {"assigned_to_id"})


# --- the extractor on a small checkout ------------------------------------------------------------------------------


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    _write(
        tmp_path,
        "config/constants/ar_to_api_conversions.rb",
        'WELL_KNOWN_CONVERSIONS = {\n  assigned_to: "assignee",\n  done_ratio: "percentageDone"\n}.freeze\n',
    )
    _write(tmp_path, "config/initializers/inflections.rb", 'inflect.acronym "API"\n')
    _write(
        tmp_path,
        "app/models/queries/work_packages.rb",
        "module Queries::WorkPackages\n"
        "  ::Queries::Register.register(Query) do\n"
        "    filter Filter::AssignedToFilter\n"
        "    filter Filter::ApiKeyFilter\n"
        "    filter Filter::DoneRatioFilter\n"
        "    filter Filter::CustomFieldFilter\n"
        "    filter Filter::HiddenFilter\n"
        "    # filter Filter::CommentedFilter\n"
        "    exclude Filter::HiddenFilter\n"
        "  end\n"
        "end\n",
    )
    base = "app/models/queries/work_packages/filter"
    _write(
        tmp_path,
        f"{base}/assigned_to_filter.rb",
        "class Queries::WorkPackages::Filter::AssignedToFilter\n  def self.key\n    :assigned_to_id\n  end\n\n  def type\n    :list_optional\n  end\nend\n",
    )
    _write(
        tmp_path,
        f"{base}/api_key_filter.rb",
        "class Queries::WorkPackages::Filter::ApiKeyFilter < Queries::WorkPackages::Filter::BaseFilter\n  include Queries::WorkPackages::Filter::StateMixin\nend\n",
    )
    _write(
        tmp_path, f"{base}/base_filter.rb", "class Queries::WorkPackages::Filter::BaseFilter\n  def type = :text\nend\n"
    )
    _write(
        tmp_path,
        f"{base}/state_mixin.rb",
        "module Queries::WorkPackages::Filter::StateMixin\n  def available_operators\n    []\n  end\nend\n",
    )
    _write(
        tmp_path,
        f"{base}/done_ratio_filter.rb",
        "class Queries::WorkPackages::Filter::DoneRatioFilter\n  def self.key = :done_ratio\nend\n",
    )
    _write(tmp_path, f"{base}/custom_field_filter.rb", "class Queries::WorkPackages::Filter::CustomFieldFilter\nend\n")
    _write(tmp_path, f"{base}/hidden_filter.rb", "class Queries::WorkPackages::Filter::HiddenFilter\nend\n")
    return tmp_path


def test_the_extractor_names_filters_by_the_api_name_the_server_stores(checkout: Path) -> None:
    filters = qfk.read_filters(checkout)["filters"]

    assert sorted(filters) == ["apiKey", "assignee", "customField<N>", "hidden", "percentageDone"]
    assert filters["assignee"]["ar_key"] == "assigned_to_id" and filters["assignee"]["type"] == "list_optional"
    assert filters["apiKey"]["ar_key"] == "api_key"
    assert filters["customField<N>"]["ar_key"] is None


def test_the_extractor_reads_type_and_operators_through_superclass_and_mixin(checkout: Path) -> None:
    filters = qfk.read_filters(checkout)["filters"]

    assert filters["apiKey"]["type"] == "text"
    assert filters["apiKey"]["operators"] == []


def test_the_extractor_marks_an_excluded_filter_and_skips_a_commented_one(checkout: Path) -> None:
    registered, _ = qfk.registrations(checkout / "app/models/queries/work_packages.rb")

    assert registered["Filter::HiddenFilter"] is True and registered["Filter::AssignedToFilter"] is False
    assert "Filter::CommentedFilter" not in registered


def test_the_extractor_skips_a_registration_of_another_query_nested_in_the_block(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "modules/m/lib/m/engine.rb",
        "::Queries::Register.register(::Query) do\n"
        "  filter ::M::OneFilter\n"
        "  ::Queries::Register.register(::ProjectQuery) do\n"
        "    filter ::M::ProjectOnlyFilter\n"
        "  end\n"
        "  filter ::M::TwoFilter\n"
        "end\n",
    )

    registered, _ = qfk.registrations(tmp_path / "modules/m/lib/m/engine.rb")

    assert sorted(registered) == ["::M::OneFilter", "::M::TwoFilter"]


def test_the_extractor_reads_a_loop_over_a_list_of_classes_and_its_exclusion(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "modules/m/lib/m/engine.rb",
        "::Queries::Register.register(::Query) do\n"
        "  filter ::M::OneFilter\n"
        "  [\n"
        "    ::M::LoopedFilter,\n"
        "    ::M::OtherLoopedFilter\n"
        "  ].each do |filter|\n"
        "    filter filter\n"
        "    exclude filter\n"
        "  end\n"
        "end\n",
    )

    registered, _ = qfk.registrations(tmp_path / "modules/m/lib/m/engine.rb")

    assert registered == {"::M::OneFilter": False, "::M::LoopedFilter": True, "::M::OtherLoopedFilter": True}


def test_a_loop_over_a_list_written_on_one_line_excludes_only_its_own_classes(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "modules/m/lib/m/engine.rb",
        "::Queries::Register.register(::Query) do\n"
        "  filter ::M::OneFilter\n"
        "  [::M::LoopedFilter, ::M::OtherLoopedFilter].each do |filter|\n"
        "    filter filter\n"
        "    exclude filter\n"
        "  end\n"
        "end\n",
    )

    registered, _ = qfk.registrations(tmp_path / "modules/m/lib/m/engine.rb")

    assert registered == {"::M::OneFilter": False, "::M::LoopedFilter": True, "::M::OtherLoopedFilter": True}


def test_a_comment_inside_a_loop_list_neither_resets_the_list_nor_adds_a_class(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "modules/m/lib/m/engine.rb",
        "::Queries::Register.register(::Query) do\n"
        "  [\n"
        "    ::M::LoopedFilter,\n"
        "    # [legacy] ::M::RetiredFilter\n"
        "    ::M::OtherLoopedFilter\n"
        "  ].each do |filter|\n"
        "    filter filter\n"
        "    exclude filter\n"
        "  end\n"
        "end\n",
    )

    registered, _ = qfk.registrations(tmp_path / "modules/m/lib/m/engine.rb")

    assert registered == {"::M::LoopedFilter": True, "::M::OtherLoopedFilter": True}


def test_the_snapshot_records_the_tags_the_fetch_script_pins() -> None:
    assert SNAPSHOT["pins"] == op_sources.pinned_versions()


def test_a_loop_variable_without_a_loop_in_the_block_is_an_error(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "modules/m/lib/m/engine.rb",
        "::Queries::Register.register(::Query) do\n  filter ::M::OneFilter\n  filter filter\nend\n",
    )

    with pytest.raises(qfk.UnreadableRegistrationError, match="engine.rb"):
        qfk.registrations(tmp_path / "modules/m/lib/m/engine.rb")


@pytest.mark.parametrize(
    "line", ["filter some_filter_class", "filter ::M::OneFilter, ::M::TwoFilter", "filter", "filter(filter_class)"]
)
def test_a_filter_line_that_names_no_single_class_is_an_error_not_a_dropped_filter(tmp_path: Path, line: str) -> None:
    _write(
        tmp_path,
        "modules/m/lib/m/engine.rb",
        f"::Queries::Register.register(::Query) do\n  filter ::M::OneFilter\n  {line}\nend\n",
    )

    with pytest.raises(qfk.UnreadableRegistrationError, match="engine.rb"):
        qfk.registrations(tmp_path / "modules/m/lib/m/engine.rb")


def test_the_extractor_reads_a_runtime_addition_to_the_conversion_table(checkout: Path) -> None:
    _write(checkout, "modules/m/lib/m/engine.rb", 'Constants::ARToAPIConversions.add("grids/my_page": "grid")\n')

    assert qfk.read_filters(checkout)["runtime_conversions"] == {"grids/my_page": "grid"}


def test_the_extractor_lists_a_class_it_cannot_find_instead_of_dropping_it(checkout: Path) -> None:
    (checkout / "app/models/queries/work_packages/filter/api_key_filter.rb").unlink()

    result = qfk.read_filters(checkout)

    assert "apiKey" not in result["filters"]
    assert len(result["unresolved"]) == 1 and "ApiKeyFilter: no file" in result["unresolved"][0]


def test_a_name_is_looked_up_under_its_enclosing_namespace_innermost_first_and_must_be_unique(tmp_path: Path) -> None:
    _write(tmp_path, "app/models/a/b/thing_filter.rb", "class A::B::ThingFilter\nend\n")
    _write(tmp_path, "app/models/a/thing_filter.rb", "class A::ThingFilter\nend\n")
    _write(tmp_path, "modules/m/app/models/c/dup_filter.rb", "class C::DupFilter\nend\n")
    _write(tmp_path, "app/models/c/dup_filter.rb", "class C::DupFilter\nend\n")
    checkout = qfk.Checkout(tmp_path)

    assert checkout.resolve("ThingFilter", namespaces=("A::B", "A")).name == "thing_filter.rb"
    assert checkout.resolve("ThingFilter", namespaces=("A::B", "A")).parent.name == "b"
    assert checkout.resolve("::A::ThingFilter").parent.name == "a"
    with pytest.raises(qfk.UnresolvedConstantError, match="dup_filter.rb"):
        checkout.resolve("C::DupFilter")


@pytest.mark.parametrize(
    ("ar_key", "api"),
    [
        ("assigned_to_id", "assignee"),
        ("subject_or_id", "subjectOr"),
        ("is_milestone", "isMilestone"),
        ("project_phase_definition_id", "projectPhaseDefinition"),
        ("done_ratio", "percentageDone"),
        ("estimated_hours", "estimatedTime"),
        ("member_of_group", "memberOfGroup"),
        ("observed_in_version_id", "observedInVersion"),
    ],
)
def test_the_converted_names_are_the_ones_a_running_server_lists(ar_key: str, api: str) -> None:
    assert api in FILTERS
    assert FILTERS[api]["ar_key"] == ar_key


needs_sources = pytest.mark.skipif(
    bool(op_sources.checkout_problems(dict(SNAPSHOT["pins"]), op_sources.SOURCES)),
    reason="the snapshot's source checkouts are not under op-sources/",
)


@needs_sources
def test_the_snapshot_is_what_the_sources_say() -> None:
    assert qfk.build(SNAPSHOT["pins"]) == SNAPSHOT


# --- the names and the value model of a stored filter ------------------------------------------------------------------

# Written by hand from the sources (`principal_base_filter.rb` includes `MeValueFilterMixin`; the user format of a custom
# field includes `MeValueFilter`), not read from the snapshot they check.
ME_KEYS = {"assignee", "assigneeOrGroup", "author", "responsible", "sharedWithUser", "watcher", "customField<N>"}
# Id-valued types whose values are not ids: the boolean filters (`BooleanFilter` mixin, `BooleanList` strategy) and the
# storage hosts (`filter_column` is `host`).
SCALAR_LIST_EXAMPLES = {
    "isMilestone",
    "sharedWithMe",
    "backlogInbox",
    "bcfIssueAssociated",
    "storageUrl",
    "linkableToStorageUrl",
}
ID_EXAMPLES = {
    "assignee",
    "author",
    "status",
    "version",
    "targetVersion",
    "project",
    "type",
    "priority",
    "parent",
    "storage",
    "linkableToStorage",
    "customField<N>",
}
SCALAR_EXAMPLES = {"subject", "dueDate", "percentageDone", "search", "createdAt", "manualSort", "description"}


def test_the_shipped_names_module_is_the_snapshot() -> None:
    assert qfk.NAMES_MODULE.read_text() == qfk.render_names_module(SNAPSHOT)
    assert stored_filter_names.API_NAME_OF_SPELLING == qfk.spellings(SNAPSHOT)


def test_every_filter_of_the_snapshot_has_exactly_one_value_model() -> None:
    ids, scalars = stored_filter_names.ID_VALUED_KEYS, stored_filter_names.SCALAR_VALUED_KEYS

    assert not ids & scalars
    assert ids | scalars == set(FILTERS)


def test_the_value_model_of_the_known_filters() -> None:
    ids, scalars = stored_filter_names.ID_VALUED_KEYS, stored_filter_names.SCALAR_VALUED_KEYS

    assert ID_EXAMPLES <= ids
    assert SCALAR_LIST_EXAMPLES | SCALAR_EXAMPLES <= scalars


def test_the_keys_that_accept_me_are_the_principal_filters_and_the_custom_field_filter() -> None:
    assert stored_filter_names.ME_VALUED_KEYS == ME_KEYS


@pytest.mark.parametrize(
    ("spelling", "api"),
    [
        ("assigned_to", "assignee"),
        ("assigned_to_id", "assignee"),
        ("assignee", "assignee"),
        ("author", "author"),
        ("status", "status"),
        ("status_id", "status"),
        ("version_id", "version"),
        ("target_version_id", "targetVersion"),
        ("manual_sort", "manualSort"),
        ("sprint_id", "sprint"),
        ("percentageDone", "percentageDone"),
    ],
)
def test_a_spelling_the_server_stores_maps_to_the_api_name(spelling: str, api: str) -> None:
    assert stored_filter_names.API_NAME_OF_SPELLING[spelling] == api


def test_a_spelling_two_filters_share_stops_the_generator() -> None:
    mutated = json.loads(json.dumps(SNAPSHOT))
    mutated["filters"]["newFilter"] = {**FILTERS["author"], "ar_key": "assigned_to_id"}

    with pytest.raises(qfk.SpellingCollisionError):
        qfk.spellings(mutated)


def test_a_filter_of_a_type_nobody_classified_stops_the_generator() -> None:
    with pytest.raises(qfk.UnclassifiedFilterError):
        qfk.value_model("newFilter", {"type": "geo_point", "boolean": False})


def test_a_filter_is_scalar_only_where_every_release_says_so() -> None:
    ids = {"type": "list", "boolean": False}
    boolean = {"type": "list", "boolean": True}

    assert qfk._shared_value_model("newFilter", [ids, boolean]) == "id"
    assert qfk._shared_value_model("newFilter", [boolean, ids]) == "id"
    assert qfk._shared_value_model("newFilter", [boolean, boolean]) == "scalar"


def test_a_filter_accepts_me_only_where_every_release_says_so() -> None:
    assert qfk._shared_accepts_me("newFilter", [{"accepts_me": True}, {"accepts_me": False}]) is False
    assert qfk._shared_accepts_me("newFilter", [{"accepts_me": False}, {"accepts_me": True}]) is False
    assert qfk._shared_accepts_me("newFilter", [{"accepts_me": True}, {"accepts_me": True}]) is True
    assert qfk._shared_accepts_me(qfk.CUSTOM_FIELD_PATTERN, [{"accepts_me": False}]) is True


def test_every_type_the_snapshot_holds_is_classified_by_the_generator() -> None:
    types = {entry["type"] for api, entry in FILTERS.items() if api != qfk.CUSTOM_FIELD_PATTERN}

    assert types <= qfk.ID_VALUED_TYPES | qfk.SCALAR_VALUED_TYPES


def test_the_text_filters_of_an_id_valued_type_each_name_their_source() -> None:
    assert set(qfk.SCALAR_LIST_KEYS) <= set(FILTERS)
    assert all(reason for reason in qfk.SCALAR_LIST_KEYS.values())
    assert {
        api
        for api, entry in FILTERS.items()
        if entry["value_model"] == "scalar" and entry["type"] in qfk.ID_VALUED_TYPES
    } == (SCALAR_LIST_EXAMPLES)


def test_the_extractor_reads_the_boolean_and_me_traits_through_mixins_and_strategies(checkout: Path) -> None:
    base = "app/models/queries/work_packages/filter"
    _write(
        checkout,
        "app/models/queries/work_packages.rb",
        "module Queries::WorkPackages\n"
        "  ::Queries::Register.register(Query) do\n"
        "    filter Filter::FlagFilter\n"
        "    filter Filter::StrategyFilter\n"
        "    filter Filter::PrincipalFilter\n"
        "    filter Filter::PlainFilter\n"
        "  end\n"
        "end\n",
    )
    _write(
        checkout,
        f"{base}/flag_filter.rb",
        "class Queries::WorkPackages::Filter::FlagFilter\n  include Queries::Filters::Shared::BooleanFilter\nend\n",
    )
    _write(
        checkout,
        f"{base}/strategy_filter.rb",
        "class Queries::WorkPackages::Filter::StrategyFilter\n  def type_strategy\n"
        "    ::Queries::Filters::Strategies::BooleanList.new self\n  end\nend\n",
    )
    _write(
        checkout,
        f"{base}/principal_filter.rb",
        "class Queries::WorkPackages::Filter::PrincipalFilter\n"
        "  include Queries::WorkPackages::Filter::MeValueFilterMixin\nend\n",
    )
    _write(checkout, f"{base}/plain_filter.rb", "class Queries::WorkPackages::Filter::PlainFilter\nend\n")
    _write(
        checkout,
        f"{base}/me_value_filter_mixin.rb",
        "module Queries::WorkPackages::Filter::MeValueFilterMixin\n  include Queries::Filters::Shared::MeValueFilter\nend\n",
    )
    _write(
        checkout,
        "app/models/queries/filters/shared/me_value_filter.rb",
        "module Queries::Filters::Shared::MeValueFilter\nend\n",
    )
    _write(
        checkout,
        "app/models/queries/filters/shared/boolean_filter.rb",
        "module Queries::Filters::Shared::BooleanFilter\nend\n",
    )

    filters = qfk.read_filters(checkout)["filters"]

    assert {
        api: (entry["boolean"], entry["accepts_me"]) for api, entry in filters.items() if api != "customField<N>"
    } == {
        "flag": (True, False),
        "strategy": (True, False),
        "principal": (False, True),
        "plain": (False, False),
    }


# --- the representation and the value model of a filter ----------------------------------------------------------------

FILTER_DIR = "app/models/queries/work_packages/filter"
BASE_FILE = "app/models/queries/filters/base.rb"
PRIORITY_FILE = f"{FILTER_DIR}/priority_filter.rb"
BASE_RUBY = "class Queries::Filters::Base\n  def ar_object_filter?\n    false\n  end\n\n  def value_objects\n    []\n  end\nend\n"
PRIORITY_RUBY = """\
class Queries::WorkPackages::Filter::PriorityFilter < Queries::WorkPackages::Filter::WorkPackageFilter
  def ar_object_filter?
    true
  end

  def value_objects
    available_priorities = priorities.index_by(&:id)

    values.filter_map { |priority_id| available_priorities[priority_id.to_i] }
  end

  private

  def priorities
    @priorities ||= IssuePriority.active
  end
end
"""
PRIORITY = vm.ValueModel(
    hops=(vm.Hop(PRIORITY_FILE, "value_objects"), vm.Hop(PRIORITY_FILE, "priorities")),
    terminals=("IssuePriority",),
    models=("IssuePriority",),
)
TABLE = {"priority": (PRIORITY,)}


@pytest.fixture
def tree(checkout: Path) -> Path:
    """The `checkout` with a base class, a work package filter base and three filters: an object filter, a scalar one and
    one that inherits the empty `value_objects` of the base."""
    _write(checkout, BASE_FILE, BASE_RUBY)
    _write(
        checkout,
        f"{FILTER_DIR}/work_package_filter.rb",
        "class Queries::WorkPackages::Filter::WorkPackageFilter < ::Queries::Filters::Base\nend\n",
    )
    _write(checkout, PRIORITY_FILE, PRIORITY_RUBY)
    _write(
        checkout,
        f"{FILTER_DIR}/subject_filter.rb",
        "class Queries::WorkPackages::Filter::SubjectFilter < Queries::WorkPackages::Filter::WorkPackageFilter\nend\n",
    )
    _write(
        checkout,
        f"{FILTER_DIR}/manual_sort_filter.rb",
        "class Queries::WorkPackages::Filter::ManualSortFilter < Queries::WorkPackages::Filter::WorkPackageFilter\n"
        "  def ar_object_filter?\n    true\n  end\nend\n",
    )
    return checkout


def _edit(root: Path, relative: str, old: str, new: str) -> None:
    """Replace one unique anchor of a file: a plain `replace` would be a silent no-op for a typo."""
    path = root / relative
    text = path.read_text()
    assert text.count(old) == 1, f"{relative}: anchor {old!r} occurs {text.count(old)} times"
    path.write_text(text.replace(old, new))


def _representation(root: Path, relative: str) -> str:
    return vm.representation_of(qfk.Checkout(root), root / relative)


def _models(root: Path, table: dict | None = None, *, subject: str = "priority", release: str = "17.0") -> tuple:
    return vm.resolve_models(
        qfk.Checkout(root), release, subject, root / PRIORITY_FILE, TABLE if table is None else table
    )


def test_a_filter_is_linked_scalar_or_valueless_by_what_its_class_inherits(tree: Path) -> None:
    assert _representation(tree, PRIORITY_FILE) == "linked"
    assert _representation(tree, f"{FILTER_DIR}/subject_filter.rb") == "scalar"
    assert _representation(tree, f"{FILTER_DIR}/manual_sort_filter.rb") == "valueless"


def test_an_empty_value_filter_stays_valueless_only_while_the_inherited_value_objects_is_empty(tree: Path) -> None:
    _edit(tree, BASE_FILE, "    []\n", "    Status.all\n")

    with pytest.raises(vm.ValueObjectsChangedError, match="base.rb"):
        _representation(tree, f"{FILTER_DIR}/manual_sort_filter.rb")


def test_a_scalar_filter_is_scalar_whatever_the_inherited_value_objects_says(tree: Path) -> None:
    _edit(tree, BASE_FILE, "    []\n", "    Status.all\n")

    assert _representation(tree, f"{FILTER_DIR}/subject_filter.rb") == "scalar"


@pytest.mark.parametrize("body", ["!custom_field.nil?", "true if project", "(true)"])
def test_an_object_flag_that_is_not_a_literal_stops_the_generator(tree: Path, body: str) -> None:
    _edit(tree, PRIORITY_FILE, "    true\n", f"    {body}\n")

    with pytest.raises(vm.UnreadableRepresentationError, match="ar_object_filter"):
        _representation(tree, PRIORITY_FILE)


def test_a_class_with_no_object_flag_anywhere_stops_the_generator(tree: Path) -> None:
    (tree / BASE_FILE).write_text("class Queries::Filters::Base\nend\n")

    with pytest.raises(vm.UnreadableRepresentationError, match="ar_object_filter"):
        _representation(tree, f"{FILTER_DIR}/subject_filter.rb")


def test_a_chain_that_holds_gives_the_models_of_the_entry(tree: Path) -> None:
    assert _models(tree) == ("IssuePriority",)


def test_a_linked_class_without_an_entry_stops_the_generator(tree: Path) -> None:
    with pytest.raises(vm.MissingValueModelError, match="priority"):
        _models(tree, {})


def test_a_release_no_variant_covers_stops_the_generator(tree: Path) -> None:
    table = {"priority": (vm.ValueModel(**{**vars(PRIORITY), "since": "17.5"}),)}

    with pytest.raises(vm.MissingValueModelError, match="17.0"):
        _models(tree, table)


def test_two_variants_that_cover_one_release_stop_the_generator(tree: Path) -> None:
    with pytest.raises(vm.AmbiguousValueModelError, match="17.0"):
        _models(tree, {"priority": (PRIORITY, PRIORITY)})


def test_a_variant_applies_only_inside_its_releases(tree: Path) -> None:
    until = vm.ValueModel(**{**vars(PRIORITY), "until": "16.6"})
    since = vm.ValueModel(**{**vars(PRIORITY), "models": ("Status",), "since": "17.0"})
    table = {"priority": (until, since)}

    assert _models(tree, table, release="16.6") == ("IssuePriority",)
    assert _models(tree, table, release="17.0") == ("Status",)


def test_an_entry_for_a_filter_that_is_not_linked_in_a_release_stops_the_generator() -> None:
    with pytest.raises(vm.UnusedValueModelError, match="subject"):
        vm.ensure_not_modelled({"subject": (PRIORITY,)}, "subject", "17.0")


def test_an_entry_for_a_filter_that_is_not_linked_before_its_first_release_is_allowed() -> None:
    table = {"scored": (vm.ValueModel(**{**vars(PRIORITY), "since": "16.5"}),)}

    vm.ensure_not_modelled(table, "scored", "16.4")


def test_an_entry_no_release_used_stops_the_generator() -> None:
    with pytest.raises(vm.UnusedValueModelError, match="orphan"):
        vm.ensure_every_entry_used({"priority": (PRIORITY,), "orphan": (PRIORITY,)}, {"priority"})


def test_a_file_of_a_chain_that_is_gone_stops_the_generator(tree: Path) -> None:
    table = {"priority": (vm.ValueModel(**{**vars(PRIORITY), "hops": (vm.Hop("app/gone.rb", "value_objects"),)}),)}

    with pytest.raises(vm.MissingSourceFileError, match="app/gone.rb"):
        _models(tree, table)


def test_a_hop_whose_method_the_file_does_not_define_stops_the_generator(tree: Path) -> None:
    _edit(tree, PRIORITY_FILE, "def priorities", "def prios")

    with pytest.raises(vm.HopMethodMissingError, match="priorities"):
        _models(tree)


def test_a_hop_the_previous_body_does_not_name_stops_the_generator(tree: Path) -> None:
    _edit(tree, PRIORITY_FILE, "priorities.index_by", "[].index_by")

    with pytest.raises(vm.HopNotReachedError, match="priorities"):
        _models(tree)


def test_a_hop_name_that_is_only_the_tail_of_a_longer_name_is_not_named(tree: Path) -> None:
    _edit(tree, PRIORITY_FILE, " priorities.index_by", " all_priorities.index_by")

    with pytest.raises(vm.HopNotReachedError, match="priorities"):
        _models(tree)


def test_priority_mapped_to_status_is_rejected_by_the_terminal_check(tree: Path) -> None:
    forged = vm.ValueModel(**{**vars(PRIORITY), "terminals": ("Status",), "models": ("Status",)})

    with pytest.raises(vm.TerminalNotFoundError, match="Status"):
        _models(tree, {"priority": (forged,)})


def test_a_terminal_that_occurs_elsewhere_in_the_file_does_not_satisfy_the_last_hop(tree: Path) -> None:
    _edit(tree, PRIORITY_FILE, "IssuePriority.active", "Priority.active")
    _edit(tree, PRIORITY_FILE, "  private\n", "  def unrelated\n    IssuePriority.none\n  end\n\n  private\n")

    with pytest.raises(vm.TerminalNotFoundError, match="IssuePriority"):
        _models(tree)


def test_a_terminal_must_be_the_whole_constant_not_the_tail_of_a_namespaced_one(tree: Path) -> None:
    _edit(tree, PRIORITY_FILE, "IssuePriority.active", "Legacy::IssuePriority.active")

    with pytest.raises(vm.TerminalNotFoundError, match="IssuePriority"):
        _models(tree)


def test_a_terminal_may_follow_a_leading_double_colon(tree: Path) -> None:
    _edit(tree, PRIORITY_FILE, "IssuePriority.active", "::IssuePriority.active")

    assert _models(tree) == ("IssuePriority",)


def test_the_first_hop_must_be_where_the_class_gets_its_value_objects(tree: Path) -> None:
    _write(
        tree,
        f"{FILTER_DIR}/shadowing_filter.rb",
        "class Queries::WorkPackages::Filter::ShadowingFilter < Queries::WorkPackages::Filter::PriorityFilter\n"
        "  def value_objects\n    []\n  end\nend\n",
    )

    with pytest.raises(vm.NotEffectiveDefinitionError, match="shadowing_filter.rb"):
        vm.resolve_models(qfk.Checkout(tree), "17.0", "priority", tree / f"{FILTER_DIR}/shadowing_filter.rb", TABLE)


def test_a_method_defined_twice_in_one_file_stops_the_generator(tree: Path) -> None:
    _edit(tree, PRIORITY_FILE, "  private\n", "  def priorities\n    []\n  end\n\n  private\n")

    with pytest.raises(vm.AmbiguousMethodError, match="priorities"):
        _models(tree)


CASE_RUBY = """\
module Queries::Filters::Shared::CustomFields
  class ListOptional
    def value_objects
      case field_format
      when "version"
        ::Version.where(id: values)
      when "list"
        custom_field.custom_options.where(id: values)
      else
        super
      end
    end
  end
end
"""
CASE_FILE = "app/models/queries/filters/shared/custom_fields/list_optional.rb"


def _branch_model(branch: str, terminal: str) -> dict:
    return {
        f"customField<N>:{branch}": (
            vm.ValueModel(
                hops=(vm.Hop(CASE_FILE, "value_objects"),), terminals=(terminal,), models=("X",), branch=branch
            ),
        )
    }


@pytest.fixture
def case_tree(tree: Path) -> Path:
    _write(tree, CASE_FILE, CASE_RUBY)
    return tree


def _case_models(root: Path, branch: str, terminal: str) -> tuple:
    return vm.resolve_models(
        qfk.Checkout(root),
        "17.0",
        f"customField<N>:{branch}",
        root / CASE_FILE,
        _branch_model(branch, terminal),
    )


@pytest.mark.parametrize(("branch", "terminal"), [("version", "Version"), ("list", "custom_options")])
def test_a_format_branch_is_checked_against_its_own_branch(case_tree: Path, branch: str, terminal: str) -> None:
    assert _case_models(case_tree, branch, terminal) == ("X",)


@pytest.mark.parametrize(("branch", "terminal"), [("version", "custom_options"), ("list", "Version")])
def test_a_terminal_that_only_the_other_branch_holds_stops_the_generator(
    case_tree: Path, branch: str, terminal: str
) -> None:
    with pytest.raises(vm.TerminalNotFoundError, match=terminal):
        _case_models(case_tree, branch, terminal)


def test_a_branch_the_body_does_not_have_stops_the_generator(case_tree: Path) -> None:
    with pytest.raises(vm.TerminalNotFoundError, match="user"):
        _case_models(case_tree, "user", "Version")


def test_a_value_model_that_names_no_model_or_no_terminal_is_a_table_error() -> None:
    with pytest.raises(ValueError, match="models"):
        vm.ValueModel(hops=PRIORITY.hops, terminals=("IssuePriority",), models=())
    with pytest.raises(ValueError, match="terminals"):
        vm.ValueModel(hops=PRIORITY.hops, terminals=(), models=("IssuePriority",))
    with pytest.raises(ValueError, match="value_objects"):
        vm.ValueModel(hops=(vm.Hop(PRIORITY_FILE, "priorities"),), terminals=("X",), models=("X",))


class _Collections:
    def __init__(self, found: dict[str, set[str]]) -> None:
        self.found = found

    def collections_of(self, model: str) -> frozenset[str]:
        if model not in self.found:
            raise RuntimeError(f"{model}: no path helper")
        return frozenset(self.found[model])


def _facts(
    root: Path, collections: _Collections, *, data: dict | None = None, release: str = "17.0", table: dict | None = None
) -> dict:
    data = data or {"filters": {"priority": {"file": PRIORITY_FILE}}, "formats": {}}
    return vm.value_facts(qfk.Checkout(root), lambda: collections, release, data, TABLE if table is None else table)


def test_the_facts_of_a_linked_filter_are_its_representation_models_and_collections(tree: Path) -> None:
    facts = _facts(tree, _Collections({"IssuePriority": {"priorities"}}))

    assert facts["filters"] == {
        "priority": {"representation": "linked", "value_models": ["IssuePriority"], "value_collections": ["priorities"]}
    }


def test_a_model_without_a_path_helper_in_a_release_where_the_filter_exists_stops_the_generator(tree: Path) -> None:
    with pytest.raises(RuntimeError, match="IssuePriority: no path helper"):
        _facts(tree, _Collections({}))


def test_a_model_without_a_path_helper_is_not_asked_in_a_release_where_the_filter_class_is_absent(tree: Path) -> None:
    data = {"filters": {}, "formats": {}}

    assert _facts(tree, _Collections({}), data=data)["filters"] == {}


def test_a_scalar_filter_has_a_representation_and_no_collections(tree: Path) -> None:
    data = {"filters": {"subject": {"file": f"{FILTER_DIR}/subject_filter.rb"}}, "formats": {}}

    assert _facts(tree, _Collections({}), data=data)["filters"] == {"subject": {"representation": "scalar"}}


def test_an_entry_for_a_filter_that_turns_out_scalar_stops_the_generator(tree: Path) -> None:
    data = {"filters": {"subject": {"file": f"{FILTER_DIR}/subject_filter.rb"}}, "formats": {}}

    with pytest.raises(vm.UnusedValueModelError, match="subject"):
        _facts(tree, _Collections({}), data=data, table={"subject": (PRIORITY,)})


def test_a_linked_class_the_table_does_not_know_stops_the_generator_with_the_missing_entry(tree: Path) -> None:
    with pytest.raises(vm.MissingValueModelError, match="priority"):
        _facts(tree, _Collections({"IssuePriority": {"priorities"}}), table={})


def test_the_custom_field_formats_are_keyed_by_their_subfilter_class(case_tree: Path) -> None:
    _write(
        case_tree,
        "app/models/queries/filters/shared/custom_fields/base.rb",
        "class Queries::Filters::Shared::CustomFields::Base < Queries::Filters::Base\nend\n",
    )
    data = {
        "filters": {},
        "formats": {"string": {"subfilter": "Queries::Filters::Shared::CustomFields::Base"}},
    }

    assert _facts(case_tree, _Collections({}), data=data)["formats"] == {"string": {"representation": "scalar"}}


def test_the_representation_of_a_key_that_differs_by_release_is_linked_where_one_release_links_it() -> None:
    assert qfk.merged_representation("scored_list", {"scalar", "linked"}) == "linked"
    assert qfk.merged_representation("manualSort", {"valueless"}) == "valueless"


def test_a_key_that_is_scalar_in_one_release_and_valueless_in_another_stops_the_generator() -> None:
    with pytest.raises(qfk.RepresentationConflictError, match="odd"):
        qfk.merged_representation("odd", {"scalar", "valueless"})


# --- the snapshot's representation and value collections --------------------------------------------------------------


def _subjects(snapshot: dict) -> dict[str, dict]:
    return qfk.value_subjects(snapshot)


def test_every_filter_key_and_format_of_the_snapshot_has_a_representation() -> None:
    subjects = _subjects(SNAPSHOT)

    assert {"representation"} <= {field for entry in subjects.values() for field in entry}
    assert all(entry["representation"] in {"linked", "scalar", "valueless"} for entry in subjects.values())
    assert qfk.CUSTOM_FIELD_PATTERN not in subjects
    assert set(subjects) == (set(FILTERS) - {qfk.CUSTOM_FIELD_PATTERN}) | {
        f"{qfk.CUSTOM_FIELD_PATTERN}:{name}" for name in SNAPSHOT["custom_field_formats"]
    }


def test_the_collections_and_models_are_recorded_for_the_linked_subjects_only() -> None:
    for subject, entry in _subjects(SNAPSHOT).items():
        linked = entry["representation"] == "linked"
        assert ("value_collections" in entry) is linked, subject
        assert ("value_models" in entry) is linked, subject
        assert not linked or (entry["value_collections"] and entry["value_models"]), subject


def test_the_manual_sort_filter_is_valueless_and_the_storage_filters_are_scalar_although_their_value_model_is_id() -> (
    None
):
    subjects = _subjects(SNAPSHOT)

    assert subjects["manualSort"]["representation"] == "valueless"
    assert {key: subjects[key]["representation"] for key in ("storage", "linkableToStorage", "fileLinkOrigin")} == {
        "storage": "scalar",
        "linkableToStorage": "scalar",
        "fileLinkOrigin": "scalar",
    }


def test_the_shipped_names_module_carries_the_representation_and_the_collections_of_the_snapshot() -> None:
    subjects = _subjects(SNAPSHOT)

    assert stored_filter_names.REPRESENTATION == {key: entry["representation"] for key, entry in subjects.items()}
    assert stored_filter_names.VALUE_COLLECTIONS == {
        key: frozenset(entry["value_collections"]) for key, entry in subjects.items() if "value_collections" in entry
    }


def test_every_entry_of_the_value_models_is_a_linked_subject_of_the_snapshot() -> None:
    assert set(vm.VALUE_MODELS) == qfk.linked_subjects(SNAPSHOT)
    vm.ensure_every_entry_used(vm.VALUE_MODELS, qfk.linked_subjects(SNAPSHOT))


def test_the_collections_of_a_key_are_the_union_over_every_release_that_has_it() -> None:
    assert FILTERS["project"]["value_collections"] == ["portfolios", "programs", "projects"]
    assert FILTERS["sprint"]["value_collections"] == ["sprints"]
