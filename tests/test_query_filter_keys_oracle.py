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
