# A shared daily check against live SudokuPad

This repo runs no scheduled check against the live app, and shares none with
sudokupad-scripts or sudokumaker-custom-constraints.

## Why this is out of scope

sudokupad-scripts already has a nightly watch: it records SudokuPad fresh and
runs its full live suite, so an app change that breaks what that suite covers
shows within a day. sudokumaker-custom-constraints works against SudokuMaker,
a different app, so one check could not serve all three.

The nightly watch does not run this repo's loader or renderer. An app change
that breaks only those shows on the next decode or render that uses a new
HAR. A second scheduled job, with its own failures to triage, costs more than
finding out then.

Revisit if an app change makes a render or a decode wrong without an error.

## Prior requests

- #6: "Unify SudokuPad codec, add pure-Python decode, and share DOM canary"
