"""Python side of `render_real.js`: the environment it runs in and the rules for launching it."""

import json
import os
import subprocess
import sys
from pathlib import Path

from sudokupad_render import codec

SCRIPT = Path(__file__).parent / "render_real.js"


class RenderError(Exception):
    """A render failed, in the renderer's own words. `png` is the output that failed, or None when the
    renderer failed with every output of its launch written."""

    def __init__(self, png, reason):
        super().__init__(reason)
        self.png = png


def node_env():
    """The environment `render_real.js` runs in: the globally installed `playwright` on NODE_PATH."""
    npm_root = subprocess.run(
        ["npm", "root", "-g"], capture_output=True, text=True, check=True
    ).stdout.strip()
    return {**os.environ, "NODE_PATH": npm_root}


def scl_file(png):
    """Where `screenshot` writes the scl of a `.json` source drawn to `png`: `out.png` -> `out.scl.txt`."""
    return Path(png).with_suffix(".scl.txt")


def _launches(shots, grid, viewbox):
    """The launches that draw `shots`, each as `(argv, pngs)`. `--local` applies to a whole launch, so the scl
    sources go in one warm browser and the links in another; a `.json` source is drawn from its `scl_file`."""
    local, links = [], []
    for src, png in shots:
        src, png = Path(src), Path(png)
        if src.name.endswith(".url.txt"):
            links.append((src, png))
        else:
            local.append((scl_file(png) if src.name.endswith(".json") else src, png))
    shared = ["--viewbox"] if viewbox else []
    batches = ((["--local", *(["--grid"] if grid else [])], local), ([], links))
    return [
        (
            [
                "node",
                str(SCRIPT),
                *flags,
                *shared,
                *(str(x) for pair in batch for x in pair),
            ],
            [png for _, png in batch],
        )
        for flags, batch in batches
        if batch
    ]


def screenshot(shots, *, grid=False, viewbox=False):
    """Draw each `(source, png)` pair of `shots`: the one place the Node renderer is launched. A source is a
    `.url.txt` (a load link), a `.json` (a decoded puzzle, whose scl is left at `scl_file(png)`) or else an scl
    file. `grid` keeps SudokuPad's cell grid on the sources that are not links (a link keeps its own setting);
    `viewbox` also writes each board's viewBox to `viewbox_file(png)`. Raises `RenderError` at the first output that fails: a failed pair leaves
    no png and its launch stops there, so that output is the first of the launch without one."""
    env = node_env()
    for src, png in shots:
        if Path(src).name.endswith(".json"):
            scl_file(png).write_text(codec.dump_scl(json.loads(Path(src).read_text())))
    for argv, pngs in _launches(shots, grid, viewbox):
        done = subprocess.run(argv, env=env, stderr=subprocess.PIPE, text=True)
        if done.returncode:
            raise RenderError(
                next((png for png in pngs if not png.exists()), None),
                done.stderr.strip() or f"render_real.js exited {done.returncode}",
            )
        sys.stderr.write(done.stderr)


def viewbox_file(png):
    """Where a render with `viewbox` writes the board svg's viewBox for `png`: `out.png` -> `out.viewbox`
    (`viewboxFile` in the script; `test_render_real.py` checks the two agree)."""
    return Path(png).with_suffix(".viewbox")


def open_url(url):
    """Open a load URL or a file in Chris's browser: `wslview`, since a load URL is past `explorer.exe`'s limit (AGENTS.md)."""
    subprocess.run(["wslview", url], check=True)
