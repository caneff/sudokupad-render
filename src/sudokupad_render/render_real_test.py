"""`render_real.js` fails loud instead of writing a bad screenshot.

The renderer is driven through its command line, or through its exported `shoot` and `checkCapture`
(and its `writeAtomic`) with a stubbed page or `fs` where a failure cannot be produced from
outside. The pages are local `file://` pages (a recorded 431 for a refused load) standing in for
SudokuPad: a `Start Puzzle` button, then `svg#svgrenderer`. The tests marked `needs_playwright` need
Chromium via Playwright but no network, and are skipped when Playwright is not installed; the rest
(argument parsing, the Python `render_real.screenshot` wrapper) run anywhere.
"""

import json
import os
import struct
import subprocess
import time
import zlib
from pathlib import Path

import pytest

from sudokupad_render import codec, render_real
from sudokupad_render.testkit import (
    ENV,
    SCRIPT,
    count_pixels,
    har_entry,
    in_browser,
    needs_node,
    needs_playwright,
    no_renderer,
    parse_args,
    renderer_default_har,
    renderer_launches,
    write_har,
)


@pytest.fixture(autouse=True)
def _pages_har(tmp_path_factory, monkeypatch):
    """Every render replays a HAR, and the stand-in pages below are recorded in it by `_src` (a replay serves
    nothing else, `file://` included). It starts empty."""
    if ENV is not None:
        monkeypatch.setitem(
            ENV,
            "SUDOKUPAD_HAR",
            write_har(tmp_path_factory.mktemp("har") / "pages.har"),
        )


# A stand-in board: 300x300 CSS px, so a 2x capture is 600x600.
_BOARD = """
<button id=go>Start Puzzle</button>
<script>
const NS = 'http://www.w3.org/2000/svg';
function rects(svg, n, fill) {
  for (let i = 0; i < n; i++) {
    const r = document.createElementNS(NS, 'rect');
    r.setAttribute('x', i * 9); r.setAttribute('y', 0);
    r.setAttribute('width', 8); r.setAttribute('height', 8); r.setAttribute('fill', fill);
    svg.appendChild(r);
  }
}
function board(height) {
  const svg = document.createElementNS(NS, 'svg');
  svg.id = 'svgrenderer'; svg.setAttribute('width', 300); svg.setAttribute('height', height);
  svg.style.display = 'block';
  return svg;
}
document.getElementById('go').onclick = () => { %s };
</script>
"""

_PAGES = {
    # 30 elements at once, then the board grows over half a second to 300px tall.
    "growing": """
      const svg = board(100); rects(svg, 30, 'red'); document.body.appendChild(svg);
      let step = 0;
      const t = setInterval(() => {
        svg.setAttribute('height', 100 + 40 * ++step); rects(svg, 10, 'blue');
        if (step == 5) clearInterval(t);
      }, 100);""",
    # The 24-element placeholder in a short box, a 600 ms gap, then the real draw at full height.
    "placeholder": """
      const svg = board(100); rects(svg, 24, 'red'); document.body.appendChild(svg);
      setTimeout(() => { svg.setAttribute('height', 300); rects(svg, 80, 'blue'); }, 600);""",
    # The element count never changes; only the box grows, in steps under the stability window.
    "resizing": """
      const svg = board(100); rects(svg, 30, 'red'); document.body.appendChild(svg);
      let step = 0;
      const t = setInterval(() => { svg.setAttribute('height', 100 + 25 * ++step); if (step == 8) clearInterval(t); }, 100);""",
    "stable": "const svg = board(300); rects(svg, 30, 'red'); document.body.appendChild(svg);",
    # SudokuPad's solved dialog: a lime panel over the board 450 ms after the click, just after the draw is judged stable (a wait under ~150 ms misses it), removed by Framework.closeDialog.
    "dialog": """
      const svg = board(300); rects(svg, 30, 'red'); document.body.appendChild(svg);
      window.Framework = { closeDialog() { document.querySelector('.dialog').remove(); } };
      setTimeout(() => {
        const d = document.createElement('div'); d.className = 'dialog';
        d.style.cssText = 'position:absolute;left:0;top:0;width:300px;height:300px;background:#00ff00';
        document.body.appendChild(d);
      }, 450);""",
    # SudokuPad's board svg carries its coordinate system in a viewBox (a 4x4 grid: 64 units a cell, 16 of margin).
    "viewbox": "const svg = board(300); svg.setAttribute('viewBox', '-16 -16 288 288'); rects(svg, 30, 'red'); document.body.appendChild(svg);",
    "blank": "const svg = board(300); rects(svg, 30, 'white'); document.body.appendChild(svg);",
}


