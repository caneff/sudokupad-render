"""`codec` decodes every non-plain payload with SudokuPad's own `PuzzleLoader`, run in Node over the app files
of the recorded HAR (`sudokupad_loader.js`).

These tests use a stand-in app (`puzpatcher.bundle.js` and `puzzleloader.js` of a few lines, in a synthetic HAR),
so they check the harness, not SudokuPad, and need only `node`. What the real loader returns for the real
links is in `test_codec.py`, which needs the recording.
"""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from sudokupad_render import codec
from sudokupad_render.testkit import ENV, har_entry, needs_playwright, write_har

pytestmark = pytest.mark.usefixtures("offline")

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

BUNDLE = "const loadFPuzzle = {}; const PuzzleZipper = {};"  # what the real bundle defines for the loader
LOADER = """
const PuzzleLoader = { parsePuzzleData: async id => {
  if (id.includes('boom')) throw new Error('the loader threw on ' + id);
  if (id.includes('{')) return JSON.parse(id.slice(id.indexOf('{')));                 // a puzzle spelled out in the link
  if (id.includes('fail')) { console.error('parsePuzzleData:', 'bad body'); return id; }     // its own failure: the input back
  return { id: md5Digest(id), seen: id, fetch: typeof fetch, window: typeof window, document: typeof document };
} };
"""


@pytest.fixture
def stub_app(tmp_path, monkeypatch):
    har = write_har(
        tmp_path / "app.har",
        har_entry(
            "https://sudokupad.app/puzpatcher.bundle.js?v=1",
            BUNDLE,
            "application/javascript",
        ),
        har_entry(
            "https://sudokupad.app/puzzleloader.js?v=1",
            LOADER,
            "application/javascript",
        ),
    )
    monkeypatch.setenv("SUDOKUPAD_HAR", har)
    return har


@needs_node
def test_the_loader_runs_the_apps_own_code_with_an_md5_stand_in_and_nothing_else(
    stub_app,
):
    puzzle = codec.decode("fpuzzlesABC", "src").puzzle
    assert puzzle["seen"] == "fpuzzlesABC"
    assert puzzle["id"] == hashlib.md5(b"fpuzzlesABC").hexdigest()
    assert (puzzle["fetch"], puzzle["window"], puzzle["document"]) == ("undefined",) * 3


@needs_node
def test_a_string_back_from_the_loader_is_a_failure_naming_the_input_and_the_loaders_message(
    stub_app,
):
    with pytest.raises(ValueError, match="the-link") as e:
        codec.decode("fpuzzlesfail", "the-link")
    assert "bad body" in str(e.value)


@needs_node
def test_an_error_thrown_by_the_loader_names_the_input_too(stub_app):
    with pytest.raises(ValueError, match="the-link.*the loader threw on fpuzzlesboom"):
        codec.decode("fpuzzlesboom", "the-link")


