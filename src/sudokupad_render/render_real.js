// Screenshot how SudokuPad ACTUALLY renders a puzzle, in real Chrome.
//
// Setup (once):  npm i -g playwright && npx playwright install chromium
// Run:           NODE_PATH="$(npm root -g)" node render_real.js [--har <file>] [--local [--grid]] [--viewbox] <src> <out.png> [<src> <out.png> ...]
//            or  NODE_PATH="$(npm root -g)" node render_real.js [same flags] --requests <file.json | ->
//   <src>  a sudokupad.app link carrying a full scl… puzzle, or a path to a .url.txt written by codec.save
//   --local  <src> is a .scl.txt file instead, rendered with no link published: the browser's request
//            for api/puzzle/local-<n> is answered with the file's scl, so any size loads (the long-URL
//            cap is Cloudflare's, and a short link is public). It hides SudokuPad's cell grid ...
//   --grid   ... unless --grid keeps it (the art builds draw their own grid; the LMD archive wants SudokuPad's)
//   --har    the recording of SudokuPad's app to replay (default: the one sudokupad-scripts' `live/cache.mjs` names)
//   --requests  the batch as JSON (`-` reads stdin): a list of {"src", "out", "actions"?}. `actions` makes it a
//            state render: SudokuPad action strings (`sl:r5c1`, `vl:5`, `cd:3`, `pm:2`, `co:q`, `ds`) applied
//            through the app's own `act` after the puzzle loads and its dialogs close, then a deselect.
//
// SudokuPad's own app is replayed from a recording that sudokupad-scripts' `live/cache.mjs` owns (`shared_recording.js`):
// it records a missing one, refreshes a stale one, and fetches and keeps a request the recording lacks. With a fresh,
// complete recording a render reaches the network only for a puzzle it was not handed. A request the network cannot
// answer fails the render naming its URL. Third-party hosts (cookiebot, analytics, GTM) are aborted.
// A short link (sudokupad.app/<id>) is refused: expanding it asks SudokuPad's server, so render its saved scl.
//
// A blank or clipped capture, or any other failed pair, exits non-zero and leaves nothing at that
// out (an older file there is removed); a batch stops at the first failing pair. A write that dies
// leaves no partial file at out (a kill can leave out.<pid>.tmp beside it).
//
// Pass more src/out pairs to shoot a batch in one warm browser — the color
// iteration loop stays quick (browser launch amortizes over the batch). Each pair gets a fresh page in its own
// context, so nothing one puzzle saved (SudokuPad keeps progress in localStorage by puzzle id) reaches the next.
const fs = require('fs');
const path = require('path');
const util = require('util');
const { openRecording } = require('./shared_recording.js');

const LINKS = JSON.parse(fs.readFileSync(path.join(__dirname, 'sudokupad_links.json'), 'utf8'));   // codec.py reads the same file
const APP_HOSTS = LINKS.hosts;

// Write beside `out`, then rename, so a crash never leaves a partial file at the final name.
function writeAtomic(out, buf) {
  const tmp = `${out}.${process.pid}.tmp`;
  try { fs.writeFileSync(tmp, buf); fs.renameSync(tmp, out); }
  catch (e) { fs.rmSync(tmp, { force: true }); throw e; }
}

const resolveSrc = s => (!/^https?:/.test(s) && fs.existsSync(s)) ? fs.readFileSync(s, 'utf8').trim() : s;

// SudokuPad exposes no "puzzle loaded" flag on window, and svg#svgrenderer already holds a
// 24-element placeholder on the first frame, so completion is inferred: the svg's element count
// and box unchanged for STABLE_MS, with more elements than the placeholder has. The 24 is measured
// on one puzzle (docs/research/2026-09-28-sudokupad-render-completion-signal.md) and assumed for the
// rest: a load whose placeholder is larger would be captured early with exit 0.
const PLACEHOLDER_ELEMENTS = 24;
const STABLE_MS = 300;

