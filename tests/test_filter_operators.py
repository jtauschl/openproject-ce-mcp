"""`tools/api-check/filter_operators.py` on small source trees: how a filter and a custom field format get their operators.

The reader follows the server's own resolution (the nearest `available_operators` or `type_strategy` in Ruby lookup order,
else the strategy of the filter's `type`; the strategy's symbols sliced by its operator map), so each form it reads has a
tree here that proves it, and each form it does not read is listed in `problems` instead of becoming a default. The proof
against the real sources is `test_query_filter_keys_oracle.py` and the live comparison in
`tests/integration/test_stored_query_filter_names.py`.
"""

from __future__ import annotations

from pathlib import Path

import filter_operators as fo
import pytest
import query_filter_keys as qfk

OPERATORS = "app/models/queries/operators"
STRATEGIES = "app/models/queries/filters/strategies"
FILTERS = "app/models/queries/work_packages/filter"
SHARED = "app/models/queries/filters/shared"


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _operator(root: Path, relative: str, name: str, symbol: str | None, parent: str = "Base", nested: str = "") -> None:
    body = f"    set_symbol {symbol}\n" if symbol else ""
    _write(
        root,
        f"{OPERATORS}/{relative}.rb",
        f"module Queries::Operators{nested}\n  class {name} < {parent}\n{body}  end\nend\n",
    )