@needs_node
def test_the_loader_reads_the_recording_without_pulling_in_the_screenshot_tool():
    probe = "require('./sudokupad_loader.js'); console.log(Object.keys(require.cache).map(f => require('path').basename(f)).join(' '))"
    loaded = subprocess.run(
        ["node", "-e", probe],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert "shared_recording.js" in loaded and "render_real.js" not in loaded


@needs_node
def test_a_recording_that_cannot_be_had_is_an_environment_error_that_says_why(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SUDOKUPAD_HAR", str(tmp_path / "none.har"))
    with pytest.raises(RuntimeError, match="no recording to replay"):
        codec.decode("fpuzzlesABC", "src")


@needs_playwright
@pytest.mark.parametrize("script", ["sudokupad_loader.js", "render_real.js"])
def test_without_the_sibling_checkout_the_error_names_where_it_looked(tmp_path, script):
    alone = tmp_path / "alone"
    alone.mkdir()
    for name in ("shared_recording.js", "sudokupad_links.json", script):
        shutil.copy(Path(__file__).parent / name, alone / name)
    scl = tmp_path / "p.scl.txt"
    scl.write_text("sclAAAA")
    args = ["--local", str(scl), str(tmp_path / "out.png")]
    result = subprocess.run(
        ["node", str(alone / script), *(args if script == "render_real.js" else [])],
        env=ENV,
        input="fpuzzlesABC",
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0
    assert str(tmp_path / "sudokupad-scripts" / "live" / "cache.mjs") in result.stderr
    assert "git clone https://github.com/chinstrap45/sudokupad-scripts" in result.stderr


@needs_node
def test_a_recording_without_the_loader_names_the_missing_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SUDOKUPAD_HAR", write_har(tmp_path / "thin.har"))
    with pytest.raises(RuntimeError, match="puzpatcher.bundle.js"):
        codec.decode("fpuzzlesABC", "src")


def test_a_plain_json_scl_link_never_starts_node(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("node was started")

    monkeypatch.setattr(subprocess, "run", refuse)
    puzzle = {"lines": [], "metadata": {"title": "T"}}
    assert codec.decode(codec.dump_scl(puzzle), "src") == (puzzle, "scl")


@needs_node
def test_a_ctc_link_goes_through_the_loader_even_when_its_body_is_json(stub_app):
    body = codec.lzstring.LZString().compressToBase64(json.dumps({"lines": []}))
    decoded = codec.decode("ctc" + body, "src")
    assert decoded.form == "ctc"
    assert decoded.puzzle["seen"] == "ctc" + body


def _hoisted(puzzle):
    return codec.decode("fpuzzles" + json.dumps(puzzle), "src").puzzle


@needs_node
def test_the_loaders_metadata_cages_become_metadata_and_a_repeated_rules_cage_joins_on_a_newline(
    stub_app,
):
    puzzle = _hoisted(
        {
            "cages": [
                {"value": "title: T"},
                {"value": "rules: one"},
                {"value": "rules: two"},
                {"cells": [[0, 0]], "unique": True},
                {"value": "solution: 1234"},
            ]
        }
    )
    assert puzzle["metadata"] == {"title": "T", "rules": "one\ntwo", "solution": "1234"}
    assert puzzle["cages"] == [{"cells": [[0, 0]], "unique": True}]


@needs_node
def test_a_metadata_object_the_puzzle_already_has_wins_over_a_cage_of_the_same_name(
    stub_app,
):
    puzzle = _hoisted(
        {
            "metadata": {"title": "kept"},
            "cages": [{"value": "title: from a cage"}, {"value": "author: A"}],
        }
    )
    assert puzzle["metadata"] == {"title": "kept", "author": "A"}


@needs_node
def test_only_the_five_metadata_names_are_hoisted_and_a_cage_with_cells_stays(stub_app):
    cages = [
        {"value": "foglight: r1c1"},
        {"cells": [[0, 0]], "value": "title: not metadata"},
    ]
    puzzle = _hoisted({"cages": cages})
    assert puzzle["cages"] == cages and "metadata" not in puzzle


@needs_node
def test_a_newer_recorded_loader_wins_over_an_older_one(tmp_path, monkeypatch):
    """A re-record after a SudokuPad update is merged in after the files it refreshes."""
    older, newer = LOADER, LOADER.replace("seen: id", "seen: 'newer'")
    monkeypatch.setenv(
        "SUDOKUPAD_HAR",
        write_har(
            tmp_path / "two.har",
            har_entry(
                "https://sudokupad.app/puzpatcher.bundle.js?v=1",
                BUNDLE,
                "application/javascript",
            ),
            har_entry(
                "https://sudokupad.app/puzzleloader.js?v=1",
                older,
                "application/javascript",
            ),
            har_entry(
                "https://sudokupad.app/puzpatcher.bundle.js?v=2",
                BUNDLE,
                "application/javascript",
            ),
            har_entry(
                "https://sudokupad.app/puzzleloader.js?v=2",
                newer,
                "application/javascript",
            ),
        ),
    )
    assert codec.decode("fpuzzlesABC", "src").puzzle["seen"] == "newer"


@needs_node
def test_app_code_that_does_not_load_in_plain_node_is_an_environment_error_not_a_bad_link(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(
        "SUDOKUPAD_HAR",
        write_har(
            tmp_path / "newer-app.har",
            har_entry(
                "https://sudokupad.app/puzpatcher.bundle.js?v=9",
                "window.addEventListener('x');",
                "application/javascript",
            ),
            har_entry(
                "https://sudokupad.app/puzzleloader.js?v=9",
                LOADER,
                "application/javascript",
            ),
        ),
    )
    with pytest.raises(RuntimeError, match="puzpatcher.bundle.js.*does not load"):
        codec.decode("fpuzzlesABC", "src")


def test_a_missing_node_is_an_environment_error_that_says_so(monkeypatch):
    def no_node(*a, **k):
        raise FileNotFoundError("node")

    monkeypatch.setattr(subprocess, "run", no_node)
    with pytest.raises(RuntimeError, match="node is not installed"):
        codec.decode("fpuzzlesABC", "src")