async function waitForRender(pg) {
  await pg.waitForFunction(
    ([stableMs, placeholder]) => {
      const s = document.querySelector('svg#svgrenderer');
      if (!s) return false;
      const n = s.querySelectorAll('*').length, r = s.getBoundingClientRect();
      const sig = `${n} ${r.width}x${r.height}`, now = performance.now();
      const w = window.__renderWatch || (window.__renderWatch = { sig: '', since: now });
      if (w.sig !== sig) { w.sig = sig; w.since = now; }
      return n > placeholder && now - w.since >= stableMs;
    },
    [STABLE_MS, PLACEHOLDER_ELEMENTS], { timeout: 30000, polling: 'raf' });
}

// SudokuPad opens its "already solved" dialog over the board of any puzzle that loads finished (one
// that still carries its solution, or whose entered grid satisfies its rules), and an element
// screenshot captures the dialog with the board. It opens a moment after the draw, so wait for it,
// then close it with the app's own `Framework.closeDialog`. The wait is what every render without a
// dialog pays.
const DIALOG_WAIT_MS = 1500;

async function closeSolvedDialog(pg) {
  try { await pg.waitForSelector('.dialog', { state: 'visible', timeout: DIALOG_WAIT_MS }); } catch (e) { if (e.name !== 'TimeoutError') throw e; return; }
  await pg.evaluate(() => Framework.closeDialog());
  await pg.waitForSelector('.dialog', { state: 'hidden', timeout: 5000 });
}

// Decode the PNG in the page (no image dependency here) and refuse a single-colour image or one
// smaller than the svg's own box at the page's device scale (1 px slack for rounding).
async function checkCapture(pg, out, png, box) {
  const { w, h, blank, dsf } = await pg.evaluate(async b64 => {
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
    const bmp = await createImageBitmap(new Blob([bytes], { type: 'image/png' }));
    const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
    const g = c.getContext('2d'); g.drawImage(bmp, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height).data;
    let blank = true;
    for (let i = 4; i < d.length && blank; i += 4)
      blank = d[i] === d[0] && d[i + 1] === d[1] && d[i + 2] === d[2] && d[i + 3] === d[3];
    return { w: bmp.width, h: bmp.height, blank, dsf: devicePixelRatio };
  }, Buffer.from(png).toString('base64'));
  if (blank) throw new Error(`${out}: capture is blank (a single colour)`);
  if (w + 1 < box.width * dsf || h + 1 < box.height * dsf)
    throw new Error(`${out}: capture is ${w}x${h}px, smaller than the svg's ${box.width * dsf}x${box.height * dsf}px box`);
}

function withSettings(url, settings) {
  const i = url.indexOf('#'), [base, frag] = i < 0 ? [url, ''] : [url.slice(0, i), url.slice(i)];
  return base + (base.includes('?') ? '&' : '?') + settings.join('&') + frag;
}

// Every load hides SudokuPad's peeking-Sven image (`hidesvenpeek`, declared in app-settings.js v0.611.0).
// A `--local` load also hides the cell grid unless `--grid`: the art builds draw their own, an archive
// render wants SudokuPad's. A link keeps whatever grid setting its own URL carries.
// A state render (one with actions) also draws digit outlines, so digits stay legible over solver colours, and
// turns the conflict checker off, so a candidate a later step removes never shows red.
const settingsFor = ({ local, grid, actions }) => [
  'setting-hidesvenpeek=1',
  ...(local && !grid ? ['setting-nogrid=1'] : []),
  ...(actions ? ['setting-outlinesondigits=1', 'setting-conflictchecker=0'] : []),
];

