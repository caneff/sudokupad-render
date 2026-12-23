"""Python side of `render_real.js`: the environment it runs in and the rules for launching it."""

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple, Self

from sudokupad_render import codec

SCRIPT = Path(__file__).parent / "render_real.js"
SHARED_RECORDING = Path(__file__).parent / "shared_recording.js"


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


class Shot(NamedTuple):
    """One render: `src` drawn to `png`, after `actions` when it is a state render (`actions` not None)."""

    src: Path
    png: Path
    actions: Sequence[str] | None = None

    @classmethod
    def of(cls, shot: Sequence) -> Self:
        """A `(src, png)` pair or `(src, png, actions)` triple as a `Shot`."""
        src, png, *actions = shot
        return cls(Path(src), Path(png), *actions)

    @property
    def is_link(self) -> bool:
        return self.src.name.endswith(".url.txt")


def _launches(
    shots: list[Shot], grid: bool, viewbox: bool
) -> list[tuple[list[str], list[Path], str]]:
    """The launches that draw `shots`, each as `(argv, pngs, stdin)`: the batch goes on stdin as `--requests`
    JSON. `--local` applies to a whole launch, so the scl sources go in one warm browser and the links in
    another; a `.json` source is drawn from its `scl_file`."""
    local = [s for s in shots if not s.is_link]
    links = [s for s in shots if s.is_link]
    shared = ["--viewbox"] if viewbox else []
    batches = ((["--local", *(["--grid"] if grid else [])], local), ([], links))
    launches = []
    for flags, batch in batches:
        if batch:
            requests = [
                {
                    "src": str(
                        scl_file(s.png) if s.src.name.endswith(".json") else s.src
                    ),
                    "out": str(s.png),
                    **({} if s.actions is None else {"actions": list(s.actions)}),
                }
                for s in batch
            ]
            argv = ["node", str(SCRIPT), *flags, *shared, "--requests", "-"]
            launches.append((argv, [s.png for s in batch], json.dumps(requests)))
    return launches


def default_har() -> Path:
    """The recording of SudokuPad's app a render replays: `$SUDOKUPAD_HAR`, else the file sudokupad-scripts keeps (`harPath`
    in its `live/cache.mjs`; `render_cache_test.py` checks the two agree)."""
    override = os.environ.get("SUDOKUPAD_HAR")
    if override:
        return Path(override)
    cache = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache) / "sudokupad-scripts" / "live" / "sudokupad.har"


def cache_dir() -> Path:
    """Where state renders are cached: `$SUDOKUPAD_RENDER_CACHE`, else `~/.cache/sudokupad-render`."""
    return Path(
        os.environ.get("SUDOKUPAD_RENDER_CACHE")
        or Path.home() / ".cache" / "sudokupad-render"
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _har_digest() -> str | None:
    """The sha256 of the recording a render replays, or None when there is none."""
    har = default_har()
    return _sha256(har) if har.is_file() else None


def _cache_key(
    source: Path, actions: Sequence[str], *, local: bool, grid: bool, har: str | None
) -> str | None:
    """What names a state render in the cache: the puzzle source's text, the actions, the flags that choose its
    settings, and the HAR (`har`, its `_har_digest`) and renderer it is drawn with (the renderer's code decides the
    settings each flag adds). `--viewbox` changes no pixel, so it is not in the key: an entry holds a viewBox once a
    render asked for one, and a render that wants it misses until then. None when there is no HAR: there is nothing
    to key."""
    if har is None:
        return None
    inputs = {
        "source": source.read_text(),
        "actions": list(actions),
        "local": local,
        "grid": grid and local,
        "har": har,
        "renderer": [_sha256(SCRIPT), _sha256(SHARED_RECORDING)],
    }
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def _copy_atomic(src: Path, dst: Path) -> None:
    """Copy `src` to `dst` by a rename, so `dst` is never left holding part of a file."""
    tmp = dst.with_name(f"{dst.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(src.read_bytes())
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)


def _cached(key: str, png: Path, *, viewbox: bool) -> list[tuple[Path, Path]]:
    """The cache entry's files, each beside the output file it holds for `png`."""
    files = [(cache_dir() / f"{key}.png", png)]
    if viewbox:
        files.append((cache_dir() / f"{key}.viewbox", viewbox_file(png)))
    return files


def screenshot(shots, *, grid=False, viewbox=False):
    """Draw each `(source, png)` pair of `shots`: the one place the Node renderer is launched. A shot may be a
    triple `(source, png, actions)`, a state render: `actions` is a list of SudokuPad action strings (`sl:r5c1`,
    `vl:5`, `cd:3`, `pm:2`, `co:q`, `ds`) applied before the screenshot. An unknown action, a selection off the
    board, a colour outside the palette (`0`-`9`, `a`-`t`) or an action that needs a selection made with none fails
    the render naming it; an action the app takes but that changes nothing (a digit typed over a given) does not. A state render is cached (`cache_dir()`), keyed by its inputs: one drawn before is
    copied from there, and when every shot is, nothing is launched. A source is a
    `.url.txt` (a load link), a `.json` (a decoded puzzle, whose scl is left at `scl_file(png)`) or else an scl
    file. `grid` keeps SudokuPad's cell grid on the sources that are not links (a link keeps its own setting);
    `viewbox` also writes each board's viewBox to `viewbox_file(png)`. Raises `RenderError` at the first output that fails: a failed pair leaves
    no png and its launch stops there, so that output is the first of the launch without one."""
    misses, keys, har = [], {}, _har_digest()
    for shot in map(Shot.of, shots):
        source = shot.src
        if source.name.endswith(".json"):
            source = scl_file(shot.png)
            source.write_text(codec.dump_scl(json.loads(shot.src.read_text())))
        if shot.actions is not None:
            key = _cache_key(
                source, shot.actions, local=not shot.is_link, grid=grid, har=har
            )
            if key:
                keys[shot.png] = key
                entry = _cached(key, shot.png, viewbox=viewbox)
                if all(cached.is_file() for cached, _ in entry):
                    for cached, out in entry:
                        _copy_atomic(cached, out)
                    continue
        misses.append(shot)
    if not misses:
        return
    env = node_env()
    for argv, pngs, stdin in _launches(misses, grid, viewbox):
        done = subprocess.run(
            argv, env=env, input=stdin, stderr=subprocess.PIPE, text=True
        )
        if done.returncode:
            raise RenderError(
                next((png for png in pngs if not png.exists()), None),
                done.stderr.strip() or f"render_real.js exited {done.returncode}",
            )
        sys.stderr.write(done.stderr)
        # A HAR that changed during the launch (this render recorded, refreshed or added to it, or another writer
        # did) leaves no telling which one each png was drawn from, so nothing is cached: the next render is.
        if _har_digest() != har:
            continue
        cache_dir().mkdir(parents=True, exist_ok=True)
        for png in pngs:
            if png in keys:
                for cached, out in _cached(keys[png], png, viewbox=viewbox):
                    _copy_atomic(out, cached)


def viewbox_file(png):
    """Where a render with `viewbox` writes the board svg's viewBox for `png`: `out.png` -> `out.viewbox`
    (`viewboxFile` in the script; `test_render_real.py` checks the two agree)."""
    return Path(png).with_suffix(".viewbox")


def open_url(url):
    """Open a load URL or a file in Chris's browser: `wslview`, since a load URL is past `explorer.exe`'s limit (AGENTS.md)."""
    subprocess.run(["wslview", url], check=True)
