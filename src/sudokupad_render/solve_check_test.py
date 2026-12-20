"""The solve check: typing a puzzle's solution into the replayed app.

The browser tests drive the real app over a made-up 4x4
(`fixtures/state/solve-check.json`, givens at r1c1 and r2c3) and read what a solver
sees: the solved dialog and the conflict marks.
"""

import json
from pathlib import Path

import pytest

from sudokupad_render import codec
from sudokupad_render.solve_check import SolveResult, solution_cells, solve_check
from sudokupad_render.testkit import ROOT, needs_app, needs_playwright

FIXTURE = Path(ROOT) / "fixtures" / "state" / "solve-check.json"


def puzzle() -> dict:
    return json.loads(FIXTURE.read_text())


def test_solution_cells_skip_givens_and_unchecked_cells() -> None:
    p = puzzle()
    p["metadata"]["solution"] = "1?3434?2.1431321"
    cells = solution_cells(p)
    assert (1, 1) not in cells  # a given
    assert (2, 3) not in cells  # a given
    assert (1, 2) not in cells  # `?`
    assert (3, 1) not in cells  # `.`
    assert cells[(1, 3)] == 3
    assert cells[(1, 4)] == 4
    assert len(cells) == 16 - 2 - 2


def test_solution_cells_name_a_puzzle_with_no_solution() -> None:
    p = puzzle()
    del p["metadata"]["solution"]
    with pytest.raises(ValueError, match="no solution string"):
        solution_cells(p)


def test_solution_cells_refuse_a_solution_that_does_not_fit_the_board() -> None:
    p = puzzle()
    p["metadata"]["solution"] = "123"
    with pytest.raises(ValueError, match="3 characters"):
        solution_cells(p)


@pytest.fixture
def scl(tmp_path: Path) -> Path:
    path = tmp_path / "solve-check.scl.txt"
    path.write_text(codec.dump_scl(puzzle()))
    return path


@needs_app
@needs_playwright
def test_typing_the_solution_opens_the_solved_dialog(scl: Path) -> None:
    result = solve_check(scl, solution_cells(puzzle()))
    assert result == SolveResult(solved=True, conflicts=0)


@needs_app
@needs_playwright
def test_one_wrong_digit_shows_conflicts_and_no_dialog(scl: Path) -> None:
    cells = solution_cells(puzzle())
    cells[(4, 4)] = 2  # r4c3 holds 2
    result = solve_check(scl, cells)
    assert not result.solved
    assert result.conflicts >= 1


@needs_app
@needs_playwright
def test_a_missing_cell_leaves_the_puzzle_unsolved_without_conflicts(
    scl: Path,
) -> None:
    cells = solution_cells(puzzle())
    del cells[(4, 4)]
    assert solve_check(scl, cells) == SolveResult(solved=False, conflicts=0)
