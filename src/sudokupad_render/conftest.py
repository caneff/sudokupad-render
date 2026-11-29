"""Shared test plumbing: the one network ban. Plain helpers live in `testkit.py`."""

import socket

import pytest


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
