"""The project sorts that read other entities, against the server sources of every pinned release.

`tools/api-check/project_orders.py` reads the providers of the latest activity and the bodies the owner rows of
`project_columns` were judged on, and pins both per release in `project_orders.json`. This file tests the extractor on
a small checkout, the snapshot against the owner tables (every provider has a row, and a row that no result field can
carry names a field no result class has), and, where the checkouts exist, the snapshot against the sources.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import op_sources
import pytest
from _entity_fields import entity_fields

from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY
from openproject_ce_mcp.project_columns import (
    LATEST_ACTIVITY_PROVIDERS,
    REQUIRED_DISK_SPACE_SUMMANDS,
    NoField,
)

_PATH = Path(__file__).resolve().parents[2] / "tools" / "api-check" / "project_orders.py"
_spec = importlib.util.spec_from_file_location("project_orders", _PATH)
po = importlib.util.module_from_spec(_spec)
sys.modules["project_orders"] = po
_spec.loader.exec_module(po)

SNAPSHOT = json.loads(po.SNAPSHOT.read_text())

# The entities a NoField row names that have no hide setting on this line; an entity in this tuple and in
# `HIDE_FIELD_ENV_BY_ENTITY` at once, or in neither, fails the test below, so a typo cannot give a silent green.
ABSENT_ON_THIS_LINE = ("revision", "budget", "repository")


def _no_field_rows() -> list[tuple[str, NoField]]:
    rows = [(f"{model}.{attribute}", row) for (model, attribute), row in LATEST_ACTIVITY_PROVIDERS.items()]
    rows += list(REQUIRED_DISK_SPACE_SUMMANDS.items())
    return [(name, row) for name, row in rows if isinstance(row, NoField)]


# --- the snapshot against the owner tables ------------------------------------------------------------------------


def test_every_provider_of_the_snapshot_has_a_row_and_no_row_names_another() -> None:
    providers = {(call["model"], call["attribute"]) for call in SNAPSHOT["registrations"]}

    assert sorted(providers ^ set(LATEST_ACTIVITY_PROVIDERS)) == []


def test_the_registrations_were_read_the_same_on_every_release() -> None:
    assert all("versions" not in call for call in SNAPSHOT["registrations"])


@pytest.mark.parametrize(("name", "row"), _no_field_rows(), ids=lambda value: value if isinstance(value, str) else "")
def test_a_value_no_field_shows_is_a_value_no_result_class_has(name: str, row: NoField) -> None:
    assert sorted(set(row.fields) & entity_fields(row.entity)) == [], f"{name}: {row.entity} shows {row.fields}"
    assert (row.entity in HIDE_FIELD_ENV_BY_ENTITY) != (row.entity in ABSENT_ON_THIS_LINE), row.entity
    assert bool(entity_fields(row.entity)) == (row.entity in HIDE_FIELD_ENV_BY_ENTITY), (
        f"{row.entity}: a hide entity needs result classes the row is judged against, and an absent one has none"
    )


def test_the_summands_of_the_disk_space_order_are_the_rows_of_the_table() -> None:
    for variant in SNAPSHOT["definitions"]["RequiredDiskSpaceOrder"]["variants"]:
        assert len(re.findall(r"COALESCE\(", variant["text"])) == len(REQUIRED_DISK_SPACE_SUMMANDS)


def test_no_release_shows_the_phase_dates_the_phase_order_reads() -> None:
    for variant in SNAPSHOT["definitions"]["ProjectPhaseRepresenter"]["variants"]:
        assert "start_date" not in (variant["text"] or "") and "finish_date" not in (variant["text"] or "")
    for variant in SNAPSHOT["definitions"]["ProjectPhaseOrder"]["variants"]:
        assert "start_date" in variant["text"] and "finish_date" in variant["text"]


def test_the_phase_representer_shows_the_active_flag_the_phase_owner_names() -> None:
    shown = [v for v in SNAPSHOT["definitions"]["ProjectPhaseRepresenter"]["variants"] if v["text"] is not None]

    assert shown and all("property :active" in [line.strip() for line in v["text"].splitlines()] for v in shown)


def test_the_work_package_id_sort_is_the_default_sort_on_every_release() -> None:
    for variant in SNAPSHOT["definitions"]["Query#set_default_sort"]["variants"]:
        assert "[%w[id asc]]" in variant["text"]
    for variant in SNAPSHOT["definitions"]["Query::SortCriteria#criteria_with_default_order"]["variants"]:
        assert '["id", false]' in variant["text"]


@pytest.mark.skipif(
    bool(op_sources.checkout_problems(dict(SNAPSHOT["pins"]), op_sources.SOURCES)),
    reason="the snapshot's source checkouts are not under op-sources/",
)
def test_the_snapshot_is_what_the_sources_say() -> None:
    assert po.build(dict(SNAPSHOT["pins"])) == SNAPSHOT


# --- the extractor on a small checkout ----------------------------------------------------------------------------

SIGNATURE = (
    "module OpenProject\n"
    "  module ProjectLatestActivity\n"
    "    class << self\n"
    "      def register(on:, attribute: :updated_at, chain: [], project_id_attribute: :project_id)\n"
    "        @registered ||= Set.new\n"
    "      end\n"
    "    end\n"
    "  end\n"
    "end\n"
)
ORDER = Path("app/order.rb")
ORDER_DEFINITIONS = {"Order": po.Definition(ORDER.as_posix(), po._class("Order"))}


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _order(summand: str = "a") -> str:
    return f"# header\n\nclass Order\n  # a comment\n  def call\n    {summand}\n  end\nend\n"


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    _write(tmp_path, po.SIGNATURE_FILE, SIGNATURE)
    _write(
        tmp_path,
        "config/initializers/activity.rb",
        "Rails.application.reloader.to_prepare do\n"
        '  OpenProject::ProjectLatestActivity.register on: "WorkPackage"\n\n'
        '  # OpenProject::ProjectLatestActivity.register on: "Commented"\n'
        '  OpenProject::ProjectLatestActivity.register on: "Changeset",\n'
        '                                              chain: "Repository",\n'
        "                                              attribute: :committed_on\n"
        '  OpenProject::ProjectLatestActivity.register on: "WikiPage",\n'
        "                                              chain: %w(Wiki),\n"
        "                                              project_id_attribute: :id\n"
        "end\n",
    )
    _write(
        tmp_path,
        "modules/m/lib/m/engine.rb",
        'config.to_prepare do\n  OpenProject::ProjectLatestActivity.register on: "Meeting"\nend\n',
    )
    _write(tmp_path, ORDER.as_posix(), _order())
    return tmp_path


def _by_model(root: Path) -> dict[str, dict]:
    return {call["model"]: call for call in po.read_registrations(root)}


def test_the_default_attribute_is_read_from_the_signature(checkout: Path) -> None:
    assert _by_model(checkout)["WorkPackage"]["attribute"] == "updated_at"

    _write(checkout, po.SIGNATURE_FILE, SIGNATURE.replace("attribute: :updated_at", "attribute: :touched_at"))

    assert _by_model(checkout)["WorkPackage"]["attribute"] == "touched_at"


def test_an_explicit_attribute_chain_and_project_id_attribute_are_read(checkout: Path) -> None:
    calls = _by_model(checkout)

    assert (calls["Changeset"]["attribute"], calls["Changeset"]["chain"]) == ("committed_on", ["Repository"])
    assert (calls["WikiPage"]["chain"], calls["WikiPage"]["project_id_attribute"]) == (["Wiki"], "id")
    assert calls["WorkPackage"]["chain"] == [] and calls["WorkPackage"]["project_id_attribute"] == "project_id"


def test_a_registration_in_a_module_engine_is_found_and_a_commented_one_is_not(checkout: Path) -> None:
    calls = _by_model(checkout)

    assert calls["Meeting"]["file"] == "modules/m/lib/m/engine.rb"
    assert "Commented" not in calls


def test_a_call_the_tool_cannot_read_is_an_error_not_a_skip(checkout: Path) -> None:
    _write(
        checkout,
        "config/initializers/activity.rb",
        "OpenProject::ProjectLatestActivity.register(**options)\n",
    )

    with pytest.raises(po.UnreadableRegistrationError, match="cannot read the arguments"):
        po.read_registrations(checkout)


def test_a_call_without_a_model_is_an_error(checkout: Path) -> None:
    _write(checkout, "config/initializers/activity.rb", "OpenProject::ProjectLatestActivity.register attribute: :x\n")

    with pytest.raises(po.UnreadableRegistrationError, match="no `on:` model"):
        po.read_registrations(checkout)


def test_a_signature_without_a_default_attribute_is_an_error(checkout: Path) -> None:
    _write(checkout, po.SIGNATURE_FILE, SIGNATURE.replace("attribute: :updated_at", "attribute:"))

    with pytest.raises(po.UnreadableRegistrationError, match="no default for `attribute`"):
        po.read_registrations(checkout)


def test_the_body_of_a_definition_loses_comments_and_blank_lines_and_stops_at_its_own_end(checkout: Path) -> None:
    body = po.read_definition(checkout, ORDER_DEFINITIONS["Order"])

    assert body == ["class Order", "  def call", "    a", "  end", "end"]


@pytest.mark.parametrize("edited", [1, 2, 3])
def test_a_change_on_any_line_of_a_pinned_body_changes_what_is_read(checkout: Path, edited: int) -> None:
    before = po.read_definition(checkout, ORDER_DEFINITIONS["Order"])
    lines = (checkout / ORDER).read_text().splitlines()
    body_lines = [i for i, line in enumerate(lines) if line.strip() and not line.strip().startswith("#")]
    lines[body_lines[edited]] += " # no\n    changed = 1"
    _write(checkout, ORDER.as_posix(), "\n".join(lines) + "\n")

    assert po.read_definition(checkout, ORDER_DEFINITIONS["Order"]) != before


def test_the_pinned_definitions_are_the_ones_the_owner_rows_were_judged_on() -> None:
    assert set(po.DEFINITIONS) == {
        "Projects::Activity",
        "OpenProject::ProjectLatestActivity",
        "LatestActivityAtOrder",
        "RequiredDiskSpaceOrder",
        "ProjectPhaseOrder",
        "Project.wiki_storage_sql",
        "Project.work_package_storage_sql",
        "ProjectPhaseRepresenter",
        "Query.new_default",
        "Query#set_default_sort",
        "WorkPackageCollectionFromQueryParamsService#call",
        "Query::SortCriteria#criteria_with_default_order",
        "PropertySelect id entry",
    }
    assert set(SNAPSHOT["definitions"]) == set(po.DEFINITIONS)


def test_a_definition_that_is_not_found_once_is_an_error(checkout: Path) -> None:
    _write(checkout, ORDER.as_posix(), _order() + "class Order\nend\n")

    with pytest.raises(po.UnreadableDefinitionError, match="2 lines match"):
        po.read_definition(checkout, ORDER_DEFINITIONS["Order"])


def test_a_definition_without_a_closing_line_is_an_error(checkout: Path) -> None:
    _write(checkout, ORDER.as_posix(), "class Order\n  def call\n  end\n")

    with pytest.raises(po.UnreadableDefinitionError, match="no closing line"):
        po.read_definition(checkout, ORDER_DEFINITIONS["Order"])


def test_an_optional_definition_is_recorded_as_absent_and_a_required_one_is_an_error(tmp_path: Path) -> None:
    optional = po.Definition("app/x.rb", po._class("X"), optional=True)

    assert po.read_definition(tmp_path, optional) is None
    with pytest.raises(po.UnreadableDefinitionError, match="missing"):
        po.read_definition(tmp_path, po.Definition("app/x.rb", po._class("X")))


def test_a_release_without_an_optional_file_is_a_variant_of_its_own(tmp_path: Path) -> None:
    definitions = {"Rep": po.Definition("app/rep.rb", po._class("Rep"), optional=True)}
    for release in ("1.0", "1.1"):
        _write(tmp_path / release, po.SIGNATURE_FILE, SIGNATURE)
        _write(tmp_path / release, "config/initializers/activity.rb", "")
    _write(tmp_path / "1.1", "app/rep.rb", "class Rep\nend\n")

    built = po.build({"1.0": "v1.0", "1.1": "v1.1"}, tmp_path, definitions)

    assert [(v["versions"], v["text"]) for v in built["definitions"]["Rep"]["variants"]] == [
        (["1.0"], None),
        (["1.1"], "class Rep\nend"),
    ]


def test_a_line_that_starts_with_an_interpolation_is_code_not_a_comment(checkout: Path) -> None:
    _write(checkout, ORDER.as_posix(), "class Order\n  def call\n    <<~SQL\n      #{joins}\n    SQL\n  end\nend\n")

    assert "      #{joins}" in po.read_definition(checkout, ORDER_DEFINITIONS["Order"])


def test_a_missing_registration_file_is_an_error_not_an_empty_list(tmp_path: Path) -> None:
    _write(tmp_path, po.SIGNATURE_FILE, SIGNATURE)

    with pytest.raises(po.UnreadableRegistrationError, match="config/initializers/activity.rb: missing"):
        po.read_registrations(tmp_path)


def _release(root: Path, registrations: str, summand: str) -> None:
    _write(root, po.SIGNATURE_FILE, SIGNATURE)
    _write(root, "config/initializers/activity.rb", registrations)
    _write(root, ORDER.as_posix(), _order(summand))


def test_two_releases_are_one_entry_where_they_agree_and_name_their_versions_where_they_differ(tmp_path: Path) -> None:
    both = 'OpenProject::ProjectLatestActivity.register on: "WorkPackage"\n'
    extra = 'OpenProject::ProjectLatestActivity.register on: "News"\n'
    _release(tmp_path / "1.0", both, "a")
    _release(tmp_path / "1.1", both + extra, "b")

    built = po.build({"1.0": "v1.0", "1.1": "v1.1"}, tmp_path, ORDER_DEFINITIONS)

    registrations = {call["model"]: call for call in built["registrations"]}
    assert "versions" not in registrations["WorkPackage"]
    assert registrations["News"]["versions"] == ["1.1"]
    variants = built["definitions"]["Order"]["variants"]
    assert [(v["versions"], v["text"].splitlines()[2].strip()) for v in variants] == [(["1.0"], "a"), (["1.1"], "b")]


def test_a_changed_body_fails_the_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sources = tmp_path / "sources"
    _release(sources / "1.0", 'OpenProject::ProjectLatestActivity.register on: "WorkPackage"\n', "a")
    monkeypatch.setattr(op_sources, "SOURCES", sources)
    monkeypatch.setattr(op_sources, "pinned_versions", lambda: {"1.0": "v1.0"})
    monkeypatch.setattr(po.error_keys, "read_tags", lambda versions: {version: f"v{version}" for version in versions})
    monkeypatch.setattr(po, "DEFINITIONS", ORDER_DEFINITIONS)
    monkeypatch.setattr(po, "SNAPSHOT", tmp_path / "snapshot.json")

    assert po.main(["--check"]) == 1
    assert po.main(["--write"]) == 0
    assert po.main(["--check"]) == 0

    _write(sources / "1.0", ORDER.as_posix(), _order("changed"))

    assert po.main(["--check"]) == 1