// Apply `actions` through SudokuPad's `Puzzle.act`, the path typing takes, then deselect. `act` accepts an
// unknown action, a cell off the board, a colour outside the palette or a mark with nothing selected without a
// word (it logs, draws nothing or draws grey), so each action is checked first and the first bad one fails the
// render naming it. An action the app takes that changes nothing (a digit over a given) is not caught.
const PALETTE = /^[0-9a-t]$/;   // the solver colours, `co:0`-`co:9` and `co:a`-`co:t`
async function applyActions(pg, actions) {
  const bad = await pg.evaluate(([actions, palette]) => {
    const P = Framework.app.puzzle;
    palette = new RegExp(palette);
    const why = a => {
      const [type, arg] = Replay.parseActA(a), kind = Puzzle.ActionShortToLong[type];
      if (!kind) return 'is not a SudokuPad action';
      if (['select', 'highlight', 'deselect'].includes(kind) && arg !== undefined) {
        const named = Puzzle.resolveRC(arg).length;
        if (!named || P.parseCells(arg).length < named) return 'selects a cell off the board';
      }
      if (['value', 'candidates', 'pencilmarks', 'colour', 'clear'].includes(kind) && !P.selectedCells.length) return 'has no cell selected';
      if (kind === 'colour' && !palette.test(arg)) return 'is not a solver colour (0-9, a-t)';
      return null;
    };
    for (const [i, a] of actions.entries()) {
      let reason;
      try { reason = why(a); } catch (e) { reason = `cannot be read: ${e.message}`; }
      if (reason) return { i, a, reason };
      P.act(a);
    }
    P.act('ds');
    return null;
  }, [actions, PALETTE.source]);
  if (bad) throw new Error(`action ${bad.i + 1}, ${JSON.stringify(bad.a)}, ${bad.reason}`);
}

// ---- The network: replay SudokuPad's app from the shared recording --------------------------------------------
//
// Playwright tries routes newest first: the third-party abort, then the HEAD rewrite, then the module's own routes
// (the recording, else the network). `capture` adds the puzzle's own route after all of them, so the scl a render
// hands over always beats whatever the recording holds for that URL.
// The trackers the module's own stubs (`routeStubs`: cookiebot, Google Tag Manager, plausible, and SudokuPad's solve
// counter, which it answers) leave to the network.
const BLOCKED_HOSTS = /(^|\.)(google-analytics\.com|doubleclick\.net)$/;
const ENCODED_FORMS = new RegExp(`^(${LINKS.prefixes.join('|')})`);
const REQUEST_WAIT_MS = 30000;

// `finish` closes the context. `har` is the recording's path, else the module's own.
async function attachNetwork(pg, { har }) {
  const { cache, file } = openRecording(har);
  try { await cache.routeSudokuPad(pg); }
  catch (e) { throw new Error(`the recording of SudokuPad's app (${file}): ${e.message}`); }
  // SudokuPad HEADs a puzzle's `bgimage` before it draws it. The module keeps only GETs and aborts any other miss,
  // so a HEAD is answered as its GET.
  await pg.route('**', r => r.request().method() === 'HEAD' ? r.fallback({ method: 'GET' }) : r.fallback());
  await pg.route(u => BLOCKED_HOSTS.test(u.hostname), r => r.abort());
  const inFlight = new Set();
  pg.on('request', r => inFlight.add(r));
  pg.on('requestfinished', r => inFlight.delete(r));
  pg.on('requestfailed', r => inFlight.delete(r));
  const net = { missing: cache.misses };    // the URLs the module aborted: not recorded, and not to be had
  net.missingMessage = () => net.missing.size
    ? `not in the recording (${file}) and not fetched: ${[...net.missing].join(' ')}` : '';
  // A miss is answered at network speed, so the board can stand still while a file it needs is still on its way.
  net.settled = async () => {
    const until = Date.now() + REQUEST_WAIT_MS;
    while (inFlight.size) {
      if (Date.now() > until) throw new Error(`no answer after ${REQUEST_WAIT_MS} ms: ${[...inFlight].map(r => r.url()).join(' ')}`);
      await new Promise(r => setTimeout(r, 20));
    }
  };
  net.assertComplete = async () => { await net.settled(); if (net.missing.size) throw new Error(net.missingMessage()); };
  net.finish = () => cache.closeRouted(pg.context());
  return net;
}

