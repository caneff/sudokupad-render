"""Helpers more than one test file uses: the node/Playwright and HAR helpers and the
codec fixtures. `conftest.py` keeps only the fixtures pytest must find there."""

import base64
import contextlib
import json
import shutil
import subprocess
from collections.abc import Callable, Generator, Sequence
from pathlib import Path
from typing import Any, ParamSpec, TypeVar

import lzstring
import pytest

from sudokupad_render import render_real

P = ParamSpec("P")
R = TypeVar("R")

ROOT = Path(__file__).resolve().parent  # the package dir: the scripts and fixtures
SCRIPT = str(render_real.SCRIPT)
APP_PAGE = str(ROOT / "app_page.js")
SHARED_RECORDING = str(ROOT / "shared_recording.js")
CODEC_FIXTURES = ROOT / "fixtures" / "codec"


def _node_env() -> dict[str, str] | None:
    if not shutil.which("node") or not shutil.which("npm"):
        return None
    try:
        env = render_real.node_env()
    except (
        subprocess.CalledProcessError
    ):  # npm is on PATH but cannot say where global modules live
        return None
    probe = subprocess.run(
        ["node", "-e", "require('playwright')"],  # noqa: S607 (node from PATH)
        env=env,
        capture_output=True,
    )
    return env if probe.returncode == 0 else None


ENV = _node_env()
_skip_without_playwright = pytest.mark.skipif(
    ENV is None, reason="node + playwright not installed"
)


def needs_playwright(test: Callable[P, R]) -> Callable[P, R]:
    """Skips `test` where Chromium is missing, and marks it `browser`."""
    return pytest.mark.browser(_skip_without_playwright(test))


def renderer_default_har() -> str:
    """The path `render_real.js` and `sudokupad_loader.js` take the recording from: the
    shared module's `harPath`."""
    script = f"require({SHARED_RECORDING!r}).openRecording().file"
    probe = subprocess.run(  # noqa: S603 (a script built from this package's path)
        ["node", "-p", script],  # noqa: S607 (node from PATH)
        capture_output=True,
        text=True,
        check=True,
    )
    return probe.stdout.strip()


needs_app = pytest.mark.skipif(
    not shutil.which("node") or not render_real.default_har().exists(),
    reason="node, or the recording of SudokuPad's app (made by any render), is missing",
)


needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def parse_args(argv: Sequence[str]) -> dict:
    """What `render_real.js`'s own `parseArgs` makes of `argv`, in node. An argv it
    refuses fails the call."""
    script = (
        f"const {{ parseArgs }} = require({SCRIPT!r});"
        "console.log(JSON.stringify(parseArgs(process.argv.slice(1))));"
    )
    return json.loads(
        subprocess.run(  # noqa: S603 (the arguments are a test's own)
            ["node", "-e", script, "--", *argv],  # noqa: S607 (node from PATH)
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout
    )


@contextlib.contextmanager
def no_renderer(
    exit_code: int = 0, stderr: str = "", draws: Sequence[Path] = ()
) -> Generator[list[dict]]:
    """Every launch of `render_real.js` in the block is recorded instead of run: it
    writes no file and exits `exit_code` having written `stderr`, after drawing only the
    files in `draws`. Yields the list of launches, each `{"argv": <its arguments>,
    "requests": <its batch>}`."""
    launched, run = [], subprocess.run

    # `subprocess.run`'s own keywords, passed through.
    def record(argv: list[str], **kw: Any) -> subprocess.CompletedProcess:  # noqa: ANN401
        if list(argv[:2]) != ["node", SCRIPT]:
            return run(argv, **kw)
        requests = json.loads(kw["input"]) if kw.get("input") else None
        launched.append({"argv": argv[2:], "requests": requests})
        for path in draws:
            path.write_bytes(b"png")
        return subprocess.CompletedProcess(argv, exit_code, "", stderr)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(render_real, "node_env", lambda: None)
        patch.setattr(subprocess, "run", record)
        yield launched


def renderer_launches(call: Callable[[], object]) -> list[dict]:
    """What `render_real.js`'s real `parseArgs` makes of the arguments of each launch
    `call` made (none is run), with the batch it was handed on stdin as `requests`."""
    with no_renderer() as launched:
        call()
    return [
        {**parse_args(run["argv"]), "requests": run["requests"]} for run in launched
    ]


def fpuzzle(**extra: object) -> dict:
    return {"size": 4, "grid": [[{} for _ in range(4)] for _ in range(4)], **extra}


def fpuzzles_link(puzzle: dict, prefix: str = "fpuzzles") -> str:
    return prefix + lzstring.LZString().compressToBase64(json.dumps(puzzle))


def har_entry(url: str, body: str, mime: str = "text/html", status: int = 200) -> dict:
    """One HAR entry: the recorded answer to a GET of `url`."""
    return {
        "startedDateTime": "2026-10-04T00:00:00.000Z",
        "time": 0,
        "cache": {},
        "timings": {"send": -1, "wait": -1, "receive": -1},
        "request": {
            "method": "GET",
            "url": url,
            "httpVersion": "HTTP/1.1",
            "headers": [],
            "queryString": [],
            "cookies": [],
            "headersSize": -1,
            "bodySize": 0,
        },
        "response": {
            "status": status,
            "statusText": "",
            "httpVersion": "HTTP/1.1",
            "cookies": [],
            "redirectURL": "",
            "headers": [{"name": "content-type", "value": mime}],
            "headersSize": -1,
            "bodySize": -1,
            "content": {"size": len(body), "mimeType": mime, "text": body},
        },
    }


def write_har(path: Path, *entries: dict) -> str:
    path.write_text(
        json.dumps(
            {
                "log": {
                    "version": "1.2",
                    "creator": {"name": "test", "version": "1"},
                    "entries": list(entries),
                }
            }
        )
    )
    return str(path)


def in_browser(body: str) -> subprocess.CompletedProcess[str]:
    """Run `body` (async JS, with `pg` a 2x page, `R` the render_real module and `A`
    app_page) in node."""
    script = f"""
      const {{ chromium }} = require('playwright'), fs = require('fs');
      const R = require({SCRIPT!r}), A = require({APP_PAGE!r});
      (async () => {{
        const b = await chromium.launch();
        const pg = await A.newPage(b);
        try {{ {body} }} finally {{ await b.close(); }}
      }})();
    """
    return subprocess.run(  # noqa: S603 (a script a test wrote)
        ["node", "-e", script],  # noqa: S607 (node from PATH)
        env=ENV,
        capture_output=True,
        text=True,
        timeout=120,
    )


def count_pixels(png: Path, rgb: tuple[int, int, int]) -> int:
    """How many pixels of `png` are exactly `rgb`, decoded by Chromium."""
    _, _, data = rgba(png)
    return sum(tuple(data[i : i + 3]) == tuple(rgb) for i in range(0, len(data), 4))


def rgba(png: Path) -> tuple[int, int, bytes]:
    """The width, height and RGBA bytes of `png`, decoded by Chromium."""
    result = in_browser(f"""
      const b64 = fs.readFileSync({str(png)!r}).toString('base64');
      console.log(JSON.stringify(await pg.evaluate(async b64 => {{
        const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
        const bmp = await createImageBitmap(new Blob([bytes], {{ type: 'image/png' }}));
        const c = document.createElement('canvas');
        c.width = bmp.width; c.height = bmp.height;
        const x = c.getContext('2d'); x.drawImage(bmp, 0, 0);
        const d = x.getImageData(0, 0, c.width, c.height).data; let s = '';
        for (let i = 0; i < d.length; i += 8192)
          s += String.fromCharCode(...d.subarray(i, i + 8192));
        return [bmp.width, bmp.height, btoa(s)];
      }}, b64)));""")
    if result.returncode:
        raise RuntimeError(result.stderr)
    width, height, data = json.loads(result.stdout)
    return width, height, base64.b64decode(data)
