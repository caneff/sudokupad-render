"""Tests for cosmetics: lines, overlays and overlay text added to a puzzle file."""

import copy
import math
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from sudokupad_render import codec, cosmetics
from sudokupad_render.render_real import screenshot
from sudokupad_render.testkit import count_pixels, needs_app, needs_playwright

PLAIN = Path(__file__).parent / "fixtures" / "har" / "plain.scl.txt"

RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)


def _plain() -> dict:
    return codec.load(str(PLAIN))


def test_add_line_appends_an_overlay_line_in_row_col_cell_units() -> None:
    puzzle = {"lines": [{"color": "#000f", "thickness": 1, "d": "M0 0 L1 1"}]}

    cosmetics.add_line(puzzle, [(0.5, 0.5), (2.5, 1.5)], color="#ff0000", thickness=6)

    assert puzzle["lines"][1:] == [
        {
            "color": "#ff0000",
            "thickness": 6,
            "wayPoints": [[0.5, 0.5], [2.5, 1.5]],
            "target": "overlay",
        }
    ]
    assert len(puzzle["lines"]) == 2


def test_add_line_makes_the_lines_list_when_the_puzzle_has_none() -> None:
    puzzle: dict = {}

    cosmetics.add_line(puzzle, [(0, 0), (1, 1)], color="#ff0000", thickness=6)

    assert len(puzzle["lines"]) == 1


def test_arrowhead_adds_a_second_line_in_the_shafts_colour_and_thickness() -> None:
    puzzle: dict = {}

    cosmetics.add_line(
        puzzle,
        [(1.0, 0.5), (1.0, 2.5)],
        color="#ff0000",
        thickness=6,
        arrowhead=True,
    )

    shaft, head = puzzle["lines"]
    assert shaft["wayPoints"] == [[1.0, 0.5], [1.0, 2.5]]
    assert (head["color"], head["thickness"], head["target"]) == (
        "#ff0000",
        6,
        "overlay",
    )


def test_arrowhead_needs_a_direction_and_a_failed_add_leaves_the_puzzle_alone() -> None:
    puzzle: dict = {}

    with pytest.raises(ValueError, match="direction"):
        cosmetics.add_line(
            puzzle, [(1, 1), (1, 1)], color="#ff0000", thickness=6, arrowhead=True
        )
    with pytest.raises(ValueError, match="two points"):
        cosmetics.add_line(puzzle, [(1, 1)], color="#ff0000", thickness=6)

    assert puzzle == {}


@given(
    r0=st.floats(-5, 5),
    c0=st.floats(-5, 5),
    angle=st.floats(0, 2 * math.pi),
    length=st.floats(0.5, 5),
    head=st.floats(0.1, 1),
)
def test_arrowhead_wings_sweep_back_45_degrees_each_side_in_any_direction(
    r0: float, c0: float, angle: float, length: float, head: float
) -> None:
    r1, c1 = r0 + length * math.sin(angle), c0 + length * math.cos(angle)
    puzzle: dict = {}

    cosmetics.add_line(
        puzzle,
        [(r0, c0), (r1, c1)],
        color="#ff0000",
        thickness=6,
        arrowhead=True,
        head_length=head,
    )

    left, tip, right = puzzle["lines"][1]["wayPoints"]
    assert tip == [r1, c1]
    back = math.atan2(r0 - r1, c0 - c1)  # from the tip back along the shaft
    swept = []
    for wing in (left, right):
        assert math.hypot(wing[0] - r1, wing[1] - c1) == pytest.approx(head)
        turn = math.atan2(wing[0] - r1, wing[1] - c1) - back
        swept.append((turn + math.pi) % (2 * math.pi) - math.pi)
    assert sorted(swept) == pytest.approx([-math.pi / 4, math.pi / 4])