// A sudokupad.app link that names a puzzle by id, not by its body: SudokuPad's server expands it. Its token rule
// (the `puzzle=` query, else the path) is `codec.link_token`'s, in Python; `test_render_har.py` checks the two agree.
// An encoded puzzle has a known prefix and is not a short id that happens to start with one (`codec._holds_a_puzzle`).
const holdsPuzzle = t => ENCODED_FORMS.test(t) && !(t.length < LINKS.minEncodedLength && /^[A-Za-z0-9_-]+$/.test(t));
function shortLinkId(url) {
  let u; try { u = new URL(url); } catch { return null; }
  if (!APP_HOSTS.includes(u.hostname)) return null;
  const path = u.pathname.slice(1);
  // An encoded body is base64, which holds `/`: its whole path is the token, as in `codec.link_token`.
  const trimmed = path.replace(/\/+$/, '');
  const token = u.searchParams.get('puzzle') ?? (holdsPuzzle(trimmed) ? path : trimmed.split('/').pop());
  return holdsPuzzle(token) ? null : token;
}

// The recording holds the app under `https://sudokupad.app` alone and serves its page for any path there (the module's
// document route); `www.sudokupad.app` is the same app, so a link on it loads from there too.
const onAppOrigin = url => url.replace(/^https:\/\/www\.sudokupad\.app\//, 'https://sudokupad.app/');

// The viewBox is how a caller maps cells (64 units each, the grid's corner at 0,0) to pixels of the capture.
const viewboxFile = out => out.replace(/\.png$/, '') + '.viewbox';

// Open `src` in the replayed app and wait until its board is drawn and any solved dialog is closed.
async function loadPuzzle(pg, src, { local, grid, actions, net, settings: more = [] }) {
  let url;
  const settings = [...settingsFor({ local, grid, actions }), ...more];
  if (local) {
    const scl = fs.readFileSync(src, 'utf8').trim(), id = `local-${Date.now()}`;
    await pg.route(`**/api/puzzle/${id}*`, r => r.fulfill({ status: 200, contentType: 'text/plain', body: scl }));
    url = withSettings(`https://sudokupad.app/${id}`, settings);
  } else {
    url = withSettings(resolveSrc(src), settings);
    const id = shortLinkId(url);
    if (id !== null) throw new Error(`${JSON.stringify(id)} is a short link: expanding it asks SudokuPad's server, which a render never reaches, so fetch it first ` +
      `(codec.load, or the archive's saved scl) and render the saved .scl.txt with --local`);
    url = onAppOrigin(url);
  }
  const resp = await pg.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 });
  // Online, the server refuses a long load URL (Cloudflare answers Big's 24,846-char one 431) and the page
  // stays empty, so no svg ever appears: fail here naming the cause, not after waitForRender's 30 s. A replay
  // answers every sudokupad.app navigation from the recorded page, so only an error status the recording itself
  // holds, or a page it lacks, gets here.
  if (resp && resp.status() >= 400) {
    const tooLong = [413, 414, 431].includes(resp.status());
    throw new Error(`HTTP ${resp.status()} loading a ${url.length}-char URL` +
      (tooLong ? '; the server refuses a load URL this long, so render its .scl.txt with --local' : ''));
  }
  // dismiss the intro modal if it shows (best effort — not every load has one)
  const start = pg.locator('button:has-text("Start Puzzle"), a:has-text("Start Puzzle")').first();
  try { await start.waitFor({ state: 'visible', timeout: 4000 }); await start.click(); } catch {}
  await waitForRender(pg);
  if (net) { await net.settled(); await waitForRender(pg); }
  await closeSolvedDialog(pg);
}

async function capture(pg, src, out, { local, grid, viewbox, net, actions }) {
  await loadPuzzle(pg, src, { local, grid, actions, net });
  if (actions) { await applyActions(pg, actions); await waitForRender(pg); }
  const board = pg.locator('svg#svgrenderer');
  const box = await board.boundingBox();
  if (!box) throw new Error(`${out}: svg#svgrenderer has no bounding box`);
  const png = await board.screenshot();
  // The dialog may open after the wait above (not seen on a loaded box, 2026-10-03).
  if (await pg.locator('.dialog').first().isVisible())
    throw new Error(`${out}: the solved dialog opened after the ${DIALOG_WAIT_MS} ms wait, so the capture holds it`);
  await checkCapture(pg, out, png, box);
  if (net) await net.assertComplete();
  writeAtomic(out, png);
  if (viewbox) writeAtomic(viewboxFile(out), await board.evaluate(svg => svg.getAttribute('viewBox')));
}

