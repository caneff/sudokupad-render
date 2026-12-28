"""Tests for codec — the puzzle file in and out."""

import contextlib
import http.client
import io
import json
import socket
import subprocess
import sys
import time
import urllib.error
from email.message import Message
from pathlib import Path

import lzstring
import pytest

from sudokupad_render import codec
from sudokupad_render.testkit import CODEC_FIXTURES, fpuzzle, fpuzzles_link, needs_app

PUZZLE = {"lines": [{"color": "#000f", "thickness": 1, "d": "M0 0 L1 1"}]}


def test_codec_holds_only_the_file_names():
    """The module's whole point: puzzle file in and out. Build tooling stays in sudokupad-art."""
    public = {
        name
        for name in vars(codec)
        if not name.startswith("_") and callable(getattr(codec, name))
    }
    assert public == {
        "load",
        "decode",
        "Decoded",
        "link_token",
        "encoded_string",
        "dump_scl",
        "save",
        "shorten",
        "save_report",
        "json_text",
    }


def test_load_reads_the_fixture_instead_of_fetching(tmp_path):
    fixture = tmp_path / "source.json"
    fixture.write_text(json.dumps(PUZZLE))

    assert codec.load("og8j5c3tiw", str(fixture)) == PUZZLE


def test_load_names_refresh_when_the_fixture_is_missing(tmp_path):
    missing = tmp_path / "source.json"

    with pytest.raises(FileNotFoundError, match="--refresh"):
        codec.load("og8j5c3tiw", str(missing))


def test_load_with_refresh_fetches_and_rewrites_the_fixture(tmp_path, monkeypatch):
    fixture = tmp_path / "source.json"
    fixture.write_text(json.dumps({"lines": ["stale"]}))
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda url, timeout: contextlib.closing(
            io.BytesIO(codec.dump_scl(PUZZLE).encode())
        ),
    )

    assert codec.load("og8j5c3tiw", str(fixture), refresh=True) == PUZZLE
    assert fixture.read_text(encoding="utf-8") == codec.json_text(PUZZLE)


def test_load_fetches_when_the_module_refresh_gate_is_on_and_refresh_is_unset(
    tmp_path, monkeypatch
):
    """`run_build --refresh` sets `codec.REFRESH`; the `load` inside the build passes no `refresh`."""
    fixture = tmp_path / "source.json"
    fixture.write_text(json.dumps({"lines": ["stale"]}))
    seen = []
    _serve(monkeypatch, codec.dump_scl(PUZZLE), seen)
    monkeypatch.setattr(codec, "REFRESH", True)

    assert codec.load("og8j5c3tiw", str(fixture)) == PUZZLE
    assert seen == ["https://sudokupad.app/api/puzzle/og8j5c3tiw"]
    assert json.loads(fixture.read_text()) == PUZZLE


def test_load_reads_the_stale_fixture_when_the_gate_is_off_and_refresh_is_unset(
    tmp_path, monkeypatch
):
    fixture = tmp_path / "source.json"
    fixture.write_text(json.dumps({"lines": ["stale"]}))
    monkeypatch.setattr(codec, "REFRESH", False)

    assert codec.load("og8j5c3tiw", str(fixture)) == {"lines": ["stale"]}


def test_load_refresh_false_overrides_the_module_gate(tmp_path, monkeypatch):
    fixture = tmp_path / "source.json"
    fixture.write_text(json.dumps({"lines": ["stale"]}))
    monkeypatch.setattr(codec, "REFRESH", True)

    assert codec.load("og8j5c3tiw", str(fixture), refresh=False) == {"lines": ["stale"]}


def test_shorten_posts_the_scl_to_createlink_and_returns_the_short_id(monkeypatch):
    """`shorten` makes a public short link in a real run; here `urlopen` is stubbed, so nothing is sent."""
    sent = []

    def fake_urlopen(req, timeout):
        sent.append((req, timeout))
        return contextlib.closing(io.BytesIO(b'{"shortid": "abc123xyz0"}'))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    assert codec.shorten("sclDEADBEEF") == "abc123xyz0"
    [(req, timeout)] = sent
    assert timeout == 15
    assert (req.full_url, req.get_method()) == (
        "https://sudokupad.app/admin/createlink",
        "POST",
    )
    assert json.loads(req.data) == {"puzzle": "sclDEADBEEF"}
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("User-agent") == "Mozilla/5.0"