def _src(tmp_path, kind):
    """Write the page and the `.url.txt` that points at it; return the url file. The page is also recorded in the
    shared HAR the autouse fixture made (`$SUDOKUPAD_HAR`), which this rewrites with every page written so far."""
    html = tmp_path / f"{kind}.html"
    html.write_text(
        f"<!doctype html><body style='margin:0;background:#fff'>{_BOARD % _PAGES[kind]}</body>"
    )
    url = tmp_path / f"{kind}.url.txt"
    url.write_text(html.as_uri())
    assert ENV is not None
    har = ENV["SUDOKUPAD_HAR"]
    with open(har) as f:
        entries = json.load(f)["log"]["entries"]
    page = html.as_uri() + "?setting-hidesvenpeek=1"
    write_har(Path(har), *entries, har_entry(page, html.read_text()))
    return str(url)


def _render(*pairs):
    args = [a for pair in pairs for a in pair]
    return subprocess.run(
        ["node", SCRIPT, *args], env=ENV, capture_output=True, text=True, timeout=120
    )


def _shoot(tmp_path, kind, out, prelude=""):
    return in_browser(f"""{prelude}
      const net = await A.attachNetwork(pg);
      try {{ await R.shoot(pg, {_src(tmp_path, kind)!r}, {str(out)!r}, {{ local: false, grid: false, net }}); console.log('accepted'); }}
      catch (e) {{ console.log('rejected: ' + e.message); }}""")


def _on_svg(method, impl):
    return f"""
      const locate = pg.locator.bind(pg);
      pg.locator = sel => {{ const l = locate(sel); if (sel === 'svg#svgrenderer') l[{method!r}] = {impl}; return l; }};"""


def _partial_write(die, path_prefix=""):
    return f"""
      const real = fs.writeFileSync;
      fs.writeFileSync = (p, buf) => {{
        if (!String(p).startsWith({path_prefix!r})) return real(p, buf);
        real(p, buf.subarray(0, 3)); {die}
        return real(p, buf);
      }};"""


def _png_size(path):
    with open(path, "rb") as f:
        return struct.unpack(">II", f.read(24)[16:24])


@needs_playwright
@pytest.mark.parametrize("kind", ["growing", "placeholder", "resizing"])
def test_waits_until_the_board_has_finished_drawing(tmp_path, kind):
    out = tmp_path / "drawn.png"
    result = _render((_src(tmp_path, kind), str(out)))
    assert result.returncode == 0, result.stderr
    assert _png_size(out) == (600, 600)


@needs_playwright
def test_viewbox_flag_writes_the_boards_viewbox_beside_the_png(tmp_path):
    out = tmp_path / "vb.png"
    result = _render(("--viewbox",), (_src(tmp_path, "viewbox"), str(out)))
    assert result.returncode == 0, result.stderr
    assert render_real.viewbox_file(out).read_text() == "-16 -16 288 288"


@needs_playwright
def test_no_viewbox_flag_writes_no_viewbox_file(tmp_path):
    out = tmp_path / "vb.png"
    result = _render((_src(tmp_path, "viewbox"), str(out)))
    assert result.returncode == 0, result.stderr
    assert not render_real.viewbox_file(out).exists()


@needs_playwright
def test_a_failed_pair_leaves_no_viewbox_file_either(tmp_path):
    out = tmp_path / "blank.png"
    render_real.viewbox_file(out).write_text("0 0 1 1")
    result = _render(("--viewbox",), (_src(tmp_path, "blank"), str(out)))
    assert result.returncode != 0
    assert not render_real.viewbox_file(out).exists()


@needs_playwright
def test_a_solved_dialog_opening_after_the_draw_is_closed_before_the_screenshot(
    tmp_path,
):
    out = tmp_path / "dialog.png"
    result = _render((_src(tmp_path, "dialog"), str(out)))
    assert result.returncode == 0, result.stderr
    assert count_pixels(out, (0, 255, 0)) == 0
    assert count_pixels(out, (255, 0, 0)) > 0


