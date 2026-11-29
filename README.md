# sudokupad-render

SudokuPad's offline renderer as a library: draw a puzzle, or a solver state on
it, with the real app replayed from a HAR. Private.

Setup, commands and rules for agents: `AGENTS.md`. Spec:
caneff/sudokupad-art#475.

## Develop

    uv sync
    just check

## From Python

    from sudokupad_render.render_real import screenshot
    screenshot([("puzzle.scl.txt", "puzzle.png")])

`screenshot` takes `(source, png)` pairs: a `.url.txt` load link, a `.json` puzzle or an
scl file. It runs `render_real.js` with the global `playwright` on `NODE_PATH`, one warm
browser per launch, and raises `RenderError` naming the first output that failed.

### State renders

    screenshot([("puzzle.scl.txt", "before.png", []),
                ("puzzle.scl.txt", "after.png", ["sl:r5c1", "vl:5", "ds", "sl:r1c2", "co:q"])])

A triple `(source, png, actions)` is a state render: the action strings go through
SudokuPad's own `act` after the puzzle loads and its dialogs close, then a deselect, so the
app draws its blue digits, centre (`cd:`) and corner (`pm:`) marks and solver colours
(`co:`, palette `0`-`9`, `a`-`t`). `sl:` adds to the selection, so deselect (`ds`) between
cells. Rows and columns index the puzzle's whole cell array, outside
cells included: on a puzzle with a row and column of outside cells above and left of the
core, the core's top-left cell is `r2c2`. A state render also sets `setting-outlinesondigits=1` and
`setting-conflictchecker=0`. An unknown action, a selection off the board, a colour outside
the palette, or a mark, colour or clear with nothing selected fails the render, naming the
output and the action, and writes no PNG. An action the app takes that changes nothing (a
digit typed over a given) is not caught.

Each request loads on a fresh page in its own browser context. State renders are cached
under `~/.cache/sudokupad-render/` (`$SUDOKUPAD_RENDER_CACHE` moves it), keyed by the
source's text, the actions, the flags, the HAR's bytes and the renderer's code; a call
whose every render is cached launches nothing. Renders without actions are not cached.

## Cosmetics

Add arrows, circles and small text labels to a puzzle file, so SudokuPad draws them:

    from sudokupad_render import codec, cosmetics
    puzzle = codec.load("puzzle.scl.txt")
    cosmetics.add_line(puzzle, [(0.5, 0.5), (0.5, 3)], color="#ff0000", thickness=8, arrowhead=True)
    cosmetics.add_overlay(puzzle, (2.5, 2.5), width=1, height=1, background_color="#00000000", border_color="#0000ff", thickness=4, rounded=True)
    cosmetics.add_text(puzzle, (3.5, 0.5), "A", font_size=40, color="#0000ff")
    cosmetics.save_scl(puzzle, "out/marked.scl.txt")

Positions are `(row, col)` in cell units: the grid spans `0..N` and a cell's centre is `r + 0.5`.
A line is stroke-only (`color`, `thickness`, `wayPoints`, `target: "overlay"`); `arrowhead`
adds a second line of two wings. An overlay is a rectangle drawn in front of the grid
(`center`, `width`, `height`, `rounded`, `backgroundColor`, and `borderColor` and `thickness`
when given); SudokuPad fills a 6-digit colour at half opacity; 8 digits with alpha `ff` (`#00ff00ff`) are solid. Text is an overlay of size 0 with `text`,
`fontSize` (pixels; a cell is 64) and `color`. Render the saved file with `screenshot`.

## The SCL codec

Puzzle data is an lz-string blob.

- **Decode**: fetch `https://sudokupad.app/api/puzzle/<id>`, strip the leading
  `scl`, then `lzstring.decompressFromBase64(rest)` → JSON.
- **Encode**: `"scl" + lzstring.compressToBase64(json.dumps(d, separators=(",",":")))`.
- **Load a result**: append the `scl…` string to `https://sudokupad.app/`.

`sudokupad_render.codec` does all of this. Size never limits the art: a puzzle past the load-URL cap
below ships through a short link.

## Verify against the real render

There is no local previewer. An earlier `preview.py` re-implemented SudokuPad's
drawing and kept lying: it drew a `rounded` full-cell underlay as a square (the
app draws a circle), drew underlays at half opacity (the app draws them near
solid), and read wayPoints as `[x, y]` so every line came out transposed. A
previewer you have to double-check is worse than none, so it was removed. Always
screenshot the real app:

    npm i -g playwright && npx playwright install chromium      # once
    NODE_PATH="$(npm root -g)" node src/sudokupad_render/render_real.js out/foo.url.txt out/foo_real.png

