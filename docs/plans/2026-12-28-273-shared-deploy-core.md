---
title: Adopt the shared deploy core (#273)
date: 2026-12-28
status: approved by the owner 2026-12-28; per #273, its restart-cap decision, and the corrections in comment 8139479206
---

# The shared deploy core

## Problem

`scripts/deploy.sh` is ours alone: 662 lines and 1,209 lines of tests that four sibling repos no longer carry, because they run `deploying-releases`' core. Fixes to the core reach us only by hand, and #272 needs `/srv/processor` to be root's.

## Approach

Install the core (version 3) and its hook harness, unedited, with `install.sh --replace` and `--harness`. Everything that is Processor's goes in `scripts/deploy_hooks.sh`:

- **Settings,** as the issue's table: `CI_JOBS=(lint test)`, `CI_AUTH=anonymous`, `UV_WRAPPER=scripts/co-pypi.sh`, `SOURCE_DIRS=()`, `IMPORT_MODULES=(processor.__main__ co_core lxml)`, the six host configs, `ENABLE_NEW=(processor-drift.timer)`, `export UV_NO_EDITABLE=1`, and a 300 s default for `PROCESSOR_DEPLOY_VERIFY_SECONDS`.
- **`verify`** for `processor.service`, with today's two proofs. `processor-drift.service` returns 2.
  1. **The start records:** `starting` on `<want>` with containment `required`, then `consuming`.
     - It reads them by the service's `InvocationID` and `MainPID`. Our script used the PID and the restart time, and a hook isn't given that time. An invocation ID belongs to one start, so an older process can't match it.
  2. **The smoke run,** as now, from `releases/<want>` and that release's own unit file.
  3. It then `say`s the pid and the smoke result, so the journal keeps both proofs (#93).
- **`post_build_check`** (new, small): refuses a build whose `processor` isn't imported from `site-packages`. A test can only show that we export `UV_NO_EDITABLE`. This shows that uv obeyed it, before anything switches.

- **`post_verify`** (added in review, CR 1): the core restarts nothing when `live` already names the build, yet exits 0 with `live is on <build>`. This hook then says, journaled, if that build isn't what runs. The recovery is `scripts/deploy.sh --verify <build>`.

`deploy/processor.service` gets the decided cap and backoff.

## Tradeoffs / alternatives

- **Keep our script and port fixes:** rejected by the issue. Every core fix would stay manual, and #272 stays blocked.
- **Pass `--no-editable` by wrapping `uv`:** rejected. `UV_WRAPPER` is the shared co-pypi script, which we may not edit. The variable needs nothing else, and I measured that it works.
- **`CI_AUTH=token`:** not now. Two cohort deploys were refused in December because the hosts share GitHub's anonymous 60 requests an hour, but none of ours were. Changing it later is one line.
- **Link the `deploying-releases` skill:** no. Like the co-pypi set, the installed copies are what run, and `docs/SKILLS.md` § Refresh will say how to `--check` them.

## Steps

Tests come first in each step.

1. **The unit.** `tests/test_main.py:274` now forbids the cap. It becomes: the backoff schedule, computed from the unit's own values, stays under `StartLimitBurst`. Then add the cap and backoff.
2. **Core, harness, hooks.** Install both, copy in the skill's contract and unit tests, exclude the harness from ruff, and exempt `deploy/nodesource.sh` in the unit test. Then write the hooks against `tests/deploy/test_deploy_hooks.py`:
   - containment off, no `consuming`, or a failed smoke run each switches back, and the old build is proved from its own release;
   - records from another invocation don't count;
   - the smoke run gets the unit's user, sandboxing, credentials directory and `SetCredential=` fallback;
   - `UV_NO_EDITABLE=1` reaches the `uv sync` in the release, and an editable build is refused;
   - the journal holds the pid and the smoke result;
   - the drift units never decide a deploy, and a new drift timer is enabled only after the verify;
   - `CI_JOBS` matches `ci.yml`.

   Our stubs for `systemd-run`, `InvocationID` and the journal go over the harness's. The starter test for leaving a checkout goes, as its docstring says.
3. **Remove `tests/test_deploy.py`.** First match each of its cases to a ported test, a core test upstream, or an accepted difference. The list goes in the PR.
4. **Other readers of the script:** `test_units`, `test_patching_knob`, `test_dependency_index`, `test_lock_audit`, `test_shellcheck` and `test_drift`, with `scripts/deploy_hooks.sh` added to `RUNTIME_FILES`. In `ci.yml`, set `GNUBIN_REQUIRED=1` on the full pytest step, so the harness can't skip there.
5. **Docs:** `DEPLOYMENT.md`, `PROVISIONING.md`, `NETWORK.md`, `MONITORING.md`, `SKILLS.md`, a dated spec amendment, `AGENTS.md`, and `.skills/context-seams-ok`. Trim to stay within the token limits: `AGENTS.md` has about 20 tokens left, `DEPLOYMENT.md` about 300.
6. **Prove it off the host:** the full suite, both `--check`s reading `current 3 3`, and shellcheck. Then a full code review, each finding fixed or declined.
7. **PR, CI green. Post the host steps, known limits and final SHA on #273. Stop before the merge.**

## The cutover (after the merge, each `sudo` step on the owner's approval)

| # | Step | Check |
|---|---|---|
| 1 | Note the live build (`0d39d88f87f4` today): the way back | `readlink /srv/processor/live` |
| 2 | `sudo chown -hR root:root /srv/processor` | owner `root:root`; `processor` still active, same pid |
| 3 | `sudo rm /srv/processor/.deploy.lock` | gone |
| 4 | `scripts/deploy.sh` (it uses `sudo` itself) | `live is on <build>`, the pid and smoke line, `NRestarts=0`, the cap loaded (`systemctl show`) |
| 5 | Drill: `scripts/deploy.sh 0d39d88f87f4`, then the new build again | both verified; one restart each |
| 6 | Watch | a real command completes; drift reads `ok` at its next hourly run |

**Way back:** `sudo chown -hR exedev:exedev /srv/processor`, then `scripts/deploy.sh 0d39d88f87f4` from a worktree at the commit before the merge.

**When:** the merge and cutover must finish before **Tuesday 2026-12-29 12:00Z**, or wait until that day's patch run is recorded. The drift check alerts 8 hours after the merge.

## Risks and known limits

- **The core has never built a release on this host.** The harness stubs `uv`, `sudo` and systemd, so step 4 is the first real run. If the build fails, nothing switches. If the verify fails, it switches back to today's build.
- **The backoff never resets by itself** [measured]. After 3 automatic restarts since the last deploy, each later crash waits 60 s. `systemctl reset-failed processor` clears it, and so does any deploy that restarts the service.
- **A stopped service is now possible:** more than 10 starts in 300 s, which takes repeated manual restarts during an outage. Automatic restarts alone reach 8.
- **Rollbacks use today's hooks,** whichever build they return to, as our script did.
- **Accepted from the issue:** host-config differences are printed but not journaled, and a changed timer that won't re-arm fails the deploy.

- **A redeploy of the live build no longer restarts it** (found in review). After an interrupted deploy, use `--verify`, not a plain re-run.

## Decided by the owner, 2026-12-28

1. **`post_build_check` is in.**
2. **The merge and cutover are today,** before the freeze. The session still stops before the merge, and at each `sudo` step.
