---
title: The drift check alerts on a deploy left unproved (#284)
date: 2026-12-29
status: approach settled by the owner in #284's pre-flight; merge and deploy wait for the owner
---

# The drift check alerts on a deploy left unproved

## Problem

A deploy that is interrupted, exits 4 or runs with `--no-restart` leaves `/srv/processor/live.unproved` (#280). `processor` may then be down, or on another build. The hourly drift check compares `live` with `main` and still reports `ok`.

## Approach

Port the host look of the shared drift check, version 5 (gregoryfoster/skills#925). After GitHub's verdict, `processor drift` takes the deploy's own lock (`flock` on `/srv/processor`), shared and non-blocking, and reads the mark:

- a deploy holds the lock: skip the host for this run, and say so in the record's new `host` field;
- a mark: `alert`, kind `unproved`, whatever GitHub said. The body gives the build, the last one proved, since when, and `scripts/deploy.sh --verify <build>`;
- the host can't be read: never `ok`. Nothing is sent, as when GitHub is silent.

Order: `unstamped`, `off_main`, `unproved`, `lag`. The body names the mark in each case. It leaves the command out for the first two, since the deploy refuses a commit that isn't on `main`.

## Tradeoffs / alternatives

- **A grace of about 15 minutes, by the mark's age** (the issue's first idea). Rejected: the lock tells a running deploy from a dead one exactly, and a grace delays the case that matters.
- **Install the shared module.** Rejected: ours differs (settings, the skills bump rule, the log record).
- **Find the root from `sys.prefix`.** Rejected: that names the release, not `live`. A setting, `CO_PROCESSOR_DEPLOY_ROOT`, defaults to `/srv/processor`.
- **Update the comment in `deploy/processor-drift.service`.** Left out: a changed unit file stops a failed deploy from switching back to the last proved build on a re-run.

## Steps

1. Tests first: `tests/test_drift.py` (the look, and the command end to end), `tests/test_settings.py`, and one in `tests/deploy/test_deploy_hooks.py` that reads the mark and the lock of the real core.
2. `read_mark` and `check_host` in `src/processor/drift.py`; the setting; the `host` field.
3. `docs/MONITORING.md`, a clause in `docs/DEPLOYMENT.md`, the spec's **Amended** entry.
4. Full suite, ruff, shellcheck. PR (`Refs #284`), code review.
5. **Pause for the owner.** Merge an open skills refresh PR first, so one deploy carries both. No deploy Tue or Fri 14:00–23:59Z.
6. The live check, each step on the owner's word:
   1. `scripts/deploy.sh --no-restart <build>`: the mark is there, and the old `processor` keeps running;
   2. `sudo systemctl start processor-drift.service`: `alert`, `unproved`. One real notice;
   3. `scripts/deploy.sh <build>`: `processor` restarted and proved, the mark gone;
   4. the drift check again: `ok`.

## Open questions / risks

- **The lock under `processor-drift.service`'s own sandbox** (`ProtectSystem=strict`, user `processor`) isn't tested before step 6.2. If it fails there, the check sends nothing, and the monitor goes `missing`.
- **The hourly timer can run between steps 6.1 and 6.3** and send the same alert. Status groups it into one fault.
