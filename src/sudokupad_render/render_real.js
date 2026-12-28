// Screenshot how SudokuPad ACTUALLY renders a puzzle, in real Chrome.
//
// Setup (once):  npm i -g playwright && npx playwright install chromium
// Run:           NODE_PATH="$(npm root -g)" node render_real.js [--local [--grid]] [--viewbox] <src> <out.png> [<src> <out.png> ...]
//            or  NODE_PATH="$(npm root -g)" node render_real.js [same flags] --requests <file.json | ->
//   <src>  a sudokupad.app link carrying a full scl… puzzle, or a path to a .url.txt written by codec.save
//   --local  <src> is a .scl.txt file instead, rendered with no link published: the browser's request
//            for api/puzzle/local-<n> is answered with the file's scl, so any size loads (the long-URL
//            cap is Cloudflare's, and a short link is public). It hides SudokuPad's cell grid ...
//   --grid   ... unless --grid keeps it (the art builds draw their own grid; the LMD archive wants SudokuPad's)
//   --requests  the batch as JSON (`-` reads stdin): a list of {"src", "out"}.
//
// SudokuPad's own app is replayed from a recording (`app_page.js`): the one `$SUDOKUPAD_HAR` names, else the one
// sudokupad-scripts keeps.
//
// Every out of the batch is removed before the browser starts, so a file there was drawn by this run. A blank or
// clipped capture, or any other failed pair, exits non-zero and leaves nothing at that out; a batch stops at the
// first failing pair. A write that dies
// leaves no partial file at out (a kill can leave out.<pid>.tmp beside it).
//
// Pass more src/out pairs to shoot a batch in one warm browser — the color
// iteration loop stays quick (browser launch amortizes over the batch). Each pair gets a fresh page in its own
// context, so nothing one puzzle saved (SudokuPad keeps progress in localStorage by puzzle id) reaches the next.
const fs = require('fs');
const path = require('path');
const util = require('util');
const { SOLVED_DIALOG_WAIT_MS, withAppPage, loadPuzzle } = require('./app_page.js');

// Write beside `out`, then rename, so a crash never leaves a partial file at the final name.
function writeAtomic(out, buf) {
  const tmp = `${out}.${process.pid}.tmp`;
  try { fs.writeFileSync(tmp, buf); fs.renameSync(tmp, out); }
  catch (e) { fs.rmSync(tmp, { force: true }); throw e; }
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

// The viewBox is how a caller maps cells (64 units each, the grid's corner at 0,0) to pixels of the capture.
const viewboxFile = out => out.slice(0, out.length - path.extname(out).length) + '.viewbox';

function removeOutputs(out) {
  fs.rmSync(out, { force: true });
  fs.rmSync(viewboxFile(out), { force: true });
}

// `e` with the out file's name in front, when it does not already hold it: Playwright's own errors never name it.
function naming(e, out) {
  if (!e.message.includes(out)) e.message = `${out}: ${e.message}`;
  return e;
}



async function capture(pg, src, out, { local, grid, viewbox, net }) {
  await loadPuzzle(pg, src, { local, grid, net });
  const board = pg.locator('svg#svgrenderer');
  const box = await board.boundingBox();
  if (!box) throw new Error(`${out}: svg#svgrenderer has no bounding box`);
  const png = await board.screenshot();
  // The dialog may open after the wait above (not seen on a loaded box, 2026-10-03).
  if (await pg.locator('.dialog').first().isVisible())
    throw new Error(`${out}: the solved dialog opened after the ${SOLVED_DIALOG_WAIT_MS} ms wait, so the capture holds it`);
  await checkCapture(pg, out, png, box);
  await net.assertComplete();
  writeAtomic(out, png);
  if (viewbox) writeAtomic(viewboxFile(out), await board.evaluate(svg => svg.getAttribute('viewBox')));
}

// A failed pair leaves nothing at `out`: the png can be written and its viewBox still fail.
async function shoot(pg, src, out, opts) {
  opts.net.missing.clear();
  try { await capture(pg, src, out, opts); }
  catch (e) {
    removeOutputs(out);
    await opts.net.settled().catch(() => {});     // `e` is the failure to report
    const missing = opts.net.missingMessage();    // a missing script often shows as a render timeout
    if (missing && !e.message.includes(missing)) e.message += `\n${missing}`;
    throw naming(e, out);
  }
  console.log('wrote', out);
}

const USAGE = 'usage: render_real.js [--local [--grid]] [--viewbox] (<src> <out.png> [<src> <out.png> ...] | --requests <file.json | ->)';
const FLAGS = ['local', 'grid', 'viewbox'];

// Strict: a flag this does not know throws, so a mistyped one is never read as a source path.
function parseArgs(argv) {
  const { values, positionals } = util.parseArgs({ args: argv, allowPositionals: true, options: {
    ...Object.fromEntries(FLAGS.map(f => [f, { type: 'boolean', default: false }])), requests: { type: 'string' } } });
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
    if (!r || !isString(r.src) || !isString(r.out) || Object.keys(r).length !== 2)
      throw new Error(`--requests entry ${i + 1} is not {"src": <string>, "out": <string>}: ${JSON.stringify(r)}`);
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
  let requests;
  try { requests = readRequests(opts, args); } catch (e) { usage(e.message); }
  for (const { out } of requests) removeOutputs(out);
  const { chromium } = require('playwright');
  const b = await chromium.launch();
  try {
    for (const { src, out } of requests) {
      try { await withAppPage(b, (pg, net) => shoot(pg, src, out, { ...opts, net })); }
      catch (e) { throw naming(e, out); }
    }
  } finally { await b.close(); }
}

module.exports = { parseArgs, writeAtomic, checkCapture, shoot, viewboxFile };
if (require.main === module) main().catch(e => { console.error(e.message); process.exit(1); });
