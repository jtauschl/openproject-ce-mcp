"""Shared unit-test fixtures."""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

# The api-check scripts import each other as plain modules, which works when run
# as scripts (their directory is sys.path[0]) but not when a test loads one by file.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "api-check"))


@pytest.fixture(autouse=True)
def _no_inherited_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # A git hook that runs the suite exports GIT_DIR and friends. A git call in
    # a test would then act on the hooked repository: git init with a
    # worktree's GIT_DIR writes core.bare=true into the shared config.
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name)


class _UnreachableClient:
    """Stands in for the OpenProject client: a lifespan only closes it, so any other use is a leak."""

    async def aclose(self) -> None:
        return None

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"the offline lifespan client was used: {name}")


@pytest.fixture
def offline_app_lifespan(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Run the lifespan of a `create_app` server without an instance to talk to.

    An in-process `Client` enters the server lifespan, and the real one reads the instance's page
    limit first. Both the name lookup and the connect are recorded, because the lookup of a host
    that does not resolve fails before any connect, and the page-limit read swallows that failure.
    """
    from openproject_ce_mcp import server

    attempts: list[str] = []

    async def open_offline(settings):
        return server.AppContext(settings=settings, client=_UnreachableClient())  # type: ignore[arg-type]

    def refuse_lookup(host, *args, **kwargs):
        attempts.append(f"getaddrinfo {host}")
        raise OSError("network is off in this test")

    def refuse_connect(self, address):
        attempts.append(f"connect {address}")
        raise OSError("network is off in this test")

    monkeypatch.setattr(server, "open_context", open_offline)
    monkeypatch.setattr(socket, "getaddrinfo", refuse_lookup)
    monkeypatch.setattr(socket.socket, "connect", refuse_connect)
    yield attempts
    assert attempts == []
