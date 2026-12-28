"""SudokuPad SCL codec — load and save puzzle JSON.

The puzzle file in and out, and nothing about how a puzzle looks or how a build runs:
sudokupad-art keeps its build tooling (outside-cell checks, version manifests,
`run_build`) on top of this."""

import http.client
import json
import pathlib
import re
import subprocess
import typing
import urllib.error
import urllib.parse
import urllib.request

import lzstring

REFRESH = False
SAVE_EXTS = (".json", ".scl.txt", ".url.txt")
HERE = pathlib.Path(__file__).resolve().parent
LOADER = HERE / "sudokupad_loader.js"
# One list for this module and app_page.js.
_LINKS = json.loads((HERE / "sudokupad_links.json").read_text())
# the encoded puzzle forms (`_holds_a_puzzle` says when a token is one); `fpuzzles`
# before its prefix `fpuz`
ENCODED_PREFIXES = tuple(_LINKS["prefixes"])
SUDOKUPAD_HOSTS = tuple(_LINKS["hosts"])
BASE_URL = "https://sudokupad.app/"
FETCH_TIMEOUT_SECONDS = 15  # the limit on either call to SudokuPad's server
LOADER_TIMEOUT_SECONDS = 60
_SHORT_ID = re.compile(r"[A-Za-z0-9_-]+")


def _holds_a_puzzle(token: str) -> bool:
    """True when `token` is an encoded puzzle: it has a known prefix and is not a short
    id that happens to start with one, which is all short-id characters and under
    `minEncodedLength` (`app_page.js` applies the same rule). That length is 24, the
    base64 length of the smallest puzzle body, `{"cells":[]}`."""
    return token.startswith(ENCODED_PREFIXES) and not (
        len(token) < _LINKS["minEncodedLength"] and _SHORT_ID.fullmatch(token)
    )


def link_token(src: str) -> str:
    """The one token a link carries (`app_page.js`'s `shortLinkId` applies the same
    rule; `render_har_test.py` checks the two agree): the `puzzleid=` query value of a
    `?puzzleid=scl…` URL, else the last path segment with any `?setting-…` query
    dropped. SudokuPad reads `puzzleid` (its `getPuzzleId`); `puzzle=`, SudokuMaker's
    parameter, is read here too, after it, and the renderer refuses it."""
    for name in ("puzzleid", "puzzle"):
        m = re.search(rf"[?&]{name}=([^&#]+)", src)
        if m:
            return urllib.parse.unquote(m.group(1))
    path = urllib.parse.urlsplit(src).path.lstrip("/")
    if _holds_a_puzzle(path.rstrip("/")):
        # an encoded body is base64, which holds `/`: the whole path is the token
        return path
    return path.rstrip("/").split("/")[-1]


def encoded_string(src: str) -> str:
    """Resolve `src` (a short id, link, encoded string or local `.scl`/`.txt` file) to a
    raw encoded string. Fetches over the network only as a last resort, once, and only
    when nothing local matched."""
    if src.endswith((".txt", ".scl")):
        text = pathlib.Path(src).read_text().strip()
        if not text.startswith(ENCODED_PREFIXES):
            raise ValueError(f"{src} does not contain an encoded puzzle string")
        return text
    if "://" in src and urllib.parse.urlsplit(src).hostname not in SUDOKUPAD_HOSTS:
        raise ValueError(f"not a sudokupad.app link: {src!r}")
    token = link_token(src)
    if _holds_a_puzzle(token):
        return token
    if not _SHORT_ID.fullmatch(token):
        raise ValueError(f"unrecognised puzzle link form: {src!r}")
    blob = _fetch_blob(token)
    if not blob.startswith("scl"):
        raise ValueError(f"unexpected payload for id={token!r}: {blob[:60]!r}")
    return blob


def _request_text(
    request: str | urllib.request.Request, what: str, timeout_note: str = ""
) -> str:
    """The text SudokuPad's server answers `request` with. A refusal, an unreachable
    host, an unreadable reply or a timeout names the URL and `what` in the error it
    raises; `timeout_note` ends the timeout's."""
    url = request if isinstance(request, str) else request.full_url
    try:
        with urllib.request.urlopen(  # noqa: S310 (both URLs start with BASE_URL, https)
            request, timeout=FETCH_TIMEOUT_SECONDS
        ) as response:
            return response.read().decode().strip()
    except urllib.error.HTTPError as e:
        raise ValueError(f"{url} answered {e.code} {e.reason} for {what}") from e
    except (OSError, http.client.HTTPException, UnicodeDecodeError) as e:
        reason = e.reason if isinstance(e, urllib.error.URLError) else e
        if isinstance(reason, TimeoutError):
            raise TimeoutError(f"{url} timed out for {what}{timeout_note}") from e
        raise ValueError(f"{url} could not be read for {what}: {reason!r}") from e


