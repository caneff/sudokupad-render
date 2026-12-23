# Folding this repo into sudokupad-art, or pinning Playwright here

sudokupad-render stays its own repo, and it runs the globally installed
Playwright, found with `npm root -g`. sudokupad-art keeps its own copies of a
few test helpers that `testkit.py` also has.

## Why this is out of scope

**Folding back.** sudokupad-art is not the only consumer. The `sp-link`,
`solve-guide` and `create-lmd-page` skills run this repo, and sudoku-kit reads
SudokuPad links through it once caneff/sudoku-kit#177 lands. Folding it back
would make each of them depend on the art repo.

**A local Playwright.** It would add a `package.json` and an npm install to
every setup. Consumers install a Python package, so they would not get this
repo's `node_modules`. Measured 2026-12-23: `npm root -g` takes 0.12 to 0.15 s
per `screenshot()` call, against about 3.3 s for a one-board render. No failure
caused by the global install was found in either repo's Playwright tickets or
the friction log.

**The Python and Node split.** SudokuPad's own code runs in Node or a browser,
so the JavaScript half has to exist.

**Shared test helpers.** About 60 lines are duplicated. Sharing them means
shipping `testkit.py` in the installed package, which ties sudokupad-art's
tests to this repo's internals. No failure was traced to the copies.

Revisit if a Playwright version mismatch breaks a render, or if the helper
copies drift and hide a bug.

## Prior requests

- #8: "Reevaluate keeping sudokupad-render as a separate repo and its npm root -g bridge"
