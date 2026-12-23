# Decoding f-puzzles and compact scl links in pure Python

`codec.decode` reads a plain-JSON `scl` body itself and hands every other form
(`ctc`, `fpuzzles`, `fpuz`, a compact `scl` body) to SudokuPad's own
`PuzzleLoader`, run in `node` over the HAR. There is no Python decoder for
those forms.

## Why this is out of scope

A Python decoder would reimplement SudokuPad's parser: the f-puzzles
conversion and the compact-key expansion. SudokuPad changes its app without
notice, so the copy would drift, and a drifted decoder can return a wrong
puzzle without failing. Running SudokuPad's own code avoids that.

The request's gain was sudoku-kit tests that run in CI, where there is no HAR.
Those tests carry a skip mark (`needs_app`) there and run on the development
machine, which has both `node` and the HAR.

Revisit if a caller has to decode one of these forms where `node` or the HAR
cannot be had.

## Prior requests

- #6: "Unify SudokuPad codec, add pure-Python decode, and share DOM canary"
