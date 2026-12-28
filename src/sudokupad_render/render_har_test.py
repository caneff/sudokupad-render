"""`render_real.js` replays SudokuPad's app from the shared recording, and only a miss reaches the network.

The tests run with `LIVE_OFFLINE=1` (a miss then fails), except those of a miss, which answer it from loopback.

A stand-in app (`APP_JS`) served from synthetic HAR entries under `https://sudokupad.app/` plays SudokuPad, so
no test needs the real app, a real recording or a network. It reads its puzzle from the page path (an
`scl…` token) or from `api/puzzle/<id>`, loads `/lazy.js` when the puzzle says `lazy`, and draws an
`svg#svgrenderer` whose red channel is `len(puzzle) % 200 + 50`: the colour says which puzzle body it was given.
"""

import contextlib
import io
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from sudokupad_render import codec
from sudokupad_render.testkit import (
    APP_PAGE,
    CODEC_FIXTURES,
    ENV,
    SCRIPT,
    count_pixels,
    har_entry,
    in_browser,
    needs_playwright,
    write_har,
)

APP = "https://sudokupad.app/"
APP_JS = """
(async () => {
  const id = new URLSearchParams(location.search).get('puzzleid') || location.pathname.slice(1);
  const body = /^scl/.test(id) ? id : await (await fetch('/api/puzzle/' + id)).text();
  if (body.includes('bin')) await fetch('/bin.dat?v=1');
  if (body.includes('img')) { await fetch('/embedded.png', { method: 'HEAD' }); await fetch('/embedded.png'); }   // a puzzle's own image (`bgimage`): SudokuPad asks with HEAD, then GET
  if (body.includes('lazy')) await new Promise(r => {
    const s = document.createElement('script'); s.src = '/lazy.js?v=1'; s.onload = s.onerror = r; document.head.appendChild(s);
  });
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  svg.id = 'svgrenderer'; svg.setAttribute('width', 300); svg.setAttribute('height', 300); svg.style.display = 'block';
  for (let i = 0; i < 30; i++) {
    const r = document.createElementNS(NS, 'rect');
    r.setAttribute('x', i * 9); r.setAttribute('width', 8); r.setAttribute('height', 8);
    r.setAttribute('fill', `rgb(${body.length % 200 + 50},0,0)`); svg.appendChild(r);
  }
  document.body.appendChild(svg);
})();
"""
APP_JS_V2 = APP_JS.replace(
    "% 200 + 50", "% 200 + 60"
)  # SudokuPad's next version draws the same board 10 lighter
PAGE = (
    "<!doctype html><body style='margin:0;background:#fff'><button>Start Puzzle</button>"
    "<script src='https://consent.cookiebot.com/uc.js'></script><script src='/app.js?v=1'></script></body>"
)
SCL = "scl" + "A" * 21  # 24 characters, the shortest a link takes for a puzzle
RED = (74, 0, 0)  # what the stand-in draws `SCL` in
RED_V2 = (84, 0, 0)
APP_HOSTS = json.loads((Path(__file__).parent / "sudokupad_links.json").read_text())[
    "hosts"
]  # every host a link to the app may name
BINARY = bytes(range(128, 256)) + b"\x00\xff"  # not valid UTF-8


def app_har(path, *extra, lazy=True):
    """A HAR holding the stand-in app, recorded (as SudokuPad's was) on one puzzle path, not the one rendered."""
    entries = [
        har_entry(APP + "local-1?setting-hidesvenpeek=1&setting-nogrid=1", PAGE),
        har_entry(APP + "app.js?v=1", APP_JS, "application/javascript"),
    ]
    if lazy:
        entries.append(
            har_entry(APP + "lazy.js?v=1", "window.lazy = 1;", "application/javascript")
        )
    return write_har(path, *entries, *extra)


def render(har, *args, timeout=120):
    assert ENV is not None
    return subprocess.run(
        ["node", SCRIPT, *args],
        env={**ENV, "SUDOKUPAD_HAR": str(har)},
        capture_output=True,
        text=True,
        timeout=timeout,
    )