Usage: `render_real.js [--record] [--har <file>] [--local [--grid]] [--viewbox] (<src> <out.png> [<src> <out.png> ...] | --requests <file.json | ->)`.
`--requests` takes the batch as a JSON list of `{"src", "out", "actions"?}` (`-` reads stdin); an entry with
`actions` is a state render (above).
`--viewbox` also writes the board svg's viewBox beside each PNG (`out.viewbox`, `x y w h`; a cell is 64 units, the
grid's corner is 0,0), which is how sudokupad-art's `render_compare.py --zoom` turns cells into pixels.
Then read `out/foo_real.png`. It loads the puzzle in Chrome, dismisses the intro
modal, waits until the board SVG stops changing, and captures it (`svg#svgrenderer`). The PNG
is written to a temp name and renamed, and a blank or clipped capture exits non-zero naming the
file and writes nothing, so a batch stops at the first bad pair. Pass more `src out` pairs
to shoot a batch in one warm browser — about 1.4 s per puzzle, so a color-variant
loop stays quick:

    NODE_PATH="$(npm root -g)" node src/sudokupad_render/render_real.js out/a.url.txt out/a.png out/b.url.txt out/b.png

`--local` renders a `.scl.txt` file instead of a link, with no short link published, and hides SudokuPad's cell grid (`--grid` keeps it; the LMD archive does):
the browser's request for the puzzle is answered with the file's scl, so any size
loads (the long-URL cap is Cloudflare's: online, a link past it fails at once with `HTTP 431`; a replay serves the
recorded page, so a long `scl…` link loads offline, and `--record` is where the 431 shows).

    NODE_PATH="$(npm root -g)" node src/sudokupad_render/render_real.js --local out/foo.scl.txt out/foo_real.png

### Offline renders

A render makes no network request. SudokuPad's own app still draws the board (we never re-implement it),
but it is replayed from a recording, a HAR, through Playwright's `routeFromHAR`. The HAR is
the one `--har <file>` names, else `$SUDOKUPAD_HAR`, else `~/.cache/sudokupad-art/sudokupad.har`. It is
SudokuPad's code, which is not open source, so it never goes in the repo (`*.har` is git-ignored) or
anywhere public. Its absence is an error that says so.

- A request the HAR does not hold fails the render, exits non-zero and names the URL, and writes no PNG.
  It never falls back to the network. Cookiebot, analytics, Google Tag Manager and SudokuPad's
  solve-counter host are aborted instead and never fail a render.
- The page's HTML is served for any puzzle path, because `--local` loads a new `local-<time>` path each time
  and the page is the same document for every id (sudokupad-art `docs/research/2026-10-04-offline-render-har.md`).
  The puzzle request is answered from your file ahead of the HAR, and a HAR never holds one.
- **Short links are refused.** Expanding `sudokupad.app/<id>` is the app's request for `api/puzzle/<id>`, a
  lookup on SudokuPad's server. Offline renders take `.scl.txt` files (`--local`) and links carrying the full
  `scl…`; fetch a short link first (`codec.load`, or the archive's saved scl) and render the saved file.
- **Record, and re-record to refresh.** `--record` renders online and adds what the app loaded to the HAR
  (an existing HAR keeps its other entries; delete it first to start over; recorders finishing together
  each keep theirs, through a `<har>.lock` file). Record across puzzles that use the features we render,
  so the files they load lazily land in it: the fixtures in `src/sudokupad_render/fixtures/har/` cover fog, emoji (`emoji-archive` is
  the set the LMD archive draws), a solved puzzle (its dialog loads `images/toby-icon.png` and
  `images/sventoby-icon.png`) and a puzzle font (SudokuPad's `?puzzlefont=`), one command each because `--local`
  applies to every pair:

        NODE_PATH="$(npm root -g)" node src/sudokupad_render/render_real.js --record --local src/sudokupad_render/fixtures/har/plain.scl.txt out/a.png src/sudokupad_render/fixtures/har/fog.scl.txt out/b.png src/sudokupad_render/fixtures/har/emoji.scl.txt out/c.png src/sudokupad_render/fixtures/har/emoji-archive.scl.txt out/e.png src/sudokupad_render/fixtures/har/solved.scl.txt out/f.png
        NODE_PATH="$(npm root -g)" node src/sudokupad_render/render_real.js --record src/sudokupad_render/fixtures/har/font.url.txt out/d.png

  A render that fails naming a missing URL (an emoji nobody recorded, a font) is fixed the same way: `--record`
  the puzzle that needs it. A new SudokuPad version is a re-record.
- **An image a puzzle embeds** (its `bgimage`, such as `i.imgur.com/7ftpArF.png` in archive puzzle 000KFK) is
  puzzle content, not analytics, and `--record` keeps it like any other response (`BLOCKED_HOSTS` is the only
  list it drops). SudokuPad HEADs such an image before drawing it, and Chrome reports a replayed HEAD as
  aborted although its 200 went through; the replay ignores that report, since only a request that got no
  response is missing. A third-party image therefore needs the puzzle itself recorded once:
  `node src/sudokupad_render/render_real.js --record --local <link>.scl.txt out/x.png`.
