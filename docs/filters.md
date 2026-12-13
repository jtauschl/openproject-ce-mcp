# Work Package Filters

<p align="center">
  <img src="../img/work-package-filters.jpg" alt="Many work package records passing through layered filters into a precise result set." width="960">  <!-- markdownlint-disable-line MD013 -->
</p>

Verified against OpenProject CE source code (versions 16.0–17.9).

This document describes all work package filter parameters available in
`list_work_packages` and `search_work_packages` tools, their official API filter
keys, supported operators, and implementation details.

## Filter Reference Table

| Parameter | Filter Key | Filter Type | Operators Used | All Available Operators | Notes |
| ----------- | ------------ | ------------- | ---------------- | ------------------------ | ------- |
| assignee | assigned_to_id | :list_optional | = | =, !, *, !* | Can filter by user ID or "me" |
| assignee_me | assigned_to_id | :list_optional | = | =, !, *, !* | Boolean shorthand for current user |
| status | status_id | :list | = | =, ! | Filter by status ID |
| open_only | status_id | :list (custom) | o | o, c, *, =, ! | Boolean for open statuses only (StatusFilter adds o/c/* operators) |
| priority | priority_id | :list | = | =, ! | Filter by priority ID |
| type | type_id | :list | = | =, ! | Filter by work package type ID |
| version | version_id | :list_optional | = | =, !, *, !* | Filter by version ID (`!*` is missing on OpenProject 16.4 only) |
| version_status | version_id | :list_optional (custom) | o, c, l | o, c, l, =, !, *, !* | o=open, c=closed, l=locked (VersionFilter adds o/c/l operators from OpenProject 16.4; 16.0 to 16.3 reject them; 16.4 alone also lacks `!*`) |
| observed_in_version | observed_in_version_id | :list_optional | = | =, !, *, !*, o, c, l | Filter by a version a bug was observed in (OpenProject 17.9+) |
| project | project_id | :list | = | =, ! | Filter by project ID |
| search | subject_or_id | :search | ** | ** | Free text search (search_work_packages only); matches only subject and numeric ID, never version/category/description or other linked fields; use the `version` filter above for version-based matches |
| created_on | created_at | :datetime_past | =d | >t-, <t-, t-, t, w, =d, <>d | Single date exact match |
| created_between | created_at | :datetime_past | <>d | >t-, <t-, t-, t, w, =d, <>d | Date range |
| updated_on | updated_at | :datetime_past | =d | >t-, <t-, t-, t, w, =d, <>d | Single date exact match |
| updated_between | updated_at | :datetime_past | <>d | >t-, <t-, t-, t, w, =d, <>d | Date range |
| due_on | due_date | :date | =d | <t+, >t+, t+, t, w, >t-, <t-, t-, =d, <>d, !* | Single date exact match |
| due_between | due_date | :date | <>d | <t+, >t+, t+, t, w, >t-, <t-, t-, =d, <>d, !* | Date range |
| overdue_only | due_date + status_id | :date + :list (custom) | <t-, o | <t+, >t+, t+, t, w, >t-, <t-, t-, =d, <>d, !* | Boolean; due_date < today AND status open. Cannot combine with due_on/due_between/due_within_days |
| due_within_days | due_date | :date | <t+ | <t+, >t+, t+, t, w, >t-, <t-, t-, =d, <>d, !* | Integer days ahead (>= 0); due_date within N days from today. Cannot combine with due_on/due_between |
| custom_field_filters | cf_\<N\> (per entry) | varies by field format | varies by field format | varies by field format | Filters by custom field value(s) — a dict of many, not a single named parameter; see "Custom-Field Filters" below |

## Filter Type Strategies

### :list

**Supported operators:** `=` (equals), `!` (not equals)

- **Used for:** status, priority, type, project
- **Behavior:** Values required, no "none" option
- **Source:** OpenProject CE 17.9
  `app/models/queries/filters/strategies/list.rb`

### :list_optional

**Supported operators:** `=` (equals), `!` (not equals), `*` (any), `!*` (none)

- **Used for:** assigned_to, version
- **Behavior:** Supports "exists" and "not exists" queries
- **Source:** OpenProject CE 17.9
  `app/models/queries/filters/strategies/list_optional.rb`

### :date

**Supported operators:** `<t+`, `>t+`, `t+`, `t`, `w`, `>t-`, `<t-`, `t-`, `=d`,
`<>d`, `!*`

- **Used for:** due_date
- **Behavior:** Full date and relative operators; can check for "no date set"
  with `!*`
- **Source:** OpenProject CE 17.9
  `app/models/queries/filters/strategies/date.rb`

### :datetime_past

**Supported operators:** `>t-`, `<t-`, `t-`, `t`, `w`, `=d`, `<>d`

- **Used for:** created_at, updated_at
- **Behavior:** Past-focused (no future operators); no "none" option (these
  fields always have values)
- **Source:** OpenProject CE 17.9
  `app/models/queries/filters/strategies/date_time_past.rb`

### :text

**Supported operators:** `~` (contains), `!~` (not contains)

- **Used for:** text custom fields (see "Custom-Field Filters" below; 17.9
  extends it as `CfText`); no parameter in the table above uses it
- **Behavior:** Pattern matching only
- **Source:** OpenProject CE 17.9
  `app/models/queries/filters/strategies/text.rb`

### :search

**Supported operators:** `**` (everywhere)

- **Used for:** subject_or_id (in search)
- **Behavior:** Matches the subject (contains) or the numeric ID (equals)
- **Source:** OpenProject CE 17.9
  `app/models/queries/filters/strategies/search.rb`,
  `app/models/queries/work_packages/filter/subject_or_id_filter.rb`

## Filter-Specific Custom Operators

Some filters extend their base strategy with custom operators via
`available_operators` and `operator_strategy` methods:

### StatusFilter (status_id)

- **Base strategy:** `:list` (=, !)
- **Custom operators:** `o` (OpenWorkPackages), `c` (ClosedWorkPackages), `*`
  (All)
- **Implementation:** Custom `operator_strategy` method
- **Source:** OpenProject CE 17.9
  `app/models/queries/work_packages/filter/status_filter.rb`

### VersionFilter (version_id)

- **Base strategy:** `:list_optional` (=, !, *, !*)
- **Custom operators:** `o` (OpenStatus), `c` (ClosedStatus), `l` (LockedStatus),
  from OpenProject 16.4; 16.0 to 16.3 offer only the base strategy. 16.4's
  operator list omits `!*` (None), so 16.4 rejects it; 16.5 restores it
- **Target versions:** from 17.7 the filter matches a work package when any
  one of its target versions matches. From 17.8 OpenProject offers
  `version_id` only while multiple versions per work package
  (`Setting::WorkPackageMultipleVersions`) are off and `target_version_id`
  only while they are on; the API maps either key to the one on offer
  (`app/models/query/deprecated_version_filter.rb`), so `version` and
  `version_status` work in both states
- **Implementation:** Custom `operator_strategy` method
- **Source:** OpenProject CE 16.4 to 17.6
  `app/models/queries/work_packages/filter/version_filter.rb`, 17.7 and 17.8
  `filter_on_target_versions_mixin.rb`, 17.9 `filter_on_versions_mixin.rb`
  (same directory)

## Operator Reference

| Operator | Name | Description | Example |
| ---------- | ------ | ------------- | --------- |
| = | Equals | Exact match | status_id = 1 |
| ! | Not equals | Exclude value | priority_id ! 5 |
| * | Any | Has any value | version_id * |
| !* | None | Has no value | due_date !* |
| ~ | Contains | Text contains | subject ~ "bug" |
| !~ | Not contains | Text doesn't contain | subject !~ "feature" |
| =d | On date | Exact date match | created_at =d 2026-01-15 |
| <>d | Between dates | Date range | due_date <>d ["2026-01-01", "2026-01-31"] |
| t | Today | Relative to today | created_at t |
| w | This week | Current week | updated_at w |
| >t- | More than ago | More than N days ago | created_at >t- 7 |
| <t- | Less than ago | Less than N days ago | updated_at <t- 3 |
| t- | Days ago | Exactly N days ago | created_at t- 1 |
| <t+ | In less than | In next N days | due_date <t+ 7 |
| >t+ | In more than | After next N days | due_date >t+ 14 |
| t+ | In | In exactly N days | due_date t+ 3 |
| o | Open | Open status/version | status_id o |
| c | Closed | Closed version | version_id c |
| l | Locked | Locked version | version_id l |
| ** | Everywhere | Search everywhere | subject_or_id ** "PROJ-123" |
| >= | Greater or equal | Numeric/date lower bound | cf_5 >= 3.14 |
| <= | Less or equal | Numeric/date upper bound | cf_5 <= 100 |
| &= | Contains all | List/user/version CF has ALL given values | cf_8 &= [1, 2] |

The last three rows are custom-field-only (see "Custom-Field Filters" above) —
no built-in filter in the table at the top of this document uses them.

## Custom-Field Filters

Filtering and read-value exposure are separate concerns. The implementation
was verified against these locations in the OpenProject CE source:
`app/models/queries/filters/shared/custom_field_filter.rb` (dispatch),
`app/models/queries/filters/shared/custom_fields/{base,list_optional,user,bool}.rb`
(per-format strategy selection),
`app/models/queries/filters/strategies/{string,text,date,cf_integer,cf_float,cf_list_optional,boolean_list}.rb`
and, from 17.9,
`app/models/queries/filters/strategies/{cf_string,cf_text,cf_date,cf_boolean_list,cf_hierarchy}.rb`
(operator sets).

Custom fields are filtered via the `custom_field_filters` parameter on
`list_work_packages`/`search_work_packages`, a dict keyed by `cf_<N>` or
`customField<N>` (both forms accepted transparently, always normalized to
`cf_<N>` on the wire):

```python
custom_field_filters = {
    "cf_12": {"operator": "=", "values": ["42"]},
    "customField7": {"operator": "~", "values": ["Acme"]},
}
```

**`cf_<N>` vs `customField<N>` — a real divergence, not a typo.** `cf_<N>` is
`CustomField#column_name` (`custom_field.rb:328`), the actual OpenProject
**filter key**. `customField<N>` is `CustomField#attribute_name(:camel_case)`,
the **JSON/PATCH key** used for reading/writing a field's value (the
`custom_fields` dict on `list_work_packages`/`get_work_package` results, and the
`custom_fields` write-path parameter on
`create_work_package`/`update_work_package`). These are two different strings
identifying the same field. Using `customField<N>` as a filter key would
silently fail or be misinterpreted without the client's normalization.

### Custom-Field Format → Filter Strategy Table

Ten CE-realistic custom-field formats exist; each dispatches to its own filter
strategy (`custom_field_filter.rb`'s `subfilter_class`, then
`custom_fields/base.rb`'s `type` case):

| Format | Filter Strategy | Operators | Notes |
| -------- | ------------------ | ----------- | ------- |
| string | `:string` (`Strategies::String`; `CfString` from 17.9) | `=`, `~`, `!`, `!~`; `*`, `!*` from 17.9 | Free string match/contains |
| text | `:text` (`Strategies::Text`; `CfText` from 17.9) | `~`, `!~`; `*`, `!*` from 17.9 | Contains-only, no exact `=` |
| link | `:string` (`Strategies::String`; `CfString` from 17.9) | `=`, `~`, `!`, `!~`; `*`, `!*` from 17.9 | No dedicated "link" strategy exists server-side (absent from every `case`/`when` in the dispatch chain); falls through to plain string, identical to the string row above in every version |
| int | `CfInteger` | `=`, `!`, `>=`, `<=`, `!*`, `*` | `base.rb` explicitly overrides `:integer` → `CfInteger`; values must parse as `Integer` |
| float | `CfFloat` | `=`, `!`, `>=`, `<=`, `!*`, `*` | Same operator set as int, `Float`-typed values |
| date | `Strategies::Date` (`CfDate` from 17.9) | `<t+`, `>t+`, `t+`, `t`, `w`, `>t-`, `<t-`, `t-`, `=d`, `<>d`, `!*`; `*` from 17.9 | Up to 17.8 the same strategy class as the built-in `due_date` row above, where `!*` matches a missing value but not a stored empty one. From 17.9 `CfDate` adds `*`, and `!*` also matches a stored empty value |
| bool | `BooleanList` (`CfBooleanList` from 17.9) | `=`, `!`; `*`, `!*` from 17.9 | Values are the literal wire strings `"t"`/`"f"` (`OpenProject::Database::DB_VALUE_TRUE`/`FALSE`), not JSON `true`/`false`; only one value per filter call. `*`/`!*` tell a "no" answer apart from no answer |
| list | `CfListOptional` | `=`, `&=`, `!`, `*`, `!*` | Differs from the built-in `:list_optional` row above: `!*`/`*` mean none/any (same symbols, CF-specific semantics), `!` is `NotEqualsAll`, and `&=` (`EqualsAll`, "contains all of") has no built-in equivalent. Values are `CustomOption` ids |
| user | `CfListOptional` (via `CustomFields::User`, inherits `ListOptional` unchanged) | `=`, `&=`, `!`, `*`, `!*` | Same operators as list; also accepts the literal value `"me"`, resolved server-side against the current user (and their group memberships) |
| version | `CfListOptional` | `=`, `&=`, `!`, `*`, `!*` | Same as list; values are `Version` ids instead of `CustomOption` ids |

**`*` and `!*` on a custom field.** `*` (any) matches work packages whose
field holds a non-empty value; `!*` (none) matches those whose field has no
value, including an empty one (`Queries::Operators::AllAndNonBlank` and
`NoneOrBlank`). Neither takes a value: pass `"values": []`, e.g.
`{"cf_12": {"operator": "!*", "values": []}}`. OpenProject 17.9 added both to
string, text, link and bool fields and `*` to date fields; int, float, list,
user and version fields have both since 16.0. On 16.0 to 17.8, `*` or `!*`
on a format that does not offer it fails with OpenProject's 400
`InvalidQuery`, like any other operator the format lacks. This MCP does not
block it beforehand: its local check accepts every operator that at least
one format in the table offers in some version (see below).

**Not covered (Enterprise-only):** `hierarchy`, `weighted_item_list` (from
16.6; 16.5 calls it `scored_list`). Both are `enterprise_feature:`-tagged in
`config/initializers/custom_field_format.rb`, so a caller cannot legitimately
have one configured on a CE instance. This MCP does not look up a field's
format, so it does not reject a filter on one either; OpenProject offers `=`,
`!` and `eq_with_descendants` for them, plus `*` and `!*` from 17.9
(`CfHierarchy`). `eq_with_descendants` is not in this MCP's operator
allowlist, so it is rejected before any request. A third format,
`calculated_value`, is likewise Enterprise-gated **and** registered
`only: %w(Project)` — it cannot exist as a work-package custom field's format
at all, so no `cf_<N>` filter on
`list_work_packages`/`search_work_packages` could ever resolve to it (nothing to
reject). Note this differs slightly by OpenProject version even where it would
matter: 17.6 folds `calculated_value` into the plain `:float`/`CfFloat`
strategy, while 17.7 introduces a dedicated `CfCalculatedValue` strategy (`=`,
`!`, `>=`, `<=`, `=t`, `=f`, `!*`, `*`) — moot for this MCP either way, since
the field can never attach to a work package.

### Global (no-project) filtering constraint

`Queries::WorkPackages::Filter::CustomFieldContext.custom_fields(context)`
excludes `user`- and `version`-format custom fields entirely from the global,
no-project filter set (`.where.not(field_format: %w(user version))`) — only
project-scoped queries consider these two formats filterable. A
`custom_field_filters` entry referencing a `user`- or `version`-format field
without also passing `project` will fail server-side with an unhelpful "filter
not available" error; always pass `project` when filtering on one of these two
formats.

### Operator validation: local syntax check only, no per-call schema probe

`list_work_packages`/`search_work_packages` validate `custom_field_filters`
locally only for **syntax**: the `cf_<N>`/`customField<N>` key shape, and that
the operator is one of the symbols legal for *at least one* CE custom-field
format (the union across the table above). They do **not** probe a live schema
to confirm the operator is legal for a *specific* field's actual format —
OpenProject's own custom-field `available_filters`/query-filter-schema machinery
(`GET /api/v3/queries/filter_instance_schemas/cf_<N>`) is the authoritative
source for that, and querying it per filter would add a network round trip to
every `list_work_packages`/`search_work_packages` call that uses
`custom_field_filters`, at exactly the same "cost per resolution" tradeoff the
write path's schema-probe-based name resolution already has (see
`_get_write_schema` in `work_package_service.py`) — except unlike the write
path, list/search calls have no single project+type context guaranteeing one
probe suffices. An operator that is syntactically valid but illegal for a
specific field's format is rejected by OpenProject itself with a clean `400
InvalidQuery` response, mapped by this MCP to a `ValueError`/`InvalidInputError`
carrying OpenProject's own message, rather than a raw or opaque failure. A
future implementation could add client-side format-aware validation via the
query-filter-schema endpoint above.

### Hidden custom fields

A custom field matched by `OPENPROJECT_HIDE_CUSTOM_FIELDS` cannot be used in
`custom_field_filters` — the call is rejected with a clear error before any
network request, not silently dropped from the filter list (unlike the read-side
value-masking behavior, which silently omits rather than rejects).
Both canonical spellings of the field's key (`cf_<N>` and `customField<N>`) are
checked against configured hide patterns, since a pattern might have been
written using either form. `custom_field_filters` is also rejected while the group `members` field is hidden, whatever
the format of the field (see [Field hiding](field-hiding.md)).

### Friendly names not supported

Only raw `cf_<N>`/`customField<N>` keys are accepted. Friendly-name resolution
(as supported on the write path's `custom_fields` parameter, resolved against a
project+type schema probe) is not supported here.
`list_work_packages`/`search_work_packages` have no reliable single project+type
context to resolve a name against safely: `project` is optional, two projects
can define same-named-but-different custom fields, and a friendly name might not
even be enabled on every project in scope. Learn a field's `cf_<N>` id from any
prior `get_work_package`/`list_work_packages` call's `custom_fields` dict keys.
They use `customField<N>`; strip the `customField` prefix and use `cf_<N>`.

### Project attributes

`list_projects` takes the same `custom_field_filters` shape (`cf_<N>` or `customField<N>` keys) for
project attributes and the same hidden-field rules. `sort_by` accepts `id`, `identifier`, `name`,
`public`, `created_at`, `updated_at` (OpenProject 16.5+), `latest_activity_at`, `project_status`,
`required_disk_space`, `lft`, `typeahead`, `cf_<N>` (not a text attribute: the server excludes it) and
`project_phase_<N>`. There is no `group_by` on projects. A column that needs a newer release than the
instance runs is refused with the release it needs. Verified against the OpenProject source trees 16.0
to 17.9.

### Custom-field sort/group

Custom fields are also sortable/groupable via their `cf_<N>` key on
`sort_by`/`group_by`. See `_CUSTOM_FIELD_PATTERN` in `tools_validation.py` and
the `sort_by`/`group_by` parameter docs on `list_work_packages`. Note this
pass-through is intentionally permissive at the MCP layer (any `cf_\d+`-shaped
string is accepted locally): OpenProject itself builds the real sort/group SQL
from each field's select-instance definition, and not every format is guaranteed
sortable/groupable there (e.g. `text` CFs are excluded from select-instance
ordering server-side) — an unsupported combination surfaces as OpenProject's own
error rather than being pre-validated client-side, the same tradeoff as the
operator validation above.

## Implementation Notes

### Official Filter Keys

This implementation uses **official filter keys** as defined in OpenProject's
source filter files (`def self.key`). Examples:

- `type_id` for type filtering
- `version_id` for version filtering
- `assigned_to_id` for assignee filtering

These keys correspond to the filter model definitions in OpenProject CE and
ensure consistent, future-proof API usage.

**Source:** OpenProject CE source code
`app/models/queries/work_packages/filter/*_filter.rb` (each defines `def
self.key`)

### Date Format Requirements

- **Date filters** (`due_date`): Accept `YYYY-MM-DD` format
- **DateTime filters** (`created_at`, `updated_at`): Accept `YYYY-MM-DD` format
  (converted to DateTime by API)
- **Date ranges:** Pass as array `["start_date", "end_date"]` with start ≤ end
  validation

### Date Filter Constraints

Date filter parameters are mutually exclusive per field:

- Use either `created_on` or `created_between` (single date vs. range)
- Use either `updated_on` or `updated_between` (single date vs. range)
- Use either `due_on` or `due_between` (single date vs. range)

## Source Verification

Filter keys and operators are cross-checked against OpenProject CE source code:

- **Filter definitions:** `app/models/queries/work_packages/filter/*.rb`
- **Strategy definitions:** `app/models/queries/filters/strategies/*.rb`
- **Test coverage:** payload-shape contract tests in `tests/unit/`

Custom-field filtering is additionally cross-checked against:

- **Filter dispatch:**
  `app/models/queries/filters/shared/custom_field_filter.rb`,
  `app/models/queries/filters/shared/custom_fields/{base,list_optional,user,bool}.rb`
- **Strategies:**
  `app/models/queries/filters/strategies/{string,text,date,cf_integer,cf_float,
  cf_list_optional,boolean_list}.rb`, from 17.9 also
  `app/models/queries/filters/strategies/{cf_string,cf_text,cf_date,
  cf_boolean_list,cf_hierarchy}.rb`
- **`*`/`!*` on custom fields:**
  `app/models/queries/operators/{all_and_non_blank,none_or_blank}.rb`
- **Enterprise gating / format registration:**
  `config/initializers/custom_field_format.rb`
- **Global-scope constraint:**
  `app/models/queries/work_packages/filter/custom_field_context.rb`
- **`calculated_value` divergence:**
  `app/models/queries/filters/shared/custom_fields/base.rb` and
  `app/models/queries/filters/strategies/cf_calculated_value.rb`
- **Test coverage:** `tests/unit/test_tool_validation.py` (key/shape
  validation), `tests/unit/test_app_work_package_service.py` (per-format
  filter-shape + hide-field rejection), `tests/unit/test_work_package_tools.py`
  and `tests/unit/test_work_package_reads.py` (tool → client → httpx
  wire-payload forwarding), `tests/integration/test_work_packages.py`
  (round trip against the seeded custom field)

## See Also

- [Documentation hub](README.md) — full documentation index
- [tools.md](tools.md) - MCP tool documentation
- [OpenProject API v3
  documentation](https://www.openproject.org/docs/api/introduction/)
