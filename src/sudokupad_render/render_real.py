"""Python side of `render_real.js`: the environment it runs in and the rules for launching it."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from sudokupad_render import codec

SCRIPT = Path(__file__).parent / "render_real.js"
HAR_STORE = Path(__file__).parent / "har_store.js"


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


def _shot(shot):
    """A shot as `(src, png, actions)`: a `(src, png)` pair is a plain render, with no actions."""
    src, png, *rest = shot
    return Path(src), Path(png), (rest[0] if rest else None)


def _batch_args(batch):
    """How one launch is handed its batch, as `(argv tail, stdin)`: src/out pairs on the command line, or, when a
    shot carries actions, the whole batch as `--requests` JSON on stdin."""
    if all(actions is None for _, _, actions in batch):
        return [str(x) for src, png, _ in batch for x in (src, png)], None
    requests = [
        {
            "src": str(src),
            "out": str(png),
            **({} if actions is None else {"actions": list(actions)}),
        }
        for src, png, actions in batch
    ]
    return ["--requests", "-"], json.dumps(requests)


def _launches(shots, grid, viewbox):
    """The launches that draw `shots`, each as `(argv, pngs, stdin)`. `--local` applies to a whole launch, so the
    scl sources go in one warm browser and the links in another; a `.json` source is drawn from its `scl_file`."""
    local, links = [], []
    for src, png, actions in map(_shot, shots):
        if src.name.endswith(".url.txt"):
            links.append((src, png, actions))
        else:
            source = scl_file(png) if src.name.endswith(".json") else src
            local.append((source, png, actions))
    shared = ["--viewbox"] if viewbox else []
    batches = ((["--local", *(["--grid"] if grid else [])], local), ([], links))
    launches = []
    for flags, batch in batches:
        if batch:
            tail, stdin = _batch_args(batch)
            argv = ["node", str(SCRIPT), *flags, *shared, *tail]
            launches.append((argv, [png for _, png, _ in batch], stdin))
    return launches


def default_har() -> Path:
    """The recording of SudokuPad's app a render replays: `$SUDOKUPAD_HAR`, else its default path (`defaultHar` in
    `har_store.js`; `render_cache_test.py` checks the two agree)."""
    return Path(
        os.environ.get("SUDOKUPAD_HAR")
        or Path.home() / ".cache" / "sudokupad-art" / "sudokupad.har"
    )


def cache_dir() -> Path:
    """Where state renders are cached: `$SUDOKUPAD_RENDER_CACHE`, else `~/.cache/sudokupad-render`."""
    return Path(
        os.environ.get("SUDOKUPAD_RENDER_CACHE")
        or Path.home() / ".cache" / "sudokupad-render"
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cache_key(
    source: Path, actions: list[str], *, local: bool, grid: bool
) -> str | None:
    """What names a state render in the cache: the puzzle source's text, the actions, the flags that choose its
    settings, and the HAR and renderer it is drawn with (the renderer's code decides the settings each flag
    adds). `--viewbox` changes no pixel, so it is not in the key: an entry holds a viewBox once a render asked for
    one, and a render that wants it misses until then. None when there is no HAR: the render fails, naming it, and there is nothing to key."""
    har = default_har()
    if not har.is_file():
        return None
    inputs = {
        "source": source.read_text(),
        "actions": list(actions),
        "local": local,
        "grid": grid and local,
        "har": _sha256(har),
        "renderer": [_sha256(SCRIPT), _sha256(HAR_STORE)],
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
    `vl:5`, `cd:3`, `pm:2`, `co:q`, `ds`) applied before the screenshot, and an action the app would not take fails
    the render naming it. A state render is cached (`cache_dir()`), keyed by its inputs: one drawn before is
    copied from there, and when every shot is, nothing is launched. A source is a
    `.url.txt` (a load link), a `.json` (a decoded puzzle, whose scl is left at `scl_file(png)`) or else an scl
    file. `grid` keeps SudokuPad's cell grid on the sources that are not links (a link keeps its own setting);
    `viewbox` also writes each board's viewBox to `viewbox_file(png)`. Raises `RenderError` at the first output that fails: a failed pair leaves
    no png and its launch stops there, so that output is the first of the launch without one."""
    misses, keys = [], {}
    for src, png, actions in map(_shot, shots):
        source = src
        if src.name.endswith(".json"):
            source = scl_file(png)
            source.write_text(codec.dump_scl(json.loads(src.read_text())))
        key = None
        if actions is not None:
            local = not src.name.endswith(".url.txt")
            key = _cache_key(source, actions, local=local, grid=grid)
        if key:
            entry = _cached(key, png, viewbox=viewbox)
            if all(cached.is_file() for cached, _ in entry):
                for cached, out in entry:
                    _copy_atomic(cached, out)
                continue
            keys[png] = key
        misses.append((src, png, actions))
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
        for png in pngs:
            if png in keys:
                cache_dir().mkdir(parents=True, exist_ok=True)
                for cached, out in _cached(keys[png], png, viewbox=viewbox):
                    _copy_atomic(out, cached)


def viewbox_file(png):
    """Where a render with `viewbox` writes the board svg's viewBox for `png`: `out.png` -> `out.viewbox`
    (`viewboxFile` in the script; `test_render_real.py` checks the two agree)."""
    return Path(png).with_suffix(".viewbox")


def open_url(url):
    """Open a load URL or a file in Chris's browser: `wslview`, since a load URL is past `explorer.exe`'s limit (AGENTS.md)."""
    subprocess.run(["wslview", url], check=True)
