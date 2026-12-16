"""Shared test plumbing: the one network ban. Plain helpers live in `testkit.py`."""

import socket

import pytest

from sudokupad_render.testkit import ENV


@pytest.fixture(autouse=True)
def refuse_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any fetch or socket connection fails loudly.

    So a test proves the code stayed offline.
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


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared recording module never reaches the network: a test with a stand-in HAR
    must not have it record SudokuPad over it, or fetch what the HAR lacks."""
    monkeypatch.setenv("LIVE_OFFLINE", "1")
    if ENV is not None:
        monkeypatch.setitem(ENV, "LIVE_OFFLINE", "1")