def test_load_joins_an_emoji_that_sudokupad_stored_as_two_utf16_units(
    tmp_path, monkeypatch
):
    """SudokuPad compresses UTF-16 units, so an emoji outside the BMP arrives as a surrogate pair;
    load returns the one character, and the fixture it writes is valid UTF-8."""
    body = '{"metadata":{"title":"Emoji \ud83e\udedb fixture"}}'
    blob = "scl" + lzstring.LZString().compressToBase64(body)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda url, timeout: contextlib.closing(io.BytesIO(blob.encode())),
    )
    fixture = tmp_path / "source.json"

    assert codec.load("abcd123xyz", str(fixture), refresh=True) == {
        "metadata": {"title": "Emoji \U0001fadb fixture"}
    }
    assert (
        json.loads(fixture.read_text(encoding="utf-8"))["metadata"]["title"]
        == "Emoji \U0001fadb fixture"
    )


def test_load_joins_an_emoji_title_on_the_plain_json_path_without_the_node_loader(
    monkeypatch,
):
    """`needs_app` is not set: the surrogate join is the plain decode's own, and a fall-through to the node loader fails here."""

    def no_loader(*args, **kwargs):
        raise AssertionError("fell through to SudokuPad's loader")

    monkeypatch.setattr("subprocess.run", no_loader)
    blob = "scl" + lzstring.LZString().compressToBase64(
        '{"metadata":{"title":"Emoji \ud83e\udedb fixture"}}'
    )

    assert codec.load(blob) == {"metadata": {"title": "Emoji \U0001fadb fixture"}}


def _plain_link(body: object) -> str:
    return _compact_link(json.dumps(body))


def test_load_hoists_the_metadata_cages_of_a_plain_json_scl_body() -> None:
    link = _plain_link(
        {
            "cages": [
                {"value": "title: T"},
                {"value": "rules: R"},
                {"value": "5", "cells": [[0, 0]]},
            ]
        }
    )

    puzzle = codec.load(link)

    assert puzzle["metadata"] == {"title": "T", "rules": "R"}
    assert puzzle["cages"] == [{"value": "5", "cells": [[0, 0]]}]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"lines": []}, id="no-cages"),
        pytest.param({"cages": [{"value": "5", "cells": [[0, 0]]}]}, id="sum-cage"),
        pytest.param({"cages": None}, id="null-cages"),
        pytest.param({"cages": [None, "a"]}, id="cages-that-are-not-objects"),
    ],
)
def test_load_leaves_a_plain_json_scl_body_without_metadata_cages_unchanged(
    body: dict[str, object],
) -> None:
    assert codec.load(_plain_link(body)) == body


@pytest.mark.parametrize("metadata", [None, []], ids=["null", "empty-list"])
def test_load_reads_a_null_or_empty_metadata_beside_a_title_cage_as_none(
    metadata: object,
) -> None:
    link = _plain_link({"metadata": metadata, "cages": [{"value": "title: T"}]})

    assert codec.load(link)["metadata"] == {"title": "T"}


def test_decode_refuses_a_plain_json_list_naming_the_src() -> None:
    with pytest.raises(ValueError, match="'the-src' .*not a puzzle object"):
        codec.decode(_plain_link([1, 2, 3]), "the-src")


def _serve(monkeypatch, payload, seen):
    def fake(url, timeout):
        seen.append(url)
        return contextlib.closing(io.BytesIO(payload.encode()))

    monkeypatch.setattr("urllib.request.urlopen", fake)


@pytest.mark.parametrize("name", ["puzzle.scl", "puzzle.scl.txt", "puzzle.txt"])
def test_load_reads_a_local_scl_file(tmp_path, name):
    path = tmp_path / name
    path.write_text(codec.dump_scl(PUZZLE) + "\n")

    assert codec.load(str(path)) == PUZZLE


