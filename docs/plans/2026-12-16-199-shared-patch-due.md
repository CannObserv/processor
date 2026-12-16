---
title: Retire processor patching onto patching-hosts' shared patch-due check (#199)
date: 2026-12-16
status: approved by the owner 2026-12-16 (RUNTIME_FILES dropped, renotify 86400 kept; key at the skill's default path, revised below). Brief: #199's body, its pre-flight (comment 7774895649), the review's corrections (comments 7776222645, 7776585425)
---

# The shared patch-due check

## Problem

Nothing notices a missed Tuesday window. `processor patching` (#113) has been off since #168. It counts a run only from a `## Patch run record` comment, and the cohort operator doesn't post one. So the timer is in `DORMANT_TIMERS` and `co-processor-patching` is paused (CannObserv/status#162). The skill now ships a check that reads the host's own run history, whoever ran it (gregoryfoster/skills#625, vendored since `6ac60d5`). Without sudo it already reads `ok`, dated by the operator's 12-15 run (`/var/backups/patching-hosts-20261215T141815Z`). Turning it on before Tue 2026-12-22 14:00Z covers the next window.

## Approach

One PR, `199-patch-due`, then the host steps in due.md's order, each approved in this thread.

- **The knob gets the line** `patch-due 01M6RKA237BX5MMWH0CM4V599E`. It goes in a new `# --- the patch-due check` block after `report`. The key file and the URL are left to default: `/etc/patching-hosts/status-checkin.key` and `http://status:9000/api/v1/monitors`, as measured by `read-knob.sh`.
  - The monitor is reused.
  - **The key is a copy** of the tenant's `/etc/processor/status-checkin.key`, at the skill's default path (owner, 2026-12-16). The disk GC's `/etc/cannobserv/disk-gc/checkin.key` is a copy too. Rotating the tenant key means updating all three copies, and PROVISIONING.md says so.
  - The monitor's templates already fit: the shared check sends `kind`, `host`, `last_run`, `window` and `body`. It has no fault list to change.
- **The PR retires `processor patching`:**
  - **Code:** `src/processor/patching.py`; `PatchingSettings`; the CLI's `patching` command and `_patching`; `drift.github`'s `expect=`, which #113 added for patching alone; `_check_in`'s `patching.Verdict`.
  - **Units:** `deploy/processor-patching.{service,timer}`.
  - **Deploy:** the `DORMANT_TIMERS` mechanism, meaning the array and its two uses in `deploy.sh`. With its only member gone, an empty array would hand `grep -vxF -e` no pattern.
  - **Tests:** `tests/test_patching.py`, and the patching parts of `test_units.py`, `test_deploy.py` (two tests) and `test_patching_knob.py:251`.
- **Docs:**
  - **`docs/PATCHING.md` § The patch-due check is rewritten** for the shared check:
    - the kinds, linking due.md;
    - the monitor and the key (a copy at the default path);
    - the units, installed from the main checkout as § The daily report's are;
    - the rehearsal, with our key path;
    - what a skills bump or knob change needs;
    - how to remove it.
  - **Smaller edits:** `PROVISIONING.md`'s key consumers; `DEPLOYMENT.md:56/78/145`; the knob's *No quiet line* comment; `.skills/doc-sections`; the `.socraticodecontextartifacts.json` description.
  - **No spec amendment:** the spec doesn't mention patching (grep).
- **TDD:** each test change lands red in its own commit, then green.

**Owner decision: does `.skills/patching-hosts` leave `RUNTIME_FILES`?**

- **Recommended: drop it.** Once the module is gone, nothing in a release reads the knob. The shared unit and the report both read the main checkout's copy, and do so live.
- **What dropping it changes:**
  - **Code and docs:** `drift.py`; `test_drift.py`, which gains the converse doc test (the docs name *only* runtime paths); AGENTS.md's deploy rule, which frees a few tokens at 5,996/6,000; `DEPLOYMENT.md:56`; and PATCHING.md's *Two copies of the knob*, which becomes one copy.
  - **What a knob change needs:** no deploy. A `patch-due` key path or a `report … at` change needs a re-install, with `--check` first. Window and other lines apply at the next tick.
- **Keeping it** costs nothing now but guards nothing: a knob-only merge would still demand a deploy and raise drift alerts.

## Tradeoffs / alternatives

- **A new monitor.** Rejected: it needs a Status filing to create, plus a new key or a second tenant key. The old monitor's channels were rehearsed on #113.
- **Keep `processor patching` beside the shared check.** Rejected: due.md says one check per monitor, and nothing could turn ours back on, since the operator posts no record line.
- **Keep `DORMANT_TIMERS` empty, behind a guard.** Rejected: that's a mechanism with no member, and git history holds it if one is ever needed.
- **`renotify` 3600 (due.md) instead of our 86400.** Not proposed. Daily reminders of a standing miss are enough for one weekly window. The Status post only asks for `enabled: true` unless you say otherwise.

## Steps

**PR (worktree `.worktrees/199-patch-due`):**

1. **Red, the knob:** `test_patching_knob.py` asserts that `read-knob.sh` reads `patch_due` as this monitor and the default key `/etc/patching-hosts/status-checkin.key`, with `findings: []`. Green: the knob line, plus the rewritten *No quiet line* comment.
2. **Red, runtime paths** (if dropped): `.skills/patching-hosts` moves to `test_drift`'s does-not-count cases, and the converse doc test is added. Green: `drift.py`, AGENTS.md's deploy rule, `DEPLOYMENT.md:56`.
3. **Red, the retirement:**
   - `test_units`'s installed-unit set excludes `processor-patching.*`;
   - `test_patching_knob:251`'s `WorkingDirectory=` set excludes it too;
   - `main(["patching"])` exits 2, as argparse does for an unknown command.

   Green: delete the module, its settings, CLI, units and `tests/test_patching.py`; drop `expect=` and the `DORMANT_TIMERS` mechanism with its two deploy tests.
4. **Docs:** PATCHING.md, PROVISIONING.md, DEPLOYMENT.md, `.skills/doc-sections`, the manifest. Then run `check-seams.sh` and prune only the acks it flags (`.skills/context-seams-ok`, `context-loss-ok`).
5. **Gate:**
   - `uv run pytest` (full suite, containment `required`), ruff, `scripts/shellcheck.sh`;
   - a `--root` fixture install with the PR's knob;
   - a non-root `--print`, with a `sudo` that exits 1 first on `PATH`, and checked with `journalctl -t sudo`.
6. **Code review** (`reviewing-code-python-fastapi`): fix or record each finding; skipped checks go under **Known limits:**; name the final SHA. **Pause for your go to ship.**

**Host, after the merge, each sudo step approved here, in due.md step 6's order:**

7. **Pull and deploy:** `git pull --ff-only` in `~/processor` and `git submodule update` (a no-op: same skills). Then `scripts/deploy.sh`, since `src/` changed. Its note names the two old units as not in the release.
8. **Key:** `sudo install -m 0600 -o root -g root /etc/processor/status-checkin.key /etc/patching-hosts/status-checkin.key`. It copies file to file, so the key never appears in argv or the terminal.
   **Install:** `sudo bash $S/install-due.sh --host co-processor --config /home/exedev/processor/.skills/patching-hosts`, where `$S` is the main checkout's `skills-vendor/…/patching-hosts/scripts`, run from `/home/exedev/processor`. Expect `key_file_ok: true` and `timer_enabled: "disabled"`.
9. **Read:** `sudo bash $S/patch-due.sh --host co-processor --config … --print` → `ok` (if it reads `missed`, the run comes first).
10. **Start:** `sudo systemctl start patching-hosts-due.service`, then read `checked in ok (ok): HTTP 202` in `journalctl -u patching-hosts-due.service -n 5`.
11. **Status (your approval):** a comment on CannObserv/status#162 asking for `enabled: true`, drafted in this thread. Wait for Status's confirmation.
12. **Timer:** `sudo systemctl enable --now patching-hosts-due.timer`. Read the next `:00:30` tick.
13. **Rehearsal:** due.md step 7 as written, with the absolute `--config`. Expect `checked in alert (test): HTTP 202`. You confirm the email and Slack notices; the next hourly `ok` clears it.
14. **Old units:** `sudo rm /etc/systemd/system/processor-patching.{service,timer}` and `sudo systemctl daemon-reload` (the timer is already disabled). Check that `systemctl list-unit-files 'processor-patching*'` is empty.
15. **Record:** the host steps on #199. Tue 12-22: `due` from 14:00Z, then `ok` after the operator's run.

## Open questions / risks

- **Your call:** drop `.skills/patching-hosts` from `RUNTIME_FILES` (recommended), or keep it.
- **Your call:** `renotify`, 86400 kept (recommended) or 3600.
- **Root runs the main checkout's script,** as the report already does: `exedev` has sudo, so no new privilege. An edit under `skills-vendor/` there becomes code root runs hourly, and a skills bump changes it in place. That's why `install-due.sh --check` follows a `git submodule update`.
- **A disabled monitor still pages on an alert.** Step 9 reads `ok` before step 10 sends anything. The rehearsal (step 13) is a deliberate page.
- **If Status is slow to answer step 11,** the `ok` check-ins can't page. The timer waits for the confirmation, and 12-22 is the deadline.
