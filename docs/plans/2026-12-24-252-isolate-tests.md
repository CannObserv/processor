---
title: Isolate the tests from other suites and from each other (#252)
date: 2026-12-24
status: per #252, the coordinator's pre-flight of 2026-12-24 and the corrections in comment 8022292884
---

# Isolated tests

## Problem

- **Between suites:** every worktree's integration tests use `localhost:6379`. They flush databases 14 and 15, reset `ACL LOG`, redefine an ACL user and set `maxmemory`, all of which a second suite or a deploy's smoke run sees.
- **Within a suite:** six tests in `tests/test_main.py` call `main(["run"])` in the pytest process, which leaves it undumpable. `test_the_child_cannot_read_the_parents_environment` then fails if it runs later.

## Approach

- **`scratch_bus`**, a session fixture in `tests/conftest.py`, starts a `valkey-server` on a free port, in memory only. Every bus test takes its URL from it.
  - The server must report the pid we started, so a port lost to another suite is retried, never shared.
  - `setpriv --pdeathsig KILL` ends it with a pytest that was killed.
- **CI keeps its service container** (`CI` is set): the broker's pinned engine, one suite per runner. A machine without `valkey-server` also uses `localhost:6379`.
- **No server is a failure, not a skip.** The three fixtures that skipped no longer do.
- **`make_undumpable` is patched for all of `test_main.py`.** `test_run_is_undumpable_before_it_reads_anything` still proves the call and `tests/test_contain.py` the effect.
- **A suite-wide guard** fails any test that leaves the process undumpable, and puts the flag back so only that test fails.

## Tradeoffs

- **A lock on the shared server** was the other option. It's smaller, but suites would queue, a deploy would wait on a suite, and the wait needs a limit.
- **The smoke scripts don't change.** No suite uses their server now. Two smoke runs at once still collide: the second refuses.

## Steps

1. `tests/test_conftest.py`, failing: the guard, two sessions at once, a killed session.
2. The fixture and the guard, then the test modules.
3. Docs: `AGENTS.md`, `DEPLOYMENT.md`, `SKILLS.md`, the spec's Section 7.
4. Proof: two full suites started together from two worktrees, three times, with the smoke script run on `localhost:6379` meanwhile; then both tiers shuffled.

## Out of scope

The `integration` marker's text in `pyproject.toml` still says `localhost:6379`: the drift check counts that file as undeployed code. `ci.yml` doesn't change. No deploy.