def test_load_of_a_short_id_passes_the_fetch_timeout_to_urlopen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timeouts: list[float] = []

    def fake(url: str, timeout: float) -> contextlib.closing[io.BytesIO]:
        timeouts.append(timeout)
        return contextlib.closing(io.BytesIO(codec.dump_scl(PUZZLE).encode()))

    monkeypatch.setattr("urllib.request.urlopen", fake)

    codec.load("og8j5c3tiw")

    assert timeouts == [15]


def test_shorten_against_a_server_that_never_answers_fails_within_the_time_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real loopback socket that accepts and never replies, so only the limit `shorten` passes can end it."""
    monkeypatch.undo()  # this test needs the real `urlopen`, against loopback only
    with socket.create_server(("127.0.0.1", 0)) as server:
        monkeypatch.setattr(
            codec, "BASE_URL", f"http://127.0.0.1:{server.getsockname()[1]}/"
        )
        monkeypatch.setattr(codec, "FETCH_TIMEOUT_SECONDS", 0.2)
        started = time.monotonic()

        with pytest.raises(TimeoutError, match="may have made the link") as caught:
            codec.shorten("sclDEADBEEF")

    assert time.monotonic() - started < 5
    assert "admin/createlink" in str(caught.value)


@pytest.mark.parametrize(
    ("reply", "failure", "match"),
    [
        pytest.param(b"<html>no</html>", None, "no short id.*<html>", id="not-json"),
        pytest.param(b'{"error": 1}', None, "no short id", id="no-shortid-key"),
        pytest.param(b"[]", None, "no short id", id="not-an-object"),
        pytest.param(
            b"",
            urllib.error.HTTPError("u", 500, "Oops", Message(), None),
            "createlink answered 500 Oops",
            id="http-500",
        ),
        pytest.param(
            b"",
            urllib.error.URLError("no route to host"),
            "createlink could not be read.*no route",
            id="unreachable",
        ),
    ],
)
def test_shorten_names_what_failed(
    monkeypatch: pytest.MonkeyPatch,
    reply: bytes,
    failure: Exception | None,
    match: str,
) -> None:
    def fake(req: object, timeout: float) -> contextlib.closing[io.BytesIO]:
        if failure:
            raise failure
        return contextlib.closing(io.BytesIO(reply))

    monkeypatch.setattr("urllib.request.urlopen", fake)

    with pytest.raises(ValueError, match=match):
        codec.shorten("sclDEADBEEF")


@pytest.mark.parametrize("error", [AssertionError, AttributeError])
def test_decode_lets_a_programming_error_show(
    monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    def bug(puzzle: dict) -> dict:
        raise error("a bug")

    monkeypatch.setattr(codec, "_hoist_metadata", bug)

    with pytest.raises(error, match="a bug"):
        codec.decode(codec.dump_scl(PUZZLE), "src")


@pytest.mark.parametrize(
    ("failure", "raised"),
    [
        pytest.param(TimeoutError("timed out"), TimeoutError, id="read-timeout"),
        pytest.param(
            urllib.error.URLError(TimeoutError("timed out")),
            TimeoutError,
            id="connect-timeout",
        ),
        pytest.param(
            urllib.error.HTTPError("u", 404, "Not Found", Message(), None),
            ValueError,
            id="http-404",
        ),
        pytest.param(
            urllib.error.URLError("no route to host"), ValueError, id="unreachable"
        ),
        pytest.param(http.client.IncompleteRead(b""), ValueError, id="cut-reply"),
        pytest.param(
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte"),
            ValueError,
            id="unreadable",
        ),
    ],
)
def test_load_names_the_url_and_id_when_the_fetch_fails(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, raised: type[Exception]
) -> None:
    def fail(url: str, timeout: float) -> None:
        raise failure

    monkeypatch.setattr("urllib.request.urlopen", fail)

    with pytest.raises(raised) as caught:
        codec.load("og8j5c3tiw")

    assert "https://sudokupad.app/api/puzzle/og8j5c3tiw" in str(caught.value)
    assert "id='og8j5c3tiw'" in str(caught.value)
    assert caught.value.__cause__ is failure
    if isinstance(failure, urllib.error.HTTPError):
        assert "404 Not Found" in str(caught.value)


@pytest.mark.parametrize("short_id", ["sclab12xyz", "ctcab12xyz", "fpuzab12xy"])
@pytest.mark.parametrize(
    "form",
    [
        "{}",
        "https://sudokupad.app/{}",
        "https://sudokupad.app/{}/",
        "https://sudokupad.app/?puzzle={}",
        "https://sudokupad.app/?puzzleid={}",
    ],
)
def test_load_fetches_a_short_id_that_starts_like_an_encoded_puzzle(
    monkeypatch: pytest.MonkeyPatch, short_id: str, form: str
) -> None:
    seen: list[str] = []
    _serve(monkeypatch, codec.dump_scl(PUZZLE), seen)

    assert codec.load(form.format(short_id)) == PUZZLE
    assert seen == [f"https://sudokupad.app/api/puzzle/{short_id}"]


def test_encoded_string_keeps_a_short_prefixed_token_with_a_base64_only_character(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []
    _serve(monkeypatch, "sclFETCHED", seen)

    assert codec.encoded_string("sclN4Ig+w==") == "sclN4Ig+w=="
    assert seen == []


@pytest.mark.parametrize(
    ("token", "fetched"),
    [("scl" + "a" * 20, True), ("scl" + "a" * 21, False)],
    ids=["23-is-a-short-id", "24-is-a-puzzle"],
)
def test_encoded_string_fetches_a_prefixed_token_only_under_24_characters(
    monkeypatch: pytest.MonkeyPatch, token: str, fetched: bool
) -> None:
    seen: list[str] = []
    _serve(monkeypatch, "sclFETCHED", seen)

    assert codec.encoded_string(token) == ("sclFETCHED" if fetched else token)
    assert bool(seen) == fetched


@pytest.mark.parametrize(
    "encoded",
    [
        "scl" + "a" * 30,
        "ctc" + "a" * 30,
        "fpuz" + "a" * 30,
        "fpuzzles" + "a" * 30,
    ],
    ids=["scl", "ctc", "fpuz", "fpuzzles"],
)
@pytest.mark.parametrize("name", ["puzzle.txt", "puzzle.scl"])
def test_encoded_string_reads_every_encoded_form_from_a_file(
    tmp_path: Path, name: str, encoded: str
) -> None:
    path = tmp_path / name
    path.write_text(encoded + "\n")

    assert codec.encoded_string(str(path)) == encoded


@needs_app
def test_load_reads_a_ctc_or_fpuzzles_string_from_a_txt_file(tmp_path: Path) -> None:
    body = lzstring.LZString().compressToBase64(json.dumps(PUZZLE))
    ctc = tmp_path / "ctc.txt"
    ctc.write_text("ctc" + body)
    fpuzzles = tmp_path / "f.txt"
    fpuzzles.write_text(fpuzzles_link(fpuzzle(title="From a file")))

    assert codec.load(str(ctc)) == PUZZLE
    assert codec.load(str(fpuzzles))["metadata"]["title"] == "From a file"


@pytest.mark.parametrize(
    "src, token",
    [
        ("AbC123xyZ", "AbC123xyZ"),
        ("og8j5c3tiw/", "og8j5c3tiw"),
        ("Xog8j5c3tiw", "Xog8j5c3tiw"),
        ("og8j5c3tiwX", "og8j5c3tiwX"),
        ("XXog8j5c3tiwXX", "XXog8j5c3tiwXX"),
        ("a_b-c9", "a_b-c9"),
        ("https://sudokupad.app/AbC123xyZ", "AbC123xyZ"),
        ("https://sudokupad.app/og8j5c3tiw/", "og8j5c3tiw"),
        ("https://sudokupad.app/some/path/og8j5c3tiw", "og8j5c3tiw"),
        ("https://sudokupad.app/og8j5c3tiw?setting-nogrid=true", "og8j5c3tiw"),
    ],
)
def test_load_resolves_a_short_id_to_its_api_fetch(monkeypatch, src, token):
    seen = []
    _serve(monkeypatch, codec.dump_scl(PUZZLE), seen)

    assert codec.load(src) == PUZZLE
    assert seen == [f"https://sudokupad.app/api/puzzle/{token}"]


def test_load_raises_naming_the_id_when_the_api_payload_is_not_scl(monkeypatch):
    _serve(monkeypatch, "<html>not found</html>", [])

    with pytest.raises(ValueError, match="og8j5c3tiw"):
        codec.load("og8j5c3tiw")


@pytest.mark.parametrize(
    "query",
    ["puzzleid={}", "puzzle={}", "puzzle=abc123&puzzleid={}"],
    ids=["puzzleid", "puzzle", "puzzleid-wins"],
)
def test_load_reads_a_puzzle_query_url_without_a_fetch(query):
    # scl base64 holds `+`, which a query parser would turn into a space
    puzzle = next(
        p
        for p in ({"lines": [{"d": f"M0 0 L{i} 1"}]} for i in range(200))
        if "+" in codec.dump_scl(p)
    )
    scl = codec.dump_scl(puzzle)

    assert codec.load("https://sudokupad.app/?" + query.format(scl)) == puzzle


@needs_app
def test_load_decodes_a_ctc_form_as_the_scl_puzzle_without_a_fetch():
    """SudokuPad's loader aliases `ctc` to `scl`: a ctc body is the SCL puzzle itself."""
    body = lzstring.LZString().compressToBase64(json.dumps(PUZZLE))

    assert codec.load("ctc" + body) == PUZZLE
    assert codec.load("https://sudokupad.app/ctc" + body) == PUZZLE
    assert codec.load("https://sudokupad.app/?puzzle=ctc" + body) == PUZZLE


