"""`render_real.js` renders offline: it replays SudokuPad's app from a HAR and never touches the network.

A stand-in app (`APP_JS`) served from synthetic HAR entries under `https://sudokupad.app/` plays SudokuPad, so
no test needs the real app, a real recording or a network. It reads its puzzle from the page path (an
`scl…` token) or from `api/puzzle/<id>`, loads `/lazy.js` when the puzzle says `lazy`, and draws an
`svg#svgrenderer` whose red channel is `len(puzzle) % 200 + 50`: the colour says which puzzle body it was given.
"""

import base64
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from sudokupad_render import codec
from sudokupad_render.testkit import (
    ENV,
    HAR_STORE,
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
  const id = new URLSearchParams(location.search).get('puzzle') || location.pathname.slice(1);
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
SCL = "sclAAAAAAAAAA"  # 13 characters: the stand-in draws it in rgb(63,0,0)
RED = (63, 0, 0)
RED_V2 = (73, 0, 0)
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
    return subprocess.run(
        ["node", SCRIPT, "--har", har, *args],
        env=ENV,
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
def test_the_puzzle_request_wins_over_a_har_entry_for_the_same_url(tmp_path, scl):
    out = tmp_path / "out.png"
    har = app_har(
        tmp_path / "app.har",
        har_entry(
            APP + "api/puzzle/local-111", "STALE-FROM-THE-HAR-RECORDING", "text/plain"
        ),
    )
    result = in_browser(f"""
      const real = Date.now;
      Date.now = () => new Error().stack.includes('render_real.js') ? 111 : real();     // the page id of this render
      const urls = [];
      pg.on('request', r => urls.push(r.url()));
      const net = await R.attachNetwork(pg, {{ har: {har!r} }});
      await R.shoot(pg, {scl!r}, {str(out)!r}, {{ local: true, grid: false, net }});
      await net.finish(true);
      console.log(JSON.stringify(urls));""")
    assert result.returncode == 0, result.stderr
    assert APP + "api/puzzle/local-111" in json.loads(
        result.stdout.splitlines()[-1]
    )  # the id is Date.now's, so the HAR entry was in play
    assert count_pixels(out, RED) > 0


@needs_playwright
def test_a_scl_link_renders_offline_from_the_same_har(tmp_path):
    url = tmp_path / "p.url.txt"
    url.write_text(APP + SCL + "?setting-nogrid=1")
    out = tmp_path / "out.png"
    result = render(app_har(tmp_path / "app.har"), str(url), str(out))
    assert result.returncode == 0, result.stderr
    assert count_pixels(out, RED) > 0


@needs_playwright
@pytest.mark.parametrize("flags", [[], ["--record"]], ids=["offline", "record"])
def test_a_short_link_is_refused_telling_the_caller_to_render_the_saved_file(
    tmp_path, flags
):
    url = tmp_path / "short.url.txt"
    url.write_text(APP + "abc123")
    out = tmp_path / "out.png"
    result = render(app_har(tmp_path / "app.har"), *flags, str(url), str(out))
    assert result.returncode != 0
    assert "short link" in result.stderr and "abc123" in result.stderr, result.stderr
    assert "fetch it first" in result.stderr
    assert not out.exists()


@needs_playwright
def test_a_missing_har_is_an_error_naming_the_record_step(tmp_path, scl):
    har = tmp_path / "none.har"
    result = render(str(har), "--local", scl, str(tmp_path / "out.png"))
    assert result.returncode != 0
    assert str(har) in result.stderr and "--record" in result.stderr, result.stderr


class _App(BaseHTTPRequestHandler):
    """The stand-in app on loopback, for a recording: any path is the page, plus `app.js` and a third-party script."""

    seen = []
    version = 1  # which SudokuPad the page and its app.js are

    def do_HEAD(self):
        self.do_GET(send_body=False)

    def do_GET(self, send_body=True):
        type(self).seen.append(self.path)
        body, mime = (
            (APP_JS_V2 if "v=2" in self.path else APP_JS, "application/javascript")
            if self.path.startswith("/app.js")
            else ("window.lazy = 1;", "application/javascript")
            if self.path.startswith("/lazy.js")
            else (BINARY, "image/png")
            if self.path.startswith("/embedded.png")
            else (BINARY, "text/html")
            if self.path.startswith("/bin.dat")  # a font served with the wrong type
            else (SCL, "text/plain")
            if self.path.startswith("/api/puzzle/")
            else (PAGE.replace("v=1", f"v={type(self).version}"), "text/html")
        )
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 (the stdlib name)
        pass


@pytest.fixture
def app_server():
    _App.seen = []
    _App.version = 1
    server = HTTPServer(("127.0.0.1", 0), _App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, _App.seen
    server.shutdown()


def _link(tmp_path, server, name, token):
    path = tmp_path / f"{name}.url.txt"
    path.write_text(f"http://127.0.0.1:{server.server_port}/{token}")
    return str(path)


def _urls(har):
    return [e["request"]["url"] for e in json.loads(open(har).read())["log"]["entries"]]


@needs_playwright
def test_a_recording_renders_online_then_replays_with_the_server_gone(
    tmp_path, app_server
):
    server, seen = app_server
    har = str(tmp_path / "rec.har")
    link = _link(tmp_path, server, "a", SCL)
    online = tmp_path / "online.png"
    result = render(har, "--record", link, str(online))
    assert result.returncode == 0, result.stderr
    assert seen, "the recording never reached the server"
    urls = _urls(har)
    assert any("/app.js" in u for u in urls)
    assert not any("cookiebot" in u for u in urls)
    server.shutdown()
    offline = tmp_path / "offline.png"
    result = render(har, link, str(offline))
    assert result.returncode == 0, result.stderr
    assert online.read_bytes() == offline.read_bytes()


@needs_playwright
def test_a_second_recording_adds_to_the_har_instead_of_replacing_it(
    tmp_path, app_server
):
    server, _ = app_server
    har = str(tmp_path / "rec.har")
    first = _link(tmp_path, server, "a", "sclAAAAAAAAAAbin")
    second = _link(tmp_path, server, "b", "sclBBBBBBBBBBlazy")
    assert render(har, "--record", first, str(tmp_path / "1.png")).returncode == 0
    assert render(har, "--record", second, str(tmp_path / "2.png")).returncode == 0
    urls = _urls(har)
    assert any("/bin.dat" in u for u in urls), urls
    assert any("/lazy.js" in u for u in urls), urls
    assert sum(u.split("?")[0].split("/")[-1].startswith("scl") for u in urls) == 1, (
        urls
    )  # one copy of the page, not one per puzzle


@needs_playwright
def test_a_recording_never_holds_a_puzzle_body(tmp_path, app_server):
    server, _ = app_server
    har = str(tmp_path / "rec.har")
    result = render(
        har, "--record", _link(tmp_path, server, "a", "abc123"), str(tmp_path / "1.png")
    )
    assert result.returncode == 0, result.stderr
    assert not any("/api/puzzle/" in u for u in _urls(har)), _urls(har)


@needs_playwright
def test_a_binary_file_served_as_text_is_recorded_byte_for_byte(tmp_path, app_server):
    server, _ = app_server
    har = str(tmp_path / "rec.har")
    assert (
        render(
            har,
            "--record",
            _link(tmp_path, server, "a", "sclAAAAAAAAAAbin"),
            str(tmp_path / "1.png"),
        ).returncode
        == 0
    )
    entries = [
        e
        for e in json.load(open(har))["log"]["entries"]
        if "/bin.dat" in e["request"]["url"]
    ]
    assert len(entries) == 1, (
        entries
    )  # not also the mangled copy the recorder saw of the fetch
    content = entries[0]["response"]["content"]
    assert (
        content.get("encoding") == "base64"
        and base64.b64decode(content["text"]) == BINARY
    ), content


@needs_playwright
def test_an_image_a_puzzle_embeds_is_recorded_and_replays_for_the_head_and_the_get_the_app_makes(
    tmp_path, app_server
):
    server, seen = app_server
    har = str(tmp_path / "rec.har")
    link = _link(tmp_path, server, "a", "sclAAAAAAAimg")
    assert render(har, "--record", link, str(tmp_path / "online.png")).returncode == 0
    assert any("/embedded.png" in u for u in _urls(har)), _urls(har)
    server.shutdown()

    offline = render(har, link, str(tmp_path / "offline.png"))

    assert offline.returncode == 0, offline.stderr
    assert (tmp_path / "online.png").read_bytes() == (
        tmp_path / "offline.png"
    ).read_bytes()


@needs_playwright
def test_a_re_recording_after_an_update_replaces_the_old_app_in_the_har(
    tmp_path, app_server
):
    server, _ = app_server
    har = str(tmp_path / "rec.har")
    link = _link(tmp_path, server, "a", SCL)
    assert render(har, "--record", link, str(tmp_path / "v1.png")).returncode == 0
    _App.version = 2  # SudokuPad ships its next version
    assert render(har, "--record", link, str(tmp_path / "v2.png")).returncode == 0
    server.shutdown()

    offline = tmp_path / "offline.png"
    result = render(har, link, str(offline))

    assert result.returncode == 0, result.stderr
    assert count_pixels(offline, RED_V2) > 0 and count_pixels(offline, RED) == 0


@needs_playwright
def test_recorders_finishing_together_all_keep_their_entries(tmp_path):
    """`mergeHar` reads, merges and renames the HAR; without a lock, recorders that finish together each merge into
    the same old copy and the last rename drops the others' entries. A large HAR makes the read-to-rename window wide."""
    har = tmp_path / "shared.har"
    base = [
        har_entry(
            f"https://sudokupad.app/old-{i}.js", "x" * 2000, "application/javascript"
        )
        for i in range(3000)
    ]
    write_har(har, *base)
    recorders = 6
    for i in range(recorders):
        write_har(
            tmp_path / f"fresh{i}.rec",
            har_entry(
                f"https://sudokupad.app/new-{i}.js", "y", "application/javascript"
            ),
        )
    script = f"""
      const R = require({HAR_STORE!r}), i = process.argv[1];
      const at = Number(process.argv[2]); while (Date.now() < at) {{}}
      R.mergeHar({str(har)!r}, {str(tmp_path)!r} + '/fresh' + i + '.rec');
    """
    start = str(int(time.time() * 1000) + 3000)
    procs = [
        subprocess.Popen(
            ["node", "-e", script, "--", str(i), start],
            env=ENV,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(recorders)
    ]
    errors = [p.communicate()[1] for p in procs]
    assert [p.returncode for p in procs] == [0] * recorders, errors
    urls = _urls(str(har))
    assert [
        i for i in range(recorders) if f"https://sudokupad.app/new-{i}.js" not in urls
    ] == []
    assert len([u for u in urls if "/old-" in u]) == 3000
    assert not list(tmp_path.glob("shared.har.*")), list(tmp_path.glob("shared.har.*"))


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
    APP + "?puzzle=" + SCL,
    APP + "abc123",
    APP + "ctcQQ?setting-nogrid=1",
    APP + "fpuzzlesXYZ",
    APP + "fpuzXYZ#x",
    APP + "?puzzle=abc123",
    APP + "scf123",
    APP,
    "https://www.sudokupad.app/" + SCL,
    APP + "some/path/og8j5c3tiw",
    APP + "abc123/",
]


def short_link_ids(links):
    """`render_real.js`'s `shortLinkId` for each link, run in node."""
    script = f"const R = require({SCRIPT!r}); console.log(JSON.stringify(process.argv.slice(1).map(R.shortLinkId)));"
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
def test_the_renderer_and_the_codec_agree_on_which_links_name_a_puzzle_by_its_body():
    """`shortLinkId` (render_real.js) restates `codec.link_token`'s rule; neither may drift from the other."""
    by_body_js = [token is None for token in short_link_ids(LINKS)]
    by_body_py = [codec.link_token(u).startswith(codec.ENCODED_PREFIXES) for u in LINKS]
    assert by_body_js == by_body_py, list(zip(LINKS, by_body_js, by_body_py))


@needs_playwright
def test_the_renderer_names_the_same_token_as_the_codec_for_extra_path_parts_and_a_trailing_slash():
    """The agreement test above compares only the by-body verdict; this compares the token `shortLinkId` returns."""
    links = LINKS[-2:]  # the extra-path and trailing-slash links
    assert (
        short_link_ids(links)
        == ["og8j5c3tiw", "abc123"]
        == [codec.link_token(u) for u in links]
    )
