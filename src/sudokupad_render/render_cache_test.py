"""The render cache: `screenshot()` serves a state render it drew before, unlaunched.

`no_renderer(draw=True)` stands in for `render_real.js`: each launch is recorded; the
k-th writes `<src text>|<actions>|launch <k>` at each of its outputs, so an output names
the launch that drew it. The real round trip is the last test.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from sudokupad_render import render_real
from sudokupad_render.testkit import (
    STATE_FIXTURE,
    needs_app,
    needs_node,
    needs_playwright,
    no_renderer,
    renderer_default_har,
)


@pytest.fixture
def har(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "app.har"
    path.write_text('{"log": {"entries": []}}')
    monkeypatch.setenv("SUDOKUPAD_HAR", str(path))
    return path


@pytest.fixture
def scl(tmp_path: Path, har: Path) -> Path:
    path = tmp_path / "p.scl.txt"
    path.write_text("sclAAAA")
    return path


def test_a_repeated_state_render_is_served_from_the_cache_with_no_launch(
    tmp_path: Path, scl: Path
) -> None:
    first, again = tmp_path / "first.png", tmp_path / "again.png"
    with no_renderer(draw=True) as launched:
        render_real.screenshot([(scl, first, ["sl:r1c1", "vl:2"])])
        render_real.screenshot([(scl, again, ["sl:r1c1", "vl:2"])])
    assert len(launched) == 1
    assert again.read_text() == "sclAAAA|['sl:r1c1', 'vl:2']|launch 1"


def test_a_batch_launches_only_for_the_requests_the_cache_misses(
    tmp_path: Path, scl: Path
) -> None:
    a, b, c = (tmp_path / f"{x}.png" for x in "abc")
    with no_renderer(draw=True) as launched:
        render_real.screenshot([(scl, a, ["vl:1"])])
        render_real.screenshot([(scl, b, ["vl:1"]), (scl, c, ["vl:2"])])
    assert len(launched) == 2
    assert b.read_text() == "sclAAAA|['vl:1']|launch 1"
    assert c.read_text() == "sclAAAA|['vl:2']|launch 2"


# Each changes one input of a render of `scl` with ["vl:1"], and gives the actions and
# the `screenshot` keywords of the second render.
Change = Callable[[Path, Path, pytest.MonkeyPatch], tuple[list[str], dict[str, bool]]]


def _change_actions(
    scl: Path, har: Path, patch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, bool]]:
    return ["vl:3"], {}


def _change_source(
    scl: Path, har: Path, patch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, bool]]:
    scl.write_text("sclBBBB")
    return ["vl:1"], {}


def _change_har(
    scl: Path, har: Path, patch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, bool]]:
    har.write_text('{"log": {"entries": [1]}}')
    return ["vl:1"], {}


def _change_renderer(
    scl: Path, har: Path, patch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, bool]]:
    changed = har.with_name("shared_recording.js")
    changed.write_text(render_real.SHARED_RECORDING.read_text() + "\n// new\n")
    patch.setattr(render_real, "SHARED_RECORDING", changed)
    return ["vl:1"], {}


def _change_grid(
    scl: Path, har: Path, patch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, bool]]:
    return ["vl:1"], {"grid": True}


def _ask_viewbox(
    scl: Path, har: Path, patch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, bool]]:
    return ["vl:1"], {"viewbox": True}


@pytest.mark.parametrize(
    "change",
    [
        _change_actions,
        _change_source,
        _change_har,
        _change_renderer,
        _change_grid,
        _ask_viewbox,
    ],
    ids=["actions", "source", "har", "renderer", "grid", "viewbox"],
)
def test_a_render_that_differs_in_any_input_is_drawn_again(
    tmp_path: Path,
    scl: Path,
    har: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: Change,
) -> None:
    with no_renderer(draw=True) as launched:
        render_real.screenshot([(scl, tmp_path / "a.png", ["vl:1"])])
        actions, opts = change(scl, har, monkeypatch)
        render_real.screenshot([(scl, tmp_path / "b.png", actions)], **opts)
    assert len(launched) == 2


def test_a_viewbox_render_is_served_at_its_own_output_names(
    tmp_path: Path, scl: Path
) -> None:
    with no_renderer(draw=True) as launched:
        render_real.screenshot([(scl, tmp_path / "a.out", ["vl:1"])], viewbox=True)
        render_real.screenshot([(scl, tmp_path / "b.out", ["vl:1"])], viewbox=True)
    assert len(launched) == 1
    assert (tmp_path / "b.out").read_text() == "sclAAAA|['vl:1']|launch 1"
    assert render_real.viewbox_file(tmp_path / "b.out").read_text() == "0 0 1 1"


def test_a_render_with_no_actions_is_never_cached(tmp_path: Path, scl: Path) -> None:
    with no_renderer(draw=True) as launched:
        render_real.screenshot([(scl, tmp_path / "a.png")])
        render_real.screenshot([(scl, tmp_path / "b.png")])
    assert len(launched) == 2
    assert (tmp_path / "b.png").read_text() == "sclAAAA|None|launch 2"


def test_a_failed_render_caches_nothing(tmp_path: Path, scl: Path) -> None:
    png = tmp_path / "a.png"
    with no_renderer(exit_code=1, stderr="boom", draw=True) as launched:
        for _ in range(2):
            with pytest.raises(render_real.RenderError):
                render_real.screenshot([(scl, png, ["vl:1"])])
    assert len(launched) == 2


def test_a_render_during_which_the_har_changes_is_not_cached_and_the_next_one_is(
    tmp_path: Path, scl: Path, har: Path
) -> None:
    """The change may be this render's own miss or another writer's refresh.

    Either way the png cannot be tied to one HAR, so it is cached under neither the HAR
    as it stood before the launch nor the one after it.
    """

    def fill_a_miss() -> None:  # the same entry each time: only launch 1 changes it
        har.write_text('{"log": {"entries": [1]}}')

    with no_renderer(draw=True, during=fill_a_miss) as launched:
        render_real.screenshot([(scl, tmp_path / "a.png", ["vl:1"])])
        cache = render_real.cache_dir()
        assert not cache.exists() or not any(cache.iterdir())
        for name in ("b", "c"):
            render_real.screenshot([(scl, tmp_path / f"{name}.png", ["vl:1"])])
    assert len(launched) == 2
    assert (tmp_path / "c.png").read_text().endswith("launch 2")


@needs_node
@pytest.mark.parametrize(
    "env",
    [{}, {"SUDOKUPAD_HAR": "/somewhere/else.har"}, {"XDG_CACHE_HOME": "/elsewhere"}],
    ids=["default", "env", "xdg"],
)
def test_the_cache_reads_the_same_har_as_the_renderer(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name in ("SUDOKUPAD_HAR", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert render_real.default_har() == Path(renderer_default_har())


@needs_app
@needs_playwright
def test_a_real_state_render_repeated_launches_nothing(tmp_path: Path) -> None:
    first, again = tmp_path / "first.png", tmp_path / "again.png"
    render_real.screenshot([(STATE_FIXTURE, first, ["sl:r3c1", "vl:2"])], grid=True)
    with no_renderer() as launched:
        render_real.screenshot([(STATE_FIXTURE, again, ["sl:r3c1", "vl:2"])], grid=True)
    assert launched == []
    assert again.read_bytes() == first.read_bytes()