@needs_app
def test_load_decodes_a_ctc_link_with_a_metadata_object():
    link = (CODEC_FIXTURES / "ctc-link.txt").read_text().strip()

    puzzle = codec.load("https://sudokupad.app/" + link)

    assert puzzle["metadata"] == {
        "title": "Ctc link fixture",
        "author": "nobody",
        "rules": "A made-up puzzle for the codec tests.",
    }
    assert puzzle["cages"] == [
        {"cells": [[0, 0], [0, 1]], "value": "9", "unique": True}
    ]
    assert len(puzzle["cells"]) == 9 and all(len(row) == 9 for row in puzzle["cells"])
    assert puzzle == codec.load("scl" + link.removeprefix("ctc"))


@needs_app
def test_load_converts_an_fpuz_link_to_the_scl_puzzle():
    link = (CODEC_FIXTURES / "fpuz-link.txt").read_text().strip()

    puzzle = codec.load("https://sudokupad.app/" + link)

    assert puzzle["metadata"]["title"] == "Fpuz link fixture"
    assert puzzle["metadata"]["author"] == "nobody"
    assert puzzle["metadata"]["rules"].startswith("Normal Sudoku rules apply.")
    assert len(puzzle["cells"]) == 9 and all(len(row) == 9 for row in puzzle["cells"])
    assert len(puzzle["regions"]) == 9 and all(
        len(region) == 9 for region in puzzle["regions"]
    )
    assert [0, 3] in puzzle["regions"][0] and [0, 2] in puzzle["regions"][1]
    assert len(puzzle["cages"]) == 8 and all(cage["unique"] for cage in puzzle["cages"])
    assert puzzle["cages"][0]["cells"][:5] == [[0, 0], [0, 1], [0, 2], [0, 3], [1, 0]]
    assert puzzle["global"] == ["nonconsecutive"]
    assert "size" not in puzzle and "grid" not in puzzle


