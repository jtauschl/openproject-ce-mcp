"""Tests run without the GIT_* variables a git hook exports, and without the
developer's own git configuration (see conftest)."""

from __future__ import annotations

import os


def test_only_the_isolating_git_variables_reach_a_test() -> None:
    assert {key: value for key, value in os.environ.items() if key.startswith("GIT_")} == {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
