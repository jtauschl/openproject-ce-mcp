#!/usr/bin/env bash
#
# Fetch the OpenProject source at the versions we verify our API assumptions
# against. Clones are shallow + sparse (only the API-relevant subtrees) into
# op-sources/ one level above this repo (umbrella directory), so this stays
# fast and small. Read-only reference; not part of this repo, never committed.
#
# Usage: tools/api-check/fetch-sources.sh
#
set -euo pipefail

# Both overridable so the script can be exercised against a local repository.
REPO="${OPENPROJECT_SOURCES_REPO:-https://github.com/opf/openproject.git}"

# Pinned versions as "label:tag" pairs (latest patch of each minor from 16.0).
# Lets the API check map exactly which release changes a symbol the client uses.
# 16.x = classic numeric identifiers; 17.4 adds displayId; 17.5 adds semantic ids.
# Bump / extend when verifying newer releases.
#
# Whenever you add a new version here: also read that version's official
# release notes (openproject.org/docs/release-notes/) for REST API v3
# changes, not just what check_api.py's symbol diff catches -- a symbol
# check only flags renamed/removed fields, never a field that starts
# appearing in a response without being requested (the class of bug behind
# the targetVersions form-echo regression, found in 17.7 by reading source,
# not by any automated check). Record any findings in the project's internal
# release-tracking documentation.
VERSIONS=(
    "16.0:v16.0.1"
    "16.1:v16.1.1"
    "16.2:v16.2.2"
    "16.3:v16.3.2"
    "16.4:v16.4.1"
    "16.5:v16.5.1"
    "16.6:v16.6.10"
    "17.0:v17.0.7"
    "17.1:v17.1.4"
    "17.2:v17.2.4"
    "17.3:v17.3.4"
    "17.4:v17.4.1"
    "17.5:v17.5.2"
    "17.6:v17.6.1"
    "17.7:v17.7.3"
    "17.8:v17.8.2"
    "17.9:v17.9.7"
)

# Subtrees that hold the API v3 definitions, representers and query filters,
# plus the models/contracts that define the enums, payload field names, and
# server-side validation constraints used by the constant check
# (check_api.py --constants) and manual verification passes.
# app/models and app/contracts are taken whole (not just work_package/queries)
# so a model like Document/News/WikiPage is available without extending this
# list again per future check -- these are still small subtrees relative to
# the ~3.6G a full clone costs.
SPARSE_PATHS=(
    "lib/api"
    "app/models"
    "app/contracts"
    "app/validators"   # core field-level validators (e.g. custom-field format rules)
    "app/representers" # core API v3 HAL representers, where present outside lib/api
    "app/workers"      # background jobs whose payload is a job status response (copy_project_job.rb writes its links)
    "/config/routes.rb"
    "/config/initializers/inflections.rb"      # the acronyms (API, OAuth, ...) that decide how a snake_case name is camelized on the wire
    "app/services"                             # core services: they add errors too (members, users, projects/types)
    "config/constants"                         # ar_to_api_conversions.rb: the model attribute -> API property names of an error
    "/config/initializers/activity.rb"         # the core registrations of the project latest activity (project_orders.py)
    "/config/locales/en.yml"                   # the error message templates (which ones quote a value)
    "modules/*/lib/api/v3"                     # every module's API subtree (Backlogs, Meetings, etc.)
    "modules/*/lib/open_project/*/patches/api" # module patches to core representers (e.g. Backlogs' sprint link on work packages)
    "modules/*/lib/**/engine.rb"               # extend_api_response blocks that add fields to core representers (Costs, Meetings, ...), the registrations of query filters and the runtime additions to the ARToAPIConversions table
    # the registry of custom field formats: which formats a custom field filter can have
    "/config/initializers/custom_field_format.rb"
    # the backlogs filter class of 16.0 to 17.3 (later ones live in app/models)
    "/modules/backlogs/lib/open_project/backlogs/work_package_filter.rb"
    "modules/*/app/models"    # module-specific models (e.g. Meetings' MeetingSection, Storages)
    "modules/*/app/contracts" # module-specific validation contracts
    "modules/*/app/validator" # module-specific validators (e.g. Storages' NextcloudCompatibleHostValidator --
    # singular "validator", unlike core's plural "validators")
    "modules/*/app/representers" # module-specific API v3 HAL representers (e.g. Boards/Grids widgets)
    "modules/*/app/queries"      # module-specific query/filter objects (mirrors core's app/models/queries)
    "modules/*/app/services"     # module-specific service objects (e.g. Wikis::PageLinkMetadataService --
    # holds the metadata service behind the wiki page link route)
)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEST_BASE="${OPENPROJECT_SOURCES_DIR:-$(dirname "$ROOT")/op-sources}"
mkdir -p "$DEST_BASE"

for entry in "${VERSIONS[@]}"; do
    ver="${entry%%:*}"
    tag="${entry#*:}"
    dest="$DEST_BASE/$ver"
    if [ -d "$dest/.git" ]; then
        echo "[$ver] already present ($(git -C "$dest" describe --tags 2>/dev/null || echo '?')), syncing sparse-checkout paths."
        git -C "$dest" sparse-checkout set --no-cone "${SPARSE_PATHS[@]}"
        continue
    fi
    echo "[$ver] cloning $tag (sparse, shallow) -> $dest"
    rm -rf "$dest"
    git -c advice.detachedHead=false clone --depth 1 --branch "$tag" \
        --filter=blob:none --sparse "$REPO" "$dest"
    # Non-cone mode so individual file paths (config/routes.rb) are allowed.
    git -C "$dest" sparse-checkout set --no-cone "${SPARSE_PATHS[@]}"
    echo "[$ver] done: $(git -C "$dest" describe --tags)"
done

echo
echo "Sources ready under $DEST_BASE/. Run: python tools/api-check/check_api.py"
