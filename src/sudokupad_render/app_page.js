// A page on SudokuPad's own app, replayed: the network, the load and the waits `render_real.js` and `solve_check.js` share.
//
// SudokuPad's app is replayed from a recording that sudokupad-scripts' `live/cache.mjs` owns (`shared_recording.js`):
// it records a missing one, refreshes a stale one, and fetches and keeps a request the recording lacks. With a fresh,
// complete recording a load reaches the network only for a puzzle it was not handed. A request the network cannot
// answer fails the load naming its URL. Third-party hosts (cookiebot, analytics, GTM) are aborted.
// A short link (sudokupad.app/<id>) is refused: expanding it asks SudokuPad's server, so load its saved scl.
const fs = require('fs');
const path = require('path');
const { openRecording } = require('./shared_recording.js');

const LINKS = JSON.parse(fs.readFileSync(path.join(__dirname, 'sudokupad_links.json'), 'utf8'));   // codec.py reads the same file
const APP_HOSTS = LINKS.hosts;

const resolveSrc = s => (!/^https?:/.test(s) && fs.existsSync(s)) ? fs.readFileSync(s, 'utf8').trim() : s;

// SudokuPad exposes no "puzzle loaded" flag on window, and svg#svgrenderer already holds a
// 24-element placeholder on the first frame, so completion is inferred: the svg's element count
// and box unchanged for STABLE_MS, with more elements than the placeholder has. The 24 is measured
// on one puzzle (sudokupad-art docs/research/2026-09-28-sudokupad-render-completion-signal.md) and assumed for the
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
const SOLVED_DIALOG_WAIT_MS = 1500;

// True when a dialog opened within `ms`.
async function dialogOpens(pg, ms) {
  try { await pg.waitForSelector('.dialog', { state: 'visible', timeout: ms }); return true; }
  catch (e) { if (e.name !== 'TimeoutError') throw e; return false; }
}

async function closeSolvedDialog(pg) {
  if (!await dialogOpens(pg, SOLVED_DIALOG_WAIT_MS)) return;
  await pg.evaluate(() => Framework.closeDialog());
  await pg.waitForSelector('.dialog', { state: 'hidden', timeout: 5000 });
}

function withSettings(url, settings) {
  const i = url.indexOf('#'), [base, frag] = i < 0 ? [url, ''] : [url.slice(0, i), url.slice(i)];
  return base + (base.includes('?') ? '&' : '?') + settings.join('&') + frag;
}

// Every load hides SudokuPad's peeking-Sven image (`hidesvenpeek`, declared in app-settings.js v0.611.0).
// A `--local` load also hides the cell grid unless `--grid`: the art builds draw their own, an archive
// render wants SudokuPad's. A link keeps whatever grid setting its own URL carries.
const settingsFor = ({ local, grid }) => [
  'setting-hidesvenpeek=1',
  ...(local && !grid ? ['setting-nogrid=1'] : []),
];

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

// `finish` closes the context.
async function attachNetwork(pg) {
  const { cache, file } = openRecording();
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
// (the `puzzleid=` query, else the path, as SudokuPad's `getPuzzleId` reads it) is `codec.link_token`'s, in Python; `render_har_test.py` checks the two agree.
// An encoded puzzle has a known prefix and is not a short id that happens to start with one (`codec._holds_a_puzzle`).
const holdsPuzzle = t => ENCODED_FORMS.test(t) && !(t.length < LINKS.minEncodedLength && /^[A-Za-z0-9_-]+$/.test(t));
function shortLinkId(url) {
  let u; try { u = new URL(url); } catch { return null; }
  if (!APP_HOSTS.includes(u.hostname)) return null;
  const path = u.pathname.slice(1);
  // An encoded body is base64, which holds `/`: its whole path is the token, as in `codec.link_token`.
  const trimmed = path.replace(/\/+$/, '');
  const token = u.searchParams.get('puzzleid') || (holdsPuzzle(trimmed) ? path : trimmed.split('/').pop());
  return holdsPuzzle(token) ? null : token;
}

// `?puzzle=` is SudokuMaker's parameter. SudokuPad does not read it, so such a link would open nothing and the render
// would wait out its 30 s: refuse it before the load.
function refuseUnreadParameter(url) {
  let u; try { u = new URL(url); } catch { return; }
  if (APP_HOSTS.includes(u.hostname) && u.searchParams.has('puzzle') && !u.searchParams.get('puzzleid'))
    throw new Error('the link carries ?puzzle=, which SudokuPad does not read, so it would open nothing: use ?puzzleid=');
}

// The recording holds the app under `https://sudokupad.app` alone and serves its page for any path there (the module's
// document route); `www.sudokupad.app` is the same app, so a link on it loads from there too.
const onAppOrigin = url => url.replace(/^https:\/\/www\.sudokupad\.app\//, 'https://sudokupad.app/');

// Open `src` in the replayed app and wait until its board is drawn and any solved dialog is closed.
async function loadPuzzle(pg, src, { local, grid, net, settings: more = [] }) {
  let url;
  const settings = [...settingsFor({ local, grid }), ...more];
  if (local) {
    const scl = fs.readFileSync(src, 'utf8').trim(), id = `local-${Date.now()}`;
    await pg.route(`**/api/puzzle/${id}*`, r => r.fulfill({ status: 200, contentType: 'text/plain', body: scl }));
    url = withSettings(`https://sudokupad.app/${id}`, settings);
  } else {
    url = withSettings(resolveSrc(src), settings);
    refuseUnreadParameter(url);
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
  await net.settled();
  await waitForRender(pg);
  await closeSolvedDialog(pg);
}

const newPage = b => b.newPage({ viewport: { width: 1000, height: 1000 }, deviceScaleFactor: 2 });

// Run `use(page, net)` on a fresh page of browser `b` with the replayed app's network attached, then close the context.
async function withAppPage(b, use) {
  const pg = await newPage(b);
  const net = await attachNetwork(pg);
  try { return await use(pg, net); }
  finally { await net.finish(); }
}

module.exports = { SOLVED_DIALOG_WAIT_MS, newPage, attachNetwork, withAppPage, dialogOpens, shortLinkId, loadPuzzle };
