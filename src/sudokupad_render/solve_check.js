// Type a solution into a puzzle in the replayed SudokuPad and report what a solver would see.
//
// Run:  NODE_PATH="$(npm root -g)" node solve_check.js -     (the request on stdin)
//   request: {"src": <.scl.txt path>, "cells": [[row, col, digit], ...]}, rows and columns 1-based over the
//            whole board, outside cells included.
//   stdout:  {"solved": <the solved dialog opened>, "conflicts": <conflict marks showing>}
//
// Each cell is selected and given its digit through the app's own `act`, the path a click and a bare digit key
// take, and read back: a cell off the board, or one that did not take its digit, fails the run naming it, rather
// than reading as an unsolved board. The conflict checker is set on, as for a solver. One puzzle per browser
// process: a second puzzle loaded in one page session takes no typed input.
const fs = require('fs');
const { newPage, attachNetwork, loadPuzzle } = require('./render_real.js');

// After the last digit the app opens its solved dialog within a moment; a board it does not solve opens none.
const DIALOG_WAIT_MS = 3000;
// The solved dialog opens under the app's "Congrats" header, and a puzzle's own message replaces only its body. A puzzle
// with no solution string opens the same header over "Puzzle doesn't include solution" for any conflict-free grid, which
// is no solve, so that body is refused.
const SOLVED_TEXT = /Congrats/i;
const NO_SOLUTION_TEXT = /doesn't include solution/i;

async function typeCells(pg, cells) {
  const bad = await pg.evaluate(cells => {
    const P = Framework.app.puzzle;
    const problems = [];
    for (const [r, c, d] of cells) {
      const name = `r${r}c${c}`;
      if (!Number.isInteger(d) || d < 0 || d > 9) { problems.push(`${name} digit ${JSON.stringify(d)} is not 0-9`); continue; }
      if (P.parseCells(name).length !== 1) { problems.push(`${name} is off the board`); continue; }
      P.act('ds'); P.act(`sl:${name}`); P.act(`vl:${d}`);
      const got = P.parseCells(name)[0].value;
      if (String(got) !== String(d)) problems.push(`${name} holds ${JSON.stringify(got)} after typing ${d}`);
    }
    P.act('ds');
    return problems;
  }, cells);
  if (bad.length) throw new Error(`the cells were not typed: ${bad.join('; ')}`);
}

async function solveCheck(pg, net, { src, cells }) {
  await loadPuzzle(pg, src, { local: true, grid: false, actions: null, net, settings: ['setting-conflictchecker=1'] });
  await typeCells(pg, cells);
  let solved = true;
  try { await pg.waitForSelector('.dialog', { state: 'visible', timeout: DIALOG_WAIT_MS }); }
  catch (e) { if (e.name !== 'TimeoutError') throw e; solved = false; }
  if (solved) {
    const text = await pg.locator('.dialog').first().innerText();
    solved = SOLVED_TEXT.test(text) && !NO_SOLUTION_TEXT.test(text);
  }
  const conflicts = await pg.evaluate(() => document.querySelectorAll('#cell-errors > *').length);
  return { solved, conflicts };
}

async function main() {
  if (process.argv.length !== 3 || process.argv[2] !== '-') { console.error('usage: solve_check.js -   (the request JSON on stdin)'); process.exit(2); }
  const request = JSON.parse(fs.readFileSync(0, 'utf8'));
  const { chromium } = require('playwright');
  const b = await chromium.launch();
  try {
    const pg = await newPage(b);
    const net = await attachNetwork(pg, {});
    try {
      const result = await solveCheck(pg, net, request);
      await net.assertComplete();
      console.log(JSON.stringify(result));
    } finally { await net.finish(); }
  } finally { await b.close(); }
}

main().catch(e => { console.error(e.message); process.exit(1); });
