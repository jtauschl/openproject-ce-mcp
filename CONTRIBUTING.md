# Development

<p align="center">
  <img src="img/development.jpg" alt="A Python development pipeline passing source modules through tests and containers into a verified package." width="960">
</p>

Bug reports and feature requests are welcome via
[GitHub Issues](https://github.com/jtauschl/openproject-ce-mcp/issues/new/choose);
the issue templates ask for the details needed to reproduce a bug or evaluate a
request. Questions belong in
[GitHub Discussions](https://github.com/jtauschl/openproject-ce-mcp/discussions).
Report security vulnerabilities privately, as described in
[SECURITY.md](SECURITY.md).

## Where to send a pull request

`main` is frozen at the last release. Base your PR on the branch that
matches your change:

- `release/0.4.6`: bugfixes for the released version.
- `release/0.5.0`: new development for the next release.

Fixes on `release/0.4.6` are carried into `release/0.5.0` by the maintainer,
so a fix needs only one PR.

## Set up

```bash
# bugfix on the released version:
git clone -b release/0.4.6 https://github.com/jtauschl/openproject-ce-mcp.git

# new development for the next release:
git clone -b release/0.5.0 https://github.com/jtauschl/openproject-ce-mcp.git

cd openproject-ce-mcp

./dev bootstrap
```

`./dev bootstrap` installs the locked dependencies and builds the editable install with the locked, hashed build
backend (the `build` dependency group in `uv.lock`). Run the project's tools as `uv run --no-sync ...`:
without `--no-sync`, `uv run` after a change to `pyproject.toml` rebuilds the editable install in an isolated
environment with a build backend resolved from PyPI at that moment, without a pin or a hash.

## Run tests

Before pushing, run the full gate: `./dev ci` (lint, types, tests with the
coverage gate, the tests again on the lowest supported Python, build). Besides `uv`, it needs `shellcheck`, `shfmt` 3.15.0
and `actionlint` on your `PATH`. `./dev test` runs the unit tests alone. Run the tests from a git checkout: an unpacked sdist is not supported, because some
tests read `.github/`, `docker/`, `tools/` and `dev`, which the sdist does not ship. `./dev test-lowest`
runs them on the Python named by `requires-python` in `pyproject.toml`, in a separate environment (`.venv-lowest`,
created on the first run, about two minutes): a test that passes on the newest interpreter can still break on the
floor, for example through annotation introspection. The lint
tools (`bandit`, `semgrep`, `twine`, `pip-licenses`) come from the locked project
`tools/lint`, and `./dev semgrep` fetches its rules at a pinned commit of
`semgrep/semgrep-rules`, so the first run needs the network and `git`. The
build backend (hatchling) of the distribution comes from the locked project `tools/build`: `./dev
dist` exports its lock as hashed build constraints, and a bump arrives as a
Dependabot PR or with `uv lock --upgrade-package hatchling --project
tools/build`. The editable install of `./dev bootstrap` uses the same backend through the `build` group of
`uv.lock`; both locks must name the same hatchling version (a test checks it), so bump it in both:
`uv lock --upgrade-package hatchling` and the command above. `./dev editable-check` proves on every build that
this install does not resolve a backend from PyPI.

**Unit tests** (no network — run against `httpx` mocks):

```bash
uv run --no-sync pytest
```

**Integration tests** (require a disposable, non-production OpenProject instance; they create, update and delete data):

```bash
OPENPROJECT_BASE_URL=https://op.example.com \
OPENPROJECT_API_TOKEN=opapi-... \
OPENPROJECT_TEST_PROJECT=mcp-test \
OPENPROJECT_TEST_DESTRUCTIVE_TARGET=https://op.example.com \
uv run --no-sync pytest -m integration -v
```

`OPENPROJECT_TEST_PROJECT` is the project identifier used for write tests; it has no default, must be one identifier, and its name must contain a disposable token (`test`, `tst`, `tmp`, `sandbox`, `playground`, `scratch` or `disposable`, separated by `-` or `_`). `OPENPROJECT_TEST_DESTRUCTIVE_TARGET` repeats the base URL and says that this instance may be written to; it is only required when the target is not loopback (the local Docker instances need only the first three variables). A run that misses a required variable stops before the first test, and `tools/measure-context.py` stops before its first request. Integration tests are excluded from the default run (`-m 'not integration'`) and must be opted in explicitly.

The token should belong to an admin. A test that opens a client allowed to write outside the test project creates disposable projects, and OpenProject lets only an admin delete a project, so with any other token those tests (and the ones that read `coreVersion`, which only an admin sees) skip instead of leaving projects behind. A test that changes instance settings or reads server state through a Rails script needs the Docker harness (`OPENPROJECT_DOCKER_SERVICE`) and skips without it.

For local, throwaway instances across every supported OpenProject minor (16.0 through the latest — see [`docker/test/README.md`](docker/test/README.md) for exactly which versions and why each one matters), see [`docker/test/`](docker/test/) — `docker/test/up.sh` boots and seeds them and prints the env block to run the integration tests against each. To verify the client's API assumptions against the OpenProject source across releases, see [`tools/api-check/`](tools/api-check/).

## After code changes

The MCP server runs as a subprocess. After any code change, restart your MCP client before updated tools become active.

## Conventions

### Design

- **Every write is preview-then-confirm, with no way around it.** OpenProject's own permissions stay the final authority.
- **Add a tool for a capability, not for an endpoint.** Follow the [Tool catalog conventions](docs/architecture.md#tool-catalog-conventions) for naming, `get_*` versus `list_*`, group placement, and descriptions.
- **Keep the context cost low.** Every enabled tool's description adds to a fixed catalog cost in every session. Every field a response returns adds to the cost of each call.
- **Check OpenProject behavior against its source**, not only against the published spec.
- **Follow the existing pattern.** Don't add defensive code for cases that can't happen.

### Code and tests

- **Test the actual claim**, not just that the code path ran. A new client method needs both a unit test and an integration test.
- **Tool docstrings are short and state the contract:** what the tool does, any non-obvious or consequential effects (such as notifications or irreversibility), and constraints the schema can't express. Don't repeat parameter types or the server instructions.
- **Inline comments explain WHY, never WHAT.** Comment only what the code can't show: a hidden constraint, a workaround, an invariant. Don't include history, dates, or PR and ticket references.
- **Don't silence lint or type findings locally.** The one exception is a genuine false positive: suppress it with the rule ID and a one-line reason.

### Commits, changelog, PRs

- **Use an imperative commit subject under ~72 characters.** Put the WHY, spec deviations, and how you verified the change in the body.
- **The CHANGELOG records the user-visible WHAT, never the WHY.** Keep entries as short as possible. Skip internal changes. Mark breaking changes with **Breaking:**.
- **Keep one concern per PR.**
- **Everything committed is in English.**

## See also

- [Documentation hub](docs/README.md) — full documentation index
- [Architecture](docs/architecture.md) — module layout, request flow, and the safety model