@pytest.fixture
def scl(tmp_path):
    path = tmp_path / "p.scl.txt"
    path.write_text(SCL)
    return str(path)


@needs_playwright
def test_a_local_render_replays_the_app_from_the_har_for_a_page_path_it_never_recorded(
    tmp_path, scl
):
    out = tmp_path / "out.png"
    result = render(app_har(tmp_path / "app.har"), "--local", scl, str(out))
    assert result.returncode == 0, result.stderr
    assert count_pixels(out, RED) > 0


@needs_playwright
def test_a_request_missing_from_the_har_fails_the_render_naming_the_url(tmp_path, scl):
    lazy = tmp_path / "lazy.scl.txt"
    lazy.write_text("sclAAAAAAAAAAlazy")
    out = tmp_path / "out.png"
    result = render(
        app_har(tmp_path / "app.har", lazy=False), "--local", str(lazy), str(out)
    )
    assert result.returncode != 0
    assert APP + "lazy.js?v=1" in result.stderr, result.stderr
    assert not out.exists()


@needs_playwright
def test_the_puzzle_request_wins_over_a_har_entry_for_the_same_url(
    tmp_path, scl, monkeypatch
):
    out = tmp_path / "out.png"
    har = app_har(
        tmp_path / "app.har",
        har_entry(
            APP + "api/puzzle/local-111", "STALE-FROM-THE-HAR-RECORDING", "text/plain"
        ),
    )
    monkeypatch.setitem(ENV, "SUDOKUPAD_HAR", har)
    result = in_browser(f"""
      const real = Date.now;
      Date.now = () => new Error().stack.includes('app_page.js') ? 111 : real();     // the page id of this render
      const urls = [];
      pg.on('request', r => urls.push(r.url()));
      const net = await A.attachNetwork(pg);
      await R.shoot(pg, {scl!r}, {str(out)!r}, {{ local: true, grid: false, net }});
      await net.finish(true);
      console.log(JSON.stringify(urls));""")
    assert result.returncode == 0, result.stderr
    assert APP + "api/puzzle/local-111" in json.loads(
        result.stdout.splitlines()[-1]
    )  # the id is Date.now's, so the HAR entry was in play
    assert count_pixels(out, RED) > 0


@needs_playwright
@pytest.mark.parametrize("host", APP_HOSTS)
def test_a_scl_link_renders_offline_from_the_same_har(tmp_path, host):
    url = tmp_path / "p.url.txt"
    url.write_text(f"https://{host}/{SCL}?setting-nogrid=1")
    out = tmp_path / "out.png"
    result = render(app_har(tmp_path / "app.har"), str(url), str(out))
    assert result.returncode == 0, result.stderr
    assert count_pixels(out, RED) > 0


@needs_playwright
def test_a_puzzleid_link_renders_the_puzzle_its_query_names(tmp_path: Path) -> None:
    url = tmp_path / "p.url.txt"
    url.write_text(f"{APP}?puzzleid={SCL}")
    out = tmp_path / "out.png"
    result = render(app_har(tmp_path / "app.har"), str(url), str(out))
    assert result.returncode == 0, result.stderr
    assert count_pixels(out, RED) > 0


@needs_playwright
def test_a_puzzle_parameter_link_is_refused_before_the_app_loads(
    tmp_path: Path,
) -> None:
    url = tmp_path / "p.url.txt"
    url.write_text(f"{APP}?puzzle={SCL}")
    out = tmp_path / "out.png"
    started = time.monotonic()
    result = render(app_har(tmp_path / "app.har"), str(url), str(out))
    assert result.returncode != 0
    assert "?puzzle=" in result.stderr and "?puzzleid=" in result.stderr, result.stderr
    assert time.monotonic() - started < 20  # not the 30 s render wait
    assert not out.exists()


