# Changelog

All notable changes to this project will be documented in this file. Versions
follow [semantic versioning](https://semver.org); 0.1.0 is the first release
and 0.2.0 the first one published to PyPI.

---

## [0.5.0] - Unreleased

0.5.0 brings further community contributions, API coverage checks that find
missing endpoints and drift on their own, and hardened write and tool
contracts. It also prepares the server for OpenProject 18 and makes it easier
to install and discover.

### Added

- `OPENPROJECT_API_TOKEN_VAR` names the environment variable that holds the token, for clients such as Codex that cannot map a variable by name.
- `update_work_package_comment` previews and confirms replacement of an existing
  comment, including permission checks and warnings about notifications and
  irreversible text replacement.
- List and upload attachments on wiki pages, forum posts, meetings and comments.
- List available assignees and relation candidates for work packages.
- `get_work_package` lists the statuses OpenProject offers the current user for
  a work package when `include_allowed_statuses` is set.
- A rejected unknown argument names the closest allowed one, e.g. `id (did you mean work_package_id?)`.
- `OPENPROJECT_TOOL_PROFILE=core` registers only a starter set of 21 tools; `configure` asks for it and `doctor` shows both counts.
- A rejected status, priority, type, version, sprint, role, activity or schema value lists the allowed values; an ambiguous name lists its matches.
- `update_work_package` and `bulk_update_work_packages` edit a stored description in place with `description_append` and
  `description_replace`.
- `update_work_package_comment` edits a stored comment in place with `comment_append` and `comment_replace`.
- `update_project` edits a stored description and status explanation in place with `<field>_append` and `<field>_replace`.
- `update_version`, `update_document` and `update_news` edit a stored description in place with `description_append`
  and `description_replace`.
- Opt-in `extended` tools list a project's budgets, a version's shared projects, watchable users, movable-to projects
  and repository revisions, within `OPENPROJECT_READ_PROJECTS`.
- `OPENPROJECT_HIDE_BUDGET_FIELDS` and `OPENPROJECT_HIDE_REVISION_FIELDS` hide the fields of budgets and revisions.
- `get_notification` reads one notification with its details and activity, and
  `mark_notifications_unread` marks one or all read notifications unread.
- `set_query_starred` stars or unstars a saved query; a public query needs its
  project in `OPENPROJECT_WRITE_PROJECTS`, or the write scope `*` without one.
- `select` on `bulk_create_work_packages` and `bulk_update_work_packages` picks fields of each written work package
  as `result.<field>`.
- `doctor` reports the Python version and executable and checks in-process that the server builds and dispatches
  tool calls.
- `doctor` warns when a client configuration file with an OpenProject entry is group- or other-readable (POSIX only).
- `doctor` separates TLS and certificate errors from plain connection failures and adds remediation hints.
- `OPENPROJECT_LOG_FORMAT=json` writes one structured JSON line per tool call to stderr, without payload content or
  credentials; off by default.
- `list_meetings` accepts a `title` filter (case-insensitive substring,
  also matching a recurring series' title) on OpenProject 17.9 and later.
- `end_recurring_meeting` ends a recurring meeting series and deletes its
  already created future occurrences; the series and its past occurrences are
  kept (OpenProject 17.8 and later).
- Work packages expose `observed_in_versions` (OpenProject 17.9+): readable, writable through the create, update and
  bulk tools, and filterable in `list_work_packages`.
- `observed_in_versions` follows the scope and hiding rules of the other version fields.

### Changed

- Tool descriptions and the server instructions no longer name a tool outside the `core` starter set; the docs call the six default-on groups "default groups".
- **Breaking:** `get_work_package_activities` is now `list_work_package_activities` and `get_work_package_relations` is
  `list_work_package_relations`: both return collections, like every other per-work-package list.
- `OPENPROJECT_VERIFY_SSL=false` on an `https://` base URL logs a startup warning naming the host and pointing to
  `SSL_CERT_FILE`; `doctor` repeats the hint.
- **Breaking:** `OPENPROJECT_READ_PROJECTS` and `OPENPROJECT_WRITE_PROJECTS` match a project's identifier or numeric id
  only, not its name; a name that cannot match an identifier stops the server at start.
- **Breaking:** on an instance with semantic display ids, writes that take a work package by bare number are refused
  unless `expect_display_id` names the ticket, e.g. `"PROJ-51"`.
- **Breaking:** a parent named by a bare number needs `expect_parent_display_id` on the create and update tools.
- A rejected status change on `update_work_package` and `bulk_update_work_packages` lists the statuses OpenProject's
  form offers, including the current one.
- A write rejected for its `version` or `target_versions` lists the versions the form offers within the read scope;
  closed or locked ones cannot be assigned.
- **Breaking:** `get_work_packages` takes `work_package_ids` instead of `ids`.
- **Breaking:** each entry of `validation_errors` is an object with `message` and `error_codes`, no longer a string.
- A rejected request (422) starts its error with OpenProject's error class and attribute, e.g.
  `PropertyConstraintViolation (subject)`.
- **Breaking:** a confirmed bulk write returns a lean item per success without
  `select`; select `["work_package_id", "state", "result"]` for the whole written work package.
- A `select` that names `id` on a bulk write now points to `work_package_id`.
- **Breaking:** every tool returns one compact JSON text block without `outputSchema` or
  `structuredContent`; clients that read either must parse the text block.
- The tool catalog is 2,200 to 16,700 tokens smaller, depending on the enabled scopes.
- Tools that returned untrimmed results now drop the derivable `count` of nested collections.
- Setting an `OPENPROJECT_HIDE_*` variable no longer changes how other tools serialise results.
- **Breaking:** Python 3.11 or later is required; Python 3.10 is no longer
  supported. Install or upgrade under Python 3.11+ (for example
  `pipx install --python python3.11 openproject-ce-mcp`).
- **Breaking:** tool errors carry stable uppercase codes, such as `VALIDATION_FAILED`, instead of lowercase `[category]`
  prefixes; callers must match the codes listed in `docs/tools.md`.
- Project scope denials, disabled capabilities and OpenProject's own 403 carry separate codes; 409 and 429 no longer
  report as validation or unavailable.
- An unexpected internal error is sanitized to `[INTERNAL_ERROR] An internal error occurred.`
- Written text drops a `<user-content>` pair copied from a read result; only a value that is exactly one wrapped text loses it.
- `update_work_package`, `update_project`, `update_version`, `update_document`, `update_news` and
  `update_work_package_comment` refuse a full text that holds a truncated read copy ending in `…`.
- The preview and result of a change to a stored long text state its length before and after.
- The display-id guard and the `target` fields are described once in the server instructions, not in each tool; the catalog shrinks by 500 to 700 tokens.

### Removed

- **Breaking:** `get_status`, `get_priority`, `get_type` and `get_help_text` are removed; read the row from the matching `list_*` tool, which no longer reports an unknown id as not found.
- `list_statuses` and `list_priorities` are cached for up to 300 seconds.
- With `OPENPROJECT_HIDE_STATUS_FIELDS=id` or the priority, type or help text equivalent, the list rows carry no id.
- **Breaking:** `create_board` and `update_board` no longer accept `hidden`,
  which OpenProject ignores and the tools have not sent since 0.4.3.
- **Breaking:** `OPENPROJECT_ALLOWED_PROJECTS`/`_READ`/`_WRITE` no longer emit
  a startup/`doctor` deprecation warning or get prefilled by `configure`.
  These names have had no effect on the running server since 0.3.0; use
  `OPENPROJECT_READ_PROJECTS`/`OPENPROJECT_WRITE_PROJECTS`.

Thanks to our contributor: [@feci](https://github.com/feci) ([#35](https://github.com/jtauschl/openproject-ce-mcp/pull/35), [#36](https://github.com/jtauschl/openproject-ce-mcp/pull/36), [#43](https://github.com/jtauschl/openproject-ce-mcp/pull/43), [#44](https://github.com/jtauschl/openproject-ce-mcp/pull/44)).

## [0.4.6] - Unreleased

### Added

- `bulk_create_meeting_agenda_items` creates an ordered agenda in one call; agenda items take `position` on create and update ([#65](https://github.com/jtauschl/openproject-ce-mcp/issues/65)).
- `update_work_package` and `bulk_update_work_packages` accept `none` to clear `start_date` and `due_date`.
- `OPENPROJECT_HIDE_PROJECT_WORK_PACKAGE_CONTEXT_FIELDS` hides fields of the `get_project_work_package_context` result, like the other `OPENPROJECT_HIDE_<ENTITY>_FIELDS` settings.

### Changed

- **Breaking:** a filter on a hidden field is refused on every list ([which](docs/field-hiding.md)), for example `search` of `list_users` with `email` hidden; drop the filter.
- **Breaking:** a `cf_<N>` sort or group is refused while user or principal `email` is hidden, and `custom_field_filters` while group `members` is hidden.
- **Breaking:** the status, type, priority, sprint, bucket and user sorts, `open_only`, `overdue_only`, `version_status`, `lft` and `include_images` follow the hiding of the entity that shows the value.
- **Breaking:** the project sorts `latest_activity_at`, `required_disk_space` and `project_phase_<id>` follow the hiding of the entities whose values they order by.
- **Breaking:** `execute_query` refuses a saved query whose filter, sort or group-by uses a hidden field, and `create_board` and `update_board` refuse to store one ([details](docs/field-hiding.md)).
- **Breaking:** with a field hidden, a saved query filter is refused for a hidden entity's id, an unknown operator or an unreadable value (a deleted user, a malformed `values` list).
- **Breaking:** the `project` filter of `list_work_packages` and `search_work_packages` leaves out subprojects while the project hierarchy is hidden.
- **Breaking:** `list_versions`, `list_sprints`, `list_types` and `list_query_filter_instance_schemas` refuse `project` while a field that shows the selected set, the project tree or its activity is hidden ([which](docs/field-hiding.md)); drop `project`.
- **Breaking:** `get_project_work_package_context` returns null `available_versions` and leaves out version and `type` form entries while the fields that show those sets are hidden ([which](docs/field-hiding.md)); unhide the field to read them.
- **Breaking:** help text `attribute_caption` is now the attribute label (null on 16.x before) and the stored caption is the new `caption`; add `caption` to hide lists naming `attribute_caption`.
- **Breaking:** `list_views` and `get_view` hide `name`, `query`, `public`, `starred`, `project_id` and `project` while the board field of that name (`query`: board `name`) is hidden; the matching filters are refused ([which](docs/field-hiding.md)).
- **Breaking:** a project phase `name` and `phase_definition` follow the phase definition `name`.
- **Breaking:** a costs-by-type `cost_type` and `cost_type_id` follow the cost entry `cost_type`.
- **Breaking:** `toggle_activity_emoji_reaction` is refused while the reaction `emoji` is hidden, and `list_views(search)` while the view `query` is hidden.
- **Breaking:** hiding `work_package_subject` of a notification now hides its `subject` too, and the reverse.
- **Breaking:** `get_project_configuration` leaves out an instance setting while the instance configuration field of that name is hidden; a notification's `project_id` and `project_name` follow the work package `project`.
- **Breaking:** `get_user` and the user schedule tools refuse a login while user `login` is hidden ([which](docs/field-hiding.md#typed-references)); pass the id or `me`.
- **Breaking:** `list_recurring_meeting_occurrences` is refused while working day `working` or `day_of_week` or non-working day `date` is hidden; unhide it.
- `create_user` checks `admin` and `status` against the hide settings only when named, so hiding either field no longer blocks every user creation; leave the parameter out.

### Removed

- **Breaking:** `get_project_phase` no longer returns `start_date` and `finish_date`, which were always null; stop reading them.
- **Breaking:** `get_job_status` no longer returns `created_resource_type`, `created_resource_id` and `created_resource_name`, which were always null; read `project` and `project_id`, the copy target, instead.
- **Breaking:** work package results no longer carry `readonly`, which Community Edition never renders; stop reading it and drop it from `select`.
- **Breaking:** `list_query_filter_instance_schemas` and `get_query_filter_instance_schema` no longer return `name` and `filter`: `name` was a constant, `filter` always null; use `id`.
- **Breaking:** `list_documents` rows no longer carry `attachment_count`, which was always 0 there; `get_document` still returns it. Drop it from `select`.

### Fixed

- `openproject-ce-mcp doctor --help` describes what the command checks and what its exit status means.
- The server starts again with `mcp` 2.4.0 on Python 3.11 and newer: the startup self-check of strict argument validation now runs through the SDK client.
- A built-in key such as `subject` or `parent` in `custom_fields` is refused; a custom field comment follows its field's hide setting on writes.
- `get_project_work_package_context` and `get_project_admin_context` no longer list the definition of a hidden custom field or of its comment.
- Write and delete previews and rejected writes no longer show, in their `payload`, values of fields hidden by `OPENPROJECT_HIDE_<ENTITY>_FIELDS`.
- `create_grid` and `update_grid` no longer show, in their form echo, stored widget filter values on hidden fields, of hidden entities, or that cannot be identified.
- `delete_user_working_hours` leaves out hidden fields in the schedule its preview and result show.
- Write results no longer repeat a hidden field's value in identity fields, `target`, `payload` copies of ids or messages.
- Hiding an attachment's `title` or `file_name` hides both: the title of an upload is its file name.
- `create_work_package`, `create_subtask` and `bulk_create_work_packages` no longer copy an automatically scheduled parent's dates into a child that names none; with no dated child it loses its span ([details](docs/tools.md#dates-of-a-work-package-created-under-a-parent)).
- Read results no longer repeat a hidden field's value outside its record (batch `id`, costs, attachments, `url`s, project copies, `ancestors` rows); batch items gain `index`.
- Records the server sends without a name are labelled `Unnamed <kind>`, no longer with a text built from their id, which repeated a hidden `id`.
- A project allowlist pattern matches the trimmed name of a project in every path, as it does in a list.
- `get_board`, board previews and results no longer show values of a filter on a hidden field; previews also drop values naming a hidden entity's id.
- Server error texts, `validation_errors`, rejected commits and bulk items no longer name a field hidden by `OPENPROJECT_HIDE_*`; a name pattern now redacts work package errors.
- `list_boards` honours `offset` and `limit`: without a filter it ignored both, because the boards collection is unpaginated.
- `list_reminders` takes `offset` and `limit`: it returned the first page with a `next_offset` the caller could not pass back.
- `get_work_package_activities` pages back through the history with `offset` (the result gains `offset`, `total` and `next_offset`): activities older than `limit` were unreachable.
- `get_project_work_package_context` sets `available_versions_truncated` when the project has more versions than one page; `list_versions` pages through them.
- `list_recurring_meeting_occurrences` sets `limit_reached` when the upcoming occurrences fill `limit`, so a larger `limit` may show more.
- The previews of `delete_reminder`, `delete_user_working_hours` and `set_user_locked` name their target; lock and unlock report a missing user before `confirm`.
- `get_job_status` returns the job message between the `<user-content>` tags like every other long-form text.
- The `list_projects` description no longer says `select` drops the project attributes: `select` keeps `custom_fields` when it names it.
- The `select` texts of `get_work_packages` and the bulk work package tools no longer promise a null `error` or a null `result` for a rejected write.
- Board filter values of records outside the instance-wide collections read `<kind> (name withheld)` instead of the href; user and role values show their name.
- `get_project_work_package_context` masks the names and option titles of hidden fields, which it returned unmasked.
- `list_project_phase_definitions` and the parent picklist of `get_project_admin_context` read every page; they stopped after the first page of the server before.
- `select` of `list_relations` no longer offers `queried_perspective`, and `select` of `bulk_create_work_packages` no longer offers `parent_target`; both were never filled.
- A confirmed `update_work_package` or `bulk_update_work_packages` names the work package's status and subject after the write in `target`, not before it.
- `get_user` and `list_users` report `locked` from the account status; it was always null. Hiding `status` or `locked` hides both in user results.
- `get_user` returns `auth_source` for a user with an LDAP auth source; it was always null.
- `get_storage` and `list_storages` return `tenant_id` and `drive_id` of OneDrive storages, and `create_storage` sends them under the names the server reads; they were dropped before.
- Writes read only the options of the fields they set; an update on a project with thousands of possible parents took over a minute (#66).
- A confirmed `bulk_create_work_packages` or `bulk_update_work_packages` no longer returns an item's `payload` when `select` names it.
- Writes refuse parents, agenda item links, relations, user names and more while the field that owns them is hidden; some were not checked before ([list](docs/field-hiding.md#writes-every-key-a-tool-sends)).
- The occurrence `filter`, the project `lft` and `typeahead` sorts and the version sort and group columns follow every hidden field they select by.
- The five storage filters, `relatable` and `ancestor` of a saved query follow every hidden field they select by ([which](docs/field-hiding.md)).
- `spent_time`, `spent_units`, the occurrence `state` and the template values of a recurring meeting are left out while the field they copy is hidden; `execute_query` rows too.
- A saved query value that the server kept by reading a hidden field is refused by `execute_query` and board writes and withheld by board reads.
- The `derived_*` members of a work package and the progress sum of a list are left out while a field they are computed from is hidden.
- The `inferred_*` flags of `get_my_project_access` are left out while the role names, update rights or membership they are computed from are hidden.

### Security

- Requires `mcp` 2.2 or later, the first release without five advisories (GHSA-qx49-fqc8-xw99, GHSA-w4fh-qvv9-3v23, GHSA-5h93-6whr-6q8j, GHSA-rwrf-2pqf-9j8j, GHSA-84m7-p3x7-pcfv).
- A redirect, absolute URL or link outside the instance's origin or `/api/v3` is refused, except attachment-content download hops; no redirect replays a write body elsewhere.
- **Breaking:** `OPENPROJECT_BASE_URL` with credentials in the URL is refused at startup; pass the token in `OPENPROJECT_API_TOKEN`.

## [0.4.5] - 2026-11-08

### Added

- `get_project_phase` returns the `active` flag.
- `update_work_package` and `bulk_update_work_packages` show the work package a given `parent` resolved to in `parent_target`, before and after `confirm`.
- `create_project`, `update_project` and `copy_project` show the project a given `parent` resolved to in `parent_target`.
- `list_projects` takes `sort_by`, which accepts project attributes such as `name`, `created_at` and `latest_activity_at`.
- Project custom fields: `get_project` and `list_projects` read them, `create_project`, `update_project` and `copy_project` write them, `list_projects` filters and sorts by them.

### Fixed

- Work package writes can clear a list, user or version custom field with `null`; the client refused it before.
- Long text custom fields on projects and work packages are stored; OpenProject dropped a plain string without an error before.
- `copy_project` no longer fails with HTTP 500 on a project with a commented attribute; naming a comment in a copy is refused.
- Descriptions of `estimated_time`, `remaining_time` and `hours` state that a day is 24 hours; `duration` is documented as whole days.
- `create_news` and `update_news` limit the summary to 255 characters, as OpenProject does; the client allowed 500 and the server then refused it.
- Write previews no longer echo hidden custom field values; a hidden `custom_fields` also refuses writes and hidden `cf_<N>` sort or group columns.
- The server instructions fit the 4,096 characters Claude Code reads; the opt-in tool groups and the clearing rule were cut off.
- The server instructions name every field that `"none"` clears.
- The server instructions name every flag an opt-in tool needs, including its `_WRITE` flag.
- Writes that take a work package reference show the resolved work package in `target`, so a misread bare number is visible before `confirm`.
- A `parent` name that equals another project's identifier no longer moves the project under that one unseen.
- `get_project_phase` now reports the phase definition, which was always empty.
- `update_meeting` can clear the location: `location=""` empties it instead of being dropped without a message.
- Descriptions of `update_work_package`, `bulk_update_work_packages` and `update_membership` now state what an empty text does.
- Work-package tool descriptions and the assignee error no longer point to `list_users`, which needs admin read; assignee ids come from `list_project_memberships`.
- A project-not-found message names `list_projects` only when that tool is registered.

### Security

- Returned text escapes look-alikes of the `<user-content>` tags (other case, zero-width characters, angle-bracket variants), so stored text cannot imitate the boundary.
- The API token no longer appears in the printed form of the settings.

## [0.4.4] - 2026-10-28

### Security

- The package requires `certifi` 2026.10.18 or newer, whose bundle drops the
  emSign roots with compromised intermediate keys.

## [0.4.3] - 2026-10-28

### Security

- A work package field hidden with `OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS` could
  still be read through a query; filters, search, `sort_by` and `group_by` on it
  are refused.
- Versions, sprints (17.3+) and backlog buckets (17.6+) shared in from a project
  outside `OPENPROJECT_READ_PROJECTS` are no longer named in results; groups
  keep their counts as `[outside read scope]`.
- A version, sprint or bucket whose defining project the token cannot see is
  covered only under `*`.
- A project link counts for the allowlists only if it points to a project on the
  configured instance, also under `*`.
- `create_grid` accepts only `/my/page`, `/projects/<identifier>` and
  `/projects/<identifier>/boards`.
- A project renamed in 17.3+ stayed reachable by its former identifier, and list
  totals counted it for up to five minutes; allowlists now match the current
  identifier.
- `mark_notifications_read` ignored `OPENPROJECT_READ_PROJECTS`; it now marks
  only notifications of covered projects, in the preview too.
- `update_relation` and `delete_relation` check both work packages against both
  allowlists before the preview.
- `list_work_package_meeting_agenda_items` leaves out meetings of projects the
  read allowlist does not cover.
- Version lists, version lookups by name and the allowed values of
  `get_project_work_package_context` and `get_project_admin_context` leave out
  versions, sprints and buckets defined outside the read allowlist;
  `list_time_entry_activities` names only covered projects.
- Write previews, the `copy_project` preview and `get_board` show titles only
  for links everyone sees alike.
- Parent and ancestor projects outside the read allowlist are no longer named,
  and the delete preview no longer shows children or ancestors there.
- Work package lists no longer count, group or sum subprojects outside the read
  allowlist.
- `get_work_package_activities` omits change details unless the read scope is
  `*` and no hidden field can appear (`details_omitted: true`).
- `render_text` is refused unless `OPENPROJECT_READ_PROJECTS` is `*` and none of
  the fields its macros name is hidden.

### Added

- Listed in the official MCP Registry as
  `io.github.jtauschl/openproject-ce-mcp`.
- Installable with Homebrew: `brew tap jtauschl/tap`, `brew trust --formula
  jtauschl/tap/openproject-ce-mcp`, `brew install openproject-ce-mcp`.
- Every tool declares MCP annotations (read-only, destructive, idempotent,
  open-world).

### Changed

- Tool descriptions state each action and its consequences, `select` lists every
  accepted field, and the server instructions name every opt-in tool group.
- If `OPENPROJECT_BASE_URL` has another path than OpenProject uses in its links
  (path-rewriting proxy), project checks fail with `[configuration_error]`
  naming both paths instead of passing under `*`.
- A capability without a project is visible only when
  `OPENPROJECT_READ_PROJECTS` is `*`.
- `configure` and `doctor` read Codex's configuration from `CODEX_HOME`;
  `doctor` runs `codex mcp list` up to twice.
- The package requires `pydantic` 2.12+ and `typing-extensions` 4.16+, installs
  `httpx` (below 0.29) with SOCKS support, and needs `tomli` on Python 3.10.
- An allowlist pattern like `my-project` also matches a project named "My
  Project" in the project tools.

### Fixed

- On OpenProject 17.8+, `version` on create, update and bulk tools reported
  success but assigned nothing, and `version: none` cleared nothing; it is
  written through `target_versions` now.
- A missing resource in a version-gated feature was reported as "requires
  OpenProject X or newer" on current instances; the error now says what is
  missing.
- A collection was treated as complete when a page came back short, so elements
  went missing under a lower maximum page size; it ends at the server's `total`,
  and startup lowers the page size to the instance maximum.
- Lists no longer stop paging when the allowlist drops a row of a full page, and
  a partial attachment size sum is no longer returned as the total.
- Fewer requests: linked projects are read once per call, and the current user,
  statuses, priorities and configuration expire after five minutes.
- Form errors with several violated constraints list every message, and a board
  filter operator is no longer percent-encoded.
- `list_time_entries` with `user` resolves the reference to an id and reports
  ambiguous names; entries carry `user_id`.
- The `user` of an activity or a posted comment is filled, and `assignee: "me"`
  or a name lookup works when another group's read switch is off.
- Tool arguments are checked, not converted: a wrong type (`true` as an id,
  `"yes"` as `confirm`) is refused with `[validation_error]` before any request,
  bulk items follow the documented schema, and `NaN`, `Infinity` and non-finite
  timeouts are rejected.
- Updates refuse to change `version`, `target_versions`, `sprint` or a version
  custom field when that would silently remove an assignment outside the read
  scope.
- `execute_query` masks hidden custom fields and the metadata of a hidden
  `description`; `render_text` returns its markup as `html`.
- The SBOM names `openproject-ce-mcp` as root with every runtime dependency.
- Help texts and GitHub and GitLab bodies carry the `<user-content>` delimiter.
- Titles for `responsible`, `priority`, `category`, `project_phase`, custom
  field options, users and groups report ambiguity instead of taking the first
  match; names are searched literally (`_`, `%`) across all pages.
- Reference parameters accept numeric ids; a project given as digits matches by
  id only, and `search_work_packages` looks up only numeric and display ids.
- A confirmed `delete_project`, `delete_user` or `delete_group` no longer claims
  the deletion finished, and the user and group previews show their target.
- `list_work_package_file_links` takes `offset` and `limit`.
- Wrong facts in tool descriptions and docs are corrected, including version
  floors (reminders 16.1, `version_status` 16.4, sprints 17.3, backlog buckets
  17.6, wiki links 17.5 to 17.7, agenda items 17.6 and 17.7).
- `OPENPROJECT_VERIFY_SSL=false` and the proxy settings take effect while
  retries are enabled, the default.
- Project grids and boards page grids are matched against the allowlists by
  their project, and project filters no longer return items of another project
  with the same name.
- Board `sort_by` accepts `"id:asc"` and a bare field, honors upper-case
  directions and rejects invalid ones; `sort_by` on work package lists and
  `get_query_sort_by` accept `field-direction` as well as `field:direction`.
- `update_board` with only `hidden` is refused, and the board tools no longer
  send `hidden`.
- `sort_by` and `group_by` accept `observed_in_versions`, `target_versions`,
  `sprint`, `backlog_bucket` and `position`, naming the release a column needs.
- `delete_work_package_wiki_link` rejects the id of an inline link before the
  request.
- `update_recurring_meeting` without `title` no longer erases the titles of
  future occurrences (17.4+); `delete_meeting` rejects a recurring template's
  id.
- `create_meeting` rejects `state` and `notify` and creates exactly the named
  participants; `update_meeting` rejects `participant_user_refs`.
- `mark_notifications_read` without an id changes only unread notifications.
- `availability_factor` is a whole number from 0 to 100, and `percentage_done`
  takes only a whole number from 0 to 100.
- Invalid `select` errors say no request was sent.
- Starting with missing or invalid configuration prints a short error and exits
  with status 1; `configure --help` shows the command run.
- `doctor` finds Claude Code's local-scope entry on Windows, lists the meeting
  and user-schedule write settings, and checks each client's entry on its own.

Thanks to our contributor: [@webadmin-stattreisen](https://github.com/webadmin-stattreisen) ([#45](https://github.com/jtauschl/openproject-ce-mcp/pull/45)).

## [0.4.2] - 2026-10-09

### Security

- Bumped `pyjwt` and `urllib3` to fix known vulnerabilities in transitive
  dependencies.
- `list_work_packages` without a project no longer counts work packages of
  projects that match only `OPENPROJECT_WRITE_PROJECTS` in totals, groups and
  sums.

### Changed

- Source-audited and runtime-smoke-tested against OpenProject 17.9.

### Fixed

- Long-text writes (descriptions, comments, custom field strings) are no longer
  limited to 10,000 characters.
- The server instructions no longer call Budgets Enterprise-only.
- `select` on the bulk tools and `get_work_packages` accepts the per-item fields
  `index`, `success` and `error`.
- `list_time_entry_activities` works on servers that answer the activities probe
  with HTTP 400.
- With `mcp` 2.1 or later, rejected input and failed calls show their error
  category and message again instead of `Error executing tool <name>`, and an
  unknown argument is logged as a rejected call, not a crash.
- Projects created after the server started are recognized by identifier- and
  pattern-based allowlists without a restart.
- `list_work_packages` without a project no longer fails when an archived
  project matches the read allowlist.
- The `CONTRIBUTING.md` links on the PyPI page point to the repository.

## [0.4.1] - 2026-09-22

### Security

- Meeting agenda items and meeting outcomes now enforce the write project
  allowlist on a linked work package, closing a gap where linking could
  bypass `OPENPROJECT_WRITE_PROJECTS`.
- Sanitized tool error messages no longer allow a caller-influenced value to
  suppress the intended error category.
- Bumped `anyio`, `click`, and `httpx2` to fix known CVEs in transitive
  dependencies (found via `pip-audit`; not reachable through this project's
  own code paths, upgraded as a precaution).

## [0.4.0] - 2026-09-12

Complete the layered `app/` architecture migration so the codebase can scale
beyond a monolithic client while expanding and hardening the Community Edition
tool surface. This release adds new domains, richer work-package and attachment
capabilities, simpler installation, clearer permission and error behavior, and
broader OpenProject version compatibility.

### Security

- Updated `cryptography` to 50.0.0 to fix the high-severity
  GHSA-g6cj-pr64-35w5 padding-oracle vulnerability.
- Hidden project fields no longer leak through the available-parent-projects
  list.
- Unexpected bulk work-package errors no longer expose internal details.

### Added

#### Attachments

- `get_attachment_content` returns bounded image or text content for supported
  attachments and a clear skip reason for unsupported or oversized files.
- `list_work_package_attachments` gains `include_images`, inlining the listed
  images under one aggregate byte budget and reporting per-attachment skip
  reasons in `images`.

#### Work packages

- `list_work_packages`/`search_work_packages` gain `include_sums` (server-
  computed group aggregates), `overdue_only`/`due_within_days` (due-date
  filtering), and `custom_field_filters` (filter by custom field value).
- `bulk_update_work_packages` now supports `sprint`.
- `bulk_create_work_packages`/`bulk_update_work_packages` item fields now
  accept `parent` as well as `parent_work_package_id`, and both gain a
  `select` parameter to shrink an unconfirmed preview's echoed payload.
- `get_project` now returns the project's ancestor chain (`ancestors`).
- `get_work_package_relations` results now carry `queried_perspective`, a
  caller-relative reading of the relation (direction, effective type).
- `list_work_packages`/`search_work_packages`/`get_work_package`/
  `get_work_packages`/`list_my_open_work_packages` now expose custom field
  values.
- Work-package results now expose `has_project_attributes` on OpenProject
  17.7 and later.
- `create_work_package`/`create_subtask`/`update_work_package` (and both
  bulk tools' per-item fields) gain `target_versions`, OpenProject 17.7+'s
  multi-value successor to `version` — cannot be combined with `version`
  in the same call. Every work package result now also carries
  `target_versions`; `version` stays as a derived single-value field,
  `None` when more than one target version is assigned.

#### Search and result shaping

- `list_documents`, `list_views`, and `list_sprints` gain a `search`
  parameter.
- `get_document`, `get_news`, `get_wiki_page`, and meeting agenda-item and
  outcome lists gain per-call text limits; documents and news return their
  full descriptions by default.
- `get_work_package`, `list_actions`, `list_capabilities`, `list_time_entries`,
  `list_notifications`, meeting lists, and attachment lists gain response-field
  selection; attachment lists also gain pagination.
- Attachment lists can include total file size, and time-entry lists can
  include total hours.

#### New domains

- Wiki-link CRUD is available on OpenProject 17.6 and later.
- `execute_query` runs saved OpenProject queries.
- Storage tools manage external storages and project-storage connections.
- The Meetings domain covers meetings, agenda items, sections, outcomes, and
  recurring meetings.
- Costs read tools include `get_cost_entry`,
  `list_work_package_cost_entries`, `get_work_package_costs_by_type`,
  and `get_cost_type`.
- GitHub/GitLab integration links, forum posts, and Backlogs buckets have
  dedicated read tools.
- Per-user schedule tools manage non-working times and working hours.

### Changed

#### Tool interface

- Tool descriptions are substantially shorter across the whole catalog,
  reducing the fixed per-session token cost of the tool catalog itself.
- A project-scoped read tool is no longer registered when
  `OPENPROJECT_READ_PROJECTS` is empty, matching how write tools already
  behaved.
- **Breaking:** project-favorite operations are consolidated into
  `set_project_favorite(favorite: bool)`.
- **Breaking:** user locking operations are consolidated into
  `set_user_locked(locked: bool)`.
- **Breaking:** work-package watcher operations are consolidated into
  `set_work_package_watcher(watching: bool)`.
- **Breaking:** notification-read operations are consolidated into
  `mark_notifications_read(notification_id=None)`.
- **Breaking:** `list_project_sprints` is replaced by
  `list_sprints(project=None, ...)`.
- **Breaking:** `maximum_attachment_file_size`/`file_size` output fields
  renamed to `maximum_attachment_file_size_bytes`/`file_size_bytes`.

### Removed

- **Breaking:** `get.ps1`/`get.sh` and `uninstall.ps1`/`uninstall.sh` are
  removed. Use `pipx`, or `git clone` with `uv sync --dev` for a source install.
- **Breaking:** removed client-constructed `url` fields (and a few sub-
  collection hrefs) from MCP output models across most domains — these
  never resolved to a real page.
- **Breaking:** every non-bulk write/delete result's `confirmed`/
  `requires_confirmation` boolean pair is replaced by a single `state`
  field. Bulk work-package writes are unaffected.
- **Breaking:** `search_work_packages`'s `query` parameter is renamed to
  `search`, matching every other search-capable tool.
- **Breaking:** `list_roles` now returns a paginated result instead of the
  complete role collection in one call.
- **Breaking:** the legacy env-var names deprecated in 0.3.0 are removed. Use
  `OPENPROJECT_READ_PROJECTS`/`OPENPROJECT_WRITE_PROJECTS`, the individual
  `OPENPROJECT_ENABLE_<GROUP>_READ` flags, `OPENPROJECT_ENABLE_EXTENDED_READ`,
  and `OPENPROJECT_ENABLE_PERSONAL_WRITE`; the old auto-confirm flags have no
  replacement.

### Fixed

- Some write rejections showed a generic message instead of the actual
  reason (e.g. a rejected storage connection on Community Edition). The
  specific reason is now surfaced.
- A permission-denied response could be misreported as an authentication
  failure if OpenProject's rejection bundled an unrelated detail message
  mentioning "token" or "authenticate".
- Time and cost entries now retain their work-package association on
  OpenProject versions earlier than 16.6.
- `list_projects` and `list_work_packages`/`search_work_packages` no
  longer report a false `truncated: true` when exactly the requested
  `limit` of allowed results exists and nothing else does.
- User-typed fields (`responsible`, and user/version reference custom fields)
  can now be set on work-package writes.
- Time-entry activities can now be resolved when OpenProject returns their
  allowed values as a link.
- `update_document`'s `description` field no longer corrupts the stored
  value into an unusable string.
- The setup wizard now offers the Meetings and per-user schedule (non-working
  times, working hours) tool groups — both were previously always on with no
  way to configure them through `configure`.

Thanks to our contributor: [@ThomasPIET](https://github.com/ThomasPIET) ([#32](https://github.com/jtauschl/openproject-ce-mcp/pull/32)).

## [0.3.8] - 2026-08-25

### Added

- `search_work_packages` resolves numeric and display IDs such as `PROJ-42`
  directly and returns the result separately as `exact_match`.

### Changed

- The setup wizard's quick-mode write-scope question now asks per category
  instead of offering only `none`/`work-packages`/`all`.

### Fixed

- Work-package writes can set `version` without a false conflict with target
  versions.
- The source installers install their dependencies before starting setup.
- The Windows installer keeps the calling PowerShell window open on failure
  and reports an unsupported Python installation clearly.
- Source installation works reliably with PowerShell 5.1 TLS defaults.
- The Windows setup wizard accepts pasted API tokens without corrupting them.

### Known Issues

- Source installation on Windows ARM64 (`win_arm64`) requires the Visual
  Studio Build Tools C++ workload because `cryptography` has no prebuilt wheel
  for this platform. Alternatively, use `win_amd64` or WSL. The missing wheel
  is tracked upstream in
  [modelcontextprotocol/python-sdk#3373](https://github.com/modelcontextprotocol/python-sdk/issues/3373).

## [0.3.7] - 2026-08-17

### Security

- Updated `cryptography` to 50.0.0 to fix the high-severity
  GHSA-79v4-65xg-pq6g padding-oracle vulnerability.

### Fixed

- `list_my_open_work_packages` now returns complete allowed results under a
  restricted project read scope, including matches beyond the first server
  page.
- User-typed fields (`responsible`, and user/version reference custom fields)
  can now be set on work-package writes: the candidates are read from the
  linked `allowedValues` collection when the schema embeds none.

Thanks to our contributor: [@mehow-vng](https://github.com/mehow-vng) ([#24](https://github.com/jtauschl/openproject-ce-mcp/pull/24)).

## [0.3.6] - 2026-08-10

### Changed

- **Breaking:** Client-constructed `url` fields and related collection links
  are removed from most output models. Server-provided `download_url`,
  `avatar_url`, `identity_url`, and resolvable `url` fields remain available.
- **Breaking:** `list_work_package_attachments`, `list_reminders`, and
  `list_work_package_file_links` now use `offset`/`limit` and return paginated
  results with `total`, `next_offset`, and `truncated`. Treat `total` as a
  lower bound and continue paging until `next_offset` is `null`.
- Batch work-package reads limit concurrent requests to ten.
- Project allowlist checks for relations, notifications, reminders, and work-
  package hierarchies run concurrently for faster restricted-scope reads.

### Fixed

- Tools reject unknown or misspelled arguments instead of silently using
  defaults.
- Generic setup instructions use a token-free example file instead of writing
  a real token to `.mcp.json`.
- Setup and uninstall operations report filesystem failures cleanly and
  continue processing other selected clients.
- Collection tools now honor requested page sizes, return reliable pagination
  state, and avoid hiding boards beyond the server's default result cap.

---

## [0.3.5] - 2026-08-02

### Added

- `create_time_entry_until` and `update_time_entry_until` accept start and end
  times and calculate the duration. Time-entry durations also accept
  fractional seconds.

### Changed

- **Breaking:** `create_time_entry` and `update_time_entry` no longer accept
  the unsupported `end_time` parameter. Use the new `*_until` tools when both
  start and end times are known.

### Fixed

- User locking, notification-read operations, and password-based user creation
  now succeed against the OpenProject API.
- Work-package field hiding remains effective when returning hierarchies under
  a restricted read scope.
- Name-based sprint lookup includes matches beyond the first page.
- Work-package and project context results no longer duplicate or expose
  non-writable schema fields.
- Truncated time-entry comments report their original length and truncation
  state.
- Malformed, invisible, or unrelated project and attachment links are denied
  consistently instead of passing scope checks.

---

## [0.3.4] - 2026-07-29

### Changed

- **Breaking:** The ineffective `lang` preference field is removed. Use
  `update_user`'s `language` field instead.

### Security

- Relation targets, job statuses, copied projects, categories, grids, and
  project memberships now consistently enforce project allowlists.
- API path IDs containing `.` or `..` segments are rejected before requests
  are sent.
- Hidden-field rules now cover time-entry `start_time`/`end_time` writes, user
  preference updates, and grid results.
- Project, document, version, attachment, reminder, relation, and activity
  descriptions, plus time-entry comments, are now consistently marked as
  untrusted user content.

### Fixed

#### Time entries and reminders

- Time-entry previews now reflect OpenProject validation, and named activities
  work for users with only the "Log own time" permission.
- Reminder updates and deletions no longer fail on every call.

#### Lists and lookups

- Relation, membership, attachment, time-entry, grid, notification, reminder,
  file-link, view, document, version, sprint, news, user, and group listings no
  longer hide results because of single-page or fixed-cap fetching.
- Pagination terminates safely when an endpoint ignores its requested page
  size.
- Capability, sort-by, and job-status lookups now return valid IDs and work on
  the supported OpenProject versions.
- Group results report the correct member count.

#### Work packages and projects

- Work-package reads work on classic OpenProject versions and tolerate hierarchy
  links without display IDs.
- Parent-project choices contain only allowed projects and no longer expose full
  project details.
- Bulk work-package updates accept `sprint`, and their validation errors name
  `assignee` and `responsible` consistently.
- File-link writes no longer report a fabricated work-package ID.

#### Preferences and metadata

- Extended metadata tools honor their read-enablement setting.
- Null link collections and user identity URLs are handled correctly.

---

## [0.3.3] - 2026-07-28

### Security

- Board moves, parent-project changes, work-package parent and relation changes,
  job statuses, capabilities, watchers, file links, hierarchies, attachments,
  reminders, groups, users, and grids now consistently enforce project scope and
  hidden-field rules.
- Project-scoped results no longer leak subjects, identifiers, names, or
  principals from disallowed projects.

### Fixed

- News, document, and time-entry truncation honor their own hidden-field
  settings.
- Emoji-reaction previews no longer require the work-package write feature to
  be enabled, while still enforcing the project write allowlist.
- Projects created, copied, or renamed become immediately available to scoped
  tools without a server restart.
- Unscoped work-package lists return a clear permission error when they cannot
  prove that all results are allowed.
- Capability filtering works on OpenProject 16.x.
- Grid lists are paginated.
- Permission-denied responses include OpenProject's specific error message.

---

## [0.3.2] - 2026-07-20

### Fixed

- Milestone work packages now return their actual start and due dates.
- Closing a work package without an estimated time now succeeds on the first
  attempt.

---

## [0.3.1] - 2026-07-18

### Fixed

- Bulk work-package writes report indexed errors for unknown item fields
  instead of silently dropping them.
- Bulk work-package creation preserves `estimated_time`, `remaining_time`, and
  `duration`.
- A write scope narrower than the read scope no longer rejects otherwise
  allowed writes.

---

## [0.3.0] - 2026-07-17

Harden project isolation with fail-closed scopes and mandatory confirmation for
every write. Expand work-package querying, scheduling, hierarchy, and Backlogs
support while making setup and responses easier to use.

### Added

#### Work packages

- `get_work_packages` reads up to 100 work packages in parallel with per-item
  errors, deduplication, and field selection.
- Work-package lists support sorting, grouping, and filters for assignee,
  status, priority, and created, updated, or due dates.
- Work-package reads and writes expose richer scheduling, time-tracking,
  metadata, hierarchy, and progress fields.
- Nullable assignee, responsible, category, project phase, version, and sprint
  links can be cleared with `none` in single and bulk updates.
- Backlogs-enabled instances gain sprint reads and writable work-package sprint
  links.

#### Reliability and setup

- Transient HTTP failures are retried with configurable exponential backoff.
- `list_versions` supports text search, and project references fall back to an
  exact display-name match.
- The new `doctor` command diagnoses configuration and connectivity end to end.

### Changed

- **Breaking:** Every write and delete now requires `confirm=true`;
  `OPENPROJECT_AUTO_CONFIRM_WRITE` and `OPENPROJECT_AUTO_CONFIRM_DELETE` no
  longer bypass confirmation.
- **Breaking:** Project scopes are renamed to `OPENPROJECT_READ_PROJECTS` and
  `OPENPROJECT_WRITE_PROJECTS` and now deny access when empty or unset. Update
  configurations that still use the former `OPENPROJECT_ALLOWED_PROJECTS*`
  names before upgrading.
- **Breaking:** Personal, administrative, and extended read tools now require
  their dedicated opt-in scopes, which default to disabled.
- **Breaking:** Project-scoped write feature flags now default to enabled, with
  the fail-closed `OPENPROJECT_WRITE_PROJECTS` scope remaining the effective
  gate. Administrative and personal write flags remain disabled by default.
- **Breaking:** Attachment uploads no longer use the current directory as a
  fallback. `OPENPROJECT_ATTACHMENT_ROOT` must be configured as an absolute
  path.
- Tool registration now requires every scope used by a tool to be enabled.
- Setup gains quick, advanced, and non-interactive modes, a live connection
  test, and a final configuration preview.
- Hidden fields are omitted instead of returned as null, responses are more
  compact, and single work-package reads return long text in full.

### Fixed

- `OPENPROJECT_LOG_LEVEL` is honored and accepts `DEBUG`.
- Project, version, sprint, user, and group listings paginate correctly under
  search and restricted project scopes.
- Work-package field selection includes requested metadata, and list results
  expose `parent_display_id`.
- User write previews now use OpenProject's form validation.
- Work-package comments report the correct author without leaking unrelated
  activity details.
- Text fields can be cleared with an empty string across supported update
  tools.
- Bulk item IDs, scalar values, and ambiguous type names are validated without
  crashes or unsafe coercion.

### Security

- User-provided content is delimited and identified as untrusted.
- Sprint lists, reference resolution, and deprecated scope handling no longer
  allow cross-project data exposure or writes.
- Watcher and activity fields honor their hidden-field settings.
- List totals no longer reveal matches in disallowed projects.

---

## [0.2.3] - 2026-07-07

### Fixed

- Work-package attachment uploads no longer fail with a server error.
- The MCP initialization handshake reports this package's version.

### Added

- The MCP initialization response explains Community Edition API limits to
  connected agents.
- Work packages can be nested, re-parented, or detached with the new `parent`
  parameter.

---

## [0.2.2] - 2026-07-06

### Security

- File-link deletion and activity emoji reactions now enforce the project write
  allowlist.

### Fixed

- Group reads no longer crash when members are visible.
- Time-entry creation accepts semantic work-package references.
- Validation errors for `responsible` name the correct field.
- `openproject-ce-mcp configure` now exits cleanly on Ctrl+C.

### Changed

- A remote plain-HTTP base URL now warns that the API token will be transmitted
  without encryption.

---

## [0.2.1] - 2026-07-01

### Changed

- Setup now asks independently about global and project-scoped registration and
  writes only the selected targets.
- Re-running setup preserves existing values field by field.
- The writable-project prompt clarifies that `*` means all readable projects.

### Added

- Setup gives client-specific restart instructions.
- `configure --uninstall` also removes project-local registrations in the
  current directory.

---

## [0.2.0] - 2026-07-01

Publish the first PyPI release under the `openproject-ce-mcp` name. Add a
guided setup command and a top-level command-line interface for installation
and client registration.

### Added

- PyPI distribution, installable with `pip`, `pipx`, or `uv tool install`.
- `openproject-ce-mcp configure` registers the server with detected MCP
  clients.
- Top-level CLI: `openproject-ce-mcp --help`/`--version`.

### Changed

- The package is renamed to `openproject-ce-mcp`; the MCP server key remains
  `openproject`, so existing client registrations keep working.

### Fixed

- The shell installer no longer crashes on its first interactive prompt.
- Re-running `configure --global` pre-fills from an existing client
  registration.
- `configure` warns before writing a token-bearing `.mcp.json` into an
  unrelated project directory.

---

## [0.1.0] - 2026-07-01

Deliver the first Community Edition MCP server with broad OpenProject API v3
coverage. Provide guarded read and write access, compact MCP responses, and an
interactive setup flow for supported clients.

### Added

#### Core OpenProject domains

- Read and write tools cover projects, work packages, versions, boards,
  memberships, users, groups, news, notifications, grids, preferences, and
  time entries.
- Read or API-supported update tools cover documents, wiki pages, categories,
  instance configuration, query metadata, help texts, working days, custom
  options, actions, capabilities, and text rendering.
- Work-package tools include structured and free-text search, subtasks,
  comments, relations, activity history, bulk writes, watchers, attachments,
  and Nextcloud file links.
- Project-prefixed work-package identifiers such as `PROJ-123` are accepted by
  single-item, relation, and parent operations; numeric IDs remain canonical.

#### Setup and safety

- Interactive setup detects Claude Code, Claude Desktop, Codex, Cursor, and VS
  Code/Copilot and can register or remove the server in their configurations.
- Read, write, and administrative capabilities have independent feature gates,
  with write access disabled by default.
- Project allowlists match identifiers, names, numeric IDs, and glob patterns
  case-insensitively.
- Writes and deletes use a preview-and-confirm flow, while OpenProject role
  permissions remain the final authority.
- Attachment uploads are confined to `OPENPROJECT_ATTACHMENT_ROOT` and reject
  paths outside it as well as credential and configuration files.
- Field-hiding settings apply to reads and writes, and list results remain
  bounded and compact.

### Security

- Project allowlists protect relations, reminders, copied projects, and other
  linked resources from cross-project access.
- Hidden work-package subjects are not exposed through relation tools.