def _fetch_blob(token: str) -> str:
    """The text the API holds for short id `token`."""
    return _request_text(f"{BASE_URL}api/puzzle/{token}", f"id={token!r}")


def shorten(scl: str) -> str:
    """A short id for `scl` from SudokuPad's createlink endpoint. It makes a public
    short link, so only a real publish calls it; `load(<id>)` fetches the same scl back.
    """
    req = urllib.request.Request(  # noqa: S310 (BASE_URL is https)
        f"{BASE_URL}admin/createlink",
        method="POST",
        data=json.dumps({"puzzle": scl}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
    )
    reply = _request_text(
        req,
        f"a {len(scl)}-char puzzle",
        "; the server may have made the link anyway",
    )
    try:
        return json.loads(reply)["shortid"]
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError(f"{req.full_url} gave no short id: {reply[:60]!r}") from e


class Decoded(typing.NamedTuple):
    """A decoded link: the SCL `puzzle`, and `form`, the prefix (`scl`, `ctc`, …) the
    link carried."""

    puzzle: dict
    form: str


def _plain_scl(encoded: str) -> object:
    """The one decode that needs no SudokuPad logic (lzstring and `json.loads`); None
    when the body is not JSON."""
    text = lzstring.LZString().decompressFromBase64(
        urllib.parse.unquote(encoded[len("scl") :])
    )
    if not text:
        return None
    # SudokuPad compresses UTF-16 units, so an emoji outside the BMP decodes as two
    # surrogates; join them.
    try:
        return json.loads(text.encode("utf-16", "surrogatepass").decode("utf-16"))
    except ValueError:
        return None


def _sudokupad_parse(encoded: str) -> dict:
    """`encoded` parsed by SudokuPad's own `PuzzleLoader.parsePuzzleData`
    (`sudokupad_loader.js`, over the recording `render_real.js` replays). ValueError is
    a bad body; RuntimeError is the recording, its app code or node."""
    try:
        run = subprocess.run(  # noqa: S603 (a fixed script; the link goes on stdin)
            ["node", str(LOADER)],  # noqa: S607 (node from PATH)
            input=encoded,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=LOADER_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(
            f"the SudokuPad loader timed out after {LOADER_TIMEOUT_SECONDS} s"
        ) from e
    except FileNotFoundError as e:
        raise RuntimeError(
            "node is not installed: SudokuPad's PuzzleLoader runs in it "
            '(README, "Offline renders")'
        ) from e
    if run.returncode == 2:
        raise RuntimeError(run.stderr.strip())
    if run.returncode:
        raise ValueError(run.stderr.strip() or f"the loader exited {run.returncode}")
    try:
        return json.loads(run.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"the SudokuPad loader's output was not JSON: {e}") from e


_META_TAG = re.compile(r"(title|author|rules|solution|msgcorrect): ?([\s\S]*)")


def _hoist_metadata(puzzle: dict) -> dict:
    """`puzzle` with its metadata cages moved into `metadata`, the shape every caller
    reads. A plain-JSON body and the loader both carry a title, author, rules, solution
    or solve message as a cage with no cells and a `name: value` value, which
    SudokuPad's `App.extractPuzzleMeta` reads at load; this does that move for those
    five names only (another `name: value` cage, a `foglight:` one for instance, stays a
    cage). A repeated `rules` joins on a newline, any other repeat keeps the last, and
    an existing `metadata` wins, as it does in `App.extractPuzzleMeta`. A null or empty
    `metadata` counts as none."""
    all_cages = puzzle.get("cages") or []
    cages, meta = [], {}
    for cage in all_cages:
        tag = (
            _META_TAG.fullmatch(str(cage.get("value", "")))
            if isinstance(cage, dict) and not cage.get("cells")
            else None
        )
        if not tag:
            cages.append(cage)
        elif tag[1] == "rules" and "rules" in meta:
            meta["rules"] += "\n" + tag[2]
        else:
            meta[tag[1]] = tag[2]
    if len(cages) == len(all_cages):
        return puzzle
    return {
        **puzzle,
        "cages": cages,
        "metadata": {**meta, **(puzzle.get("metadata") or {})},
    }


def decode(encoded: str, src: str) -> Decoded:
    """Decompress an encoded string to a `Decoded` SCL puzzle. A plain-JSON `scl…` body
    is read here; every other payload (a `ctc…` or f-puzzles link, a compact JS-literal
    body from a SudokuMaker or Penpa import) goes through SudokuPad's own loader. Either
    way the metadata cages come back hoisted (`_hoist_metadata`). A `ValueError` (a bad
    body, including one that is not a puzzle object) names `src`; the loader's
    `RuntimeError` passes through."""
    prefix = next((p for p in ENCODED_PREFIXES if encoded.startswith(p)), None)
    if prefix is None:
        raise ValueError(
            f"{src!r} is not a decodable puzzle: it starts with no known prefix "
            f"({', '.join(ENCODED_PREFIXES)})"
        )
    try:
        body = _plain_scl(encoded) if prefix == "scl" else None
        if body is None:
            body = _sudokupad_parse(encoded)
        if not isinstance(body, dict):
            raise ValueError(
                f"the body is a {type(body).__name__}, not a puzzle object"
            )
        return Decoded(_hoist_metadata(body), prefix)
    except (KeyError, TypeError, ValueError, IndexError) as e:
        raise ValueError(f"{src!r} is not a decodable {prefix}… puzzle: {e}") from e


def load(src: str, fixture: str | None = None, refresh: bool | None = None) -> dict:
    """Load a puzzle from a short id, a sudokupad URL (a `?setting-…` query is dropped,
    a `?puzzleid=scl…` one decodes offline), an `scl…`/`ctc…`/`fpuzzles…`/`fpuz…`
    string, or a local `.json`/`.scl`/`.txt` file. Returns the SCL puzzle dict; every
    payload but a plain-JSON `scl…` is parsed by SudokuPad's own loader (`decode`).

    With `fixture`, read that tracked source file instead — so a build runs offline.
    `src` is then only the record of where the fixture came from, until `refresh` is on:
    then `src` is fetched and the fixture rewritten from it. `refresh` defaults to the
    module's `REFRESH` gate (set by `run_build` from `--refresh`); pass it explicitly to
    override that."""
    if refresh is None:
        refresh = REFRESH
    if fixture and not refresh:
        if not pathlib.Path(fixture).exists():
            raise FileNotFoundError(
                f"no source fixture {fixture} — run the build with --refresh "
                "to fetch it"
            )
        return json.loads(pathlib.Path(fixture).read_text())
    if fixture:
        puzzle = load(src)
        pathlib.Path(fixture).write_text(json_text(puzzle))
        return puzzle
    if src.endswith(".json"):
        return json.loads(pathlib.Path(src).read_text())
    return decode(encoded_string(src), src).puzzle


def json_text(puzzle: dict) -> str:
    """The text of a puzzle's `.json` file on disk: the one shape `save`, `load`'s
    fixture write and the archive share."""
    return json.dumps(puzzle, indent=2, ensure_ascii=False)


def dump_scl(puzzle: dict) -> str:
    """Encode a puzzle dict to an `scl…` string, compact JSON then LZString base64."""
    out = json.dumps(puzzle, separators=(",", ":"))
    return "scl" + lzstring.LZString().compressToBase64(out)


def save(puzzle: dict, basename: str, url_suffix: str = "") -> int:
    """Write `<basename>` `.json`, `.scl.txt` and `.url.txt`, making the parent
    directory if needed (e.g. `out/foo`). `url_suffix` is appended to the URL in
    `.url.txt`. Returns scl length."""
    pathlib.Path(basename + ".json").parent.mkdir(parents=True, exist_ok=True)
    scl = dump_scl(puzzle)
    pathlib.Path(basename + ".json").write_text(json_text(puzzle))
    pathlib.Path(basename + ".scl.txt").write_text(scl)
    pathlib.Path(basename + ".url.txt").write_text(BASE_URL + scl + url_suffix + "\n")
    return len(scl)


def save_report(
    puzzle: dict, basename: str, limit: int = 15500, url_suffix: str = ""
) -> int:
    """Save like `save`, then print the scl byte count, plus a note when it exceeds
    `limit` that the long load URL will not open and the puzzle ships through a short
    link (`shorten`); the art is never cut to fit (see sudokupad-art's README, "URL size
    limit"). Returns scl length."""
    n = save(puzzle, basename, url_suffix=url_suffix)
    print("scl bytes:", n)
    if n > limit:
        print(
            f"note: {basename} scl {n} bytes is past {limit}; "
            "the long load URL will not open, "
            "so ship and preview it through a short link (codec.shorten)"
        )
    return n