@needs_playwright
def test_a_solved_dialog_that_opens_after_the_wait_fails_the_capture_and_writes_nothing(
    tmp_path,
):
    out = tmp_path / "late.png"
    opens_during_capture = _on_svg(
        "screenshot",
        """(real => async (...a) => {
        await pg.evaluate(() => { const d = document.createElement('div'); d.className = 'dialog'; d.textContent = 'Solved'; document.body.appendChild(d); });
        return real(...a);
      })(l.screenshot.bind(l))""",
    )

    result = _shoot(tmp_path, "stable", out, opens_during_capture)

    assert (
        "rejected" in result.stdout
        and "dialog" in result.stdout
        and str(out) in result.stdout
    ), result.stdout
    assert not out.exists()


@needs_playwright
def test_blank_capture_fails_and_writes_nothing(tmp_path):
    out = tmp_path / "blank.png"
    result = _render((_src(tmp_path, "blank"), str(out)))
    assert result.returncode != 0
    assert str(out) in result.stderr
    assert not out.exists()


@needs_playwright
def test_a_load_the_recording_answers_with_a_refusal_fails_fast_naming_the_status(
    tmp_path, monkeypatch
):
    """Online, Cloudflare answers SudokuPad's 24 KB URL 431 and no page loads. A replay never reaches that server (every
    sudokupad.app navigation gets the recorded page), so the check is met only for a navigation the recording itself
    holds a refusal for: here a loopback address no page route covers."""
    url_file = tmp_path / "long.url.txt"
    url_file.write_text("http://127.0.0.1:9/scl" + "A" * 24000)
    out = tmp_path / "refused.png"
    har = write_har(
        tmp_path / "refused.har",
        har_entry(url_file.read_text() + "?setting-hidesvenpeek=1", "", status=431),
    )
    monkeypatch.setitem(ENV, "SUDOKUPAD_HAR", har)
    started = time.monotonic()
    result = subprocess.run(
        ["node", SCRIPT, str(url_file), str(out)],
        env=ENV,
        capture_output=True,
        text=True,
        timeout=120,
    )
    elapsed = time.monotonic() - started
    assert result.returncode != 0
    assert "HTTP 431" in result.stderr, result.stderr
    assert "--local" in result.stderr, result.stderr
    assert str(out) in result.stderr
    assert not out.exists()
    assert elapsed < 20, (
        f"took {elapsed:.0f}s: the 30 s render wait ran instead of failing at the load"
    )


def _png(width, height):
    """A valid 8-bit RGB PNG, white except one red pixel (so it is not blank)."""
    rows = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    rows = bytearray(rows)
    rows[1:4] = b"\xff\x00\x00"

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(rows)))
        + chunk(b"IEND", b"")
    )


@needs_playwright
def test_shoot_hands_the_size_guard_the_svgs_real_box(tmp_path):
    small = tmp_path / "small.png"
    small.write_bytes(_png(100, 100))
    out = tmp_path / "shot.png"
    result = _shoot(
        tmp_path,
        "stable",
        out,
        _on_svg("screenshot", f"async () => fs.readFileSync({str(small)!r})"),
    )
    assert "capture is 100x100px, smaller than the svg's" in result.stdout, (
        result.stdout + result.stderr
    )
    assert not out.exists()


# Each failure between load and write reaches the user naming the out file, so a batch's failing pair is known.
_STUBS = {
    "render wait times out": "pg.waitForFunction = async () => { throw new Error('Timeout 30000ms exceeded.'); };",
    "svg has no box": _on_svg("boundingBox", "async () => null"),
    "screenshot times out": _on_svg(
        "screenshot", "async () => { throw new Error('Timeout 30000ms exceeded.'); }"
    ),
}


@needs_playwright
@pytest.mark.parametrize("stub", _STUBS.values(), ids=_STUBS.keys())
def test_every_failure_names_the_out_file(tmp_path, stub):
    out = tmp_path / "named.png"
    result = _shoot(tmp_path, "stable", out, stub)
    assert result.stdout.startswith("rejected:"), result.stderr
    assert str(out) in result.stdout


