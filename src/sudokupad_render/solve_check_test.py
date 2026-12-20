"""The solve check: typing a puzzle's solution into the replayed app.

The browser tests drive the real app over a made-up 4x4
(`fixtures/state/solve-check.json`, givens at r1c1 and r2c3) and read what a solver
sees: the solved dialog and the conflict marks.
"""

import json
from pathlib import Path

import pytest

from sudokupad_render import codec
from sudokupad_render.render_real import RenderError
from sudokupad_render.solve_check import SolveResult, solution_cells, solve_check
from sudokupad_render.testkit import ROOT, needs_app, needs_playwright

FIXTURE = Path(ROOT) / "fixtures" / "state" / "solve-check.json"


def puzzle() -> dict:
    return json.loads(FIXTURE.read_text())


def test_solution_cells_skip_givens_and_unchecked_cells() -> None:
    p = puzzle()
    p["metadata"]["solution"] = "1?343412.1431321"  # r2c3 is a given with a digit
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


@needs_app
@needs_playwright
def test_a_cell_off_the_board_fails_the_run_naming_it(scl: Path) -> None:
    with pytest.raises(RenderError, match="r9c9 is off the board"):
        solve_check(scl, {(9, 9): 5})


@needs_app
@needs_playwright
def test_a_digit_the_app_does_not_take_fails_the_run_naming_it(scl: Path) -> None:
    with pytest.raises(RenderError, match="r1c1 holds"):
        solve_check(scl, {(1, 1): 4})  # r1c1 is a given 1


@needs_app
@needs_playwright
def test_a_missing_puzzle_file_is_a_render_error(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="no-such"):
        solve_check(tmp_path / "no-such.scl.txt", {(1, 2): 2})


@needs_app
@needs_playwright
def test_a_request_the_recording_lacks_fails_the_run_naming_it(tmp_path: Path) -> None:
    p = puzzle()
    p["metadata"]["bgimage"] = "https://sudokupad.app/images/not-recorded.png"
    path = tmp_path / "bg.scl.txt"
    path.write_text(codec.dump_scl(p))
    with pytest.raises(RenderError, match=r"not-recorded\.png"):
        solve_check(path, solution_cells(p))


@needs_app
@needs_playwright
def test_a_puzzle_with_its_own_solved_message_still_reads_as_solved(
    tmp_path: Path,
) -> None:
    p = puzzle()
    p["metadata"]["msgcorrect"] = "The dark one rises."
    path = tmp_path / "own-message.scl.txt"
    path.write_text(codec.dump_scl(p))
    assert solve_check(path, solution_cells(p)) == SolveResult(solved=True, conflicts=0)


@needs_app
@needs_playwright
def test_a_puzzle_with_no_solution_string_is_not_read_as_solved(
    tmp_path: Path,
) -> None:
    """The app opens its Congrats dialog for any conflict-free grid of such a puzzle."""
    p = puzzle()
    cells = solution_cells(p)
    del p["metadata"]["solution"]
    path = tmp_path / "no-solution.scl.txt"
    path.write_text(codec.dump_scl(p))
    assert solve_check(path, cells) == SolveResult(solved=False, conflicts=0)