// A failed pair leaves nothing at `out`, so an older render there cannot pass for this one.
async function shoot(pg, src, out, opts) {
  if (opts.net) opts.net.missing.clear();
  try { await capture(pg, src, out, opts); }
  catch (e) {
    fs.rmSync(out, { force: true });
    fs.rmSync(viewboxFile(out), { force: true });
    if (opts.net) await opts.net.settled().catch(() => {});     // `e` is the failure to report
    const missing = opts.net && opts.net.missingMessage();     // a missing script often shows as a render timeout
    if (missing && !e.message.includes(missing)) e.message += `\n${missing}`;
    if (!e.message.includes(out)) e.message = `${out}: ${e.message}`;   // Playwright's own errors never name it
    throw e;
  }
  console.log('wrote', out);
}

const newPage = b => b.newPage({ viewport: { width: 1000, height: 1000 }, deviceScaleFactor: 2 });

const USAGE = 'usage: render_real.js [--har <file>] [--local [--grid]] [--viewbox] (<src> <out.png> [<src> <out.png> ...] | --requests <file.json | ->)';
const FLAGS = ['local', 'grid', 'viewbox'];

// Strict: a flag this does not know throws, so a mistyped one is never read as a source path.
function parseArgs(argv) {
  const { values, positionals } = util.parseArgs({ args: argv, allowPositionals: true, options: {
    ...Object.fromEntries(FLAGS.map(f => [f, { type: 'boolean', default: false }])), har: { type: 'string' }, requests: { type: 'string' } } });
  return { opts: { ...values }, args: positionals };
}

// The batch: `--requests`' JSON list, else the src/out pairs. Throws naming what is wrong with it.
function readRequests(opts, args) {
  if (opts.requests === undefined) {
    if (args.length < 2 || args.length % 2) throw new Error('give src/out pairs, or the batch with --requests');
    return Array.from({ length: args.length / 2 }, (_, i) => ({ src: args[2 * i], out: args[2 * i + 1] }));
  }
  if (args.length) throw new Error(`--requests takes the whole batch, so no src/out pair goes beside it: ${args.join(' ')}`);
  const text = fs.readFileSync(opts.requests === '-' ? 0 : opts.requests, 'utf8');
  const requests = JSON.parse(text);
  const isString = x => typeof x === 'string' && x !== '';
  if (!Array.isArray(requests) || !requests.length) throw new Error('--requests needs a non-empty JSON list');
  for (const [i, r] of requests.entries())
    if (!r || !isString(r.src) || !isString(r.out) || (r.actions !== undefined && !(Array.isArray(r.actions) && r.actions.every(a => typeof a === 'string'))))
      throw new Error(`--requests entry ${i + 1} is not {"src": <string>, "out": <string>, "actions"?: [<string>, ...]}: ${JSON.stringify(r)}`);
  return requests;
}

function usage(why) {
  console.error((why ? `${why}\n` : '') + USAGE);
  process.exit(2);
}

async function main() {
  let parsed;
  try { parsed = parseArgs(process.argv.slice(2)); } catch (e) { usage(e.message); }
  const { opts, args } = parsed;
  if (opts.har === '') usage();
  let requests;
  try { requests = readRequests(opts, args); } catch (e) { usage(e.message); }
  const { chromium } = require('playwright');
  const b = await chromium.launch();
  try {
    for (const { src, out, actions } of requests) {
      const pg = await newPage(b);
      let net;
      try {
        net = await attachNetwork(pg, { har: opts.har });
        await shoot(pg, src, out, { ...opts, actions, net });
      } finally { if (net) await net.finish(); }
    }
  } finally { await b.close(); }
}

module.exports = { parseArgs, writeAtomic, checkCapture, shoot, newPage, attachNetwork, shortLinkId, loadPuzzle };
if (require.main === module) main().catch(e => { console.error(e.message); process.exit(1); });