@needs_playwright
def test_a_missing_box_is_reported_as_such(tmp_path):
    out = tmp_path / "nobox.png"
    result = _shoot(tmp_path, "stable", out, _STUBS["svg has no box"])
    assert "no bounding box" in result.stdout, result.stdout + result.stderr


@needs_playwright
def test_shoot_writes_the_capture_atomically(tmp_path):
    out = tmp_path / "shot.png"
    result = _shoot(
        tmp_path,
        "stable",
        out,
        _partial_write("process.kill(process.pid, 'SIGKILL');", str(out)),
    )
    assert result.returncode == -9, result.stdout + result.stderr
    assert not out.exists()


@needs_playwright
def test_failed_render_removes_an_older_file_at_out(tmp_path):
    out = tmp_path / "stale.png"
    out.write_bytes(b"OLD")
    result = _render((_src(tmp_path, "blank"), str(out)))
    assert result.returncode != 0
    assert not out.exists()


@needs_playwright
def test_batch_stops_at_the_first_failing_pair(tmp_path):
    first, bad, last = (tmp_path / n for n in ("first.png", "bad.png", "last.png"))
    result = _render(
        (_src(tmp_path, "growing"), str(first)),
        (_src(tmp_path, "blank"), str(bad)),
        (_src(tmp_path, "growing"), str(last)),
    )
    assert result.returncode != 0
    assert first.exists()
    assert not bad.exists()
    assert not last.exists()


def _write_atomic(tmp_path, die):
    out = tmp_path / "shot.png"
    crash = f"""
      const fs = require('fs');{_partial_write(die)}
      try {{ require({SCRIPT!r}).writeAtomic({str(out)!r}, Buffer.from('0123456789')); }}
      catch (e) {{ if (e.message !== 'failed mid-write') throw e; }}
    """
    return out, subprocess.run(["node", "-e", crash])


@needs_node
def test_a_write_that_fails_midway_cleans_up_after_itself(tmp_path):
    _, run = _write_atomic(tmp_path, "throw new Error('failed mid-write');")
    assert run.returncode == 0
    assert sorted(os.listdir(tmp_path)) == []


@needs_node
def test_a_write_killed_midway_leaves_nothing_at_the_final_name(tmp_path):
    out, run = _write_atomic(tmp_path, "process.kill(process.pid, 'SIGKILL');")
    assert run.returncode == -9
    assert (
        not out.exists()
    )  # out.<pid>.tmp may remain beside it: a kill cannot clean up


# A link that carries its puzzle: under `minEncodedLength` (24) characters it would be a short link, and refused.
BODY_LINK = "https://sudokupad.app/scl" + "abc" * 7


def _loaded_url(tmp_path, src, **opts):
    out = tmp_path / "out.png"
    result = in_browser(f"""
      pg.goto = async url => {{ console.log('LOAD ' + url); throw new Error('stop'); }};
      const net = await A.attachNetwork(pg);
      try {{ await R.shoot(pg, {json.dumps(str(src))}, {json.dumps(str(out))}, {{ ...{json.dumps(opts)}, net }}); }} catch (e) {{}}""")
    [url] = [l[5:] for l in result.stdout.splitlines() if l.startswith("LOAD ")]
    return url


@pytest.fixture
def scl(tmp_path):
    path = tmp_path / "p.scl.txt"
    path.write_text("sclx")
    return path


@needs_playwright
def test_every_load_hides_peeking_sven(tmp_path, scl):
    assert "setting-hidesvenpeek=1" in _loaded_url(tmp_path, BODY_LINK)
    assert "setting-hidesvenpeek=1" in _loaded_url(tmp_path, scl, local=True)
    assert "setting-hidesvenpeek=1" in _loaded_url(tmp_path, scl, local=True, grid=True)


@needs_playwright
def test_a_local_render_hides_the_grid_unless_the_caller_asks_for_it(tmp_path, scl):
    assert "setting-nogrid=1" in _loaded_url(tmp_path, scl, local=True)
    assert "nogrid" not in _loaded_url(tmp_path, scl, local=True, grid=True)


