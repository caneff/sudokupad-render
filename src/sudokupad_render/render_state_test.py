"""State renders: `screenshot()` applies SudokuPad actions to a puzzle, then shoots it.

These drive the real app, replayed from the HAR on this machine, over a made-up 4x4
fixture (`fixtures/state/white-dot.json`: givens 1 at r1c1 and 3 at r2c3, a white dot
between r1c2 and r1c3), and assert pixel facts read off the PNG through its viewBox.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from subprocess import CompletedProcess, run

import pytest

from sudokupad_render import codec, render_real
from sudokupad_render.testkit import (
    ENV,
    SCRIPT,
    STATE_FIXTURE,
    needs_app,
    needs_node,
    needs_playwright,
    rgba,
)

FIXTURE = STATE_FIXTURE
CELL = 64  # svg units per cell; the grid's corner is at 0,0


@dataclass
class Board:
    """A rendered board: its pixels and the viewBox that maps cells onto them."""

    width: int
    height: int
    data: bytes
    viewbox: tuple[float, float, float, float]

    def to_pixel(self, x: float, y: float) -> tuple[int, int]:
        """The pixel under svg point (x, y)."""
        vx, vy, vw, vh = self.viewbox
        return int((x - vx) / vw * self.width), int((y - vy) / vh * self.height)

    def rgb(self, px: int, py: int) -> tuple[int, int, int]:
        i = (py * self.width + px) * 4
        r, g, b = self.data[i : i + 3]
        return r, g, b

    def pixel(self, x: float, y: float) -> tuple[int, int, int]:
        """The colour at svg point (x, y)."""
        return self.rgb(*self.to_pixel(x, y))

    def count(
        self, predicate: Callable[[tuple[int, int, int]], bool], row: int, col: int
    ) -> int:
        """How many pixels of cell r<row>c<col> (1-based) satisfy `predicate`."""
        x0, y0 = self.to_pixel((col - 1) * CELL, (row - 1) * CELL)
        x1, y1 = self.to_pixel(col * CELL, row * CELL)
        return sum(
            predicate(self.rgb(px, py)) for py in range(y0, y1) for px in range(x0, x1)
        )


def board(png: Path) -> Board:
    viewbox = render_real.viewbox_file(png).read_text().split()
    width, height, data = rgba(png)
    vx, vy, vw, vh = (float(v) for v in viewbox)
    return Board(width, height, data, (vx, vy, vw, vh))


def blue(rgb: tuple[int, int, int]) -> bool:
    """SudokuPad's entered-digit blue, loosely: far more blue than red."""
    r, g, b = rgb
    return b > 150 and r < 100 and b - g > 40


def state(tmp_path: Path, *requests: list[str]) -> list[Board]:
    """Render the fixture once per action list, in one call, and read each board."""
    pngs = [tmp_path / f"state-{i}.png" for i in range(len(requests))]
    render_real.screenshot(
        [(FIXTURE, png, actions) for png, actions in zip(pngs, requests, strict=True)],
        grid=True,
        viewbox=True,
    )
    return [board(png) for png in pngs]


@needs_app
@needs_playwright
def test_an_entered_digit_draws_blue_in_its_cell(tmp_path: Path) -> None:
    (shot,) = state(tmp_path, ["sl:r3c1", "vl:2"])
    assert shot.count(blue, 3, 1) > 50
    assert shot.count(blue, 3, 2) == 0


SOLVER_Q = (197, 224, 252)  # solver colour `q`, read off a render of this fixture
WHITE = (255, 255, 255)
DOT = (2 * CELL, CELL / 2)  # the white dot's centre: on the r1c2/r1c3 edge


def red(rgb: tuple[int, int, int]) -> bool:
    """A conflict-checker red, loosely: a conflicting cell fills (217, 156, 156)."""
    r, g, b = rgb
    return r - g > 40 and r - b > 40


@needs_app
@needs_playwright
def test_a_solver_colour_draws_under_the_white_dot_whose_centre_stays_white(
    tmp_path: Path,
) -> None:
    (shot,) = state(tmp_path, ["sl:r1c2", "sl:r1c3", "co:q"])
    x, y = DOT
    assert shot.pixel(x, y) == WHITE
    assert shot.pixel(x - 14, y) == SOLVER_Q  # just outside the dot, in r1c2
    assert shot.pixel(x + 14, y) == SOLVER_Q  # and in r1c3


