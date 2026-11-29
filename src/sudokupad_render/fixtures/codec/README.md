# Codec fixtures — real links, one request each

- `ctc-link.txt` — a `sudokupad.app/ctc…` link ("Yeeted Digits" decodes from it), found on 2026-10-03 as an
  indexed SudokuPad page (web search "sudokupad.app/ctc"; its source URL is `https://sudokupad.app/` followed by
  the whole file content, which is the link). SudokuPad's own loader (`puzzleloader.js`,
  `PuzzleFormats`: `{prefix: 'scl', alias: ['ctc'], parse: parsePuzzleScl}`) parses `ctc` exactly as `scl`;
  `codec` still sends a `ctc` link through the loader, which moves a `metadata` object into cages (`codec._hoist_metadata` moves it back).
- `fpuz-link.txt` — a `sudokupad.app/fpuz…` link ("Trifecta" by Jeet Sampat: nine-cell cages and
  non-consecutive), found on 2026-10-03 as an indexed SudokuPad page (web search "sudokupad.app/fpuzzlesN4Ig";
  its source URL is `https://sudokupad.app/` followed by the whole file content). It uses the `fpuz` prefix, not
  `fpuzzles`; the loader treats them as one form, and `test_codec.py` builds an `fpuzzles` link of its own. SudokuPad's loader aliases `fpuz` and `fpuzzles`
  (`{prefix: 'fpuz', alias: ['fpuzzles'], parse: parsePuzzleFpuz}`).

Both decode through SudokuPad's own loader (`sudokupad_loader.js`, which runs `PuzzleLoader.parsePuzzleData` over the
app files of the recording `render_real.js` replays): `test_codec.py` needs that recording and skips without it. The
conversion is SudokuPad's own; `codec` only moves the loader's title, author, rules, solution and solve-message cages into
`metadata` (`_hoist_metadata`).
