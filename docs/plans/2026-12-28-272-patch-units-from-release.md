---
issue: 272
status: approved (owner, 2026-12-28)
---

# Run the patch-due check and the daily report from the release

## Problem

Root runs two units from the main checkout, hourly and daily: `patching-hosts-due` and `patching-hosts-report`. An uncommitted edit or a switched branch there becomes code that root runs. #273 made releases root's, so the units can now run from `live` instead. What is left is the cost the issue names: skills bumps and knob edits would reach the units by a deploy, no longer by a pull.

This adds no privilege boundary, since `exedev` has `sudo`. No incident is on record. The gain is that root runs only committed, deployed code.

## Approach

Each release carries `skills/patching-hosts` at the commit it pins, added by `build_extra` in `scripts/deploy_hooks.sh`. Both units are then installed through `live` with `--scripts-dir`.

**The drift check counts the knob, and a skills bump that changes a file the units run** (the owner, 2026-12-28; the draft recommended the knob alone). Either one alerts after 8 hours undeployed. Any other skills bump rides along with the next deploy.

December replayed, from the 1st to the 28th (16 deploys, 17 skills bumps, 7 knob merges) [computed from `git` and the journal]:

| The drift check counts | Extra deploys needed |
|---|---|
| Every skills bump, and the knob (upstream's advice) | 13 |
| **Bumps that change a file the units run, and the knob (chosen)** | **8** |
| The knob alone | 2 |

**How it tells.** GitHub's compare shows a bump as two commits, old and new, in the submodule's patch. The check lists each commit's tree in `gregoryfoster/skills` (one request each, 60 KB) and compares the hashes of the files the units run. The compare API would not do: it lists 300 files at most, and four days of that repo already changed 242. A bump it can't read (no patch, a commit GitHub doesn't know, a list cut short) counts. GitHub not answering stays silent, as today.

**The files the units run** are 8 scripts and the 4 unit templates: `patch-due.sh`, `report.sh`, what they load, and `assets/{due,report}/*.tmpl`. They are listed in `src/processor/drift.py`, and a test follows the vendored scripts and fails when the list is wrong. So a skills bump that adds a library turns its own PR red until the list has it.

## Tradeoffs / alternatives

- **Count every bump, as upstream's `due.md` says.** Simplest, but about 13 more deploys a month, each restarting Processor.
- **Count the knob alone** (the draft's choice). 2 more deploys, but the units could run an older skill with nothing to bound it.
- **Count everything under the skill's `scripts/` and `assets/`.** No list to keep, but it also counts the run's own scripts (`apply.sh`, `reboot-chain.sh`), which the units never run.
- **`--no-restart` for skills-only deploys.** Rejected: `live` would name a build Processor isn't running, and pruning could later delete the release it does run.
- **Leave the units on the checkout, and close #272.** Declined by the owner.

## Steps

1. **Tests first, the build.** The harness leaves submodules out, so our tests give its world a small vendor repo and a gitlink. Cases: the release holds the skill at the pinned commit, not at the checkout's; a pin that can't be fetched, or a submodule never initialised, refuses the deploy before the switch.
2. **`build_extra`.** Revised in review: it fetches a pin the checkout lacks, and refuses only when it can't. The scripts are not in `REQUIRED_ARTIFACTS`: that would refuse a rollback to a build with an older skill, so `post_verify` says it instead.
3. **`post_verify` says when the installed units need a re-install.** It runs both installers from `live` with `--check` through `sudo -n`, which writes nothing. It also says when a rollback's release has no patching scripts. A note, never a rollback. Today that check is a manual step after each skills bump, and bumps will no longer be when it matters.
4. **The drift check:** `.skills/patching-hosts` joins `RUNTIME_FILES`, and a skills bump counts by the files the units run. Tests: a bump that changes one counts, one that doesn't is `none that runs`, one that can't be read counts, GitHub refusing the second repo is silent, and the walk asks for each commit's tree once.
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

- `report.sh --print` from the release exits 0 and names the skill's commit.

**Not checked:** either installer as root on `/srv/processor`.

## Open questions / risks

1. **More requests to GitHub:** 2 more an hour while live is behind a skills bump, and 20 in all at worst, of the 60 an hour shared with the deploy.
2. **Between a knob merge and its deploy there are two knobs.** The operator plans from `main`'s, and the units read the old one. The drift alert bounds that at 8 hours. #199 removed this on purpose, so it is a step back.
3. **A rollback to a release built before this breaks both units** until the next deploy. The patch-due monitor's grace (90 min) reports that, and `post_verify` says it at once.
4. **A skills bump that changes how runs are recorded** can still wait up to 8 hours. Deploy it before the next patch window: the run uses the checkout's scripts, and the check would still be reading with the older ones. That goes in the runbook, and nothing enforces it.