@needs_playwright
def test_a_short_link_is_refused_telling_the_caller_to_render_the_saved_file(
    tmp_path,
):
    url = tmp_path / "short.url.txt"
    url.write_text(APP + "abc123")
    out = tmp_path / "out.png"
    result = render(app_har(tmp_path / "app.har"), str(url), str(out))
    assert result.returncode != 0
    assert "short link" in result.stderr and "abc123" in result.stderr, result.stderr
    assert "fetch it first" in result.stderr
    assert not out.exists()


@needs_playwright
def test_a_missing_recording_that_cannot_be_made_is_an_error_naming_it(tmp_path, scl):
    har = tmp_path / "none.har"
    result = render(str(har), "--local", scl, str(tmp_path / "out.png"))
    assert result.returncode != 0
    assert str(har) in result.stderr and "no recording" in result.stderr, result.stderr


# The slow file's delay: well past the render's own fixed waits (300 ms of stability and the 1.5 s solved-dialog
# wait), so a render that did not wait for it would shoot without it on any box.
SLOW_S = 6


class _Files(BaseHTTPRequestHandler):
    """A loopback host for the files a recording lacks: `lazy.js`, an image, and a slow one."""

    seen: list[str] = []

    def do_GET(self):
        type(self).seen.append(self.path)
        if self.path.startswith("/slow"):
            time.sleep(SLOW_S)
        body, mime = (
            (BINARY, "image/png")
            if self.path.startswith("/embedded.png")
            else (b"window.lazy = 1;", "application/javascript")
        )
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 (the stdlib name)
        pass


@pytest.fixture
def files(online):
    """The loopback host, with the network allowed."""
    _Files.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Files)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", _Files.seen
    server.shutdown()


def _fresh_har(path, app_js):
    """A recording the module replays as it is, with the network allowed: written now, so it is not stale, and
    holding fabric.js, because the module takes a recording without it for incomplete and records SudokuPad over it."""
    return write_har(
        path,
        har_entry(APP + "local-1", PAGE),
        har_entry(APP + "app.js?v=1", app_js, "application/javascript"),
        har_entry(APP + "fabric.js", "//", "application/javascript"),
    )


def _urls(har):
    return [
        e["request"]["url"] for e in json.loads(Path(har).read_text())["log"]["entries"]
    ]


@needs_playwright
@pytest.mark.parametrize(
    "puzzle,path",
    [("lazy", "/lazy.js?v=1"), ("img", "/embedded.png")],
    ids=["a script", "an image asked with HEAD then GET"],
)
def test_a_file_the_recording_lacks_is_fetched_and_kept(tmp_path, files, puzzle, path):
    host, seen = files
    app = APP_JS.replace("'/lazy.js", f"'{host}/lazy.js").replace(
        "'/embedded.png'", f"'{host}/embedded.png'"
    )
    har = _fresh_har(tmp_path / "app.har", app)
    scl = tmp_path / "p.scl.txt"
    scl.write_text(SCL + puzzle)
    first = render(har, "--local", str(scl), str(tmp_path / "1.png"))
    assert first.returncode == 0, first.stderr
    assert host + path in _urls(har), _urls(har)

    seen.clear()
    again = render(har, "--local", str(scl), str(tmp_path / "2.png"))

    assert again.returncode == 0, again.stderr
    assert seen == []


@needs_playwright
def test_a_render_waits_for_a_file_that_is_still_on_its_way(tmp_path, files):
    host, _ = files
    app = APP_JS.replace(
        "document.body.appendChild(svg);\n",
        "document.body.appendChild(svg);\n"
        f"  fetch('{host}/slow').then(() => {{ const r = document.createElementNS(NS, 'rect');"
        " r.setAttribute('width', 50); r.setAttribute('height', 50); r.setAttribute('y', 100);"
        " r.setAttribute('fill', 'rgb(0,255,0)'); svg.appendChild(r); });\n",
    )
    out = tmp_path / "out.png"
    scl = tmp_path / "p.scl.txt"
    scl.write_text(SCL)
    har = _fresh_har(tmp_path / "app.har", app)
    result = render(har, "--local", str(scl), str(out))
    assert result.returncode == 0, result.stderr
    assert count_pixels(out, (0, 255, 0)) > 0


