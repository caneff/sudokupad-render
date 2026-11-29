// The recording of SudokuPad's app, as a HAR file: where it lives, how it is read, merged and written, and the
// files `render_real.js` replays and `sudokupad_loader.js` loads out of it.
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');

const LINKS = JSON.parse(fs.readFileSync(path.join(__dirname, 'sudokupad_links.json'), 'utf8'));   // codec.py reads the same file
const APP_HOSTS = LINKS.hosts;

// Write beside `out`, then rename, so a crash never leaves a partial file at the final name.
function writeAtomic(out, buf) {
  const tmp = `${out}.${process.pid}.tmp`;
  try { fs.writeFileSync(tmp, buf); fs.renameSync(tmp, out); }
  catch (e) { fs.rmSync(tmp, { force: true }); throw e; }
}

const defaultHar = () => process.env.SUDOKUPAD_HAR || path.join(os.homedir(), '.cache', 'sudokupad-art', 'sudokupad.har');

const readHar = file => fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : null;

// The HAR at `file`, or an error that says how to make one. `sudokupad_loader.js` reads the same recording.
function requireHar(file) {
  const har = readHar(file);
  if (!har) throw new Error(`no recording of SudokuPad's app at ${file}: record one first with render_real.js --record (README, "Offline renders")`);
  return har;
}

// The body of the newest recorded entry from the app's host that `matches`. A re-record is merged in after the
// entries it refreshes, so the last one is the newest: serving the first would keep the old app after an update.
function recordedBody(har, matches) {
  const e = har.log.entries.filter(e => e.request.method === 'GET' && APP_HOSTS.includes(new URL(e.request.url).hostname)
    && e.response.content.text && matches(e)).pop();
  return e && (e.response.content.encoding === 'base64' ? Buffer.from(e.response.content.text, 'base64') : e.response.content.text);
}

// The app's page HTML as recorded. It is one document for every puzzle path (checked on two ids in
// docs/research/2026-10-04-offline-render-har.md), so any puzzle path is served this one.
const recordedPage = har => recordedBody(har, e => /^text\/html/.test(e.response.content.mimeType));

// One of the app's own files by its path, `puzzleloader.js` for `/puzzleloader.js?v=…`; `sudokupad_loader.js` reads these.
const recordedFile = (har, name) => recordedBody(har, e => new URL(e.request.url).pathname === `/${name}`);

// Whether a recorded entry belongs in the HAR. The app's request for the puzzle is answered live, so the HAR is
// never a puzzle cache; a request the recording aborted (a third-party host) is in it with status -1.
const keepEntry = e => e.response.status > 0 && !/\/api\/puzzle\//.test(e.request.url);

const requestKey = e => `${e.request.method} ${e.request.url}`;
const keptBytes = e => e.response.content.encoding === 'base64';
const pageHash = e => {
  const c = e.response.content;
  return e.request.method === 'GET' && /^text\/html/.test(c.mimeType) && c.text
    ? crypto.createHash('sha1').update(c.text).digest('hex') : null;
};

// `old` plus `fresh`, one entry per request, the newer replacing the older. Two exceptions: `keepBinaryBytes`
// makes the recorder see a request twice, once as served and once as fetched, and the entry that kept the
// bytes wins; and a page of HTML is its own content (every puzzle path gets the same document), so a
// document already held under another URL is not kept twice.
function mergeEntries(old, fresh) {
  const byRequest = new Map();
  for (const e of [...old, ...fresh.filter(keepEntry)]) {
    const held = byRequest.get(requestKey(e));
    if (!(held && keptBytes(held) && !keptBytes(e))) byRequest.set(requestKey(e), e);
  }
  const byPage = new Map([...byRequest.values()].map(e => [pageHash(e) ?? requestKey(e), e]));
  return [...byPage.values()];
}

// Run `fn` holding `<file>.lock`, taken by creating it (`wx` fails when it exists). Recorders finishing together
// would otherwise each merge into the same old copy and the last rename would drop the others' entries. A lock
// older than LOCK_STALE_MS belongs to a recorder that was killed, and is taken over.
const LOCK_STALE_MS = 60000, LOCK_WAIT_MS = 120000;
function withLock(file, fn) {
  const lock = `${file}.lock`, until = Date.now() + LOCK_WAIT_MS;
  for (;;) {
    try { fs.closeSync(fs.openSync(lock, 'wx')); break; }
    catch (e) {
      if (e.code !== 'EEXIST') throw e;
      let age = 0; try { age = Date.now() - fs.statSync(lock).mtimeMs; } catch { continue; }    // released while we looked
      if (age > LOCK_STALE_MS) { fs.rmSync(lock, { force: true }); continue; }
      if (Date.now() > until) throw new Error(`${lock} is held by another recorder; delete it if none is running`);
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 50);
    }
  }
  try { return fn(); } finally { fs.rmSync(lock, { force: true }); }
}

// Add `fresh`'s entries to the HAR at `file`.
function mergeHar(file, fresh) {
  const mine = readHar(fresh);
  fs.rmSync(fresh, { force: true });
  if (!mine) return;
  fs.mkdirSync(path.dirname(file), { recursive: true });
  withLock(file, () => {
    const old = readHar(file);
    mine.log.entries = mergeEntries(old ? old.log.entries : [], mine.log.entries);
    writeAtomic(file, JSON.stringify(mine));
  });
}

module.exports = { LINKS, APP_HOSTS, defaultHar, requireHar, recordedPage, recordedFile, mergeHar, writeAtomic };
