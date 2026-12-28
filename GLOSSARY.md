# sudokupad-render

SudokuPad's offline renderer: the real app, replayed from a recording, drawing
a puzzle on it.

## Language

**HAR**:
The recording of SudokuPad's app that a render replays instead of reaching the
network, shared with sudokupad-scripts, which owns it. It is SudokuPad's code
and never enters a repo.
_Avoid_: Cache, snapshot