@needs_app
def test_load_loads_an_fpuzzles_link_of_our_own_through_the_loader():
    link = fpuzzles_link(
        fpuzzle(
            title="Ours",
            author="Me",
            ruleset="Digits.",
            thermometer=[{"lines": [["R1C1", "R1C2"]]}],
        ),
        "fpuzzles",
    )

    decoded = codec.decode(link, "src")

    assert decoded.form == "fpuzzles"
    assert decoded.puzzle["metadata"] == {
        "title": "Ours",
        "author": "Me",
        "rules": "Digits.",
    }
    assert len(decoded.puzzle["cells"]) == 4
    assert "thermometer" not in decoded.puzzle and "grid" not in decoded.puzzle


def test_load_reads_a_bare_scl_string_whose_base64_holds_a_slash():
    puzzle = _body_with_slash(codec.dump_scl)

    assert codec.load(codec.dump_scl(puzzle)) == puzzle


def _body_with_slash(
    encode=lambda p: lzstring.LZString().compressToBase64(json.dumps(p)),
):
    """A small puzzle whose encoded body (by `encode`) holds a `/`, as nearly every real-sized one does."""
    return next(
        p
        for p in (
            {"lines": [{"d": f"M{i} 0 L1 {i * 7 % 13}", "c": f"#{i * 977:06x}"}]}
            for i in range(3000)
        )
        if "/" in encode(p)
    )