HAR_FIXTURES = Path(__file__).parent / "fixtures" / "har"


def test_the_solved_fixture_loads_finished_so_the_recording_holds_the_solved_dialogs_files():
    puzzle = codec.decode(
        (HAR_FIXTURES / "solved.scl.txt").read_text(), "fixture"
    ).puzzle
    entered = "".join(
        str(cell.get("value", ".")) for row in puzzle["cells"] for cell in row
    )
    assert entered == puzzle["metadata"]["solution"] and "." not in entered


LINKS = [
    APP + SCL,
    APP + "?puzzleid=" + SCL,
    APP + "abc123",
    APP + "ctc" + "Q" * 24 + "?setting-nogrid=1",
    APP + "fpuzzles" + "X" * 24,
    APP + "fpuz" + "X" * 24 + "#x",
    APP + "sclab12xyz",
    APP + "sclN4Ig+w==",  # short, but `+` and `=` are no short-id characters: a body
    APP + "ctcab12xyz/",
    APP + "?puzzleid=fpuzab12xy",
    APP + "?puzzleid=abc123",
    APP + "scf123",
    APP,
    "https://www.sudokupad.app/" + SCL,
    APP + "some/path/og8j5c3tiw",
    APP + "abc123/",
]


def short_link_ids(links):
    """`app_page.js`'s `shortLinkId` for each link, run in node."""
    script = f"const A = require({APP_PAGE!r}); console.log(JSON.stringify(process.argv.slice(1).map(A.shortLinkId)));"
    return json.loads(
        subprocess.run(
            ["node", "-e", script, "--", *links],
            env=ENV,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout
    )


@needs_playwright
def test_the_renderer_and_the_codec_agree_on_which_links_name_a_puzzle_by_its_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`shortLinkId` (app_page.js) restates the codec's rule; neither may drift from the other."""
    fetched: list[str] = []

    def fake(url: str, timeout: float) -> contextlib.closing[io.BytesIO]:
        fetched.append(url)
        return contextlib.closing(io.BytesIO(b"sclFETCHED"))

    monkeypatch.setattr("urllib.request.urlopen", fake)

    def by_body(link: str) -> bool:
        """The codec hands the link's own body back, with no fetch and no refusal."""
        fetched.clear()
        try:
            codec.encoded_string(link)
        except ValueError:
            return False
        return not fetched

    by_body_js = [token is None for token in short_link_ids(LINKS)]
    by_body_py = [by_body(u) for u in LINKS]
    assert by_body_js == by_body_py, list(zip(LINKS, by_body_js, by_body_py))


@needs_playwright
@pytest.mark.parametrize("short_id", ["sclab12xyz", "ctcab12xyz", "fpuzab12xy"])
def test_the_renderer_takes_a_prefixed_short_id_for_a_short_link(
    short_id: str,
) -> None:
    links = [
        APP + short_id,
        f"https://www.sudokupad.app/{short_id}/",
        APP + "?puzzleid=" + short_id,
    ]

    assert short_link_ids(links) == [short_id] * len(links)


@needs_playwright
def test_the_renderer_takes_an_encoded_link_for_no_short_link() -> None:
    links = [
        APP + (CODEC_FIXTURES / name).read_text().strip()
        for name in ("ctc-link.txt", "fpuz-link.txt")
    ]

    assert short_link_ids(links) == [None, None]


@needs_playwright
def test_the_renderer_names_the_same_token_as_the_codec_for_extra_path_parts_and_a_trailing_slash():
    """The agreement test above compares only the by-body verdict; this compares the token `shortLinkId` returns."""
    links = LINKS[-2:]  # the extra-path and trailing-slash links
    assert (
        short_link_ids(links)
        == ["og8j5c3tiw", "abc123"]
        == [codec.link_token(u) for u in links]
    )
