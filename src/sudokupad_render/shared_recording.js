// The recording of SudokuPad's app is owned by sudokupad-scripts' `live/cache.mjs`: where it lives, recording it,
// refreshing it (24 h, or SudokuPad's version) and filling it on a miss. Its header documents them. This file finds that
// module in a sibling checkout and loads it.
const fs = require('fs');
const os = require('os');
const path = require('path');

const MODULE = path.join('sudokupad-scripts', 'live', 'cache.mjs');

// The nearest `MODULE` at `from` or above it: beside this repo's checkout, and so also found from one of its worktrees
// or from an install in the `.venv` of another repo checked out beside it.
function findModule(from) {
  const looked = [];
  for (let dir = from; ; dir = path.dirname(dir)) {
    const file = path.join(dir, MODULE);
    if (fs.existsSync(file)) return file;
    looked.push(file);
    if (dir === path.dirname(dir)) break;
  }
  throw new Error(`no sudokupad-scripts checkout, which holds the recording of SudokuPad's app. Looked for:\n  ${looked.join('\n  ')}\n` +
    'Clone it beside this repo\'s checkout: git clone https://github.com/chinstrap45/sudokupad-scripts && (cd sudokupad-scripts && npm install)');
}

function sharedRecording() {
  const file = findModule(__dirname);
  try { return require(file); }
  catch (e) { throw new Error(`${file} does not load (${e.message}): run npm install in ${path.dirname(path.dirname(file))}`); }
}

// The module and the recording's path: `har` when given, else the module's own `harPath`. The module reads its path
// only from `SUDOKUPAD_HAR` (its routes take no path), so a `--har` reaches it through that variable, set here alone.
function openRecording(har) {
  const cache = sharedRecording();
  if (har) process.env.SUDOKUPAD_HAR = har;
  return { cache, file: cache.harPath(process.env, os.homedir()) };
}

module.exports = { sharedRecording, openRecording };