@needs_app
def test_load_keeps_a_slash_inside_a_path_form_scl_fpuzzles_or_ctc_url():
    puzzle = _body_with_slash()
    body = lzstring.LZString().compressToBase64(json.dumps(puzzle))

    for prefix in ("scl", "ctc"):
        assert codec.load(f"https://sudokupad.app/{prefix}{body}") == puzzle
    slashed = next(
        f
        for f in (fpuzzle(title=f"slash hunt {i * 7919}") for i in range(3000))
        if "/" in fpuzzles_link(f)
    )
    for prefix in ("fpuzzles", "fpuz"):
        assert (
            codec.load(f"https://sudokupad.app/{fpuzzles_link(slashed, prefix)}")[
                "metadata"
            ]["title"]
            == slashed["title"]
        )


def test_load_refuses_a_foreign_host_without_fetching():
    with pytest.raises(ValueError, match="example.org"):
        codec.load("https://example.org/og8j5c3tiw")


@needs_app
def test_load_refuses_a_body_outside_base64():
    with pytest.raises(ValueError, match="fpuzzles has a space"):
        codec.load("fpuzzles has a space")


COMPACT = (
    "{id:'x',cs:64,ce:[[,,],[,,]],"
    "l:[{target:'cell-grids',th:4.3,c:#0,wp:[[9,0],[0,0]]}],"
    "u:[{c2:CFCFCF,ct:[-1.5,4.5],w:13,h:1},{borderSize:1.7,c1:#0,c2:#F,r:1,ct:[0.5,-0.5],w:0.886,h:0.886}],"
    "o:[{'stroke-width':0,fs:40.8,te:'?',ct:[-1.24,1.5],h:0,w:0},{fs:40.8,te:3,ct:[1,1],h:0,w:0}],"
    "ca:[{unique:f,hidden:t,ce:[[0,0],[8,8]]},{v:'title: Toy fixture'},{v:'solution: 123'}]}"
)


def _compact_link(body=COMPACT):
    return "scl" + lzstring.LZString().compressToBase64(body)


@needs_app
def test_load_expands_the_compact_keys_the_way_sudokupads_zipper_does():
    """The syntax SudokuPad's PuzzleZipper writes: empty cell slots,
    abbreviated keys, `#0`/`#F`/`CFCFCF` colours, `t`/`f` booleans, quoted keys, metadata cages."""

    p = codec.decode(_compact_link(), "src").puzzle

    assert p["cells"] == [[{}, {}, {}], [{}, {}, {}]]
    assert p["lines"][0] == {
        "target": "cell-grids",
        "thickness": 4.3,
        "color": "#000000",
        "wayPoints": [[9, 0], [0, 0]],
    }
    assert p["underlays"][0]["backgroundColor"] == "#CFCFCF"
    assert (p["underlays"][1]["borderColor"], p["underlays"][1]["backgroundColor"]) == (
        "#000000",
        "#FFFFFF",
    )
    assert p["underlays"][1]["center"] == [0.5, -0.5]
    assert (
        p["overlays"][0]["text"] == "?"
        and p["overlays"][0]["stroke-width"] == 0
        and p["overlays"][1]["text"] == 3
    )
    assert p["metadata"] == {"title": "Toy fixture", "solution": "123"}
    assert p["cages"] == [{"unique": False, "hidden": True, "cells": [[0, 0], [8, 8]]}]