@needs_app
@needs_playwright
def test_a_digit_over_a_solver_colour_is_outlined_in_white(tmp_path: Path) -> None:
    (shot,) = state(tmp_path, ["sl:r4c1", "co:q", "vl:2"])
    assert shot.count(lambda rgb: rgb == SOLVER_Q, 4, 1) > 1000
    # The outline is a translucent white, so it reads as lighter than the colour.
    assert shot.count(lambda rgb: rgb[0] > 225 and rgb[1] > 235, 4, 1) > 500


@needs_app
@needs_playwright
def test_a_conflicting_digit_draws_no_red(tmp_path: Path) -> None:
    (shot,) = state(tmp_path, ["sl:r1c4", "vl:1"])  # r1c1's given is a 1
    assert shot.count(blue, 1, 4) > 50
    assert not any(shot.count(red, row, col) for row in (1, 2) for col in range(1, 5))


@needs_app
@needs_playwright
def test_a_batch_renders_each_request_in_its_own_state(tmp_path: Path) -> None:
    first, second = state(tmp_path, ["sl:r3c1", "vl:2"], ["sl:r4c4", "vl:4"])
    assert first.count(blue, 3, 1) > 50
    assert first.count(blue, 4, 4) == 0
    assert second.count(blue, 4, 4) > 50
    assert second.count(blue, 3, 1) == 0


@needs_app
@needs_playwright
@pytest.mark.parametrize(
    ("lead", "action", "reason"),
    [
        ("ds", "zz:1", "is not a SudokuPad action"),
        ("ds", "sl:r9c9", "selects a cell off the board"),
        ("ds", "sl:r1c1r5c1", "selects a cell off the board"),
        ("ds", "vl:2", "has no cell selected"),
        ("ds", "cl", "has no cell selected"),
        ("sl:r2c2", "co:Z", "is not a solver colour (0-9, a-t)"),
    ],
    ids=[
        "unknown",
        "off-board",
        "partly-off-board",
        "nothing-selected",
        "clear-nothing-selected",
        "off-palette",
    ],
)
def test_a_bad_action_fails_the_batch_naming_the_request_and_the_action(
    tmp_path: Path, lead: str, action: str, reason: str
) -> None:
    good, bad = tmp_path / "good.png", tmp_path / "bad.png"
    with pytest.raises(render_real.RenderError) as e:
        render_real.screenshot(
            [(FIXTURE, good, ["sl:r3c1", "vl:2"]), (FIXTURE, bad, [lead, action])],
            grid=True,
        )
    assert e.value.png == bad
    assert str(bad) in str(e.value)
    assert f'action 2, "{action}", {reason}' in str(e.value)
    assert good.exists()
    assert not bad.exists()


def run_command(*args: str, stdin: str | None = None) -> CompletedProcess[str]:
    """`render_real.js` run with `args`, the way `screenshot` launches it."""
    return run(  # noqa: S603 -- node from PATH, the test's own arguments
        ["node", SCRIPT, *args],  # noqa: S607 -- node as the renderer launches it
        env=ENV,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@needs_node
@pytest.mark.parametrize(
    ("args", "stdin", "message"),
    [
        (["a.scl.txt", "a.png"], "[]", "no src/out pair goes beside it"),
        ([], "[]", "needs a non-empty JSON list"),
        ([], '[{"src": "a", "out": "b", "actions": "vl:1"}]', "entry 1 is not"),
        ([], '[{"src": "a"}]', "entry 1 is not"),
        ([], '[{"out": "b"}]', "entry 1 is not"),
    ],
    ids=["pairs-beside", "empty", "actions-not-a-list", "no-out", "no-src"],
)
def test_the_command_refuses_a_malformed_batch_before_launching(
    args: list[str], stdin: str, message: str
) -> None:
    result = run_command("--local", "--requests", "-", *args, stdin=stdin)
    assert result.returncode == 2
    assert message in result.stderr


@needs_app
@needs_playwright
def test_the_command_fails_a_bad_action_naming_the_output_and_the_action(
    tmp_path: Path,
) -> None:
    scl = tmp_path / "p.scl.txt"
    scl.write_text(codec.dump_scl(json.loads(FIXTURE.read_text())))
    out = tmp_path / "out.png"
    batch = tmp_path / "batch.json"
    batch.write_text(
        json.dumps([{"src": str(scl), "out": str(out), "actions": ["sl:r5c1"]}])
    )
    result = run_command("--local", "--requests", str(batch))
    assert result.returncode == 1
    assert f'{out}: action 1, "sl:r5c1", selects a cell off the board' in (
        result.stderr
    )
    assert not out.exists()