def _strategy(root: Path, relative: str, name: str, body: str, parent: str = "BaseStrategy") -> None:
    _write(
        root,
        f"{STRATEGIES}/{relative}.rb",
        f"module Queries::Filters::Strategies\n  class {name} < {parent}\n{body}  end\nend\n",
    )


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A source tree with the operator classes, the global map, the strategies and a few filters the tests extend."""
    root = tmp_path
    _write(
        root,
        "app/models/relation.rb",
        'class Relation\n  TYPE_RELATES = "relates"\n  TYPE_BLOCKS = "blocks"\n  TYPE_PARENT = "parent"\n'
        "  TYPES = {\n    TYPE_RELATES => {\n      name: 1\n    },\n    TYPE_BLOCKS => {\n      name: 2\n    }\n  }.freeze\nend\n",
    )
    _write(root, f"{OPERATORS}/base.rb", "module Queries::Operators\n  class Base\n  end\nend\n")
    _operator(root, "equals", "Equals", '"="')
    _operator(root, "equals_or", "EqualsOr", None, parent="Equals")
    _operator(root, "not_equals", "NotEquals", '"!"')
    _operator(root, "all", "All", '"*"')
    _operator(root, "all_and_non_blank", "AllAndNonBlank", None, parent="All")
    _operator(root, "none", "None", '"!*"')
    _operator(root, "contains", "Contains", '"~"')
    _operator(root, "relates", "Relates", "::Relation::TYPE_RELATES")
    _operator(root, "blocks", "Blocks", "::Relation::TYPE_BLOCKS")
    _operator(root, "open_work_packages", "OpenWorkPackages", '"o"')
    _operator(root, "ordered_work_packages", "OrderedWorkPackages", '"ow"')
    _operator(
        root, "versions/open_status", "OpenStatus", '"o"', parent="::Queries::Operators::Base", nested="::Versions"
    )
    _write(
        root,
        "app/models/queries/operators.rb",
        "module Queries::Operators\n  OPERATORS = [\n    Queries::Operators::Equals,\n    Queries::Operators::NotEquals,\n"
        "    Queries::Operators::All,\n    Queries::Operators::None,\n    Queries::Operators::Contains,\n"
        "    Queries::Operators::Relates,\n    Queries::Operators::Blocks\n  ].index_by { |o| o.symbol.to_s }.freeze\nend\n",
    )
    _write(
        root,
        "app/models/queries/filters/strategies/base_strategy.rb",
        "module Queries::Filters::Strategies\n  class BaseStrategy\n  end\nend\n",
    )
    _strategy(root, "list", "List", '    self.supported_operators = ["=", "!"]\n')
    _strategy(root, "list_optional", "ListOptional", "    self.supported_operators = %w[= ! * !*]\n", parent="List")
    _strategy(root, "string", "String", '    self.supported_operators = ["=", "~", "!"]\n')
    _write(
        root,
        "app/models/queries/filters.rb",
        "module Queries::Filters\n  STRATEGIES = {\n    list: Queries::Filters::Strategies::List,\n"
        "    list_optional: Queries::Filters::Strategies::ListOptional,\n    string: Queries::Filters::Strategies::String,\n"
        "    inexistent: Queries::Filters::Strategies::List\n  }.freeze\nend\n",
    )
    _write(
        root,
        "app/models/queries/filters/base.rb",
        "class Queries::Filters::Base\n  def available_operators\n    type_strategy.supported_operator_classes\n  end\nend\n",
    )
    return root


def _filter(root: Path, name: str, body: str, parent: str = "Queries::Filters::Base", includes: str = "") -> None:
    _write(
        root,
        f"{FILTERS}/{name}.rb",
        f"class Queries::WorkPackages::Filter::{_camel(name)} < {parent}\n{includes}{body}end\n",
    )


def _camel(name: str) -> str:
    return "".join(word.capitalize() for word in name.split("_"))


def _operators(root: Path, name: str, kind: str | None = None):
    reader = fo.OperatorReader(qfk.Checkout(root))
    found = reader.filter_operators(f"Queries::WorkPackages::Filter::{_camel(name)}", kind)
    return found, reader.problems


def _symbols(found) -> list[str]:
    return sorted(found.symbols)


def test_the_strategy_of_the_type_gives_the_operators_of_a_plain_filter(tree: Path) -> None:
    _filter(tree, "plain_filter", "")

    found, problems = _operators(tree, "plain_filter", "list")

    assert _symbols(found) == ["!", "="] and problems == []
    assert found.classes["="] == {"Queries::Operators::Equals"}


def test_an_available_operators_override_lists_operator_classes_by_symbol(tree: Path) -> None:
    _filter(
        tree,
        "state_filter",
        "  def available_operators\n    [Queries::Operators::OpenWorkPackages,\n     Queries::Operators::EqualsOr,\n"
        "     Queries::Operators::NotEquals]\n  end\n",
    )

    found, problems = _operators(tree, "state_filter", "list")

    assert _symbols(found) == ["!", "=", "o"] and problems == []
    assert found.classes["="] == {"Queries::Operators::EqualsOr"}


def test_an_empty_available_operators_list_is_an_override_not_a_missing_one(tree: Path) -> None:
    _filter(tree, "empty_filter", "  def available_operators\n    []\n  end\n")

    found, problems = _operators(tree, "empty_filter", "list")

    assert _symbols(found) == [] and problems == []


def test_a_type_strategy_override_beats_the_type(tree: Path) -> None:
    _strategy(
        tree,
        "relation",
        "Relation",
        '    self.supported_operators = ::Relation::TYPES.keys + [::Relation::TYPE_PARENT, "children"]\n',
    )
    _filter(
        tree,
        "relatable_filter",
        "  def type_strategy\n    @type_strategy ||= Queries::Filters::Strategies::Relation.new(self)\n  end\n",
    )

    found, problems = _operators(tree, "relatable_filter", "string")

    assert problems == []
    assert _symbols(found) == ["blocks", "relates"]


def test_the_nearest_definition_in_ruby_lookup_order_wins(tree: Path) -> None:
    for name, symbol in (("first", "OpenWorkPackages"), ("second", "OrderedWorkPackages")):
        _write(
            tree,
            f"{FILTERS}/{name}_mixin.rb",
            f"module Queries::WorkPackages::Filter::{_camel(name)}Mixin\n  def available_operators\n    [Queries::Operators::{symbol}]\n  end\nend\n",
        )
    _write(
        tree,
        f"{FILTERS}/parent_filter.rb",
        "class Queries::WorkPackages::Filter::ParentFilter < Queries::Filters::Base\n  def available_operators\n    [Queries::Operators::Equals]\n  end\nend\n",
    )
    _filter(
        tree,
        "child_filter",
        "",
        parent="Queries::WorkPackages::Filter::ParentFilter",
        includes="  include Queries::WorkPackages::Filter::FirstMixin\n  include Queries::WorkPackages::Filter::SecondMixin\n",
    )
    _filter(
        tree,
        "own_filter",
        "  def available_operators\n    [Queries::Operators::All]\n  end\n",
        parent="Queries::WorkPackages::Filter::ParentFilter",
    )

    child, _ = _operators(tree, "child_filter", "list")
    own, _ = _operators(tree, "own_filter", "list")

    assert _symbols(child) == ["ow"], "the module included last is searched first"
    assert _symbols(own) == ["*"], "the class's own definition beats its superclass"


def test_the_superclass_decides_where_no_module_does(tree: Path) -> None:
    _filter(tree, "parent_filter", "  def available_operators\n    [Queries::Operators::Equals]\n  end\n")
    _filter(tree, "child_filter", "", parent="Queries::WorkPackages::Filter::ParentFilter")

    found, _ = _operators(tree, "child_filter", "list")

    assert _symbols(found) == ["="]


def test_a_symbol_the_operator_map_does_not_know_is_dropped_like_the_servers_slice(tree: Path) -> None:
    _strategy(tree, "wide", "Wide", '    self.supported_operators = ["=", "o", "zz"]\n')
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "wide: Queries::Filters::Strategies::Wide,\n    inexistent:"),
    )
    _filter(tree, "wide_filter", "")

    found, problems = _operators(tree, "wide_filter", "wide")

    assert _symbols(found) == ["="] and problems == []


def test_a_supported_operators_list_extends_the_list_of_another_strategy(tree: Path) -> None:
    _strategy(tree, "extended", "Extended", '    self.supported_operators = List.supported_operators + ["~"]\n')
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "extended: Queries::Filters::Strategies::Extended,\n    inexistent:"),
    )
    _filter(tree, "extended_filter", "")

    found, problems = _operators(tree, "extended_filter", "extended")

    assert _symbols(found) == ["!", "=", "~"] and problems == []


def test_a_module_hook_that_assigns_the_operators_is_read_for_the_strategy_that_includes_it(tree: Path) -> None:
    _write(
        tree,
        f"{STRATEGIES}/numeric.rb",
        'module Queries::Filters::Strategies\n  module Numeric\n    def self.included(base)\n      base.supported_operators = ["=", "!", "*"]\n    end\n  end\nend\n',
    )
    _write(
        tree,
        f"{STRATEGIES}/counted.rb",
        "module Queries::Filters::Strategies\n  class Counted < BaseStrategy\n    include Numeric\n  end\nend\n",
    )
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "counted: Queries::Filters::Strategies::Counted,\n    inexistent:"),
    )
    _filter(tree, "counted_filter", "")

    found, problems = _operators(tree, "counted_filter", "counted")

    assert _symbols(found) == ["!", "*", "="] and problems == []


@pytest.mark.parametrize(
    ("form", "body"),
    [
        (
            "assignment",
            '    def operator_map\n      super_value = super.dup\n      super_value["="] = ::Queries::Operators::EqualsOr\n'
            '      super_value["*"] = ::Queries::Operators::AllAndNonBlank\n\n      super_value\n    end\n',
        ),
        (
            "tap",
            '    def operator_map\n      super.dup.tap do |super_value|\n        super_value["="] = ::Queries::Operators::EqualsOr\n'
            '        super_value["*"] = ::Queries::Operators::AllAndNonBlank\n      end\n    end\n',
        ),
        (
            "merge",
            '    def operator_map\n      super.dup.merge(\n        "=" => ::Queries::Operators::EqualsOr,\n'
            '        "*" => ::Queries::Operators::AllAndNonBlank\n      )\n    end\n',
        ),
    ],
)
def test_an_operator_map_addition_replaces_the_class_of_a_symbol_in_each_form(tree: Path, form: str, body: str) -> None:
    _strategy(tree, "mapped", "Mapped", '    self.supported_operators = ["=", "*", "~"]\n\n' + body)
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "mapped: Queries::Filters::Strategies::Mapped,\n    inexistent:"),
    )
    _filter(tree, "mapped_filter", "")

    found, problems = _operators(tree, "mapped_filter", "mapped")

    assert problems == [], form
    assert found.classes == {
        "=": {"Queries::Operators::EqualsOr"},
        "*": {"Queries::Operators::AllAndNonBlank"},
        "~": {"Queries::Operators::Contains"},
    }, form


def test_an_operator_map_addition_of_a_superclass_applies_to_its_subclass(tree: Path) -> None:
    _strategy(
        tree,
        "mapped",
        "Mapped",
        '    self.supported_operators = ["=", "*"]\n\n    def operator_map\n      super_value = super.dup\n'
        '      super_value["*"] = ::Queries::Operators::AllAndNonBlank\n      super_value\n    end\n',
    )
    _strategy(tree, "sub_mapped", "SubMapped", "", parent="Mapped")
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "sub_mapped: Queries::Filters::Strategies::SubMapped,\n    inexistent:"),
    )
    _filter(tree, "sub_filter", "")

    found, _ = _operators(tree, "sub_filter", "sub_mapped")

    assert found.classes["*"] == {"Queries::Operators::AllAndNonBlank"}


def test_a_symbol_of_two_operator_classes_lists_both_classes_of_the_strategies_that_use_them(tree: Path) -> None:
    _filter(tree, "state_filter", "  def available_operators\n    [Queries::Operators::OpenWorkPackages]\n  end\n")
    _filter(
        tree, "version_filter", "  def available_operators\n    [Queries::Operators::Versions::OpenStatus]\n  end\n"
    )

    state, _ = _operators(tree, "state_filter")
    version, _ = _operators(tree, "version_filter")

    assert state.classes["o"] == {"Queries::Operators::OpenWorkPackages"}
    assert version.classes["o"] == {"Queries::Operators::Versions::OpenStatus"}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    def operator_map\n      Queries::Operators::OPERATORS.dup\n    end\n", "operator_map form"),
        ("    def operator_map\n      super.dup.merge(other_map)\n    end\n", "operator_map form"),
    ],
)
def test_an_operator_map_in_another_form_is_listed_not_read_as_the_default(tree: Path, body: str, message: str) -> None:
    _strategy(tree, "odd", "Odd", '    self.supported_operators = ["="]\n\n' + body)
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "odd: Queries::Filters::Strategies::Odd,\n    inexistent:"),
    )
    _filter(tree, "odd_filter", "")

    _, problems = _operators(tree, "odd_filter", "odd")

    assert any(message in problem for problem in problems)


def test_a_line_of_an_operator_map_in_another_form_voids_the_whole_map(tree: Path) -> None:
    _strategy(
        tree,
        "mixed",
        "Mixed",
        '    self.supported_operators = ["=", "*"]\n\n    def operator_map\n      super_value = super.dup\n'
        "      super_value['*'] = ::Queries::Operators::AllAndNonBlank\n"
        '      super_value["="] = ::Queries::Operators::EqualsOr\n      super_value\n    end\n',
    )
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "mixed: Queries::Filters::Strategies::Mixed,\n    inexistent:"),
    )
    _filter(tree, "mixed_filter", "")

    _, problems = _operators(tree, "mixed_filter", "mixed")

    assert any("operator_map line super_value['*']" in problem for problem in problems)


def test_a_second_map_expression_after_the_edits_voids_the_map(tree: Path) -> None:
    _strategy(
        tree,
        "twice",
        "Twice",
        '    self.supported_operators = ["=", "*"]\n\n    def operator_map\n      super_value = super.dup\n'
        '      super_value["="] = ::Queries::Operators::EqualsOr\n'
        '      super.dup.merge("*" => ::Queries::Operators::AllAndNonBlank)\n    end\n',
    )
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "twice: Queries::Filters::Strategies::Twice,\n    inexistent:"),
    )
    _filter(tree, "twice_filter", "")

    _, problems = _operators(tree, "twice_filter", "twice")

    assert any("operator_map form super_value = super.dup" in problem for problem in problems)


def test_a_word_list_continued_on_the_next_line_is_listed_not_cut(tree: Path) -> None:
    _strategy(tree, "taken", "Taken", "    self.supported_operators = %w[= ! *]\n      .take(1)\n")
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "taken: Queries::Filters::Strategies::Taken,\n    inexistent:"),
    )
    _filter(tree, "taken_filter", "")

    found, problems = _operators(tree, "taken_filter", "taken")

    assert found is None and any("supported_operators term" in problem for problem in problems)


def test_a_statement_on_the_def_line_of_an_operator_map_voids_the_map(tree: Path) -> None:
    _strategy(
        tree,
        "inline",
        "Inline",
        '    self.supported_operators = ["=", "*"]\n\n    def operator_map; return super\n'
        '      super_value = super.dup\n      super_value["="] = ::Queries::Operators::EqualsOr\n      super_value\n    end\n',
    )
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "inline: Queries::Filters::Strategies::Inline,\n    inexistent:"),
    )
    _filter(tree, "inline_filter", "")

    _, problems = _operators(tree, "inline_filter", "inline")

    assert any("operator_map form ; return super" in problem for problem in problems)


def test_a_word_list_with_a_suffix_is_listed_not_cut(tree: Path) -> None:
    _strategy(tree, "frozen", "Frozen", "    self.supported_operators = %w[= ! *].freeze\n")
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "frozen: Queries::Filters::Strategies::Frozen,\n    inexistent:"),
    )
    _filter(tree, "frozen_filter", "")

    found, problems = _operators(tree, "frozen_filter", "frozen")

    assert found is None and any("supported_operators term" in problem for problem in problems)


def test_an_inherited_available_operators_beats_a_type_strategy_override_of_a_subclass(tree: Path) -> None:
    _strategy(tree, "relation", "Relation", "    self.supported_operators = ::Relation::TYPES.keys\n")
    _filter(tree, "parent_filter", "  def available_operators\n    [Queries::Operators::All]\n  end\n")
    _filter(
        tree,
        "child_filter",
        "  def type_strategy\n    @type_strategy ||= Queries::Filters::Strategies::Relation.new(self)\n  end\n",
        parent="Queries::WorkPackages::Filter::ParentFilter",
    )

    found, _ = _operators(tree, "child_filter", "list")

    assert _symbols(found) == ["*"], "the server calls available_operators, which only falls back to type_strategy"


@pytest.mark.parametrize(
    "line",
    [
        "    self.supported_operators = compute_operators\n",
        '    self.supported_operators = ["=", OPERATOR_NAME]\n',
        "    self.supported_operators = Missing.supported_operators + []\n",
    ],
)
def test_a_supported_operators_expression_in_another_form_is_listed_and_gives_no_operators(
    tree: Path, line: str
) -> None:
    _strategy(tree, "odd", "Odd", line)
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "odd: Queries::Filters::Strategies::Odd,\n    inexistent:"),
    )
    _filter(tree, "odd_filter", "")

    found, problems = _operators(tree, "odd_filter", "odd")

    assert found is None and problems


def test_a_strategy_without_supported_operators_is_listed(tree: Path) -> None:
    _strategy(tree, "bare", "Bare", "")
    _write(
        tree,
        "app/models/queries/filters.rb",
        (tree / "app/models/queries/filters.rb")
        .read_text()
        .replace("inexistent:", "bare: Queries::Filters::Strategies::Bare,\n    inexistent:"),
    )
    _filter(tree, "bare_filter", "")

    found, problems = _operators(tree, "bare_filter", "bare")

    assert found is None and any("no supported_operators" in problem for problem in problems)


@pytest.mark.parametrize(
    "body",
    [
        "  def available_operators\n    super + [Queries::Operators::All]\n  end\n",
        "  def type_strategy\n    @type_strategy ||= strategy_for(self)\n  end\n",
    ],
)
def test_an_override_in_another_form_is_listed_not_read_as_the_default(tree: Path, body: str) -> None:
    _filter(tree, "odd_filter", body)

    found, problems = _operators(tree, "odd_filter", "list")

    assert found is None and problems


def test_a_filter_whose_type_names_no_strategy_is_listed(tree: Path) -> None:
    _filter(tree, "typeless_filter", "")

    no_type, problems_without_type = _operators(tree, "typeless_filter", None)
    unknown, problems_unknown = _operators(tree, "typeless_filter", "mystery")

    assert no_type is None and problems_without_type
    assert unknown is None and any("mystery" in problem for problem in problems_unknown)


def test_an_operator_class_without_a_symbol_is_listed(tree: Path) -> None:
    _operator(tree, "symbolless", "Symbolless", None)
    _filter(tree, "symbolless_filter", "  def available_operators\n    [Queries::Operators::Symbolless]\n  end\n")

    found, problems = _operators(tree, "symbolless_filter", "list")

    assert found is None and any("Symbolless" in problem for problem in problems)


# --- custom field formats -------------------------------------------------------------------------------------------


def _formats_tree(tree: Path, *, registry: str) -> None:
    _write(tree, "config/initializers/custom_field_format.rb", registry)
    _strategy(tree, "float", "Float", '    self.supported_operators = ["=", "!"]\n')
    _strategy(tree, "cf_calculated_value", "CfCalculatedValue", '    self.supported_operators = ["=", "!", "~"]\n')
    _write(
        tree,
        "app/models/queries/filters.rb",
        "module Queries::Filters\n  STRATEGIES = {\n    list: Queries::Filters::Strategies::List,\n"
        "    list_optional: Queries::Filters::Strategies::ListOptional,\n    string: Queries::Filters::Strategies::String,\n"
        "    float: Queries::Filters::Strategies::Float,\n    inexistent: Queries::Filters::Strategies::List\n  }.freeze\nend\n",
    )
    _write(
        tree,
        f"{SHARED}/custom_field_filter.rb",
        "module Queries::Filters::Shared::CustomFieldFilter\n  module ClassMethods\n    private\n\n    def subfilter_class(custom_field)\n"
        '      case custom_field.field_format\n      when "list", "version"\n        ::Queries::Filters::Shared::CustomFields::ListOptional\n'
        "      else\n        ::Queries::Filters::Shared::CustomFields::Base\n      end\n    end\n  end\nend\n",
    )
    _write(
        tree,
        f"{SHARED}/custom_fields/base.rb",
        "module Queries::Filters::Shared\n  module CustomFields\n    class Base < Queries::Filters::Base\n"
        "      def type_strategy\n        @type_strategy ||= type_strategy_class.new(self)\n      end\n\n"
        "      def strategies\n        {\n          **Queries::Filters::STRATEGIES,\n"
        '          float: if custom_field.field_format == "calculated_value"\n                   Queries::Filters::Strategies::CfCalculatedValue\n                 else\n                   Queries::Filters::Strategies::Float\n                 end\n        }\n      end\n\n'
        '      def type\n        case custom_field.field_format\n        when "float", "calculated_value"\n          :float\n        else\n          :string\n        end\n      end\n\n'
        "      def type_strategy_class\n        strategies[type] || strategies[:inexistent]\n      end\n    end\n  end\nend\n",
    )
    _write(
        tree,
        f"{SHARED}/custom_fields/list_optional.rb",
        "module Queries::Filters::Shared\n  module CustomFields\n    class ListOptional < Base\n      def type\n        :list_optional\n      end\n\n"
        "      def type_strategy_class\n        ::Queries::Filters::Strategies::CfListOptional\n      end\n    end\n  end\nend\n",
    )
    _strategy(tree, "cf_list_optional", "CfListOptional", "    self.supported_operators = %w[= &= !]\n")


_NEW_REGISTRY = (
    'OpenProject::CustomFieldFormat.tap do |formats|\n  formats.register("string",\n                   label: :label_string)\n'
    '  formats.register("float",\n                   label: :label_float)\n  formats.register("calculated_value",\n                   label: :x)\n'
    '  formats.register("list",\n                   label: :label_list)\nend\n'
)
_OLD_REGISTRY = (
    "OpenProject::CustomFieldFormat.map do |fields|\n"
    '  fields.register OpenProject::CustomFieldFormat.new("string",\n                                                     label: :label_string)\n'
    '  fields.register OpenProject::CustomFieldFormat.new("float",\n                                                     label: :label_float)\nend\n'
)


def _formats(root: Path):
    reader = fo.OperatorReader(qfk.Checkout(root))
    return reader.custom_field_formats(), reader


def test_both_registration_forms_of_the_format_registry_are_read(tree: Path) -> None:
    _formats_tree(tree, registry=_NEW_REGISTRY)
    assert fo.OperatorReader(qfk.Checkout(tree)).formats() == ["string", "float", "calculated_value", "list"]

    _write(tree, "config/initializers/custom_field_format.rb", _OLD_REGISTRY)
    assert fo.OperatorReader(qfk.Checkout(tree)).formats() == ["string", "float"]


def test_a_registration_in_another_form_is_listed(tree: Path) -> None:
    _formats_tree(tree, registry='formats.register_all(%w[a b])\nformats.register("string")\n')

    reader = fo.OperatorReader(qfk.Checkout(tree))

    assert reader.formats() == ["string"]
    assert any("register_all" in problem for problem in reader.problems)


def test_each_format_follows_the_dispatch_of_its_subfilter_type_and_strategy(tree: Path) -> None:
    _formats_tree(tree, registry=_NEW_REGISTRY)

    formats, reader = _formats(tree)

    assert reader.problems == []
    assert {
        name: (facts.subfilter.rsplit("::", 1)[1], facts.type, facts.strategy.rsplit("::", 1)[1])
        for name, facts in formats.items()
    } == {
        "string": ("Base", "string", "String"),
        "float": ("Base", "float", "Float"),
        "calculated_value": ("Base", "float", "CfCalculatedValue"),
        "list": ("ListOptional", "list_optional", "CfListOptional"),
    }


def test_two_formats_of_the_same_subfilter_and_type_get_the_operators_of_their_own_strategy(tree: Path) -> None:
    _formats_tree(tree, registry=_NEW_REGISTRY)

    formats, _ = _formats(tree)

    assert formats["float"].subfilter == formats["calculated_value"].subfilter
    assert formats["float"].type == formats["calculated_value"].type
    assert sorted(formats["float"].operators.symbols) == ["!", "="]
    assert sorted(formats["calculated_value"].operators.symbols) == ["!", "=", "~"]


def test_a_format_nothing_dispatches_by_name_takes_the_else_branch(tree: Path) -> None:
    _formats_tree(tree, registry=_NEW_REGISTRY.replace("calculated_value", "brand_new"))

    formats, _ = _formats(tree)

    assert (formats["brand_new"].subfilter.rsplit("::", 1)[1], formats["brand_new"].type) == ("Base", "string")
    assert sorted(formats["brand_new"].operators.symbols) == ["!", "=", "~"]


def test_a_dispatch_in_another_form_is_listed_and_drops_the_format(tree: Path) -> None:
    _formats_tree(tree, registry=_NEW_REGISTRY)
    base = tree / f"{SHARED}/custom_fields/base.rb"
    base.write_text(base.read_text().replace("strategies[type] || strategies[:inexistent]", "pick_strategy(type)"))

    formats, reader = _formats(tree)

    assert sorted(formats) == ["list"], "only the format with its own literal strategy is still readable"
    assert any("type_strategy_class form" in problem for problem in reader.problems)


def test_a_strategy_table_in_another_form_is_listed(tree: Path) -> None:
    _formats_tree(tree, registry=_NEW_REGISTRY)
    base = tree / f"{SHARED}/custom_fields/base.rb"
    base.write_text(
        base.read_text().replace(
            "**Queries::Filters::STRATEGIES,",
            "**Queries::Filters::STRATEGIES,\n          string: custom_string_strategy,",
        )
    )

    _, reader = _formats(tree)

    assert any("strategies form" in problem for problem in reader.problems)


# --- the snapshot builder ---------------------------------------------------------------------------------------------


def _release(root: Path, version: str, strategy_symbols: str) -> None:
    """A release directory with one registered filter whose type strategy lists `strategy_symbols`."""
    release = root / version
    _write(release, "config/constants/ar_to_api_conversions.rb", "WELL_KNOWN_CONVERSIONS = {\n}.freeze\n")
    _write(release, "config/initializers/inflections.rb", 'inflect.acronym "API"\n')
    _write(
        release,
        "app/models/queries/work_packages.rb",
        "module Queries::WorkPackages\n  ::Queries::Register.register(Query) do\n    filter Filter::StateFilter\n  end\nend\n",
    )
    _write(
        release,
        f"{FILTERS}/state_filter.rb",
        "class Queries::WorkPackages::Filter::StateFilter < Queries::Filters::Base\n  def type\n    :list\n  end\nend\n",
    )
    _write(
        release,
        "app/models/queries/filters/base.rb",
        "class Queries::Filters::Base\n  def ar_object_filter?\n    false\n  end\n\n  def value_objects\n    []\n  end\nend\n",
    )
    _write(
        release,
        "app/models/relation.rb",
        'class Relation\n  TYPE_A = "a"\n  TYPES = {\n    TYPE_A => {\n      a: 1\n    }\n  }.freeze\nend\n',
    )
    _write(release, f"{OPERATORS}/base.rb", "module Queries::Operators\n  class Base\n  end\nend\n")
    _operator(release, "equals", "Equals", '"="')
    _operator(release, "all", "All", '"*"')
    _operator(release, "open_work_packages", "OpenWorkPackages", '"o"')
    _write(
        release,
        "app/models/queries/operators.rb",
        "module Queries::Operators\n  OPERATORS = [\n    Queries::Operators::Equals,\n    Queries::Operators::All,\n"
        "    Queries::Operators::OpenWorkPackages\n  ].index_by { |o| o.symbol.to_s }.freeze\nend\n",
    )
    _write(
        release,
        f"{STRATEGIES}/base_strategy.rb",
        "module Queries::Filters::Strategies\n  class BaseStrategy\n  end\nend\n",
    )
    _strategy(release, "list", "List", f"    self.supported_operators = {strategy_symbols}\n")
    _write(
        release,
        "app/models/queries/filters.rb",
        "module Queries::Filters\n  STRATEGIES = {\n    list: Queries::Filters::Strategies::List\n  }.freeze\nend\n",
    )


def test_the_snapshot_keeps_the_operators_of_every_release_and_says_where_they_differ(tmp_path: Path) -> None:
    _release(tmp_path, "1.0", '["=", "*"]')
    _release(tmp_path, "2.0", '["=", "o"]')

    built = qfk.build({"1.0": "v1.0", "2.0": "v2.0"}, tmp_path)

    assert built["filters"]["state"]["operators"] == ["*", "=", "o"]
    assert built["filters"]["state"]["operators_by_version"] == [
        {"versions": ["1.0"], "operators": ["*", "="]},
        {"versions": ["2.0"], "operators": ["=", "o"]},
    ]
    assert built["operator_classes_by_symbol"] == {
        "*": ["Queries::Operators::All"],
        "=": ["Queries::Operators::Equals"],
        "o": ["Queries::Operators::OpenWorkPackages"],
    }


def test_the_snapshot_lists_no_operators_by_release_where_they_agree(tmp_path: Path) -> None:
    _release(tmp_path, "1.0", '["=", "*"]')
    _release(tmp_path, "2.0", '["=", "*"]')

    built = qfk.build({"1.0": "v1.0", "2.0": "v2.0"}, tmp_path)

    assert "operators_by_version" not in built["filters"]["state"]