@needs_app
def test_load_refuses_a_compact_body_with_trailing_junk_naming_the_input():
    with pytest.raises(ValueError, match="the-link"):
        codec.decode(_compact_link("{id:'x',ce:[[,]]}}}garbage"), "the-link")


def _loader_ends(
    monkeypatch: pytest.MonkeyPatch, code: int, stdout: str = "", stderr: str = ""
) -> None:
    """Every `subprocess.run` answers as a loader that exited `code`, so no node or recording is needed."""
    monkeypatch.setattr(
        "subprocess.run",
        lambda args, **kwargs: subprocess.CompletedProcess(args, code, stdout, stderr),
    )


def test_decode_of_loader_output_that_is_not_json_is_a_runtime_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _loader_ends(monkeypatch, 0, stdout="not json")

    with pytest.raises(RuntimeError, match="not JSON") as raised:
        codec.decode("fpuzzlesABC", "src")

    assert isinstance(raised.value.__cause__, json.JSONDecodeError)


@pytest.mark.parametrize(
    ("code", "raised", "match"),
    [
        pytest.param(1, ValueError, "'the-src' .*bad body", id="bad-body"),
        pytest.param(2, RuntimeError, "bad body", id="recording-or-node"),
    ],
)
def test_decode_keeps_the_meaning_of_a_nonzero_loader_exit(
    monkeypatch: pytest.MonkeyPatch, code: int, raised: type[Exception], match: str
) -> None:
    _loader_ends(monkeypatch, code, stderr="bad body")

    with pytest.raises(raised, match=match):
        codec.decode("fpuzzlesABC", "the-src")


