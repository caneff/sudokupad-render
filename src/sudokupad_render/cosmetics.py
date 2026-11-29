"""Cosmetic marks on a puzzle file: lines (with an arrowhead option), overlays, text.

A caller loads a puzzle (`codec.load`), adds marks here and saves it with
`save_scl`; SudokuPad draws them. Coordinates are `(row, col)` in cell units (the
grid spans `0..N`, a cell's centre is `r + 0.5`), the same order as the README's
`wayPoints` and overlay `center`. The field names are the puzzle file's own.
"""

import math
from collections.abc import Sequence
from pathlib import Path

from sudokupad_render import codec

Point = tuple[float, float]
_WING_ANGLE = math.radians(45)  # an arrowhead's wings sweep back this far each side


def _line(way_points: list[list[float]], color: str, thickness: float) -> dict:
    return {
        "color": color,
        "thickness": thickness,
        "wayPoints": way_points,
        "target": "overlay",
    }


def add_line(
    puzzle: dict,
    way_points: Sequence[Point],
    *,
    color: str,
    thickness: float,
    arrowhead: bool = False,
    head_length: float = 0.3,
) -> None:
    """Append a stroke-only overlay line through `way_points`.

    With `arrowhead`, a second line is appended: two wings `head_length` cells
    long, ending on the last point, swept back 45 degrees either side of the
    last segment.
    """
    points = [[row, col] for row, col in way_points]
    if len(points) < 2:
        raise ValueError("a line needs at least two points")
    if arrowhead and points[-2] == points[-1]:
        raise ValueError("an arrowhead needs a last segment with a direction")
    lines = puzzle.setdefault("lines", [])
    lines.append(_line(points, color, thickness))
    if arrowhead:
        (r0, c0), (r1, c1) = points[-2], points[-1]
        length = math.hypot(r1 - r0, c1 - c0)
        ur, uc = (r1 - r0) / length, (c1 - c0) / length
        cos, sin = math.cos(_WING_ANGLE), math.sin(_WING_ANGLE)

        def wing(side: int) -> list[float]:
            return [
                r1 - head_length * (ur * cos - side * uc * sin),
                c1 - head_length * (uc * cos + side * ur * sin),
            ]

        lines.append(_line([wing(1), [r1, c1], wing(-1)], color, thickness))


def add_overlay(
    puzzle: dict,
    center: Point,
    *,
    width: float,
    height: float,
    background_color: str,
    border_color: str | None = None,
    thickness: float | None = None,
    rounded: bool = False,
) -> None:
    """Append a filled rectangle drawn in front of the grid.

    `border_color` and `thickness` are left out unless given. SudokuPad fills a
    6-digit `background_color` at half opacity; 8 digits, alpha `ff`, are solid.
    """
    overlay: dict = {
        "center": list(center),
        "width": width,
        "height": height,
        "rounded": rounded,
        "backgroundColor": background_color,
    }
    if border_color is not None:
        overlay["borderColor"] = border_color
    if thickness is not None:
        overlay["thickness"] = thickness
    puzzle.setdefault("overlays", []).append(overlay)


def add_text(
    puzzle: dict, center: Point, text: str, *, font_size: float, color: str
) -> None:
    """Append `text` as a zero-size overlay anchored at `center`.

    `font_size` is in pixels (a cell is 64).
    """
    puzzle.setdefault("overlays", []).append(
        {
            "center": list(center),
            "width": 0,
            "height": 0,
            "text": text,
            "fontSize": font_size,
            "color": color,
        }
    )


def save_scl(puzzle: dict, path: str | Path) -> Path:
    """Write `puzzle` as an `.scl.txt` file at `path`; return the path.

    The parent directory is made if needed.
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(codec.dump_scl(puzzle))
    return out
