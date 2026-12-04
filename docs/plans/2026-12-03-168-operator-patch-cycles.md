---
title: Join the cohort operator's Tuesday patch cycles (#168)
date: 2026-12-03
status: approved by the operator 2026-12-03. Brief: #168's body and its pre-flight (comment 7391756987, epic #84); corrections on the issue (comment 7391973115)
---

# Join the operator's patch cycles

## Problem

The cohort's operator patches every host on Tuesday, one at a time, from an executor that connects over Tailscale SSH. It plans a host only when three things hold: the host's posture is `scheduled`, its newest inventory reading is under 36 hours old, and it's on the operator's host list. co-processor fails all three: its posture is `automatic` (#113), it sends no reading, and Tailscale SSH is off. Once it joins, the patch-due check would page every Tuesday, since the operator records its runs elsewhere.

The order matters more than the edits. A wrong order leaves the host with no patching lane for a week, or pages the owner.

## Approach

Two PRs and two deploys, as the pre-flight suggests. Each PR is built and reviewed before its host steps, and every `sudo` step waits for the owner's approval in the session.

**PR A, the daily report** (`168-daily-report`). It adds the knob's `report` line and the report's docs. It changes nothing about how the host is patched, so it can land at once.

**PR B, the switch** (`168-posture-scheduled`). It moves the posture to `scheduled` and the window to `Tue 14:00-23:59`, removes the apt files of #113, turns the patch-due check off, and records Tailscale SSH. It is built and reviewed early, and lands only when the gate below holds.

**The gate for B.** All four, or 2026-12-08 runs as today (05:00Z, attended, patch-due check on):
1. the first report answers `sent: 201`;
2. `patching-hosts-report.timer` is enabled;
3. the operator confirms co-processor is on its host list;
4. Status confirms `co-processor-patching` is paused.

## Tradeoffs / alternatives

- **One PR for everything** — rejected: the report can prove itself days before the posture may move, and the knob is a runtime path, so one PR would hold the report behind the gate.
- **Keep the apt files and drop-ins in `deploy/`, unused** — rejected: `deploy.sh` would journal "not installed" for each on every deploy, and their tests would guard nothing. Git history is the way back, and PATCHING.md names the commit.
- **Delete the patch-due check** (`src/processor/patching.py`, both units) — rejected, on the pre-flight's advice: the operator may post the record line here later, and then the check resumes with one `enable`. The cost is one guard in `deploy.sh` (step B3).
- **`RunSSH` documented but untested** — rejected: `accept-dns` and `auto-update` each have a live test in `tests/test_tailscaled.py`, and a later `tailscale up` without `--ssh` would cut the operator off silently.

## Steps

### PR A: the daily report

- **A1. Red, then the knob.** `tests/test_patching_knob.py` gains a test that the vendored reader returns `report` as `co-processor`, `http://provisioner:9000`, `/etc/patching-hosts/inventory-key`. It fails, then the line and its comment go into the knob's global lines.
- **A2. Docs.** PATCHING.md gains *The daily report*: the units, the key path nobody here reads, that root runs the **main checkout's** `report.sh` daily, and `install-report.sh --check` after every skills bump. SKILLS.md's refresh section points at that check. AGENTS.md doesn't change.
- **A3. Review and ship.** Code review, fixes, the PR's final SHA, then a pause. On approval: merge, then `scripts/deploy.sh` (the knob is a `RUNTIME_FILES` path). Drift reads `ok`.
- **A4. Host steps,** each approved, run from the main checkout with absolute paths:
  1. `sudo tailscale debug netmap | jq .SSHPolicy`, **then** `sudo tailscale set --ssh`, then the read again. Outside the broker's `Mon 23:00–05:00Z`. The policy goes on #168.
  2. `sudo bash …/install-report.sh --host co-processor --config …`, then the same with `--check`.
  3. The owner installs the key and opens the tailnet path. The checks: `getent hosts provisioner`, `sudo test -s /etc/patching-hosts/inventory-key`.
  4. `sudo systemctl start patching-hosts-report.service`, then its journal (no sudo).
  5. `sudo systemctl enable --now patching-hosts-report.timer`.
- **A5. Reply on #168:** the knob's commit, step 2's JSON, step 4's journal lines.

### PR B: the switch

- **B1. Red, then the knob.** `test_the_knob_reads_clean` wants `scheduled`, and `test_the_window_is_the_owners` wants `Tue 14:00-23:59`. Then the knob: both lines, and its comments rewritten (the window block still explains Monday night and the broker). `records CannObserv/processor` stays.
- **B2. The apt files go.** Remove `deploy/apt/apt.conf.d/processor-periodic`, both `processor-window.conf` drop-ins, their three `HOST_CONFIGS` rows (`scripts/deploy.sh`, `tests/test_units.py`) and `tests/test_apt_automatic.py`. A new `tests/test_apt_scheduled.py` holds the node to `scheduled`: both apt timers `masked`, `APT::Periodic::Enable` effective `0`, none of the three files installed. It skips off the node by hostname.
- **B3. The patch-due check, off but kept.** `deploy.sh` never enables a timer in a new `DORMANT_TIMERS` list, which holds `processor-patching.timer`, so a rebuilt host doesn't start it. Red first in `tests/test_deploy.py`.
- **B4. Tailscale SSH on record.** `test_live_node_runs_tailscale_ssh` in `tests/test_tailscaled.py` (`tailscale debug prefs`, no sudo), and NETWORK.md says any later `tailscale up` carries `--ssh`.
- **B5. Docs.** PATCHING.md § Patching and § The patch-due check (off, and the way back for each); AGENTS.md's Patching row, rewritten without growing (5,962 of 6,000); `AGENTS.md:102`; `PROVISIONING.md:153`; DEPLOYMENT.md's two mentions; `patching.py`'s docstring.
- **B6. Review,** fixes, the final SHA, then wait for the gate.
- **B7. Host steps,** each approved, in this order:
  1. Status has confirmed the pause. Then `sudo systemctl disable --now processor-patching.timer`.
  2. Outside 12:00–14:00Z, with both apt services `inactive`: `disable --now` and `mask` both apt timers, remove `processor-periodic` and both installed drop-ins, `daemon-reload`.
  3. `uv run pytest` on co-processor, from B's worktree: green.
- **B8. Ship.** A pause, then merge and `scripts/deploy.sh`. Drift reads `ok`; `install-report.sh --check` exits 0.
- **B9. Reply on #168:** the `is-enabled` line, `read-knob.sh`'s output, the `SSHPolicy`.

## Open questions / risks

- **Where the operator reads the posture, and by when** (the owner's to answer). The daily report carries none. B must be merged before that read for the 12-08 cycle.
- **Whether the tailnet's SSH rules are acceptable** is the owner's call once A4.1 prints them. `exedev` has passwordless sudo, and no sshd runs here, so those rules alone decide who is root.
- **Between B7.2 and B8, `main`'s own suite is red on this host:** its live tests still expect `automatic`. Keep that gap short, and ship nothing else through it.
- **The ask to CannObserv/status** is a cross-repo post: drafted, posted only on the operator's approval.

## Known limits

- **A week with neither lane.** If B lands and the operator doesn't plan the host on 12-08, nothing patches it that week. The fallback is an attended run in this repo's session inside `Tue 14:00-23:59`, recorded here.
- **`-security` waits up to 7 days** where it waited under a day (owner, 2026-12-03, decided).
- **`cadence:off-window` is expected after the switch,** until a run lands in the new window. Traced in `probe.sh`, not measured: a non-root probe can't read the run directories. It gates nothing.
- **Root runs the main checkout's skill daily.** A merged skills bump changes what root runs; `--check` afterwards is the control.

## For the operator's side (Provisioner)

- **A Tailscale SSH session's OOM rank.** tailscaled runs at `-950` here. If a session inherits it, the run's apt ranks below `processor.service` (`-500`). Check `cat /proc/self/oom_score_adj` in the first session.
- **The held `tailscale` step** restarts the daemon that serves the session. `1.106.3` is pending, so the first run meets it.

## For #84

- `co-processor-patching` is paused at Status, not removed. The way back is in PATCHING.md after B.
- #113's record comments stop for operator runs. A session run still posts one.

## Revisions

- **2026-12-04, from the channel with Provisioner's agent.** The operator records each run as an issue, `Patch run record: co-processor, <date>`, not a comment; so the patch-due check's way back needs `patching.py` to read it. The operator reads the knob from `main` at 03:00 Pacific (11:00Z on 12-08): B must be merged by then. Its SSH user is `exedev`. Between runs `SSHPolicy` reads `rules: []`, which is expected: the first run's connect is the check.
- **2026-12-04, owner's decision: tailscale upgraded ahead of B.** An attended run in the one-origin lane, outside the window (1.104.7 → 1.106.4, record on #168), so the first operator run has no `tailscale` step. Provisioner's throwaway VM then showed the step would have survived anyway.
- **B5 grew:** PATCHING.md's NodeSource lines (no daily list refresh now), `.skills/doc-sections`, SocratiCode's manifest description, and the patch-due units' comments.
- **B7.1 is already cleared:** Status paused `co-processor-patching` at 2026-12-04 05:53Z (status#162).
