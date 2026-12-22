---
title: Key a push's CI and audit concurrency group on its commit (#206)
date: 2026-12-22
status: approved by the owner 2026-12-19 (reverse #34 CR 1's choice; ci.yml's comment says why). Brief: #206's body, its corrections (comment 7934830569)
---

# A concurrency group per commit on main

## Problem

`ci.yml:17–19` and `audit.yml:32–34` group on `${{ github.workflow }}-${{ github.head_ref || github.ref }}`. Off a PR that is `refs/heads/main`: one group for every commit on main. `cancel-in-progress` is false there, but GitHub keeps only one *pending* run per group whatever it says. A run in progress plus two more pushes cancels the first of the two pending runs, and `scripts/deploy.sh`'s gate (`:269–275`) refuses that commit as `cancelled` until someone re-runs it. #34 CR 1 found this and kept the key, documenting the cost; the owner reversed that on 2026-12-19.

Not seen yet: no push run of `ci.yml` or `audit.yml` on main concluded `cancelled` in the last 200 (2026-12-22).

## Approach

One PR, `206-ci-group-per-commit`.

- **The key:** `group: ${{ github.workflow }}-${{ github.head_ref || github.sha }}` in both workflows; `cancel-in-progress` unchanged. A push, a dispatch and audit's schedule take `github.sha` (no `head_ref`), so each commit gets its own group. A PR's runs keep `head_ref`: one group per branch, superseded runs cancelled. The cohort template's form (gregoryfoster/skills#537 step 11), as replicator and notifier.
- **`ci.yml`'s comment** says why the commit and not the ref: the one-pending-run rule, and #34 CR 1's choice reversed.
- **The residue:** runs of one workflow at the *same* commit still share a group. A dispatch at a pushed commit waits behind its push run; a second such dispatch cancels the first, still pending. The push run is created at the push, so it is first in its group and never the pending one. The gate reads push runs only.
- **`deploy.sh`'s `cancelled` remedy stays** (a run cancelled by hand, or one never scheduled, #23's PR). `docs/DEPLOYMENT.md`'s *Superseded* bullet (`:111`), which names the group as a cause, is reworded.
- **`deploy.sh`'s comment (`:269–272`) is left stale, on purpose.** `scripts/deploy.sh` is in the drift check's `RUNTIME_FILES` (`src/processor/drift.py:68`), so even a comment edit counts as undeployed code and alerts 8 h after merge; the owner said no deploy. The rewording rides the next change to `deploy.sh` (recorded on #206).
- **Tests** (`tests/test_ci.py`): the evaluator gains `_value` (an expression's value, `||` as Actions) and `_resolve` (`${{ }}` interpolation). For both workflows and every non-PR event each takes: two commits, two groups, no cancel. A PR's two commits share a group and cancel. A PR's group is never a push's at the same commit.
- **No spec amendment:** the spec says nothing of CI's concurrency.

## Proof

Before merge, on throwaway branches (deleted after), with `workflow_dispatch`, which takes the same `github.sha` side of the `||` as a push:

1. **Control, old key** (`2e22dec`): three empty commits on one branch, each dispatched, the 2nd and 3rd while the 1st is in progress. Expected: the 2nd `cancelled`.
2. **New key** (this PR's head): the same. Expected: all three `success`.
3. **PRs still cancel:** the PR's own runs, one per push to the branch: a superseded one ends `cancelled`.

Two runs are not enough: with nothing else in progress, the 2nd only waits. Script: three commits made with `git commit-tree`, pushed to the branch, dispatched in turn.

After merge (a proof plan, not blocking): the first time two pushes to main land while a `ci.yml` run is in progress, list `gh run list -w ci.yml -e push -b main` and check that none of the three is `cancelled`, and deploy the middle one's commit if it is live-worthy.

## Out of scope

`context-cadence.yml`'s own group (a fixed name, no cancel, on purpose). A deploy: nothing in `RUNTIME_FILES` or under `src/` or `deploy/` changes, so the drift check stays quiet.
