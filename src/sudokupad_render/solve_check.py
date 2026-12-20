"""Python side of `solve_check.js`: type a solution into a puzzle in the replayed app
and see what a solver would."""

import json
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from sudokupad_render import render_real
from sudokupad_render.render_real import RenderError

SCRIPT = Path(__file__).parent / "solve_check.js"
UNCHECKED = "?."  # a solution character that checks nothing


class SolveResult(NamedTuple):
    """What typing a solution did: `solved` is whether the solved dialog opened,
    `conflicts` how many conflict marks showed."""

    solved: bool
    conflicts: int


def solution_cells(puzzle: dict) -> dict[tuple[int, int], int]:
    """The cells a solver types to solve `puzzle`, as `{(row, col): digit}`.

    `puzzle` is a decoded one (`cells` and `metadata.solution`); rows and columns
    count from 1 over the whole board, outside cells included. These are the cells
    whose solution character checks something (not `?` or `.`), minus the cells that
    already hold a given. Raises `ValueError` when the puzzle has no solution string,
    or one that does not fit its board.
    """
    solution = puzzle.get("metadata", {}).get("solution")
    if not solution:
        msg = "the puzzle has no solution string, so there is nothing to type"
        raise ValueError(msg)
    grid = puzzle["cells"]
    width = len(grid[0])
    if len(solution) != len(grid) * width:
        msg = (
            f"the solution has {len(solution)} characters, "
            f"but the board has {len(grid)}x{width} cells"
        )
        raise ValueError(msg)
    return {
        (i // width + 1, i % width + 1): int(ch)
        for i, ch in enumerate(solution)
        if ch not in UNCHECKED and "value" not in grid[i // width][i % width]
    }


def solve_check(puzzle: Path, cells: Mapping[tuple[int, int], int]) -> SolveResult:
    """Type `cells` into the scl file `puzzle` in the replayed app, as a solver does.

    `cells` is `{(row, col): digit}`, counting from 1. Reports whether the solved
    dialog opened and how many conflict marks show. One browser process per call: only
    the first puzzle loaded in a page session takes typed input. Raises `RenderError`
    when the app fails to load the puzzle.
    """
    request = {
        "src": str(puzzle),
        "cells": [[r, c, d] for (r, c), d in sorted(cells.items())],
    }
    done = subprocess.run(  # noqa: S603
        ["node", str(SCRIPT), "-"],  # noqa: S607
        env=render_real.node_env(),
        input=json.dumps(request),
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        reason = done.stderr.strip() or f"solve_check.js exited {done.returncode}"
        raise RenderError(None, reason)
    try:
        result = json.loads(done.stdout)
        return SolveResult(result["solved"], result["conflicts"])
    except (ValueError, KeyError) as e:
        reason = f"solve_check.js printed no result ({e}): {done.stdout[:200]!r}"
        raise RenderError(None, reason) from e
