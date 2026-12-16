# sudokupad-render

SudokuPad's offline renderer: the real app, replayed from a recording, drawing
a puzzle or a solver state on it.

## Language

**HAR**:
The recording of SudokuPad's app that a render replays instead of reaching the
network, shared with sudokupad-scripts, which owns it. It is SudokuPad's code
and never enters a repo.
_Avoid_: Cache, snapshot

**State render**:
A render that applies an action list to the loaded puzzle before the
screenshot, so SudokuPad draws a solver's entered digits, marks and colours.
_Avoid_: Solve render, annotated render

**Action string**:
One SudokuPad action as the app's own action API takes it, such as `sl:r5c1`
(select a cell), `vl:5` (enter a digit) or `cd:3` (toggle a centre mark).
_Avoid_: Command, keystroke
