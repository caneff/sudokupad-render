// Type a solution into a puzzle in the replayed SudokuPad and report what a solver would see.
//
// Run:  NODE_PATH="$(npm root -g)" node solve_check.js [--har <file>] <request.json | ->
//   request: {"src": <.scl.txt path>, "cells": [[row, col, digit], ...]}, rows and columns 1-based over the
//            whole board, outside cells included.
//   stdout:  {"solved": <the solved dialog opened>, "conflicts": <conflict marks showing>}
//
// Each cell is selected and given its digit through the app's own `act`, the path a click and a bare digit key
// take; the conflict checker stays on, as for a solver. One puzzle per browser process: a second puzzle loaded
// in one page session takes no typed input.
const fs = require('fs');
const util = require('util');
const { newPage, attachNetwork, loadPuzzle } = require('./render_real.js');

const DIALOG_WAIT_MS = 3000;

async function typeCells(pg, cells) {
  await pg.evaluate(cells => {
    const P = Framework.app.puzzle;
    for (const [r, c, d] of cells) { P.act('ds'); P.act(`sl:r${r}c${c}`); P.act(`vl:${d}`); }
    P.act('ds');
  }, cells);
}

async function solveCheck(pg, { src, cells }) {
  await loadPuzzle(pg, src, { local: true, grid: false, actions: null });
  await typeCells(pg, cells);
  let solved = true;
  try { await pg.waitForSelector('.dialog', { state: 'visible', timeout: DIALOG_WAIT_MS }); }
  catch (e) { if (e.name !== 'TimeoutError') throw e; solved = false; }
  const conflicts = await pg.evaluate(() => document.querySelectorAll('#cell-errors > *').length);
  return { solved, conflicts };
}

async function main() {
  const { values, positionals } = util.parseArgs({ allowPositionals: true, options: { har: { type: 'string' } } });
  if (positionals.length !== 1) { console.error('usage: solve_check.js [--har <file>] <request.json | ->'); process.exit(2); }
  const request = JSON.parse(fs.readFileSync(positionals[0] === '-' ? 0 : positionals[0], 'utf8'));
  const { chromium } = require('playwright');
  const b = await chromium.launch();
  try {
    const pg = await newPage(b);
    const net = await attachNetwork(pg, { har: values.har });
    try {
      const result = await solveCheck(pg, request);
      await net.assertComplete();
      console.log(JSON.stringify(result));
    } finally { await net.finish(); }
  } finally { await b.close(); }
}

module.exports = { solveCheck };
if (require.main === module) main().catch(e => { console.error(e.message); process.exit(1); });
