# Field hiding

<p align="center">
  <img src="../img/field-hiding.jpg" alt="Project records passing through a privacy shield that reveals only permitted fields." width="960">  <!-- markdownlint-disable-line MD013 -->
</p>

Two env-var forms let you omit specific fields from MCP responses and reject
attempts to write them, without touching the OpenProject instance itself:

- `OPENPROJECT_HIDE_<ENTITY>_FIELDS` — comma-separated field names to omit from
  reads and reject on writes for a given entity; `*` wildcards supported (e.g.
  `OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS=custom_field_*,budget`).
- `OPENPROJECT_HIDE_CUSTOM_FIELDS` — custom field names or keys to omit; `*`
  wildcards supported.

Both are plain comma-separated lists. Field names and patterns are normalized
case-insensitively before glob matching; `-`, `_`, and spaces are treated
consistently. There is no JSON or `entity:field` syntax to quote or escape.

A pattern matches every field it covers: `OPENPROJECT_HIDE_ACTIVITY_FIELDS=details*`
hides `details`, `details_truncated` and `details_omitted`. Any hide setting for
work package fields or custom fields also makes `list_work_package_activities` leave
out the change details, because OpenProject renders every changed value into them,
and hiding fields of work packages, projects, versions, documents, meetings, posts,
users, groups, principals or views makes `render_text` refuse, because its macros render their names.

A hidden work package field is also closed as a query. `list_work_packages` and
`search_work_packages` refuse a filter, a `sort_by` column or a `group_by` column that
orders or labels by a hidden field (`version` and `target_versions` close together, and
`assigned_to` and `assignee` are one field), `list_my_open_work_packages` is refused while
`assignee` or `status` is hidden, and the aggregates of `include_sums` leave out the sums of
`estimated_time` and `remaining_time`, the progress sum while `percentage_done`, `estimated_time` or
`remaining_time` is hidden (the server computes it from the work or from the progress, by an instance setting) and
the sum of a hidden custom field. Without this, the values would show up one query at a time.

