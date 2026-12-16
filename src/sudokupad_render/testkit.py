"""Helpers more than one test file uses: the node/Playwright and HAR helpers and the codec fixtures.
`conftest.py` keeps only the fixtures pytest must find there."""

import base64
import contextlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import lzstring
import pytest

from sudokupad_render import render_real

ROOT = os.path.dirname(
    os.path.abspath(__file__)
)  # the package dir: the scripts and fixtures sit here
SCRIPT = str(render_real.SCRIPT)
SHARED_RECORDING = str(render_real.SHARED_RECORDING)
CODEC_FIXTURES = Path(ROOT) / "fixtures" / "codec"
STATE_FIXTURE = Path(ROOT) / "fixtures" / "state" / "white-dot.json"


def _node_env():
    if not shutil.which("node") or not shutil.which("npm"):
        return None
    try:
        env = render_real.node_env()
    except (
        subprocess.CalledProcessError
    ):  # npm is on PATH but cannot say where global modules live
        return None
    probe = subprocess.run(
        ["node", "-e", "require('playwright')"], env=env, capture_output=True
    )
    return env if probe.returncode == 0 else None


ENV = _node_env()
_skip_without_playwright = pytest.mark.skipif(
    ENV is None, reason="node + playwright not installed"
)


def needs_playwright(test):
    """Skips `test` where Chromium is missing, and marks it `browser`: `pytest --changed` drops the `browser` tests
    when no renderer file changed (`narrow.py`)."""
    return pytest.mark.browser(_skip_without_playwright(test))


def renderer_default_har():
    """The path `render_real.js` and `sudokupad_loader.js` take the recording from: the shared module's `harPath`."""
    script = f"require({SHARED_RECORDING!r}).sharedRecording().harPath(process.env, require('os').homedir())"
    probe = subprocess.run(
        ["node", "-p", script],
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


def parse_args(argv):
    """What `render_real.js`'s own `parseArgs` makes of `argv`, in node. An argv it refuses fails the call."""
    script = f"console.log(JSON.stringify(require({SCRIPT!r}).parseArgs(process.argv.slice(1))));"
    return json.loads(
        subprocess.run(
            ["node", "-e", script, "--", *argv],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout
    )


@contextlib.contextmanager
def no_renderer(exit_code=0, stderr="", draw=False, during=lambda: None):
    """Every launch of `render_real.js` in the block is recorded instead of run: it exits `exit_code` having
    written `stderr`. Yields the list of launches, each `{"argv": <its arguments>, "requests": <its batch>}`.
    `during` runs inside each launch.
    It writes no file, unless `draw`: then the k-th launch (from 1) writes `<src text>|<actions>|launch <k>` at
    each request's out, and `0 0 1 1` at its viewbox file under `--viewbox`."""
    launched, run = [], subprocess.run

    def record(argv, **kw):
        if list(argv[:2]) != ["node", SCRIPT]:
            return run(argv, **kw)
        during()
        requests = json.loads(kw["input"]) if kw.get("input") else None
        launched.append({"argv": argv[2:], "requests": requests})
        for r in (requests or []) if draw else []:
            body = f"{Path(r['src']).read_text()}|{r.get('actions')}|launch {len(launched)}"
            Path(r["out"]).write_text(body)
            if "--viewbox" in argv:
                render_real.viewbox_file(r["out"]).write_text("0 0 1 1")
        return subprocess.CompletedProcess(argv, exit_code, "", stderr)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(render_real, "node_env", lambda: None)
        patch.setattr(subprocess, "run", record)
        yield launched


def renderer_launches(call):
    """What `render_real.js`'s real `parseArgs` makes of the arguments of each launch `call` made (none is run),
    with the batch it was handed on stdin as `requests`."""
    with no_renderer() as launched:
        call()
    return [{**parse_args(l["argv"]), "requests": l["requests"]} for l in launched]


def fpuzzle(**extra):
    return {"size": 4, "grid": [[{} for _ in range(4)] for _ in range(4)], **extra}


def fpuzzles_link(puzzle, prefix="fpuzzles"):
    return prefix + lzstring.LZString().compressToBase64(json.dumps(puzzle))


def har_entry(url, body, mime="text/html", status=200):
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


def write_har(path, *entries):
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


def in_browser(body):
    """Run `body` (async JS, with `pg` a 2x page and `R` the render_real module) in node."""
    script = f"""
      const {{ chromium }} = require('playwright'), fs = require('fs'), R = require({SCRIPT!r});
      (async () => {{
        const b = await chromium.launch();
        const pg = await R.newPage(b);
        try {{ {body} }} finally {{ await b.close(); }}
      }})();
    """
    return subprocess.run(
        ["node", "-e", script], env=ENV, capture_output=True, text=True, timeout=120
    )


def count_pixels(png, rgb):
    """How many pixels of `png` are exactly `rgb`, decoded by Chromium."""
    _, _, data = rgba(png)
    return sum(tuple(data[i : i + 3]) == tuple(rgb) for i in range(0, len(data), 4))


def rgba(png: Path) -> tuple[int, int, bytes]:
    """The width, height and RGBA bytes of `png`, decoded by Chromium."""
    result = in_browser(f"""
      const b64 = fs.readFileSync({str(png)!r}).toString('base64');
      console.log(JSON.stringify(await pg.evaluate(async b64 => {{
        const bmp = await createImageBitmap(new Blob([Uint8Array.from(atob(b64), c => c.charCodeAt(0))], {{ type: 'image/png' }}));
        const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
        const x = c.getContext('2d'); x.drawImage(bmp, 0, 0);
        const d = x.getImageData(0, 0, c.width, c.height).data; let s = '';
        for (let i = 0; i < d.length; i += 8192) s += String.fromCharCode(...d.subarray(i, i + 8192));
        return [bmp.width, bmp.height, btoa(s)];
      }}, b64)));""")
    if result.returncode:
        raise RuntimeError(result.stderr)
    width, height, data = json.loads(result.stdout)
    return width, height, base64.b64decode(data)