def test_decode_stops_a_loader_that_runs_past_the_limit_and_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = subprocess.run

    def hung(
        args: list[str], timeout: float | None = None, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        # a real child that outlives the limit, so only the `timeout` `decode` passes can end it in time
        return run(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    monkeypatch.setattr("subprocess.run", hung)
    monkeypatch.setattr(codec, "LOADER_TIMEOUT_SECONDS", 0.2)

    with pytest.raises(RuntimeError, match="SudokuPad loader timed out after 0.2 s"):
        codec.decode("fpuzzlesABC", "src")


def test_decode_of_a_body_with_no_known_prefix_raises_a_value_error_naming_the_src():
    with pytest.raises(ValueError, match="'the-src' .* starts with no known prefix"):
        codec.decode("garbage", "the-src")


def test_load_fails_loud_naming_an_unrecognised_form():
    with pytest.raises(ValueError, match="what is this"):
        codec.load("what is this")


@needs_app
@pytest.mark.parametrize(
    "body", ["{ce:5}", "[1,2,3]", '"just a string"', "{id:'x',ce:[[,,]],l:[1,2"]
)
def test_load_names_the_input_for_a_malformed_or_non_object_body(body):
    """A body that is not a puzzle object fails with a ValueError naming the input, whatever the
    loader raises on it, and never returns a list or a string as the puzzle."""
    scl = "scl" + lzstring.LZString().compressToBase64(body)

    with pytest.raises(ValueError, match="not-a-puzzle-link"):
        codec.decode(scl, "not-a-puzzle-link")


def test_load_raises_a_clear_error_for_a_malformed_local_file(tmp_path):
    bad = tmp_path / "puzzle.scl.txt"
    bad.write_text("not an scl string")

    with pytest.raises(ValueError, match=f"{bad} does not contain an encoded"):
        codec.encoded_string(str(bad))


def test_save_report_notes_the_short_link_when_over_limit(tmp_path, capsys):
    basename = str(tmp_path / "puzzle")
    codec.save_report(PUZZLE, basename, limit=10)
    captured = capsys.readouterr()
    assert "puzzle" in captured.out
    assert "codec.shorten" in captured.out
    assert "WARNING" not in captured.out
    assert captured.err == ""


def _puzzle_of_scl_length(n):
    """A puzzle whose `dump_scl` is exactly `n` characters (a length of 3 mod 4: `scl` plus padded base64)."""
    noise = "".join(f"{(i + 1) * 2654435761 % 2**32:08x}" for i in range(4000))
    size = lambda m: len(codec.dump_scl({"pad": noise[:m]}))
    lo, hi = 0, len(noise)
    while (
        lo < hi
    ):  # the smallest pad that reaches n: the size never shrinks as the pad grows
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if size(mid) >= n else (mid + 1, hi)
    assert size(lo) == n, f"no puzzle of {n} characters (got {size(lo)})"
    return {"pad": noise[:lo]}


def test_save_and_save_report_write_a_url_with_no_suffix_by_default(tmp_path, capsys):
    codec.save(PUZZLE, str(tmp_path / "a"))
    codec.save_report(PUZZLE, str(tmp_path / "b"))

    expected = codec.BASE_URL + codec.dump_scl(PUZZLE) + "\n"
    assert (tmp_path / "a.url.txt").read_text() == expected
    assert (tmp_path / "b.url.txt").read_text() == expected


def test_save_report_prints_the_byte_count_and_returns_it(tmp_path, capsys):
    n = codec.save_report(PUZZLE, str(tmp_path / "puzzle"))

    assert n == len(codec.dump_scl(PUZZLE))
    assert capsys.readouterr().out == f"scl bytes: {n}\n"


def test_save_report_default_threshold_for_the_short_link_note_is_15500(
    tmp_path, capsys
):
    under = _puzzle_of_scl_length(15499)
    over = _puzzle_of_scl_length(15503)

    n = codec.save_report(under, str(tmp_path / "under"))
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == (f"scl bytes: {n}\n", "")
    codec.save_report(over, str(tmp_path / "over"))
    assert "codec.shorten" in capsys.readouterr().out


def test_save_report_prints_no_note_at_exactly_the_limit(tmp_path, capsys):
    puzzle = _puzzle_of_scl_length(1003)

    n = codec.save_report(puzzle, str(tmp_path / "at"), limit=1003)
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == (f"scl bytes: {n}\n", "")
    codec.save_report(puzzle, str(tmp_path / "over"), limit=1002)
    assert "codec.shorten" in capsys.readouterr().out


def test_save_writes_the_url_suffix_after_the_scl_and_one_newline(tmp_path):
    basename = str(tmp_path / "puzzle")
    codec.save(PUZZLE, basename, url_suffix="?setting-nogrid=true")
    url = (tmp_path / "puzzle.url.txt").read_text()
    assert url == codec.BASE_URL + codec.dump_scl(PUZZLE) + "?setting-nogrid=true\n"


@needs_app
def test_a_compact_source_decodes_through_the_loader_to_what_its_tracked_fixture_holds():
    link = (CODEC_FIXTURES / "compact-link.txt").read_text().strip()
    tracked = json.loads((CODEC_FIXTURES / "compact-link.json").read_text())

    assert codec.decode(link, "compact-link").puzzle == tracked


def test_json_text_is_the_one_on_disk_shape_and_save_writes_it(tmp_path):
    puzzle = {"metadata": {"title": "Emoji \U0001fadb fixture"}, "lines": [1]}
    text = codec.json_text(puzzle)
    assert text == (
        '{\n  "metadata": {\n    "title": "Emoji \U0001fadb fixture"\n  },\n  "lines": [\n    1\n  ]\n}'
    )
    codec.save(puzzle, str(tmp_path / "p"))
    assert (tmp_path / "p.json").read_text(encoding="utf-8") == text