@needs_playwright
def test_a_link_render_keeps_the_grid_setting_its_own_url_carries(tmp_path):
    assert "nogrid" not in _loaded_url(tmp_path, BODY_LINK)
    assert (
        _loaded_url(tmp_path, BODY_LINK + "?setting-nogrid")
        == BODY_LINK + "?setting-nogrid&setting-hidesvenpeek=1"
    )
    assert (
        _loaded_url(tmp_path, BODY_LINK + "#x")
        == BODY_LINK + "?setting-hidesvenpeek=1#x"
    )


@needs_node
def test_the_command_line_flags_become_the_shoot_options():
    parsed = [
        parse_args(argv)
        for argv in (
            ["--local", "a", "b"],
            ["--grid", "--local", "a", "b"],
        )
    ]
    assert parsed == [
        {
            "opts": {"local": True, "grid": False, "viewbox": False},
            "args": ["a", "b"],
        },
        {
            "opts": {"local": True, "grid": True, "viewbox": False},
            "args": ["a", "b"],
        },
    ]


@needs_node
def test_a_mistyped_flag_is_refused_not_read_as_a_source(tmp_path):
    out = tmp_path / "y.png"
    result = subprocess.run(
        ["node", SCRIPT, "--grd", "x", str(out)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert (
        result.returncode == 2 and "--grd" in result.stderr and "usage" in result.stderr
    )
    assert not out.exists()


def _variants(tmp_path):
    a, b, c = tmp_path / "a.scl.txt", tmp_path / "b.json", tmp_path / "c.url.txt"
    a.write_text("sclA")
    b.write_text(json.dumps({"id": "x", "cells": []}))
    c.write_text(BODY_LINK)
    return [(a, tmp_path / "a.png"), (c, tmp_path / "c.png"), (b, tmp_path / "b.png")]


@needs_node
def test_screenshot_launches_the_renderer_once_per_kind_with_the_options_it_understands(
    tmp_path,
):
    """The seam between `render_real.py` and `render_real.js`: the arguments Python builds, read by the script's
    own `parseArgs`. A flag renamed on one side alone fails here."""
    shots = _variants(tmp_path)
    plain = renderer_launches(lambda: render_real.screenshot(shots))
    asked = renderer_launches(
        lambda: render_real.screenshot(shots, grid=True, viewbox=True)
    )
    scl = render_real.scl_file(
        shots[2][1]
    )  # the .json variant, converted beside its png
    local = [
        {"src": str(shots[0][0]), "out": str(shots[0][1])},
        {"src": str(scl), "out": str(shots[2][1])},
    ]
    link = [{"src": str(shots[1][0]), "out": str(shots[1][1])}]
    flags = {"requests": "-"}
    assert plain == [
        {
            "opts": {"local": True, "grid": False, "viewbox": False, **flags},
            "args": [],
            "requests": local,
        },
        {
            "opts": {"local": False, "grid": False, "viewbox": False, **flags},
            "args": [],
            "requests": link,
        },
    ]
    assert asked == [
        {
            "opts": {"local": True, "grid": True, "viewbox": True, **flags},
            "args": [],
            "requests": local,
        },
        {
            "opts": {"local": False, "grid": False, "viewbox": True, **flags},
            "args": [],
            "requests": link,
        },
    ]
    assert scl.read_text() == codec.dump_scl({"id": "x", "cells": []})


def test_a_failed_render_raises_the_renderers_own_message_naming_the_output_that_failed(
    tmp_path,
):
    shots = _variants(tmp_path)[:1] + [(tmp_path / "d.scl.txt", tmp_path / "d.png")]
    drawn = shots[0][1]  # the first pair draws; a failed pair leaves no png
    with pytest.raises(render_real.RenderError) as e:
        with no_renderer(1, "d.png: capture is blank\n", draws=[drawn]):
            render_real.screenshot(shots)
    assert str(e.value) == "d.png: capture is blank" and e.value.png == shots[1][1]


def test_a_renderer_that_fails_with_every_output_written_names_no_output(tmp_path):
    shots = _variants(tmp_path)[:1]
    with pytest.raises(render_real.RenderError) as e:
        with no_renderer(1, "the HAR merge failed", draws=[shots[0][1]]):
            render_real.screenshot(shots)
    assert str(e.value) == "the HAR merge failed" and e.value.png is None


@pytest.mark.parametrize(
    "third", [["vl:1"], None, []], ids=["actions", "none", "empty"]
)
def test_screenshot_refuses_a_third_item_before_it_writes_or_launches(
    tmp_path: Path, third: list[str] | None
) -> None:
    shots = _variants(tmp_path)
    bad = (shots[0][0], tmp_path / "d.png", third)
    with no_renderer() as launched:
        with pytest.raises(ValueError, match=r"is not a \(source, png\) pair"):
            # The third item is the fault under test.
            render_real.screenshot([shots[2], bad])  # ty: ignore[invalid-argument-type]
    assert launched == []
    assert not render_real.scl_file(shots[2][1]).exists()


@needs_node
@pytest.mark.parametrize(
    ("args", "stdin", "message"),
    [
        (["a.scl.txt", "a.png"], "[]", "no src/out pair goes beside it"),
        ([], "[]", "needs a non-empty JSON list"),
        ([], '[{"src": "a", "out": "b", "actions": []}]', "entry 1 is not"),
        ([], '[{"src": "a"}]', "entry 1 is not"),
        ([], '[{"out": "b"}]', "entry 1 is not"),
    ],
    ids=["pairs-beside", "empty", "extra-key", "no-out", "no-src"],
)
def test_the_command_refuses_a_malformed_batch_before_launching(
    args: list[str], stdin: str, message: str
) -> None:
    result = subprocess.run(
        ["node", SCRIPT, "--local", "--requests", "-", *args],
        env=ENV,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 2
    assert message in result.stderr


@needs_node
@pytest.mark.parametrize(
    "env",
    [{}, {"SUDOKUPAD_HAR": "/somewhere/else.har"}, {"XDG_CACHE_HOME": "/elsewhere"}],
    ids=["default", "env", "xdg"],
)
def test_python_names_the_same_har_as_the_renderer(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name in ("SUDOKUPAD_HAR", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert render_real.default_har() == Path(renderer_default_har())


def test_a_batch_that_fails_early_leaves_no_older_file_of_any_pair(
    tmp_path: Path,
) -> None:
    """The local launch fails, so the link launch never runs: its older files go too."""
    shots = _variants(tmp_path)[:2]
    old = [f for _, png in shots for f in (png, render_real.viewbox_file(png))]
    for f in old:
        f.write_bytes(b"OLD")
    with pytest.raises(render_real.RenderError) as e:
        with no_renderer(1, "no recording"):
            render_real.screenshot(shots)
    assert e.value.png == shots[0][1]
    assert not any(f.exists() for f in old)


@needs_playwright
def test_a_render_with_no_recording_removes_every_older_output_and_names_the_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert ENV is not None
    monkeypatch.setitem(ENV, "SUDOKUPAD_HAR", str(tmp_path / "none.har"))
    one, two = tmp_path / "one.png", tmp_path / "two.png"
    old = [one, two, render_real.viewbox_file(two)]
    for f in old:
        f.write_bytes(b"OLD")
    result = _render(("--local", "p.scl.txt", str(one)), ("p.scl.txt", str(two)))
    assert result.returncode == 1
    assert result.stderr.startswith(f"{one}: "), result.stderr
    assert not any(f.exists() for f in old)


@needs_node
def test_the_renderer_and_python_name_the_same_viewbox_file() -> None:
    outs = ["d/a.png", "d/a.out", "d/a.b.png", "d/a.PNG"]
    script = f"console.log(JSON.stringify(process.argv.slice(1).map(require({SCRIPT!r}).viewboxFile)));"
    result = subprocess.run(
        ["node", "-e", script, "--", *outs], capture_output=True, text=True, check=True
    )
    assert json.loads(result.stdout) == [str(render_real.viewbox_file(o)) for o in outs]


@needs_playwright
def test_a_viewbox_render_to_a_name_that_is_no_png_writes_the_file_python_finds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = Path(_src(tmp_path, "viewbox"))
    assert ENV is not None
    monkeypatch.setenv("SUDOKUPAD_HAR", ENV["SUDOKUPAD_HAR"])
    out = tmp_path / "b.out"
    render_real.screenshot([(src, out)], viewbox=True)
    assert render_real.viewbox_file(out).read_text() == "-16 -16 288 288"
