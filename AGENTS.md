# sudokupad-render

SudokuPad's offline renderer as a library: it loads a puzzle in the real app,
replayed from a HAR, and screenshots the board. A state render also applies a
list of SudokuPad actions (entered digits, centre and corner marks, solver
colours) before the screenshot. Spec: caneff/sudokupad-art#475.

## Agent skills

### Issue tracker

Issues live in this repo's GitHub Issues (`caneff/sudokupad-render`), via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default six canonical triage roles, each label string equal to its name. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## The HAR (always on)

- **Never commit a HAR or any other SudokuPad recording.** The HAR is
  SudokuPad's own code, which is not open source, so it never goes into this
  repo or anywhere public: no commit, PR, issue, gist or artifact. `*.har` is
  git-ignored; the HAR lives outside the repo.

## Light mode only (always on)

- Render and design for SudokuPad's light mode only. Ignore dark mode.

## Solution paths (always on)

- **Never publish a solution path.** A solve path for a puzzle never goes into
  a gist, artifact or any other public channel, nor into a commit, PR or issue
  of a public repo. This repo is private, but its work is shared from public
  places. State renders made for a solve guide are made and kept outside every
  repo.
  (Chris, 2026-10-13: "Never ever publish solution paths"; the ruling covers
  every repo, agent-skills#1627.)

## Test puzzles (always on)

- **Test data holds only made-up puzzles or ChinStrap's own** (ChinStrap is
  Chris's setter name). Nobody else's real puzzle goes into a test, fixture,
  corpus, benchmark or live test: not its link, id, grid, rules text, solution
  or picture. A test that needs a real link form encodes a made-up puzzle in
  that form. (Chris, 2026-12-23: "only use chinstrap puzzles or simulated
  ones".)

## Coding standards

`CODING_STANDARDS.md` holds the conventions no gate checks; read it before writing code.

## Commands

- **Full gate — run before calling any task done:** `just check`
- Test: `uv run pytest`
- Type check: `uv run ty check`
- Lint + format: `just fmt`
- Source: `src/sudokupad_render/`; tests are interleaved as `*_test.py` next to the code

## End-to-end seam

`bash tests/all.sh` is the seam: one suite per command, stopping at the first
failure; `--list` prints the suites. `just check` calls it. `--changed <base>`
is accepted and runs the whole seam; nothing is narrowed yet. CI is local:
there are no GitHub workflow files, and the seam is the merge gate.

- **Seam**: `just check`: ruff check, ruff format, ty, shellcheck on the seam
  script, the uv lock check and pytest over `src/` (about 100 s, most of it the
  Chromium tests, which run `render_real.js` with the global `playwright` and
  the HAR on this machine and skip where either is missing)
- **Blind to**: how a render looks to a person: colour, legibility and layout
  are judged by eye from the PNG, not by a test
