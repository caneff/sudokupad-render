# Codec fixtures: made-up puzzles in real link forms

No file here needs a request: each link encodes a made-up puzzle, built with `lzstring` in the form SudokuPad
reads. Each has author "nobody" and a title that says it is a fixture.

- `compact-link.txt` and `compact-link.json`: an `scl` link whose body is the compact format SudokuPad's
  `PuzzleZipper` writes (short keys, empty cell slots, metadata cages), written by hand, and the puzzle it
  decodes to, also written by hand. The rules string holds a `\n` and a `\'` escape.
- `ctc-link.txt`: a `ctc` link around a plain-JSON 9x9 with a `metadata` object holding the title, and the
  author and rules as metadata cages for `codec._hoist_metadata` to move into it. SudokuPad's own loader
  (`puzzleloader.js`, `PuzzleFormats`: `{prefix: 'scl', alias: ['ctc'], parse: parsePuzzleScl}`) parses `ctc`
  exactly as `scl`. `codec` reads a plain-JSON `scl` body itself and sends a `ctc` link through the loader, so
  the test that compares the two forms of this body compares those two paths.
- `fpuz-link.txt`: an `fpuz` link around an f-puzzles 9x9 with title, author, rules, eight nine-cell cages,
  boxes for regions but for r1c3 and r1c4 traded, and non-consecutive, its base64 percent-encoded. It uses the `fpuz` prefix, not `fpuzzles`; the loader treats them
  as one form (`{prefix: 'fpuz', alias: ['fpuzzles'], parse: parsePuzzleFpuz}`), and `codec_test.py` builds an
  `fpuzzles` link of its own.