Every other list parameter in the table below is closed the same way: a parameter that selects the rows of a list by
the value of a field is refused, before any request, while that field is hidden (`OpenProject <entity> field '<field>' is hidden by
OPENPROJECT_HIDE_<ENTITY>_FIELDS and cannot be used to filter ('<parameter>').`). A search over a user's `email` is
the sharpest case: with the address hidden from every result, the rows that match `@rival.com` would still show it. A
user typed as a login is closed the same way ([Typed references](#typed-references)).

| Tool | Parameter | Refused while this is hidden |
| --- | --- | --- |
| `list_users` | `search` | user `name`, `login` or `email` |
| `get_user`, `get_user_working_hours`, `list_user_working_hours`, `list_user_non_working_times`, `create_user_working_hours`, `update_user_working_hours`, `delete_user_working_hours`, `create_user_non_working_time`, `update_user_non_working_time`, `delete_user_non_working_time` | `user`, `user_ref` (a typed login only) | user `login` |
| `list_principals` | `search` | principal `name` (the formatted user name; the mail is not matched) |
| `list_groups` | `search` | group `name` |
| `list_boards` | `project`, `search` | board `project_id`/`project`, `name` |
| `list_documents` | `project`, `search` | document `project_id`/`project`, `title` |
| `list_news` | `project`, `search` | news `project_id`/`project`, `title` or `summary` |
| `list_views` | `project`, `type`, `search` | view `project_id`/`project`, `type`, `name`/`query`; for `project` also board `project_id`/`project`, for `search` also board `name` |
| `list_versions` | `project`, `search` | version `defining_project` or `sharing`, `name`; for `project` also the project `parent_id`, `parent_name`, `ancestors` and `active`, and the context `available_versions` |
| `list_sprints` | `project`, `search` | `defining_workspace_id`/`defining_workspace`, `name`; for `project` also the project `parent_id`, `parent_name`, `ancestors` and `active`, and the work package `sprint` and `project` |
| `list_backlog_buckets` | `project`, `search` | `defining_workspace_id`/`defining_workspace`, `name` |
| `list_types` | `project` | context `available_types` |
| `list_query_filter_instance_schemas` | `project` | context `available_types`, the project `parent_id`, `parent_name`, `ancestors` and `active`, and the work package `project` (the union of the schemas whose availability reads the project) |
| `get_category` | `project` | category `project_id`/`project` |
| `list_grids` | `scope` | grid `scope` |
| `list_project_storages` | `project` | project storage `project_id`/`project` |
| `list_time_entries` | `project`, `work_package_id`, `user`, `spent_on_from`, `spent_on_to` | time entry `project`, `entity_type`/`entity_id`, `user`/`user_id`, `spent_on` |
| `list_meetings`, `list_recurring_meetings` | `project` | `project_id`/`project` |
| `list_meetings` | `title` | meeting `title`, recurring meeting `title` (the title of the series is matched too) |
| `list_recurring_meeting_occurrences` | `filter` (always) | recurring meeting `start_time`, `state`, `duration` or a schedule field (`frequency`, `monthly_day`, `monthly_ordinal`, `monthly_weekday`, `interval`, `end_after`, `end_date`, `iterations`, `time_zone`), meeting `start_time`, `state`, `duration`, `end_time` or `template`, working day `working` or `day_of_week`, non-working day `date` (a `working_days` series skips the days the instance does not work and its non-working dates) |
| `list_work_package_available_relation_candidates` | `query`, `relation_type` (always) | `query`: work package `subject`, `id`, `display_id`, `project`, `type` or `status`, status `is_closed`; `relation_type`: relation `type`, `from_id` or `to_id`, work package `parent_id`, `ancestors`, `children` or `project` |
| `list_notifications` | `unread_only` | notification `read` |
| `list_relations` | `relation_type` | relation `type` |
| `list_capabilities` | `project` | capability `context` (only `capability_id` still works) |
| `list_non_working_days` | `year` (always) | non-working day `date` |
| `list_user_non_working_times` | `year` (always) | `start_date` or `end_date` |

A parameter whose default selects (marked "always": the current year, `upcoming`, the relation type `relates` that OpenProject applies when no type is given) is refused whether or not the caller passes it. The candidates of a new relation leave out the work packages that already have a relation or a hierarchy link to the anchor, so `list_work_package_available_relation_candidates` is refused as a whole while the relation `type`, `from_id` or `to_id`, or the `parent_id`, `ancestors`, `children` or `project` of the work package, is hidden (with cross-project relations off, the server keeps only the candidates in the project of the anchor). The `query` row names the fields of the newest pinned server; an older server matches fewer of them, so it refuses a little more than it must.
A parameter the caller must give names a container and is not refused: the `project` of
`list_categories` and `list_project_memberships`; a row that the caller recognises elsewhere by its id is tied to that
container. The `project` of `list_capabilities` is required unless `capability_id`
is given and is refused while the capability `context` is hidden, whichever of the two is passed. A container whose membership the server decides through other
records applies the owners of the list that selects the same records: `get_project_work_package_context` returns null
`available_versions` and `available_versions_truncated` while an owner of the `list_versions` row is hidden. It leaves
out every form entry of a version type while such an owner or the version `status` is hidden (the entries of open
versions show the status; `observedInVersions` leaves with them although its membership does not). It leaves out the
`type` entry of the form and masks `available_types` while the owner of the `list_types` row is hidden. A required
version custom field that is left out no longer shows in the form the result carries; the write tools still enforce
it. `user` and `principal` have separate hide settings, so hiding `email`
of users does not hide it in `list_principals`. Hiding `email` of users also refuses the search by name:
leave the field visible, or list without the filter. `include_images` of `list_work_package_attachments` is refused
while the attachment `content_type` or `file_size_bytes` is hidden: those two choose the images that are inlined.

A work package filter or order whose value the work package row does not show is closed by the setting of the entity
that does:

- `open_only` and `overdue_only` by the status `is_closed`, `version_status` by the version `status`;
- the sort and group columns `status`, `type` and `priority` by the `position` of that entity;
- `sprint` by the sprint `start_date` and `finish_date` (the sort orders by the name, which the row shows, and then by
  the dates), `backlog_bucket` by the `name` of the bucket;
- `version`, `target_versions` and `observed_in_versions` by the version `id`: the server breaks a tie between equal
  names by the ids and groups by them (`target_versions` from 17.8 and `observed_in_versions` from 17.9 group by the
  list of the ids; the older `version` column of 17.8 and 17.9 sorts by the name of the lowest id and groups by that
  id). Releases before 17.8 group by the id and sort by the name, so there a hidden version `id` refuses a sort the
  server would not have decided by it;
- `author`, `assignee`, `assigned_to` and `responsible` by the `id` of the user and of the principal (and of the
  group for the last three): the sort orders by the names, which the row shows, and then by the id, so a hidden id
  closes these sorts;
- the project columns `lft` and `typeahead` (which orders by `lft`) by `name`, `parent_id`, `parent_name` and
  `ancestors`: the tree keeps the siblings sorted by name, so the order shows the names and the place of the project;
- the project columns `latest_activity_at`, `required_disk_space` and `project_phase_<id>` by the fields of the
  entities whose values they order by, as [Order of a list](#order-of-a-list) lists.

A column whose value the row shows under its own field (project, category, version for the name, the names of the
users and the sprint, the phase, which the row leaves out while it is inactive) is decided by the work package
setting. Not
covered: the default order of a list, which the caller does not choose, the explicit sort by the work package `id`,
which in ascending order equals the default order and in descending order reverses it, so either direction shows nothing the unsorted list does not (see
[Order of a list](#order-of-a-list)), and a project identifier or name, a principal name or a display id that the caller types as a
reference ([Typed references](#typed-references)).

`execute_query` runs the filters, the sort and the group-by that the saved query stores, so the same rule is applied
to that stored definition on every page, before any row of the page is read and before a result is returned: a
filter, a sort or a group by a field that a hide setting hides, or whose value another entity's hidden field shows
(the closed flag of a status behind the operators `o` and `c`, the status of a version behind `o`, `c` and `l`, the
milestone flag of a type), is refused with the name of the part. A filter is judged by everything it can select by,
whatever value it stores: a filter that reaches the hierarchy or the relations for one of its values is refused when
either is hidden, also for a value that does not. The `relatable` filter is refused while the work package `project`
is hidden as well: with cross-project relations off, the server limits it to the project of the work package it
names. The `relatable` and `ancestor` filters are also refused while the work package `id` is hidden: both remove the
ids they were given from the result, so the result shows which ids were stored. The five storage filters
(`linkableToStorage`, `linkableToStorageUrl`, `storage`, `storageUrl`, `fileLinkOrigin`) select through the project of
the work package and the storage the project is paired with, so they are refused while the work package `project` or
the project storage `project_id`, `project`, `storage_id` or `storage_name` is hidden; `storage`, `storageUrl` and
`fileLinkOrigin` also while the file link `storage_id` or `storage_name` is hidden, and the two url filters while the
storage `host` is hidden (the two `linkable` filters stay usable while only a file link field is hidden). A text search is refused while any custom field is hidden, one
pattern of `OPENPROJECT_HIDE_CUSTOM_FIELDS` included, because it matches their values. A query bound to a project
selects by the project of the rows and is refused while the work package `project` is hidden, whatever the flag
says. The flag `includeSubprojects` selects without a filter and follows the same rule: with the flag on, a project
filter always expands to the subprojects, and the bound project does so unless a `subprojectId` filter of its own
takes its place, so the project `parent_id`, `parent_name` and `ancestors` close both; with the flag off, or for a
global query without a project filter, only this expansion check falls away. A part or a filter operator the server may add and this server
does not know, and a definition that cannot be read, are refused while any hide setting is active. A saved query
that is refused here cannot be run in part: almost every saved query filters by `status`, so with the work package `status`
or the status `is_closed` hidden `execute_query` refuses nearly every query, and with the project `parent_id` hidden
every project-bound one that includes subprojects. The server renders the values of an object filter through the filter
class and keeps only those that are valid for the caller, so a value that is shown tells the outcome of reads on the
fields of the records it was decided by. Such a value is judged by those fields as well as by the id of its entity, per
collection of the value: a user, group or placeholder user by the user `status` and `locked`, the group `members`, the
membership `principal_id`, `project_id` and the project `active` and `public`; a work package by the membership
(`principal_id`, `project_id`, `role_ids`), the project `active`, `public`, `parent_id`, `parent_name` and `ancestors`
and the work package `project`; a version by the same and the version `sharing` and `defining_project` and the work
package `version` and `target_versions`; a project, program or portfolio by the membership, the project `active`,
`public` and the hierarchy; a type by the project `active`, the hierarchy and the project work package context
`available_types`; a priority by `is_active`; a category or a budget by its `project_id` and `project`; a sprint by the sprint
`defining_workspace` and `defining_workspace_id`, the membership, the project fields above and the work package `project`
and `sprint`; a backlog bucket by the bucket `defining_workspace` and `defining_workspace_id`, the membership and the
project `active` and `public`. A filter that holds a value of a collection is refused while any of them is hidden, and a
board detail withholds its values (it shows the title of a value whose id alone is hidden, and it withholds the values
of a filter it cannot read while any setting is active). The set is the union over every filter class that holds
values of the collection, so a filter can be refused for a field that only another filter of the same collection reads,
for example a filter that holds a type while the project `active` is hidden. A refusal that names one of these fields
tells that the server kept the value; the values the server removed are not judged (see [Known limits](#known-limits)).
The typed `project` filter of `list_work_packages` and
`search_work_packages` names the project alone, without its subprojects, while one of those project fields is hidden.
`create_board` and `update_board` apply the same rule to the selection the server would store, which their form echoes, in the
preview as well as on confirm: a board that filters, sorts or groups by a hidden field is not saved. Because the echo
includes what the server adds, a create without `filters` is judged on the default `status o` filter and is refused
while the work package `status` or the status `is_closed` is hidden. An update that leaves the stored selection as it
is (a rename, other columns) is not judged again, so a board stored before the field was hidden stays editable and
`execute_query` still refuses to run it; an update that changes the selection (a filter or its values, the sort,
the group-by, the project or the subproject expansion) is judged on the merge with what is stored. A stored value that
the server renders without a reference (a deleted user) names no record, so a board that holds one is judged on every
update, and is refused while any hide setting is active (a value the server renders without a reference is one this server cannot read). `get_board` shows the filter key, not rows.
While a hide setting is active, a filter whose own field is hidden (the owners of its key, a hidden custom field, the
text `search` while a custom field is hidden, or a key this server does not know) shows no values: the write echo
leaves out its `values` and `_links.values`, and `get_board` and the `result` of a write leave out its `values`. The
filter's key, name and operator stay, so the caller sees that the filter is there but not what it selects. The commit
still sends the stored values.

A stored filter also selects by the id its value holds, and the row shows the record by its name only, so the id is an
owner of the value. The value decides, not the key: a value that links to a user is closed by `user` `id`, `principal`
`id` and `watcher` `id`; a group by `group` `id` and `principal` `id`; a placeholder user by `principal` `id`; a version,
project (a program or portfolio included), status, type, priority, category, sprint, backlog bucket, role, custom
option, project phase definition, budget or work package by its own `id`. The ids of the two storage filters (`storage`,
`linkableToStorage`) are plain values and are closed by storage `id`. This holds for a custom field filter and for
`sharedWithUser` as well. The value `me`, a templated work package value, the items of a hierarchy field
and the backlog types name no id that a setting hides. A value this server cannot read (a deleted or system user, an
unknown collection) is refused while any hide setting is active. The price is wide on purpose: while `status` `id` is
hidden, every stored query that filters by a status is refused, and the write echo leaves out the values of that filter;
`get_board` and the `result` of a write show titles only and keep the rule of the key. A custom field filter that holds a
user, a group or `me` is also refused while `group` `members` is hidden: the server expands such a value by the group
membership, both ways.

The write echo of a grid (`create_grid`, `update_grid`) repeats the widgets as stored, and a widget that holds a query
repeats its filters: `queryProps.filters` (a JSON string) and the `filters` array of a board widget and of the grid. While
a hide setting is active each filter follows the rules above, so its `values` are left out when its own field is hidden,
when the group membership is hidden and the value is `me` under a custom field filter (the server expands it by the
membership) or when a value cannot be read; key and operator stay. A stored name counts by any spelling the server writes
(`assigned_to` and `assignee`, `version_id` for `version`). A plain value names no collection: that of an id-valued key
(`status = 5`) is a value this server cannot read and is left out, except `me` under a filter that accepts it (assignee,
assignee or group, author, responsible, shared with user, watcher, a custom field), which stands for the caller; the
values of a text, number, date or boolean filter stay. A custom field filter cannot tell its format by its name, so it
counts as id-valued.

While a hide setting is active, a `filters` member that is not read in full (invalid or deeply nested JSON, a repeated
member, text that cannot be written as UTF-8, a shape other than a list of one-key objects, a number that is not finite)
is left out whole. So is an `options` or `queryProps` member that is not an object, a `widgets` member that is not a
list, and a widget that is not an object; a null member stays. Not judged: `queryId`, the sort, group and column names
inside `queryProps`, and the reduction of stored values by the server. The commit still sends the stored widgets, and a
`grid` hide setting already leaves out `widgets` and `options`.

A hidden custom field column is closed the same way: with `custom_fields` named in the entity's
hide setting, or the field matched by `OPENPROJECT_HIDE_CUSTOM_FIELDS`, a `cf_<N>` entry in
`sort_by`, `group_by` or `custom_field_filters` is refused on work packages and projects. Naming
`custom_fields` in `OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS` or `OPENPROJECT_HIDE_PROJECT_FIELDS` also
refuses writes to `custom_fields` on that entity. This server does not read the format of a field, so a `cf_<N>` sort or group (a custom
field of the user format orders by the person's mail) is also refused while `user` `email` or `principal` `email` is
hidden, whatever the format, and the typed `custom_field_filters` of work packages and projects (a user field expands
by group membership) are refused while `group` `members` is hidden, whatever the format.

## Typed references

A caller can name a record by a value instead of its id. The server then compares the typed text with a field of the
record, so found or not found confirms that a record has that value while the field is hidden. The rule, enforced for
the kinds the table marks so: a typed reference that is not an id is refused, before any request, while the field the
server compares it with is hidden; the refusal reads like that of a filter and names the parameter.

| Reference | The server compares it with | Status |
| --- | --- | --- |
| a user: `user` of `get_user`, `user_ref` of the nine user schedule tools | user `login`; exactly `me` and a plain number (no sign, no leading zero) pass as they are, any other text is taken for a login | refused while user `login` is hidden |
| a project by identifier or name | project `identifier`, and `name` | recorded limit (`lookup_in_project`, [Known limits](#known-limits)) |
| a principal by name (time entries, meeting participants, memberships, work package assignee) | principal `name`, and `login` where the instance formats names as logins | recorded limit |

A plain number is always sent as an id, so a number that names no visible user answers with the user whose login is that
number, if one exists (the limit `typed_numeric_login`).

## Order of a list

A list the caller does not sort comes back in the order the server gives it, and a list that keeps only some
records keeps them by that order. The order follows a member that a hide setting can hide (`id`, `position`, the
journal `version`, a start time). The hide setting does not cover it: the order and the cut by it show which record
comes before another and not the value of the member itself, except where the order is a count (the journal `version`
and a `position` that counts from 1, below), so the rule is the same for every list and no list is refused
for it. What a caller chooses is judged: the `sort_by` and `group_by` of the work package list, the `sort_by` of the project list, the
`filter` of the occurrences and the sort of a saved query are refused when they use a hidden field. A sort by a
column that no result field stands for, the work package `id` among them, is not judged; the ascending `id` sort is the default
order and the descending one reverses it, so neither shows anything the unsorted list does not. The project sorts `latest_activity_at`, `required_disk_space`
and `project_phase_<id>` order by values other entities show and are refused while a field that shows one is hidden
(the `updated_at` of a project, a work package, a time entry or a meeting, the `created_at` of a revision, the `file_size_bytes` of an attachment,
the `active` flag and the definition of a phase). A value no field shows cannot be hidden and so closes no sort: the timestamps of
news, wiki pages, forum posts and budgets, the storage of a repository, the dates of a phase.

The lists whose order follows a member other than the `id` are:

- `position`: `list_statuses`, `list_priorities`, `list_types`, `list_time_entry_activities`,
  `list_project_phase_definitions`, `list_meeting_agenda_items`, `list_meeting_sections`;
- `name`: `list_categories`;
- `date`: `list_non_working_days`;
- `start_date`: `list_user_non_working_times`;
- `valid_from`: `list_user_working_hours`;
- `start_time`: `list_recurring_meeting_occurrences` (the upcoming ones, of which the server keeps the first
  `limit`, and adds the opened ones; `limit_reached` says the limit was reached, so later ones may exist, and is read from the rows before a hide
  setting applies, like the cut itself; the past ones come newest first by start time) and `list_work_package_meeting_agenda_items` (the start time of the
  meeting);
- `action`, `principal` and `context`: `list_capabilities`;
- the journal `version`: `list_work_package_activities` shows the most recent activity first and pages back
  through the history with `offset`; the `total` and the place of an entry in that order give its `version` as long
  as the journals of a work package are numbered one after the other, so a hidden `version` is declared, not kept
  secret (the same holds for the `position` of any list that counts from 1);
- `created_at`: `list_container_attachments` (the creation time of the attachment) and
  `list_work_package_revisions` (the commit time of the revision, then its `id`);
- `file_name`: `list_work_package_attachments` (the server orders the attachments of a work package by file name);
- `first_created_at`, the time of the first reaction of a group, which no result member carries:
  `list_work_package_reactions`.

A list inside a record (the `members` of a group, the `participants` of a meeting, the `available_*` options of a
context) follows the same rule.

## A person's name in other fields

The formatted name of a person (first and last name, or the login when the instance shows the username) is a value
composed of other fields, and it is a field of its own in many records. A hide setting removes a field by name and
never edits a value, and a value that is a part of another visible field stays: hiding `firstname` or `lastname` of
`user` removes those two members and leaves the same text inside `name` (and `login` where the instance shows it as
the name) and inside every member below, each of which follows the setting of its own entity. To hide a person's
name, hide the member in the setting of each entity that carries it:

- `user`: `name` (and `login` under the username format)
- `principal`: `name`
- `current_user`: `name` (and `login`), and the copy `current_user_name` of `get_my_project_access`
- `work_package`: `assignee`, `responsible`, `author`, and `custom_fields` (a custom field of the user format holds a
  person's name)
- `project`: `custom_fields`, the same
- `board`: `filters`: the value of a filter on a user or a group is that name
- `group`: `members`
- `membership`: `principal_name`
- `capability`: `principal_name`
- `time_entry`: `user`
- `cost_entry`: `user`
- `activity`: `user`
- `watcher`: `name` (and `login`)
- `meeting`: `author` and `participants` (the names inside a participant follow `participants`; a nested record is not
  stamped on its own)
- `meeting_agenda_item`: `author`, `presenter`
- `meeting_outcome`: `author`
- `recurring_meeting`: `author`
- `attachment`: `author`
- `news`: `author`
- `wiki_page_link`: `author`
- `reminder`: `creator`
- `revision`: `author_name` (the author the server renders for the commit: the mapped user, else the committer string; see [Known limits](#known-limits))
- `project_storage`: `creator`
- `emoji_reaction`: `users`
- `user_non_working_time`: `user_name`
- `user_working_hours`: `user_name`
- `category`: `default_assignee`

The `author` and `merged_by` of GitHub and GitLab records are accounts of those services, not people of the
instance, and are not in the list. A write preview hides `firstName` for `firstname` and `lastName` for `lastname`, and
both for `name`, because the server echoes the name it builds from the two parts; the reverse does not hold, as `name`
has no key of its own in a write. `list_users` searches `name`, `login` and `email` and is refused while any of the three is hidden:
the search matches all three, so it could show a hidden `login` or `email`.

## Project attributes

Project custom fields (project attributes) follow the same rules as work package custom fields:

- `OPENPROJECT_HIDE_PROJECT_FIELDS` naming `custom_fields` or `custom_comments` hides the whole dict.
- `OPENPROJECT_HIDE_CUSTOM_FIELDS` removes single entries by the raw `customField<N>` key, together with the
  `customComment<N>` entry: a comment is judged by its field's key, so it goes even when the value is not in
  the result.
- `get_project_admin_context` and `get_project_work_package_context` leave out the definition of a hidden custom field and the
  definition of its comment: the entity setting, the raw key and a name pattern of `OPENPROJECT_HIDE_CUSTOM_FIELDS` decide, and a
  comment follows its field even when the field itself is not writable.
- The preview and result `payload` of every write that shows a form payload (projects, work packages,
  versions, users, time entries and the rest) leave out hidden custom field values the form echoes back, and
  the static fields too (see "Write previews" below). The text of a rejected write follows the rule in "Server
  error texts" below.
- Like every read-side hide, reads, previews, filters and sorts follow the raw key: a pattern written as a
  friendly name refuses writes by that name but does not redact there (see below). The text of a rejected
  work package write is the exception: it also judges a custom field by its name, because the form hands the
  schema over.
- A version-valued attribute that points to a version outside `OPENPROJECT_READ_PROJECTS` reads as `null`,
  and `update_project` refuses a write that would replace such a hidden value.

## Custom fields: a read/write asymmetry

`OPENPROJECT_HIDE_CUSTOM_FIELDS` behaves differently on reads than on writes:

- **On writes** (`custom_fields` input of the work package and project write tools),
  a pattern is matched against the key as typed, the field's resolved key and the
  field's name in the form schema: a pattern written as the raw key (e.g. `customField12`)
  and one written as the name (e.g. `Story points`) both refuse the write, whichever
  of the two the caller typed.
- **On reads** (the `custom_fields`/`custom_comments` response fields of the work package
  and project read tools), a pattern matches ONLY the raw
  `customField<N>` key/wildcard — never a friendly name. Response keys are
  always the raw key (`custom_fields` never exposes friendly names), so a hide
  pattern written as a friendly name has no effect on what is hidden from reads,
  even though the identical pattern successfully blocks a write using that same
  friendly name.

Hiding a `customField<N>` entry also hides its matching `customComment<N>` entry
in `custom_comments` (the comment logically belongs to the same field); a pattern that names
the comment key (`customComment12`) hides that comment as well. In practice
`custom_comments` is always empty for work packages on stock OpenProject CE:
only Projects opt into per-custom-field comments, work packages do not (verified
against `acts_as_customizable`'s per-model `comments:` option) — the field
exists for forward compatibility only.

On writes the comment is judged by its field as well: the typed key and the key of the field it names are matched before any
schema is fetched, then the comment's own label and the field's name once the schema is known (a label pattern works in the
language of the token's user only, so a key pattern is the reliable one). `custom_comments` on the entity's hide list
refuses a comment write, `custom_fields` refuses every write of `custom_fields`.

`custom_fields` takes custom fields only. A key is read as `customField<N>` (any case, padding ignored), as `customComment<N>`
(exact case) or as the name of a custom field, so a custom field that is named `Subject` is reached by that name. Any other
key, a built-in one such as `subject`, `parent` or `_links` included, is refused: as not available, or as hidden when a hide
setting names it. A valid key that the schema does not hold is refused, not looked up as a name; text that is no valid key, such as `CUSTOMCOMMENT12`, is looked up as a name. A pattern judges a field name as the server sent it, stripped, with its runs
of spaces collapsed, and as the tools list it (collapsed and cut at 255 characters).

To hide a custom field from both reads and writes reliably, use its raw key
(e.g. `OPENPROJECT_HIDE_CUSTOM_FIELDS=customField12`) rather than its friendly
name.

## Work package `version`/`target_versions`: a coupled field pair

`version` and `target_versions` read from and write to the same underlying
OpenProject data (`version` is a derived single-value projection of
`target_versions` — see [Tool reference](tools.md) for the full semantics).
Hiding either one via `OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS` hides both:
listing only `version` (or only `target_versions`) in the pattern still
removes both fields from every response and rejects writes to either — the
other field would otherwise trivially leak the "hidden" one back out under a
different name.

## Work package `display_id`: the bare-number guard

A write that names a work package by a bare number is refused unless
`expect_display_id` (or, for a parent, `expect_parent_display_id`; for the related
work package of a relation, `expect_related_display_id`) names the
ticket (see [Tool reference](tools.md)). While
`display_id` is hidden by `OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS`, the server
cannot show or compare the display id, so the guard is off and
the expectation is refused with an error naming the hiding setting. The
refusal messages leave out any other hidden field (`project`, `subject`) as well.

## User `status`/`locked`: a coupled field pair

`locked` is derived from `status` (`status` is the value `locked` for a locked account), so the two names are one
fact. Hiding either one via `OPENPROJECT_HIDE_USER_FIELDS` hides both in every user result, and `set_user_locked` and a
`create_user` that names `status` refuse while either is hidden.

## Writes: every key a tool sends

A write is refused when a field that owns a key the write sends is hidden, except for the sends named under "What a write
does not refuse" and the limits at the end of this section. The keys are the ones the caller names and the defaults and
derived values that the tool sends itself (the list below gives examples), wherever they go: the body, an association (`_links.<name>`), the URL
(`path.<name>`) or an action (`action.<name>`). The fields that own each key are declared once and every check reads
that declaration: hiding `meeting_section_id` stops an agenda item from being linked to a
section, and hiding `parent_id` stops a work package or a project from being moved under another one. The refusal comes
before the preview and again on confirm. It names the parameter the caller used
(`OpenProject field 'meeting_section_id' is hidden by OPENPROJECT_HIDE_MEETING_AGENDA_ITEM_FIELDS and cannot be written.`)
or, where no single parameter sets the value, a fixed label (`the default for ongoing`,
`add_user_ids or remove_user_ids`). Custom fields follow their own rule (above).

- **Which values are checked.** A parameter that is left out refuses nothing, with exceptions where the tool fills in a
  value itself and checks it as the field it sets (a value that the tool sends back unchanged, below, is never
  refused). Examples: a group update derives the member list from `add_user_ids` and `remove_user_ids`; a working-hours create sends every weekday
  it leaves out as `0.0` and refuses while that `<day>_hours` is hidden (`the default for monday_hours`);
  `update_time_entry_until` sets `ongoing` to false (`the default for ongoing`); the `_until` tools compute `hours`
  from `end_time`, and `create_board` computes `showHierarchies` from `group_by`, so the refusal names those
  parameters.
- **What a write does not refuse.** The record it addresses by a value in the URL or by a lookup (the id of an update or
  delete, the user of a watcher removal, the source of a project copy), a value sent
  back unchanged so that the server keeps it (`lockVersion`, the title of a recurring meeting) and a parameter that
  only steers the server (`notify` of a comment). A user of a schedule write that is typed as a login is refused while
  user `login` is hidden ([Typed references](#typed-references)).
- **Clear values.** Where a tool passes `""` or `[]` on as the clear value (the lists and filters of a board, the
  summary and description of news, the description of a document or a version, the note of a reminder), it is a write
  and is checked. Where a tool turns an empty value into "not named" (the description of an attachment, an empty
  `user_ids` of a group), nothing is sent and nothing is refused.
- **One key, several fields.** A key that several fields own refuses when any of them is hidden (hiding `name` also
  refuses writing `firstname` and `lastname` of a user, hiding `entity_type` also refuses setting the work package of a
  time entry), and a coupled pair stays one fact (`status` and `locked`).
- **A setting written with an older name keeps refusing.** The checks used to look for a name that is not the field's
  (`parent` for `parent_id`, `meeting` for `meeting_id`, `meeting_section` for `meeting_section_id`, `work_package` for
  `work_package_id`, `entity` for a time entry's work package); those names still refuse next to the field names.
- **Order.** Where an operation checks a scope or a capability before it checks the hide settings, that check still
  comes first. Which operations do, and the order of the refusal against the reads of an operation, is not part of the
  contract; the refusal says only that the named parameter is hidden.
- **A required association refuses every write that sets it.** With `meeting_id` hidden no agenda item or section can
  be created; with `work_package_id` hidden no reminder or wiki link can be added to a work package, and with
  `container_id` or `container_type` hidden no attachment; with `from_id` or `to_id` hidden no relation can be
  created. A schedule write that only finds its user in the URL (update and delete) is not refused; a create is, under
  `user_id` and `user_name`. Initialising or cancelling an occurrence of a recurring meeting is refused while the
  meeting `state`, `start_time` or `recurring_meeting_id` is hidden. An upload is not refused while `file_size_bytes`
  is hidden: the server computes it from the file.
- **Rules that now refuse less.** `create_user` checks `admin` and `status` only when the caller names them, so hiding
  either no longer blocks every user creation: leave the parameter out (`locked` is derived and cannot be named);
  `set_user_locked` still refuses while `status` or `locked` is hidden. `add_work_package_comment` sends `internal` only
  when it is named.

In the table below a hidden field refuses a write that the checks before this one let through; refusals that existed
before are not listed. A key is shown as the tool sends it; the refusal names the parameter. An owner in another
entity is written `entity.field`.

| Entity | Key the tool sends | Refused while this field is hidden |
| --- | --- | --- |
| `attachment` | `path.container` | `container_id`, `container_type` |
| `attachment` | `path.work_package` | `container_id`, `container_type` |
| `board` | `_links.project` | `project_id` |
| `emoji_reaction` | `reaction` | `emoji`, `reaction` |
| `meeting` | `_links.project` | `project_id` |
| `meeting_agenda_item` | `_links.meeting` | `meeting_id` |
| `meeting_agenda_item` | `_links.section` | `meeting_section_id` |
| `meeting_agenda_item` | `_links.workPackage` | `work_package_id` |
| `meeting_outcome` | `_links.agendaItem` | `meeting_agenda_item_id` |
| `meeting_outcome` | `_links.workPackage` | `work_package_id` |
| `meeting_section` | `_links.meeting` | `meeting_id` |
| `membership` | `_links.principal` | `principal_id` |
| `membership` | `_links.project` | `project_id` |
| `membership` | `_links.roles` | `role_ids` |
| `news` | `_links.project` | `project`, `project_id` |
| `notification` | `action.mark_all_read` | `read` |
| `notification` | `action.mark_all_unread` | `read` |
| `notification` | `action.mark_read` | `read` |
| `notification` | `action.mark_unread` | `read` |
| `project` | `_links.parent` | `parent_id`, `parent_name` |
| `project` | `action.favorite` | `favorited` |
| `recurring_meeting` | `_links.project` | `project_id` |
| `recurring_meeting` | `action.cancel` | `meeting.state` |
| `recurring_meeting` | `action.end` | `end_after`, `end_date` |
| `recurring_meeting` | `action.init` | `meeting.state` |
| `recurring_meeting` | `path.recurring_meeting` | `meeting.recurring_meeting_id` |
| `recurring_meeting` | `path.start_time` | `meeting.start_time` |
| `relation` | `_links.to` | `from_id`, `to_id` |
| `relation` | `path.work_package` | `from_id`, `to_id` |
| `reminder` | `path.work_package` | `work_package_id` |
| `time_entry` | `_links.user` | `user_id` |
| `time_entry` | `_links.workPackage` | `entity_id`, `entity_name`, `entity_type` |
| `user` | `firstName` | `name` |
| `user` | `lastName` | `name` |
| `user_non_working_time` | `path.user` | `user_id`, `user_name` |
| `user_working_hours` | `path.user` | `user_id`, `user_name` |
| `view` | `action.set_starred` | `board.starred`, `starred` |
| `watcher` | `_links.user` | `id` |
| `wiki_page_link` | `path.work_package` | `work_package_id` |
| `work_package` | `_links.parent` | `parent_display_id`, `parent_id` |
| `work_package` | `_links.project` | `project` |

Behaviour that has not changed and is not covered. These are recorded limits, not a decision that they are safe:

- **Values the tool does not take from a caller.** A create of a board or a time entry commits the server's form
  answer as given, so a value the server fills in is not checked against its field by this rule (the initial filters
  of a board, which are only checked as the stored query they become, and the user of a time entry). The tool sends
  the author of a wiki page link from the current user. A create under a parent puts the
  parent link into the request of the second form and commits that request. The project of a subtask comes from its
  parent and is checked up front. A project copy commits the form's echo without the custom comment keys. The values
  derived when a work package is closed (`percentage_done`, `remaining_time`) are skipped while their field is hidden.
- **Recurring meetings.** An update that leaves `title` out sends the series title it read before the request, so a
  change of the title made in between is reset when the update succeeds. The title sent replaces the template's title,
  and when it differs from the title the server holds for the series, the server also changes the title of the
  occurrences that already exist, lie in the future and are not cancelled. An `init` first sets a template in the
  state `draft` to `open` and can fail afterwards, which leaves the template open. Initialising a cancelled occurrence resets its title, location,
  duration and participants from the template.
- **Lookups.** A write that only finds a record by a value (the user of a watcher removal, the source of a project
  copy) can confirm by its success or its failure that a record exists or
  relates to another one. The repeated field values are masked; the outcome is not. Adding a watcher is refused only
  while `id` is hidden: the `name` and `login` of the watching user are not checked. A user of a schedule write that is
  typed as a login is refused while user `login` is hidden ([Typed references](#typed-references)).
- **Error texts.** Rejected writes of the entities that "Server error texts" does not list keep the redaction they had,
  which hides more than necessary (the template update of an `init` included).

## Write previews: the `payload` of a result

The server's form answer echoes every attribute the contract lets the caller write, whether the caller sent it or
not, so a preview of `update_user(firstname=...)` would show the user's `status`, `login` and `email`. The `payload`
of a write result (preview, rejected and invalid; a confirmed result carries none) therefore leaves out every key
that carries a field `OPENPROJECT_HIDE_<ENTITY>_FIELDS` hides, under its wire name (`startDate` for `start_date`,
`_links.parent` for `parent_id` and `parent_name`, `firstName` and `lastName` for `firstname`, `lastname` and
`name`). The coupled pairs hide together here as everywhere (`status` and `locked`, `version` and
`target_versions`, `user` and `user_id`). The body sent to the server when you confirm is not changed.

- **An unknown key is hidden once the entity has any hide setting.** The server renders keys the client does not
  classify (module patches, newer versions); such a key is shown only while nothing of its entity is hidden. A key
  you passed in yourself and the client does not classify therefore disappears from the preview of an operator who
  hides something. Custom field keys follow their own settings (above). The same rule empties most of a preview
  whose entity has many keys the client does not classify (a grid or a board): the keys of the table stay, the rest
  goes as soon as any field of the entity is hidden.
- **The preview of a delete** reads its values from the record, which the hide setting stamps but does not
  change; it leaves out the values of the hidden fields too. When you hide `name` (or `title`, `identifier`), the
  preview of a delete names its target by its id only (see "Write results" below): hiding wins over "a preview
  names its target". The record in `result` is stamped like any read, so a hidden field is absent there as well.

## Server error texts

OpenProject answers a rejected write with errors that carry the API attribute they are about
(`status`, `effectiveDate`, `customField5`) and a message in the language of the token's account, which names
that attribute or quotes a value (`Status is invalid`). Only the attribute can be judged, so the server's text is
handled by it, wherever it reaches a caller: the `validation_errors` of a form, the text of a rejected commit or
delete, the `error` of a failed bulk item, the text of a rejected read.

- **Nothing changes while no hide setting is active.** The texts are exactly what the server sent. (Our own
  refusal to replace a version of a project names the project by the reference you passed, hide or not.)
- **While any hide setting is active** (an entity's `OPENPROJECT_HIDE_<ENTITY>_FIELDS` or
  `OPENPROJECT_HIDE_CUSTOM_FIELDS`), the server's text is not passed on. A rejected write of an entity renders
  each error again by that entity: an error whose attribute names a hidden field is replaced by `A field hidden
  by the hide settings is invalid.`, the others keep their message, so the caller still learns the visible reason.
  The attribute (an API name such as `status` or `customField5`) stays visible in the key of `validation_errors`, which
  keeps its error classes, and in the header of a 422 text (`Code (attribute): ...`).
- **What an error names is judged by the attribute.** A known attribute is hidden when the field it is about is
  hidden (a start or finish date error follows `start_date` and `due_date` both: its message quotes the soonest
  start that the predecessors allow, their finish or their start). A `base` error is hidden when a field it can describe is
  hidden (for a work package: status, versions, parent, project, type). A custom field key is judged by the
  custom field settings, by its name too in a work package write (the form's schema names it); where no name is
  known (other entities, a delete) a name pattern hides the entry, so it never leaves a title behind. A pattern is
  a name pattern unless it is exactly a raw key without wildcards (`customField5`); `cf_5` is a name pattern
  here, unlike in sorts and filters; a `customComment<N>` pattern counts as a raw key and hides the error of that comment, not the error of its field.
- **Which entities show the reason of a visible field.** The agenda item, section, outcome, news, document, reminder,
  emoji reaction, user non-working time and user working hours judge a known attribute by the fields it is about (the
  title of an agenda item also by its item type, the notes of an outcome by its kind, the working hours `days` error by
  all seven weekday hours), so a rejected write shows the reasons of the visible fields. Apart from the constant
  `UpdateConflict` text and the custom field rules above, every `base` error of these entities and every attribute they
  have no row for stays hidden while any hide setting is active (the `reactable` of an emoji reaction has a row without
  a field and stays readable). So does every ordinary attributed error of an entity without a table (recurring meeting,
  group, storage, attachment, wiki page link, file link, watcher, notification, user preferences): their messages can
  quote a value of another field or record. The constant `UpdateConflict` text and the custom field rules apply to those
  entities too. Of a wrapper error (several errors in one) the outer sentence is kept and each entry is judged alone; a
  form's `validation_errors` follow the same attribute rules, without an error code.
- **An error the policy cannot attribute is hidden while any hide setting is active:** an attribute no table
  knows, and an error without attribute (a malformed request, a filter error). The cost: with only `user.email`
  hidden, the text of a rejected filter loses its reason, while an error about a known attribute keeps its own.
- **A stale `lockVersion`** (`UpdateConflict`) is a constant sentence of the server and stays readable.
- **A 403 drops its detail** while a hide is active unless the text names an attribute the settings leave visible: a
  real 403 carries no attribute (the text of a quarantined attachment names its file), so its detail goes and the
  sentence `OpenProject denied access to this resource.` stays; a refusal for a missing permission is still said.
- **Limits.** The text of a rejected request that no service renders by an entity (the flat client, resolvers,
  the `setup` and `doctor` commands) is the generic `OpenProject rejected the request.`; so is the text of a
  service that has no entity of its own (cost, status, priority and type reads, action and capability reads,
  the GitHub and GitLab links, `render_text` and the other extended metadata reads, the project admin context). The free text of a failed copy job (`get_job_status`) is not redacted. The
  refusal to write a hidden custom field names what the caller typed, not the field's title.

## Write results: identity fields and copies of a hidden value

A write result repeats the value of a field in members beside `payload` and `result`: the identity fields
(`project`, `meeting_id`, `grid_id`, `work_package_id` ...) and the work package `target` and `related_target` of a
write that names a work package through an association (`time_entry.entity_id`, `relation.from_id` and `to_id`,
`attachment.container_id`). Each member names the field it repeats (its owner; a few members name two fields that
carry the same value, such as the id and the display id of a work package): when the settings hide that field the
member leaves the result, key and value. The owner of `project` is the field of the entity that was written
(`version.defining_project`, `membership.project_name`, `work_package.project`), not the `name` of the project;
hiding a project's name does not change another entity's result, as on reads.

- **Ids are fields.** `work_package_id`, `meeting_id` and the like leave the result when the `id` (for a work
  package reference also the `display_id`) or the named association field is hidden, in every copy: the `id`, the
  meeting, agenda item and occurrence references and the file name and size of an upload in a preview `payload` too.
  A hidden `id` leaves a delete preview without the id; the record in `result` (where the preview has one) and the
  message still describe it. The preview of a board, grid, meeting, agenda item, outcome, section, recurring meeting,
  membership, project or version has no `result`: its `payload` lists the fields of the record that are not hidden,
  each as a field of its own, so with `id` hidden it keeps the others (the name, the title, the identifier, or the
  principal and roles of a membership).
- **Every member that names a work package hides with the same two fields.** A numeric reference of a file link or a
  watcher (`work_package_id`) goes when the work package `id` or `display_id` is hidden. With `display_id` alone
  hidden the number would stay in `target.id` anyway; one owner for every work package reference keeps the rule
  uniform, and in classic identifier mode the number is all the instance reports as `displayId`. The cost is a member
  hidden that a narrower rule could keep.
- **A relation names its ends by direction.** OpenProject stores `precedes` as `follows` with the ends swapped, so
  on a create hiding `from_id` or `to_id` hides every member that names an end of the relation: the ids, the work
  package `target` and `related_target` and the destination link in the `payload`; hiding a caption of an end
  (`from_subject`, `to_subject`) hides the two targets only. A delete preview names the stored ends, which are fields
  of their own, and keeps the other one.
- **The title of an attachment is its file name**; the two hide together, in every attachment result.
- **The target of a work package create is its parent**, so it hangs on `parent_id` and `parent_display_id`; the
  target of an update is the work package itself and stays.
- **The messages of a write name no value.** They say what the tool did; the storage update preview keeps a
  fixed note about Nextcloud storages, which is advice and not the record's value.
- The `target` of a time entry is a work package: hiding `entity_id` or `entity_name` removes the `target`; the
  `parent_target` of a work package or project update goes with `parent_id` (and `parent_display_id` or `parent_name`);
  hiding the work package's own fields
  works through the work package settings as on reads.
- A value that is a part of another visible field (the date inside a visible start time, the first name inside a
  visible name, see [A person's name in other fields](#a-persons-name-in-other-fields)) stays: the fields are hidden
  one by one.

## Read results: copies of a hidden value outside the record

A read result repeats the value of a field in members beside the record, and the same rule applies: the member names
the field it repeats and leaves the result, key and value, when the settings hide that field. An id that a row
carries as its own member (`parent_id`, `from_id`) belongs to that row's entity; a member that echoes the record the
tool is about belongs to that record's entity.

- **The reference of a batch read item** (`get_work_packages`, `id`) goes when the work package `id` or `display_id`
  is hidden, also when it is the reference the caller typed. The item keeps `index`, the position of the first
  occurrence of the reference in `ids`, so the caller can still tell the items apart.
- **A hidden field named in `select`** is absent from the result, not `null`, in every select tool. The batch and
  bulk work package tools return their item fields (`id`, `index`, `success` for `get_work_packages`; `index` and
  `success` for the bulk tools) whatever `select` names, unless hidden (see the batch read item above).
- **Echoes of the record a tool is about** go with its owner: `work_package_id` of the costs by type (a display id
  resolves to an id) with the work package `id` or `display_id`, `attachment_id` of an attachment's content and the
  `download_url` of an attachment with the attachment `id`, `project_id`, `project_name` and `project_identifier` of a
  project configuration, access summary and work package context with the project `id`, `name` and `identifier`,
  `current_user_id` and `current_user_name` of the access summary with the current user's `id` and `name`, and
  `project_id` and `project` of a budget (`list_project_budgets`, copied from the project the caller names) with the
  project `id` and `name`.
- **The instance settings in a project configuration** (`maximum_attachment_file_size_bytes`, `maximum_api_v3_page_size`,
  `per_page_options`, `duration_format`, `hours_per_day`, `days_per_month`, `active_feature_flags`,
  `available_features`, `trialling_features` of `get_project_configuration`) are the values of
  `get_instance_configuration`: each goes with the instance configuration field of the same name.
- **The project of a notification** (`project_id`, `project_name`, also in `get_notification`) is the project of the work
  package the notification is about: both go with the work package `project`.
- **Option lists of the work package context** (`available_*` and `selected_type_*` of `get_project_work_package_context`) are the context's own fields: hiding a type's or status's `id` or `name` does not reach them; hide them with the context's own settings.
- **A URL built from the id of its own record** (`url` of an action, capability and query filter, column, operator,
  sort criterion and filter instance schema, `avatar_url` of a user) goes with that record's `id`. The perspective of
  a relation (`queried_perspective`) goes with `from_id`, `to_id` and `type`.
- **An occurrence names two entities**: `recurring_meeting_id` of an occurrence list goes with the recurring meeting
  `id` or the meeting's `recurring_meeting_id`, `start_time` of an occurrence with the `start_time` of either,
  `state` of an occurrence with the meeting `state`, and `meeting_id` of an occurrence with the meeting `id`.
- **A member that copies, sums or derives a field of a second entity or of other records** goes with that field: `location`, `duration` and `notify`
  of a recurring meeting are the template meeting's values (meeting `location`, `duration`, `notify`), `spent_time` of a
  work package (also in `execute_query` rows and in a confirmed write result) is the sum of the hours of its time
  entries and its descendants' (time entry `hours`), `spent_units` of a costs-by-type row the sum of the cost entries' units (cost entry
  `spent_units`), and `allowed_statuses` of a work package the statuses its update form offers (status `id` and
  `name`; the list leaves the result while either is hidden). The `derived_*` members of a work package are filled from its descendants, as `spent_time` is, and go with
  the work package fields they read: `derived_estimated_time` with `estimated_time`, `derived_remaining_time` with
  `remaining_time`, `derived_start_date` and `derived_due_date` each with both `start_date` and `due_date` (the earliest
  and the latest of the two over the descendants), and `derived_percentage_done` with `estimated_time`,
  `remaining_time` and `percentage_done` (the server computes it from the work or from the progress of the children,
  by an instance setting). The `inferred_*` flags of `get_my_project_access` are derived by this code from the caller's
  membership and the project's update right and go with the fields they read: `inferred_is_project_admin` with the
  membership `role_names`, `inferred_can_edit_project` with `role_names` and the project `can_update`,
  `inferred_can_manage_memberships` with `role_names` and the membership `can_update` and `can_update_immediately`;
  all three also go with the `membership` of the result. An aggregate is owned by the fields it reads; the inputs
  that only decide which records are summed (a status that is excluded from totals) are not owners.
- **A view shows values of the query it wraps**: `name`, `public`, `starred`, `project_id` and `project` of a view
  (`list_views`, `get_view`) are the query's values, so the board `name`, `public`, `starred`, `project_id` and
  `project` hide them as well as the view settings; the view's `query` label is the query's name and goes with the board
  `name`. The `query_id` is the view's own member.
- **The name of a project phase** is the name of its phase definition: `name` and the `phase_definition` label of a
  phase go with the phase definition `name`. `phase_definition_id` is the phase's own member.
- **A label that repeats another member of the same record** is one fact with it: `query` and `name` of a view,
  `phase_definition` and `name` of a project phase, `work_package_subject` and `subject` of a notification, `emoji` and
  `reaction` of an emoji reaction hide together, whichever of the two the setting names. A hidden `work_package_subject`
  also hides the `subject` of a notification whose resource is no work package. A reaction write is refused while
  either `reaction` or `emoji` is hidden. A count over a list the same record holds stays its own member: the reaction
  count, `member_count` of a group and `filter_count` of a board stay when the list they count is hidden.
- **The project of a job status** (`project`, and the project name inside `message`) is written when the copy job ends
  (the new project's name on success, the source project's name in a failure message): it stays while `name` of the
  project is hidden.
- **The cost type of a costs-by-type row** (`cost_type`, `cost_type_id`) is the cost type of the cost entries it sums, so
  the cost entry `cost_type` hides it.
- **The rows of `children` and `ancestors`** are the work packages (or projects) around the record: `href` follows
  the `id` and `display_id`, `title` the `subject`, `display_id` the `display_id` (a project row: `href` follows
  the project `id`, `title` the `name`). The row of the parent also follows `parent_id` and `parent_display_id`
  (project: `parent_id`, `parent_name`). A row with no
  value left is dropped; the data of the record is not edited.
- **A record the server sent without a name** is shown as `Unnamed <kind>` (`Unnamed status`, `Unnamed file link`), never
  under a text built from its id, so hiding `id` leaves nothing of the id behind. The label is display only: roles,
  time entry activities and projects are resolved by the name the server sent, a project allowlist reads that name
  too, and a `search` filter matches the text shown (while the field it matches is visible).
  The allowlist reads the trimmed name in every path (a pattern written against irregular whitespace or a name
  over 255 characters matches as it does for a project the server returned in a list).
- **The filter values of a saved board** are named by the title of their link only where every user sees the record
  alike (a status, type, priority, role, user, group, principal or project phase definition; such a link without a
  title reads `Unnamed <kind>`); a value in any other
  collection reads `<kind> (name withheld)` (`version`, `project`, `work package`, `category`, `custom option`,
  `budget`; any other collection, `placeholder_users` included, reads `record`), and a value that is no link reads
  `record (name withheld)`. The reference the server sent is never shown, in scope or not. A write preview of the
  board, and the payload of a rejected or invalid write, still echo the stored references of the filters whose field is visible, in or out of the read scope (a known
  limit of every write preview, tracked on its own); the values of a filter are left out when its field is hidden, when a value holds the id of a hidden entity, when the server kept a value by reading a hidden field, when a custom field filter's group expansion is hidden, or when a value cannot be read.
- **Every member of every result class that carries a record has a verdict**, read at the server's representer on the
  releases it names: its own column or link, a copy of its own id, a value of a second entity (the rules above), a
  recorded limit, an open one (see [Known limits](#known-limits)) or a context field (see
  [Context entities](#context-entities)). The verdict of a member rests on an inference, not on a getter read, for
  `avatar_url` of a user, `scope` of a grid, `authorization_state` of a storage, `attachment_count` of a document,
  `favorited` of a project, `sprint` of a work package and `html` of a rendered text. Seventeen classes that carry no
  record of their own (a wrapper, a count, a nested row) are judged by a written reason per member, four of them with
  owner rows for the record values they hold; an occurrence row is judged by its owner rows and an option row with its
  parent, and a member typed `Any` or as a dictionary has one verdict for the whole structure.

## Known limits

The tables above name the owner of every filter, sort, group and copied member this server has been checked against.
These selectors and members still show or order by a value that the hide setting named for them does not close; each
stays open until it is closed on its own. A test ties each limit below to the registry of open selectors: it checks that
every selector, column and class the registry lists is named here, in the bullet of its limit, and the reverse, not
that the sentences are true.

- A custom field of the `hierarchy` or `weighted_item_list` format selects and orders by the item tree and its position,
  and the enablement of a custom field is joined by the filter; no setting names them. The `calculated_value`
  derivation is not judged. On 16.0 to 17.0 a user field filter has no group expansion, so it is refused for nothing
  there.
  <!-- limit: custom-field-joins | hierarchy, weighted_item_list, calculated_value, custom_field_enablement -->
- An id a caller types by hand in a list or search call (for example `assignee` `5`) is the caller's own
  value: with `user` `id` hidden it still returns rows that show the assignee's name, so the id-to-name link stays open.
  A value the server removed from a saved query because of a read the user may not see (project
  membership, version sharing), and a filter it dropped, are not in the definition and are not judged; a removal can
  change the rows `execute_query` selects.
  A plain number is sent as an id: where no visible user has that id but a user's login is that number, the lookup
  answers with that user.
  <!-- limit: typed-ids-and-reductions | typed_id, saved_query_reduction, typed_numeric_login -->
- The sprints of a project come from its sprint source, which the sharing setting of the project and its ancestors
  chooses, and no field shows that setting. A list or a filter schema that exists only for a caller with a permission
  or a membership in the project depends on a fact about the caller, which is no field of a hideable record. The
  category filter exists only where the project has a category, and `list_categories` shows the categories of the
  project: it is a required container that no single field hides. A type or a version name that a tool resolves inside
  a project, and the `type` of `get_project_work_package_context` (which echoes `selected_type_name`), confirm whether
  the record is enabled or visible there while the set that shows it is hidden.
  <!-- limit: project-bound-facts | sprint_sharing_setting, caller_facts, category_existence, lookup_in_project -->
- `list_recurring_meeting_occurrences.recurring_meeting_id` selects the occurrences of a series by its id, which the
  `recurring_meeting_id` field of a meeting shows.
  <!-- limit: recurring-meeting-selector | list_recurring_meeting_occurrences.recurring_meeting_id -->
- The `overallCosts`, `laborCosts` and `materialCosts` sums of a work package list add up the costs of the time and cost
  entries of each work package and its descendants, and no setting hides them: the sums are money, which no field of
  a result shows.
  <!-- limit: cost-sums | cost_sums -->
- The label of a column, a sort, a grouping, a highlighted attribute or a filter is the name of the custom field
  definition when the attribute is a custom field: `HelpTextSummary.attribute_caption`, `QueryColumnSummary.name`,
  `QueryFilterSummary.name`, `QuerySortBySummary.name` and `QuerySortBySummary.column` of the query metadata tools, and
  `BoardDetail.columns`, `BoardDetail.sort_by`, `BoardDetail.group_by`, `BoardDetail.highlighted_attributes` and
  `BoardDetail.filters` of a board. The metadata and board tools do not apply the custom field hide patterns to these
  labels, so a custom field hidden by its name or key stays named there.
  <!-- limit: custom-field-definition-names | HelpTextSummary.attribute_caption, QueryColumnSummary.name, QueryFilterSummary.name, QuerySortBySummary.name, QuerySortBySummary.column, BoardDetail.columns, BoardDetail.sort_by, BoardDetail.group_by, BoardDetail.highlighted_attributes, BoardDetail.filters -->
- `RevisionSummary.author_name` follows the rule for a person's name in another record (hiding `name` of the user never
  removes it). The server renders the author of the commit from the changeset, which is the mapped user or else the
  committer string; what it renders for a mapped user, and whether that is more than the name, was not read at the
  source.
  <!-- limit: revision-author-name | RevisionSummary.author_name -->
- Some members are derived from a record that has no hide setting, so only their own field setting hides them:
  `UserDetail.identity_url` (built from the authentication provider links of the user; 16.2 and later, on 16.0 and 16.1
  it is a column of the user), `WorkPackageSummary.has_project_attributes` and `WorkPackageDetail.has_project_attributes`
  (from the custom field configuration of the project and the type; 17.7 and later), and the `project_id` and `project`
  of `PostDetail`, of `WikiPageDetail` and of `RevisionSummary` (`PostDetail.project_id`, `PostDetail.project`,
  `WikiPageDetail.project_id`, `WikiPageDetail.project`, `RevisionSummary.project_id`, `RevisionSummary.project`: the
  project of the forum, the wiki or the repository, which hiding the project's `id` or `name` does not reach; hide
  them with the `project` and `project_id` of the post, the wiki page or the revision).
  `ActivitySummary.details` names every record a journal entry refers to, and the set differs by release and by custom
  field format (for example attachments, statuses, versions, projects, types, users, custom field options, sprints on
  17.2 to 17.7 and meetings from 17.8): hiding the name of any of those records does not remove it from the details.
  The whole member is withheld only while a work package field or a custom field is hidden or the read scope is
  restricted.
  <!-- limit: copied-values-without-an-owner | identity_url, has_project_attributes, container_project, activity_details -->
- The default order of a list follows the id unless [Order of a list](#order-of-a-list) names another member. With
  semantic work package identifiers the default order of a work package list is the project identifier and the
  sequence number, which the `identifier` of a project and the `display_id` of a work package show; an ascending `id`
  sort, typed or stored in a saved query, equals that order and a descending one reverses it; both are judged like the
  default order.
  <!-- limit: default-order-and-id-sort | default_order -->
- A meeting that the server instantiated from a `working_days` series starts at a time the schedule computed, so the
  `start_time` of `list_meetings` and `get_meeting` follows the working days and the non-working dates of the instance,
  although `list_recurring_meeting_occurrences` is refused while those fields are hidden: the start time is a copied
  value, and no field of the meeting shows where it came from.
  <!-- limit: calendar-derived-start-times | materialized_start_times -->
- The grouping of the costs of a work package by cost type (`get_work_package_costs_by_type`) decides which cost entries
  are summed into a row and how many rows there are (`count`); it is no owner of the sums, so the number of cost types
  stays visible while only the cost entry `spent_units` is hidden. Hide the `cost_type` of the cost entry to remove the
  type of each row.
  <!-- limit: aggregate-groupings | aggregate_groupings -->

## Help text `attribute_caption` and `caption`

`attribute_caption` is the label of the attribute and `caption` the text an administrator stored for it (17.0 and
later): two different facts, so each hides on its own through `OPENPROJECT_HIDE_HELP_TEXT_FIELDS`. A pattern that
names only `attribute_caption` leaves the stored caption visible; add `caption` to hide it too.

## Context entities

The context entities (`project_access`, `project_admin_context`, `project_configuration`, `project_work_package_context`) hide
each listed field of their own result as a whole, including a list of options such as `available_statuses`; the rules of
the entity an option belongs to (for example `status`) are not applied to the options inside such a field. The settings
of `project_configuration` that are values of the instance follow `instance_configuration` as well (see above).

`project_admin_context.fields` and `project_work_package_context.fields` list the definitions of the writable fields, built-in ones
included. A custom field definition (and the definition of its comment) follows the hiding of custom fields of the entity. The
label, type, options and placeholder of a built-in definition such as `Subject` are schema, not a record's value, and stay listed
under a hide of that field; the entity's own hide list names a field of the context to remove it.

## Supported entities

Supported entities for `OPENPROJECT_HIDE_<ENTITY>_FIELDS`: `project`,
`membership`, `role`, `principal`, `user`, `group`, `project_access`,
`project_admin_context`, `project_configuration`, `project_work_package_context`, `action`, `capability`,
`job_status`, `project_phase_definition`, `project_phase`, `view`,
`query_filter`, `query_column`, `query_operator`, `query_sort_by`,
`query_filter_instance_schema`, `document`, `news`, `wiki_page`, `post`,
`category`, `budget`, `revision`, `attachment`, `time_entry_activity`, `time_entry`, `cost_entry`,
`cost_type`, `work_package_costs_by_type_element`, `github_pull_request`,
`gitlab_issue`, `gitlab_merge_request`, `work_package`, `relation`, `activity`,
`reminder`, `version`, `sprint`, `backlog_bucket`, `board`, `grid`,
`current_user`, `instance_configuration`, `status`, `priority`, `type`,
`watcher`, `notification`, `file_link`, `emoji_reaction`, `wiki_page_link`,
`user_preferences`, `rendered_text`, `help_text`, `working_day`,
`non_working_day`, `custom_option`, `user_non_working_time`,
`user_working_hours`, `meeting`, `meeting_agenda_item`, `meeting_outcome`,
`meeting_section`, `recurring_meeting`, `storage`, `project_storage`.

See [Configuration](configuration.md) for the two variables' required/default
values.

## See also

- [Documentation hub](README.md) — full documentation index
- [Tool reference](tools.md) — which response fields exist per entity before
  hiding
- [Configuration](configuration.md) — the full environment variable reference
