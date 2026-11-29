"""The render cache: `screenshot()` serves a state render it drew before, unlaunched.

A fake renderer stands in for `render_real.js` here: each launch is recorded, and it
writes, for every request of its batch, a file whose bytes name the request. The real
round trip is the last test.
"""

import json
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from sudokupad_render import render_real
from sudokupad_render.render_state_test import FIXTURE
from sudokupad_render.testkit import (
    SCRIPT,
    _default_har,
    needs_app,
    needs_node,
    needs_playwright,
    no_renderer,
)


@pytest.fixture
def har(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "app.har"
    path.write_text('{"log": {"entries": []}}')
    monkeypatch.setenv("SUDOKUPAD_HAR", str(path))
    return path


@pytest.fixture
def launches(har: Path) -> Iterator[list[list[dict[str, Any]]]]:
    """Each launch's batch, as the fake renderer read it.

    The fake draws `<src text>|<actions>` at each out.
    """
    seen: list[list[dict[str, Any]]] = []
    run = subprocess.run

    def fake(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:  # noqa: ANN401
        if list(argv[:2]) != ["node", SCRIPT]:
            return run(argv, **kw)
        batch = json.loads(kw["input"])
        seen.append(batch)
        for request in batch:
            body = f"{Path(request['src']).read_text()}|{request.get('actions')}"
            Path(request["out"]).write_text(body)
            if "--viewbox" in argv:
                render_real.viewbox_file(request["out"]).write_text("0 0 1 1")
        return subprocess.CompletedProcess(argv, 0, "", "")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(render_real, "node_env", lambda: None)
        patch.setattr(subprocess, "run", fake)
        yield seen


@pytest.fixture
def scl(tmp_path: Path) -> Path:
    path = tmp_path / "p.scl.txt"
    path.write_text("sclAAAA")
    return path


def test_a_repeated_state_render_is_served_from_the_cache_with_no_launch(
    tmp_path: Path, scl: Path, launches: list[list[dict[str, Any]]]
) -> None:
    first, again = tmp_path / "first.png", tmp_path / "again.png"
    render_real.screenshot([(scl, first, ["sl:r1c1", "vl:2"])])
    render_real.screenshot([(scl, again, ["sl:r1c1", "vl:2"])])
    assert len(launches) == 1
    assert again.read_bytes() == first.read_bytes()


def test_a_batch_launches_only_for_the_requests_the_cache_misses(
    tmp_path: Path, scl: Path, launches: list[list[dict[str, Any]]]
) -> None:
    render_real.screenshot([(scl, tmp_path / "a.png", ["vl:1"])])
    render_real.screenshot(
        [(scl, tmp_path / "b.png", ["vl:1"]), (scl, tmp_path / "c.png", ["vl:2"])]
    )
    assert [[r["actions"] for r in batch] for batch in launches] == [
        [["vl:1"]],
        [["vl:2"]],
    ]
    assert (tmp_path / "b.png").read_text() == "sclAAAA|['vl:1']"


def _change_actions(scl: Path, har: Path) -> dict[str, Any]:
    return {"actions": ["vl:3"]}


def _change_source(scl: Path, har: Path) -> dict[str, Any]:
    scl.write_text("sclBBBB")
    return {}


def _change_har(scl: Path, har: Path) -> dict[str, Any]:
    har.write_text('{"log": {"entries": [1]}}')
    return {}


def _change_grid(scl: Path, har: Path) -> dict[str, Any]:
    return {"grid": True}


def _ask_viewbox(scl: Path, har: Path) -> dict[str, Any]:
    return {"viewbox": True}


@pytest.mark.parametrize(
    "change",
    [_change_actions, _change_source, _change_har, _change_grid, _ask_viewbox],
    ids=["actions", "source", "har", "grid", "viewbox"],
)
def test_a_render_that_differs_in_any_input_is_drawn_again(
    tmp_path: Path,
    scl: Path,
    har: Path,
    launches: list[list[dict[str, Any]]],
    change: Callable[[Path, Path], dict[str, Any]],
) -> None:
    render_real.screenshot([(scl, tmp_path / "a.png", ["vl:1"])])
    opts = change(scl, har)
    actions = opts.pop("actions", ["vl:1"])
    render_real.screenshot([(scl, tmp_path / "b.png", actions)], **opts)
    assert len(launches) == 2


def test_a_viewbox_render_is_served_at_its_own_output_names(
    tmp_path: Path, scl: Path, launches: list[list[dict[str, Any]]]
) -> None:
    render_real.screenshot([(scl, tmp_path / "a.out", ["vl:1"])], viewbox=True)
    render_real.screenshot([(scl, tmp_path / "b.out", ["vl:1"])], viewbox=True)
    assert len(launches) == 1
    assert (tmp_path / "b.out").read_text() == "sclAAAA|['vl:1']"
    assert render_real.viewbox_file(tmp_path / "b.out").read_text() == "0 0 1 1"


def test_a_render_with_no_actions_is_never_cached(
    tmp_path: Path, scl: Path, har: Path
) -> None:
    with no_renderer() as launched:
        render_real.screenshot([(scl, tmp_path / "a.png")])
        render_real.screenshot([(scl, tmp_path / "a.png")])
    assert len(launched) == 2


def test_a_failed_render_caches_nothing(tmp_path: Path, scl: Path, har: Path) -> None:
    png = tmp_path / "a.png"
    png.write_text("an older render")  # left by a renderer that failed before writing
    with no_renderer(exit_code=1, stderr="boom") as launched:
        for _ in range(2):
            with pytest.raises(render_real.RenderError):
                render_real.screenshot([(scl, png, ["vl:1"])])
    assert len(launched) == 2


@needs_node
@pytest.mark.parametrize("env", [None, "/somewhere/else.har"], ids=["default", "env"])
def test_the_cache_reads_the_same_har_as_the_renderer(
    monkeypatch: pytest.MonkeyPatch, env: str | None
) -> None:
    if env is None:
        monkeypatch.delenv("SUDOKUPAD_HAR", raising=False)
    else:
        monkeypatch.setenv("SUDOKUPAD_HAR", env)
    assert render_real.default_har() == Path(_default_har())


@needs_app
@needs_playwright
def test_a_real_state_render_repeated_launches_nothing(tmp_path: Path) -> None:
    first, again = tmp_path / "first.png", tmp_path / "again.png"
    render_real.screenshot([(FIXTURE, first, ["sl:r3c1", "vl:2"])], grid=True)
    with no_renderer() as launched:
        render_real.screenshot([(FIXTURE, again, ["sl:r3c1", "vl:2"])], grid=True)
    assert launched == []
    assert again.read_bytes() == first.read_bytes()
