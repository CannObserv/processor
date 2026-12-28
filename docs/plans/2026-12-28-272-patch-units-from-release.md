---
issue: 272
status: draft
---

# Run the patch-due check and the daily report from the release

## Problem

Root runs two units from the main checkout, hourly and daily: `patching-hosts-due` and `patching-hosts-report`. An uncommitted edit or a switched branch there becomes code that root runs. #273 made releases root's, so the units can now run from `live` instead. What is left is the cost the issue names: skills bumps and knob edits would reach the units by a deploy, no longer by a pull.

This adds no privilege boundary, since `exedev` has `sudo`. No incident is on record. The gain is that root runs only committed, deployed code.

## Approach

Each release carries `skills/patching-hosts` at the commit it pins, added by `build_extra` in `scripts/deploy_hooks.sh`. Both units are then installed through `live` with `--scripts-dir`.

**The drift check counts the knob, and not the skill.** A knob edit is this repo's decision about this host, so it alerts after 8 hours undeployed. A skills bump rides along with the next deploy.

December replayed, from the 1st to the 28th (16 deploys, 17 skills bumps, 7 knob merges) [computed from `git` and the journal]:

| The drift check counts | Extra deploys needed |
|---|---|
| Every skills bump, and the knob (upstream's advice) | 13 |
| Bumps that change a file the units run, and the knob | 8 |
| **The knob alone (recommended)** | **2** |

**What that costs:** the units can run an older skill. In December, 9 bumps changed a file they run. Those would have waited 4.4 days at most, and under a day in 6 of the 9 cases. In a quiet month nothing bounds it.

## Tradeoffs / alternatives

- **Count every bump, as upstream's `due.md` says.** Never stale, but about 13 more deploys a month, each restarting Processor.
- **Count only bumps that change what the units run.** Precise, but the drift check would have to compare commits in a second repo, with more of the 60 GitHub requests an hour it shares with the deploy. Still 8 more deploys.
- **`--no-restart` for skills-only deploys.** Rejected: `live` would name a build Processor isn't running, and pruning could later delete the release it does run.
- **Leave the units on the checkout, and close #272.** Costs nothing, and stays reasonable: the gain is small. This is the alternative to weigh.

## Steps

1. **Tests first, the build.** The harness leaves submodules out, so our tests give its world a small vendor repo and a gitlink. Cases: the release holds the skill at the pinned commit, not at the checkout's; a pin the checkout doesn't have refuses the deploy before the switch and names `git submodule update`.
2. **`build_extra`,** with `patch-due.sh`, `report.sh` and both installers in `REQUIRED_ARTIFACTS`.
3. **`post_verify` says when the installed units need a re-install.** It runs both installers from `live` with `--check` through `sudo -n`, which writes nothing. It also says when a rollback's release has no patching scripts. A note, never a rollback. Today that check is a manual step after each skills bump, and bumps will no longer be when it matters.
4. **The drift check:** `.skills/patching-hosts` joins `RUNTIME_FILES`, with a test that the submodule stays out and why.
5. **Docs:** `PATCHING.md` (both units' sections, "One copy of the knob"), `DEPLOYMENT.md`, `SKILLS.md`, `AGENTS.md`'s deploy rule, the knob's comments. `AGENTS.md` has 1 token left, `DEPLOYMENT.md` 37 and `PATCHING.md` 153, so each addition replaces something.
6. **Code review, PR, CI green.** Pause before the merge.
7. **On the host, each `sudo` step approved:**
   1. Merge, pull, `git submodule update`, `scripts/deploy.sh`. One restart. The units still run from the checkout.
   2. `sudo bash "$S/install-due.sh" --host co-processor --scripts-dir "$S" --config /srv/processor/live/.skills/patching-hosts`, where `S=/srv/processor/live/skills-vendor/gregoryfoster-skills/skills/patching-hosts/scripts`. Then `install-report.sh` the same way.
   3. `sudo systemctl start patching-hosts-due.service`, then `patching-hosts-report.service`. Read `checked in ok … HTTP 202`, and a 200 or 201.
   4. Both `--check` runs are clean, now and after the next deploy.

**Way back:** run both installers from the main checkout without `--scripts-dir`, as `PATCHING.md` says today.

**When:** the merge and step 7 finish before Tuesday 2026-12-29 12:00Z, or wait until that day's patch run is recorded.

## Checked so far

On a scratch layout with two releases and a `live` link, without root, at `e28081f` and skills `0c15cdf9`:

- `git archive` of the pin writes the commit into `SKILL_COMMIT`, so the report still names the skill's version.
- Both installers render units through the link and exit 0.
- `patch-due.sh --print` from the release reads `ok`.
- The skill adds 2.0 MB to a 175 MB release.

**Not checked:** `report.sh` run from a release, and either installer as root on `/srv/processor`.

## Open questions / risks

1. **Decision for the owner: go ahead with the knob alone counted, or leave the units on the checkout and close #272?** I recommend going ahead: about 2 extra deploys a month.
2. **Between a knob merge and its deploy there are two knobs.** The operator plans from `main`'s, and the units read the old one. The drift alert bounds that at 8 hours. #199 removed this on purpose, so it is a step back.
3. **A rollback to a release built before this breaks both units** until the next deploy. The patch-due monitor's grace (90 min) reports that, and `post_verify` says it at once.
4. **A skills bump that changes how runs are recorded** should be deployed before the next patch window: the run uses the checkout's scripts, and the check would still be reading with the older ones. That goes in the runbook, and nothing enforces it.
