# One obvious entrypoint for the gate — agents and merges run `just check`.

# CONTRACT: `check`, `lint` and `typecheck` are named by name outside this file.
# setup-sandcastle asserts all three at install, and its rendered prompts call
# `just lint` and `just typecheck` as the implementer's per-commit fast check.
# Renaming one breaks every installed adopter — add an alias instead.

# Full gate (the seam, AGENTS.md § End-to-end seam). Run before calling any task done.
check:
    bash tests/all.sh

lint:
    uv run ruff check .
    uv run ruff format --check .

# Auto-fix + format in place.
fmt:
    uv run ruff check --fix .
    uv run ruff format .

typecheck:
    uv run ty check

test:
    uv run pytest
