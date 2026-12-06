import importlib
import socket
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from external_boundaries import EXTERNAL_BOUNDARIES, WINDOWS_OPENER
from hypothesis import settings

# Property tests draw the same examples on every run, here and in CI, and have
# no per-example deadline: the headless UI is slow. --hypothesis-profile=explore
# draws new ones.
settings.register_profile(
    "gate", derandomize=True, deadline=None, database=None, print_blob=True
)
settings.register_profile("explore", deadline=None, max_examples=1000)
settings.load_profile("gate")


@pytest.fixture(scope="session")
def empty_user_config(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("no-user-config")


@pytest.fixture(autouse=True)
def isolated_user_config(
    monkeypatch: pytest.MonkeyPatch, empty_user_config: Path
) -> None:
    """Keep every test, and the processes it starts, away from the real user file
    and the real SSH folder."""
    monkeypatch.setenv("APPDATA", str(empty_user_config))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(empty_user_config))
    monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(empty_user_config / "ssh"))


@pytest.fixture
def no_external_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail common execution boundaries during in-process application tests."""

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("The project browser attempted an external action")

    for name in (*EXTERNAL_BOUNDARIES, WINDOWS_OPENER):
        owner, attribute = name.rsplit(".", 1)
        module = importlib.import_module(owner)
        if hasattr(module, attribute):
            monkeypatch.setattr(module, attribute, unexpected)


@pytest_asyncio.fixture
async def no_app_connections(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    # Windows creates a local socket pair when starting the event loop.
    # Install the low-level guard only after that loop exists, before the app runs.
    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("The project browser attempted a socket connection")

    with monkeypatch.context() as guard:
        guard.setattr(socket.socket, "connect", unexpected)
        guard.setattr(socket.socket, "connect_ex", unexpected)
        yield
