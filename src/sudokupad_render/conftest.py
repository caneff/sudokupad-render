"""Shared test plumbing: the network bans, one for Python and one for the renderer's
node side. Plain helpers live in `testkit.py`."""

import socket

import pytest

from sudokupad_render.testkit import ENV


@pytest.fixture(autouse=True)
def refuse_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any fetch or socket connection from Python fails loudly.

    So a test proves the Python code stayed offline. Node, which this cannot reach, is
    kept off by `offline`.
    """

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("the network was used")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture(autouse=True)
def own_render_cache(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every test gets an empty render cache.

    So no render of an earlier test or run is served to it.
    """
    monkeypatch.setenv(
        "SUDOKUPAD_RENDER_CACHE", str(tmp_path_factory.mktemp("render-cache"))
    )


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared recording module never reaches the network (`LIVE_OFFLINE=1`).

    So no test records SudokuPad over a stand-in HAR, refreshes the real one, waits on
    a live run's lock or fetches what a HAR lacks. A test of a miss allows it with
    `online`.
    """
    monkeypatch.setenv("LIVE_OFFLINE", "1")
    if ENV is not None:
        monkeypatch.setitem(ENV, "LIVE_OFFLINE", "1")


@pytest.fixture
def online(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lifts `offline`'s ban, for a test whose renderer must reach the network."""
    monkeypatch.delenv("LIVE_OFFLINE")
    if ENV is not None:
        monkeypatch.delitem(ENV, "LIVE_OFFLINE")