def test_add_overlay_carries_the_border_colour() -> None:
    puzzle: dict = {}

    cosmetics.add_overlay(
        puzzle,
        (1.5, 2.5),
        width=1,
        height=1,
        background_color="#00000000",
        border_color="#0000ff",
        thickness=4,
        rounded=True,
    )

    assert puzzle["overlays"] == [
        {
            "center": [1.5, 2.5],
            "width": 1,
            "height": 1,
            "rounded": True,
            "backgroundColor": "#00000000",
            "borderColor": "#0000ff",
            "thickness": 4,
        }
    ]


def test_add_overlay_leaves_out_an_unset_border() -> None:
    puzzle: dict = {"overlays": [{"center": [0, 0]}]}

    cosmetics.add_overlay(
        puzzle, (1.5, 1.5), width=1, height=1, background_color="#00ff00"
    )

    added = puzzle["overlays"][1]
    assert "borderColor" not in added
    assert "thickness" not in added
    assert added["rounded"] is False


def test_add_text_is_a_zero_size_overlay_with_text() -> None:
    puzzle: dict = {}

    cosmetics.add_text(puzzle, (2.5, 3.5), "A", font_size=40, color="#0000ff")

    assert puzzle["overlays"] == [
        {
            "center": [2.5, 3.5],
            "width": 0,
            "height": 0,
            "text": "A",
            "fontSize": 40,
            "color": "#0000ff",
        }
    ]


def test_save_scl_writes_what_load_reads_back(tmp_path: Path) -> None:
    puzzle = _plain()
    cosmetics.add_line(puzzle, [(0.5, 0.5), (1.5, 1.5)], color="#ff0000", thickness=6)
    cosmetics.add_text(puzzle, (2.5, 2.5), "A", font_size=40, color="#0000ff")
    out = tmp_path / "nested" / "p.scl.txt"

    saved = cosmetics.save_scl(puzzle, out)

    assert saved == out
    assert out.read_text() == codec.dump_scl(puzzle)
    assert codec.load(str(out)) == puzzle


def test_a_loaded_then_saved_puzzle_is_unchanged(tmp_path: Path) -> None:
    original = _plain()
    before = copy.deepcopy(original)

    out = cosmetics.save_scl(original, tmp_path / "p.scl.txt")

    assert codec.load(str(out)) == before


@needs_app
@needs_playwright
def test_added_line_overlay_and_text_each_show_in_the_png(tmp_path: Path) -> None:
    plain = cosmetics.save_scl(_plain(), tmp_path / "plain.scl.txt")
    puzzle = _plain()
    cosmetics.add_line(
        puzzle,
        [(0.5, 0.5), (0.5, 3.0)],
        color="#ff0000",
        thickness=8,
        arrowhead=True,
        head_length=0.4,
    )
    cosmetics.add_overlay(
        puzzle,
        (2.5, 2.5),
        width=0.6,
        height=0.6,
        background_color="#00ff00ff",
        border_color="#00ff00",
        thickness=1,
    )
    cosmetics.add_text(puzzle, (3.5, 0.5), "A", font_size=60, color="#0000ff")
    added = cosmetics.save_scl(puzzle, tmp_path / "added.scl.txt")

    screenshot(
        [
            (str(plain), str(tmp_path / "plain.png")),
            (str(added), str(tmp_path / "added.png")),
        ]
    )

    for colour in (RED, GREEN, BLUE):
        assert count_pixels(tmp_path / "plain.png", colour) == 0
        assert count_pixels(tmp_path / "added.png", colour) > 0


@needs_app
@needs_playwright
def test_a_loaded_then_saved_puzzle_renders_the_same(tmp_path: Path) -> None:
    resaved = cosmetics.save_scl(_plain(), tmp_path / "resaved.scl.txt")

    screenshot(
        [(str(PLAIN), str(tmp_path / "a.png")), (str(resaved), str(tmp_path / "b.png"))]
    )

    assert (tmp_path / "a.png").read_bytes() == (tmp_path / "b.png").read_bytes()
