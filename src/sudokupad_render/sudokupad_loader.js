// Decode a SudokuPad puzzle link with SudokuPad's own PuzzleLoader, in plain Node.
//
//   echo -n "<fpuz…|ctc…|scl…>" | node sudokupad_loader.js        prints the puzzle as JSON
//
// `PuzzleLoader.parsePuzzleData(id)` is SudokuPad's own conversion of an encoded body (`scl`, `ctc`, `fpuz`,
// `fpuzzles`) into puzzle JSON; the app files come from the recording `render_real.js` replays
// (`shared_recording.js`), never from the repo, because SudokuPad is not open source. sudokupad-art docs/research/2026-10-03-sudokupad-puzzleloader-in-node.md has the probe this is built from.
//
// Exit 1 and a message on stderr when the body does not parse (`parsePuzzleData` hands the input string back on
// a parse error instead of throwing, so a string result is that failure); exit 2 when the recording cannot be had,
// holds no loader or holds code that does not load, which is the environment, not the link.
const crypto = require('crypto');
const vm = require('vm');
const { openRecording } = require('./shared_recording.js');

// puzpatcher.bundle.js is fpuzzlesdecoder.js, puzzlezipper.js, lzipper.js and puzpatcher.js in one file: it
// defines `loadFPuzzle` (the f-puzzles converter) and `PuzzleZipper` (the compact-format unzipper) that
// puzzleloader.js destructures at load.
const APP_FILES = ['puzpatcher.bundle.js', 'puzzleloader.js'];

// Anything that goes wrong here is the recording or the environment, never the link.
function loadApp(har, recordedFile) {
  const logs = [], sink = (...args) => logs.push(args.map(String).join(' '));
  // The app's code reaches for `md5Digest` (a page global, defined in a file outside the loader) to name an f-puzzles
  // puzzle; Node's md5 stands in. No fetch, window or document is given: the loader needs none to parse.
  const context = vm.createContext({
    console: { log: sink, info: sink, warn: sink, error: sink, time() {}, timeEnd() {} },
    setTimeout, clearTimeout, md5Digest: s => crypto.createHash('md5').update(s).digest('hex'),
  });
  for (const name of APP_FILES) {
    const source = recordedFile(har, name);
    if (!source) throw new Error(`the recording holds no ${name}: refresh it with LIVE_REFRESH=1 (README, "Offline renders")`);
    try { vm.runInContext(source, context, { filename: name }); }
    catch (e) { throw new Error(`the recorded ${name} does not load in plain Node (${e.message}): SudokuPad may have changed it`); }
  }
  return { loader: vm.runInContext('PuzzleLoader', context), logs };
}

// The shared recording as it stands. A decode never records or refreshes it: that launches Chromium and can wait on
// another run's lock for minutes, and a render (`render_real.js`) does both on its way to the page.
function readApp() {
  const { cache, file } = openRecording();
  const har = cache.readHar(file);
  if (!har) throw new Error(`no recording to replay at ${file}: any render records it (README, "Offline renders")`);
  return loadApp(har, cache.recordedFile);
}

async function parseLink(encoded, { loader, logs }) {
  const puzzle = await loader.parsePuzzleData(encoded);
  if (typeof puzzle === 'string') throw new Error(`SudokuPad's PuzzleLoader could not parse it${logs.length ? ': ' + logs.join(' ') : ''}`);
  return JSON.parse(JSON.stringify(puzzle));      // out of the vm context: plain objects
}

async function main() {
  let app;
  try { app = readApp(); }
  catch (e) { console.error(e.message); process.exit(2); }
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  try { process.stdout.write(JSON.stringify(await parseLink(input.trim(), app))); }
  catch (e) { console.error(e.message); process.exit(1); }
}

if (require.main === module) main();
