"""Python side of `render_real.js`: the environment it runs in and the rules for
launching it."""

import json
import os
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple, Self

from sudokupad_render import codec

SCRIPT = Path(__file__).parent / "render_real.js"
StrPath = str | os.PathLike[str]


class RenderError(Exception):
    """A render failed, in the renderer's own words. `png` is the output that failed, or
    None when the renderer failed with every output of its launch written."""

    def __init__(self, png: Path | None, reason: str) -> None:
        super().__init__(reason)
        self.png = png


def node_env() -> dict[str, str]:
    """The environment `render_real.js` runs in: the globally installed `playwright` on
    NODE_PATH."""
    npm_root = subprocess.run(
        ["npm", "root", "-g"],  # noqa: S607 (npm from PATH)
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return {**os.environ, "NODE_PATH": npm_root}


def scl_file(png: StrPath) -> Path:
    """Where `screenshot` writes the scl of a `.json` source drawn to `png`: `out.png`
    -> `out.scl.txt`."""
    return Path(png).with_suffix(".scl.txt")


class Shot(NamedTuple):
    """One render: `src` drawn to `png`."""

    src: Path
    png: Path

    @classmethod
    def of(cls, shot: Sequence) -> Self:
        """A `(src, png)` pair as a `Shot`; `ValueError` on anything else."""
        if len(shot) != 2:
            raise ValueError(f"shot {shot!r} is not a (source, png) pair")
        src, png = shot
        return cls(Path(src), Path(png))

    @property
    def is_link(self) -> bool:
        return self.src.name.endswith(".url.txt")


def _launches(
    shots: list[Shot], grid: bool, viewbox: bool
) -> list[tuple[list[str], list[Path], str]]:
    """The launches that draw `shots`, each as `(argv, pngs, stdin)`: the batch goes on
    stdin as `--requests` JSON. `--local` applies to a whole launch, so the scl sources
    go in one warm browser and the links in another."""
    local = [s for s in shots if not s.is_link]
    links = [s for s in shots if s.is_link]
    shared = ["--viewbox"] if viewbox else []
    batches = ((["--local", *(["--grid"] if grid else [])], local), ([], links))
    launches = []
    for flags, batch in batches:
        if batch:
            requests = [{"src": str(s.src), "out": str(s.png)} for s in batch]
            argv = ["node", str(SCRIPT), *flags, *shared, "--requests", "-"]
            launches.append((argv, [s.png for s in batch], json.dumps(requests)))
    return launches


def default_har() -> Path:
    """The recording of SudokuPad's app a render replays: `$SUDOKUPAD_HAR`, else the
    file sudokupad-scripts keeps (`harPath` in its `live/cache.mjs`;
    `render_real_test.py` checks the two agree)."""
    override = os.environ.get("SUDOKUPAD_HAR")
    if override:
        return Path(override)
    cache = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache) / "sudokupad-scripts" / "live" / "sudokupad.har"


def _as_scl(shot: Shot) -> Shot:
    """`shot` with a `.json` source replaced by its scl, written to
    `scl_file(shot.png)`."""
    if not shot.src.name.endswith(".json"):
        return shot
    scl = scl_file(shot.png)
    scl.write_text(codec.dump_scl(json.loads(shot.src.read_text())))
    return shot._replace(src=scl)


def screenshot(
    shots: Iterable[tuple[StrPath, StrPath]],
    *,
    grid: bool = False,
    viewbox: bool = False,
) -> None:
    """Draw each `(source, png)` pair of `shots`: the one place the Node renderer is
    launched. Anything but a pair raises `ValueError` before any file is written. A
    source is a `.url.txt` (a load link), a `.json` (a decoded puzzle, whose scl is left
    at `scl_file(png)`) or else an scl file. `grid` keeps SudokuPad's cell grid on the
    sources that are not links (a link keeps its own setting); `viewbox` also writes
    each board's viewBox to `viewbox_file(png)`. Every png and viewBox file of `shots`
    is removed before anything is drawn, so a file there was drawn by this call. Raises
    `RenderError` at the first output that fails: its launch stops there, so that output
    is the first of the launch without one."""
    taken = [Shot.of(shot) for shot in shots]
    for shot in taken:
        shot.png.unlink(missing_ok=True)
        viewbox_file(shot.png).unlink(missing_ok=True)
    taken = [_as_scl(shot) for shot in taken]
    if not taken:
        return
    env = node_env()
    for argv, pngs, stdin in _launches(taken, grid, viewbox):
        done = subprocess.run(  # noqa: S603 (argv is built by `_launches`)
            argv, env=env, input=stdin, stderr=subprocess.PIPE, text=True
        )
        if done.returncode:
            raise RenderError(
                next((png for png in pngs if not png.exists()), None),
                done.stderr.strip() or f"render_real.js exited {done.returncode}",
            )
        sys.stderr.write(done.stderr)


def viewbox_file(png: StrPath) -> Path:
    """Where a render with `viewbox` writes the board svg's viewBox for `png`: `out.png`
    -> `out.viewbox` (`viewboxFile` in the script; `render_real_test.py` checks the two
    agree)."""
    return Path(png).with_suffix(".viewbox")
