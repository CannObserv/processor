# Patching

Keeping `co-processor`'s packages current: the posture, the cohort operator's runs on Tuesday and Friday and the attended fallback, the patch-due check, the daily report, and Node.js from NodeSource (agent tooling only). Deploying and operating: [DEPLOYMENT.md](DEPLOYMENT.md).

## At a glance

| Thing | Value |
|---|---|
| Patching | `scheduled` (knob `.skills/patching-hosts`, #168): two runs a week, `Tue` and `Fri 14:00–23:59` UTC, each taking everything, by the cohort operator over Tailscale SSH on a plan the owner approves; an attended run here is the fallback. The apt timers are masked. Never a bare `apt-get upgrade`. [§ below](#patching) (#77, #113). A daily report to the inventory service ([§ The daily report](#the-daily-report)), and an hourly patch-due check to Status ([§ The patch-due check](#the-patch-due-check)) |
| Node.js | 24 LTS from NodeSource apt, agent tooling only (mayfly, SocratiCode): `deploy/nodesource.sh install\|check`, [§ below](#nodejs-agent-tooling-only) |

## Patching

Posture **`scheduled`** since #168 (operator, 2026-12-03; `automatic` from #113, 2026-11-05; `scheduled` from #77), under gregoryfoster/skills `patching-hosts` ([skills/patching-hosts](../skills/patching-hosts/SKILL.md)), read from the knob [.skills/patching-hosts](../.skills/patching-hosts). One lane, in two windows a week, Tuesday and Friday (#216), on `cadence weekly`:

- **The cohort operator runs it,** in **`Tue` and `Fri 14:00–23:59` UTC**, the same cycle each day (Friday from 2026-12-25). It launches at 12:00Z, reads the knob from `main`'s HEAD, plans the host only on a reading under 36 h old ([§ The daily report](#the-daily-report)), and runs the skill's steps over Tailscale SSH as `exedev` ([NETWORK.md § Tailscale SSH](NETWORK.md#tailscale-ssh)), each held to a plan the owner approves on exe.dev. It takes `-security`, `-updates` and the followed origins (`--lane maintenance`), the held steps, and any reboot or restart due. A `-security` fix waits up to 4 days (owner, 2026-12-17; 7 with Tuesday alone). That is the operator's plan, and nothing monitors it: a window is due only if it opens more than 6 days after the last run, so after a run the other day's window isn't, and the patch-due check alerts only after a week with no run ([§ The patch-due check](#the-patch-due-check)). Both windows are clear of the broker's (`Mon 23:00–05:00`, CannObserv/broker#67): both VMs hold the bus link, so the hosts never patch at once.
- **The fallback is an attended run** in this repo's session, the steps below, inside the window: when the operator doesn't plan the host, or its record says it stopped. A failed first contact is known by about 14:05Z.

**Nothing patches between runs.** The apt timers are masked and `APT::Periodic::Enable` reads the image's `0` (`docker-disable-periodic-update`); `tests/test_apt_scheduled.py` holds both on the node. **Never a bare `apt-get upgrade`:** it takes every origin. The skill's [run.md](../skills/patching-hosts/references/run.md) is the procedure; this section is what is particular to this host. **Back to `automatic`:** #113's three files, their test and their install are as they stood in `11ca178^`, the parent of #168's removal. Restore them, keep both timers' ranges clear of every window (`apply.sh` refuses a step that meets `apt-daily-upgrade.timer`'s), unmask and enable the timers, set the knob, and remove the patch-due check (§ below): it is for a `scheduled` host, and alerts `knob` under any other posture.

| Knob line | Why |
|---|---|
| `posture scheduled`, `cadence weekly` | A run in each window takes everything; nothing runs between. `weekly` stays: the windows are alternatives (§ above) |
| `service processor.service` | The reboot chain stops it. `--post-boot` checks its first start and `NRestarts` |
| `inflight pgrep … processor\._child` | An extraction in progress. The chain checks it again before it stops anything |
| `health` ×2 | The unit is active, and nothing at `-p warning` in 6 min ([§ Operate → Logs](DEPLOYMENT.md#operate); valid since #76) |
| `origin deb.nodesource.com follow` | Node, agent tooling ([§ Patching Node](#patching-node)) |
| `origin pkgs.tailscale.com follow`, `hold tailscale tailscale` | Its postinst restarts tailscaled, the only path to the broker and the operator's, so it is a held step approved on its own. The operator's step survives the restart ([NETWORK.md § Tailscale SSH](NETWORK.md#tailscale-ssh)) |
| `report co-processor …` | The daily reading the operator plans on ([§ The daily report](#the-daily-report)) |
| `patch-due 01M6RKA237BX5MMWH0CM4V599E` | A missed window pages ([§ The patch-due check](#the-patch-due-check)) |
| `owner /srv/processor/live self` | The release has no git origin; its `uv.lock` is this repo's ([§ The lock audit](DEPENDENCIES.md#the-lock-audit)) |
| no `datastore` | The scratch `valkey-server` (Valkey 7.2 since #54) holds test data only. It stays the skill's default `redis` held step, which takes `valkey-server` and `valkey-tools`, because its postinst restarts it |
| no `quiet` | `processor-drift.timer` ticks drift (`OnUnitActiveSec=1h`), and liveness runs inside the service |

**Host files** (compared after each deploy, installed by hand):

| Tracked | Installed | Why |
|---|---|---|
| [deploy/needrestart.conf.d/processor.conf](../deploy/needrestart.conf.d/processor.conf) | `/etc/needrestart/conf.d/` | `$nrconf{restart} = 'l'`: apt's hook lists restarts and performs none. With it unset, Ubuntu mode restarts `processor` by itself after a libssl update (its `python3.12` maps the library). `tailscaled` is static Go and maps none; only its own postinst restarts it, in the held `tailscale` step. `NEEDRESTART_MODE=l` is now a backup, not the guard |
| [deploy/apt/tailscale.pref](../deploy/apt/tailscale.pref) | `/etc/apt/preferences.d/` | Scopes the followed origin to `tailscale` and its keyring (policy.md) |

Install once, **before any apt run**, from the deploy checkout's root, after `git pull --ff-only` (until then it lags `origin/main` and has neither file):

```bash
sudo install -m 644 deploy/needrestart.conf.d/processor.conf /etc/needrestart/conf.d/processor.conf
sudo needrestart -m u -b -r l    # "Disabling Ubuntu mode, explicit restart mode configured"; never without -r l
sudo install -m 644 deploy/apt/tailscale.pref /etc/apt/preferences.d/tailscale.pref
sudo tailscale set --auto-update=false   # the tailnet's switch is off (broker#67); this is the node's own
sudo systemctl disable --now apt-daily.timer apt-daily-upgrade.timer && sudo systemctl mask apt-daily.timer apt-daily-upgrade.timer   # posture scheduled
uv run pytest tests/test_needrestart.py tests/test_tailscaled.py tests/test_apt_scheduled.py   # on the node, the installed and live tests run and pass
```

**The probe escalates by itself.** `probe.sh` runs its root readings through `sudo -n` whenever that works, without asking. So every run, including `--dry-run-into` and `--post-boot`, is a sudo step and needs the owner's approval. For a non-root read, put a `sudo` that exits 1 first on `PATH`; the root readings then land in its `not_read`.

**This host's run** (each sudo step approved in this repo's session; `<run>` = `/var/backups/patching-hosts-<UTC>`). Run the scripts under `skills/patching-hosts/scripts/` from the deploy checkout's root, pulled: each defaults its knob to `.skills/patching-hosts` at `git rev-parse --show-toplevel`, or else the working directory, and with no knob found it falls back to `automatic`, report-only.

1. No `apt-get update` by hand: with the timers masked nothing refreshes the lists, so the dry run fetches its own into `<dir>`.
2. `probe.sh --lane maintenance --refresh-into <dir> --dry-run-into <dir>`, in the background: 0 findings expected. Read the `valkey-server` candidate; it must be a `7.2` build, the broker's line (#54). Expect the probe to read the scratch server as engine `valkey`, in use, not `dormant` (the skill's `references/datastores.md`; first checked on this host at the 2026-12-01 run).
3. The needrestart proof, as above.
4. `apply.sh --approve --step bulk --lane maintenance --dry-run <dir>`, in the background, within 24 h of the dry run. It restarts nothing. With no data store there is no recovery point: `recovery-point.sh` refuses ("nothing to dump"), and the bulk records the before-versions, the rollback path, in the `<run>` it creates and prints.
5. Held steps, each approved, each `apply.sh --approve --step <name> --run <run>`:
   - `redis`: the scratch server restarts;
   - `tailscale`, if pending: a 2.3 s tailnet blip, sockets survive ([§ Tailnet flaps](NETWORK.md#tailnet-flaps), "A tailscaled restart here").
6. The reboot and restart decision, from the host, never from this run's set: a package may have landed since the last run (a deploy's, an out-of-cycle origin run's, or #113's daily `-security`). `sudo needrestart -b -r l` and `sudo grep -c '(deleted)' /proc/1/maps`. The kernel never decides one on exe.dev. Expect a reboot when `systemd` or `libsystemd0` is in the set: after those families, needrestart listed dbus and logind on co-broker and co-status, and PID 1 mapped deleted files.
7. The reboot: `reboot-chain.sh --run <run>` prints the chain; `--approve` launches it. It stops `processor` (up to `TimeoutStopSec=240`), then reboots in-guest. **Never `exe.dev restart`**: that is a hard reset (#83).
8. After it: `probe.sh --post-boot --run <run>`, NETWORK.md § Tailscale DNS → *Check after a reboot*, `NRestarts=0`, and drift and liveness `ok` in Status. The disk sensor's first tick after boot logs `checked in ok (ok): HTTP 202` within 10 min ([§ Disk GC](MONITORING.md#disk-gc)). Read `journalctl -u processor -p warning --since <window start>` raw (systemd's own lines, such as a failed stop) and through `-o cat | jq -cR 'fromjson? | …'`. A crash is `PRIORITY=6`, so check `NRestarts` too.
9. The after-probe, last, after the reboot or the no-reboot restart below: `probe.sh --refresh-into <dir>`. It is what's left pending, by class, for the record, and the only step that audits the live `uv.lock` (`pending.language`). The dry run and `--post-boot` never ask OSV ([§ The lock audit](DEPENDENCIES.md#the-lock-audit)).

**With no reboot,** restart the service anyway when needrestart lists it, or after a libssl update by either lane: `/usr/bin/python3.12`'s `_ssl` links the system `libssl.so.3`, so the old library stays mapped until a restart. `sudo grep -c 'libssl.so.3 (deleted)' /proc/$(systemctl show -p MainPID --value processor)/maps` must read 0 afterwards.

**Liveness's grace** is 900 s. The heartbeat ticks as soon as the service starts, so the silence is at most the time since the last tick (300 s), plus the stop (240 s), plus the boot. That stays inside the grace, so Status needs a warning only if a step stalls.

**Deploys don't wait for a window** (operator, 2026-10-26, #77). The skill's policy.md says a deploy that restarts a declared `service` takes one (gregoryfoster/skills#366). Here `scripts/deploy.sh` runs after each merge, as before: it restarts `processor` alone, verifies the new build and switches back on failure ([§ Deploy a change](DEPLOYMENT.md#deploy-a-change-scriptsdeploysh)). A merge that lands during a run is deployed after its post-boot checks, so a flap stays attributable.

**The record** is a comment on the day's issue here (`records CannObserv/processor`), `Patch day <date>: co-processor`, from Fri 2026-12-25's run (#234). Earlier records are issues of their own, `Patch run record: co-processor, <date>`.
- **The operator opens the issue** the day before (Mon, Thu), after 12:00Z, with the owner's token: window, lane, knob commit, pending counts by class. A day with nothing due here gets none.
- **Before the launch** (12:00Z on the day), which plans again: the 11:40Z report has landed, and any knob change is on `main`. Questions go on the issue.
- **Each run's record is a comment there,** a same-day re-plan's included, first line `## Patch run record: co-processor`. A run with no issue gets one with its record.
- **An attended run** posts there too, with the same first line, and says why the operator's didn't run. With no issue that day, it opens its own.
- **Leave closing it to the operator:** at the launch if this host is left out, with the reason; else once the window has closed and the day's runs have ended. A closed one still takes a record.
- **Never quote the operator's hidden HTML-comment markers:** it finds its own posts by them.

The record's contents are the skill's [reboot-and-record.md](../skills/patching-hosts/references/reboot-and-record.md) §7. What each run leaves pending, by class, comes from step 9 and includes:
- **Ubuntu Pro / ESM:** Pro isn't attached, and 25 esm-apps updates were visible on 2026-10-26.
- **Language:** `/srv/processor/live/uv.lock`, its OSV advisory count, owner `self`. That §7 asks for the owning repo's update mechanism; here that is `audit.yml`, report-only ([§ The lock audit](DEPENDENCIES.md#the-lock-audit)). Dependabot's version updates cover Actions only, never `uv.lock`, and its security updates, resolving through the co-pypi index since #121, are landed by hand ([§ CI pins and Dependabot](DEPENDENCIES.md#ci-pins-and-dependabot)). A count above 0 goes to that section's "Where a finding goes" and is linked from the record. A tree listed as not audited, or the class in `not_read`, is recorded as no read, never as 0.

### The patching units

Root runs the patch-due check and the daily report **from the release** (#272). `ExecStart=` names each script and the knob through `/srv/processor/live`, so a deploy moves them all together. `build_extra` in `scripts/deploy_hooks.sh` adds the skill to each release, at the commit it pins, fetching that commit if the checkout lacks it. The unit files in `/etc/systemd/system` are the skill's installers', not `deploy/`'s:

```bash
S=/srv/processor/live/skills-vendor/gregoryfoster-skills/skills/patching-hosts/scripts
K=/srv/processor/live/.skills/patching-hosts
sudo bash $S/install-due.sh --host co-processor --scripts-dir $S --config $K      # [--check]: writes nothing, exits 1 on a difference
sudo bash $S/install-report.sh --host co-processor --scripts-dir $S --config $K
```

- **When to re-install:** when a deploy says so. Each one ends with both `--check`s, and journals `patching-hosts-<name> is not as <build>'s …` when a template, a key path or the report's time changed.
- **A knob edit or a skills bump reaches the units only by a deploy.** The drift check alerts 8 h after a knob merge, or after a bump that changes a file they run (`UNIT_FILES` in `src/processor/drift.py`). Until the deploy the operator plans from `main`'s knob and the units read `live`'s. **Deploy before the next window** when a change moves a window, or how runs are recorded.
- **A release built before #272 has no scripts,** and an older skill may lack one. After a rollback to such a build the units fail until the next deploy, and the deploy says so. An installer from before 2026-12-27 has no `--scripts-dir`: the deploy then says the unit `cannot be checked`, and the unit runs on.
- **Removing a unit** (below) also takes its name out of `post_verify`.
- **Back to the checkout:** run its own copy of each installer, without `--scripts-dir`, with `--config /home/exedev/processor/.skills/patching-hosts`. Every deploy then says the units differ.

### The patch-due check

**patching-hosts' own** (#199, gregoryfoster/skills#625; the skill's [due.md](../skills/patching-hosts/references/due.md) is the procedure). `patching-hosts-due.service`, hourly at `:00:30` as root, reads the cadence from the host's own run history (`probe.sh --cadence-only`: the knob, the `/var/backups/patching-hosts-*` run directories and the markers; no apt), so a run counts whoever ran it, the operator included. It checks in to Status's `co-processor-patching` (`01M6RKA237BX5MMWH0CM4V599E`, tenant `co-processor`, status#95; interval 3600, grace 5400, renotify 86400) and never starts a run. It replaced `processor patching` (#113), which counted only a record comment, and was off from #168.

| Kind | Status | When |
|---|---|---|
| `ok` | ok | within the weekly cadence; a quiet week; or a freeze the owner declared (`exception cadence:overdue`) |
| `due` | ok | the window is open and a run is due in it: the last is more than a cadence period before it opened. No alert, by the operator's call (skills#625) |
| `missed` | alert | the window closed with no run since, and something is owed |
| `no-run` | alert | no run on record at all, and something is owed |
| `unreadable` | alert | a reading failed or couldn't be taken; the next hour reads again |
| `knob` | alert | the posture isn't `scheduled`, or no weekday window says when a run is due |
| `test` | alert | `--test-alert`, by hand |

- **A closed window with nothing on record** takes one full reading (the lists refreshed into a temp dir, about 12 s). A quiet week writes the report's quiet marker and reads `ok`; anything owed reads `missed` from 00:00:30Z the day after the due window closes: Wed after a Tuesday, Sat after a Friday. A window that opens within 6 days of a run is never due, so never `missed`. Each window is read once (`/var/lib/patching-hosts-due/settled`).
- **The knob line** is `patch-due 01M6RKA237BX5MMWH0CM4V599E`: the key file and the URL are the skill's defaults.
- **The key** is `/etc/patching-hosts/status-checkin.key`, root's, `0600`: a copy of the tenant's `/etc/processor/status-checkin.key` ([PROVISIONING.md § `/etc/processor/`](PROVISIONING.md#etcprocessor)), installed by the owner. The unit loads it by `LoadCredential=`; nothing here reads it, and `install-due.sh` prints `key_file_ok`.
- **The unit** is installed, and re-installed, as [§ The patching units](#the-patching-units) says.
- **A disabled monitor still pages on an alert** (status#95: `enabled: false` stops only its `missing` sweep), so `--print` reads `ok` before the first check-in. An `ok` after an alert sends Status's own `cleared` notice.

```bash
# S and K: § The patching units
sudo install -m 0600 -o root -g root /etc/processor/status-checkin.key /etc/patching-hosts/status-checkin.key   # once: file to file
sudo bash $S/patch-due.sh --host co-processor --config $K --print      # sends nothing
sudo systemctl start patching-hosts-due.service                        # blocks; the journal: checked in ok (…): HTTP 202
sudo systemctl enable --now patching-hosts-due.timer                   # once Status has enabled the monitor
```

The rehearsal is a real page, cleared by the next hourly `ok`: `checked in alert (test): HTTP 202`, then the notices.

```bash
sudo systemd-run --wait --collect --pipe -u patching-hosts-due-rehearsal \
  -p LoadCredential=status-checkin-key:/etc/patching-hosts/status-checkin.key \
  /bin/bash $S/patch-due.sh --host co-processor --config $K --test-alert
```

Read a run with `journalctl -u patching-hosts-due.service -n 5 -o cat`. Without root, `--print` reads the same cadence (the run directories' names are world-readable), but it escalates through the probe as the run's probes do: put a `sudo` that exits 1 first on `PATH` (§ Patching). **To remove it:** `disable --now` the timer, remove both unit files, `daemon-reload`, and drop the knob line.

### The daily report

The operator plans a host only on an inventory reading under 36 h old (#168). The knob's `report` line names the VM, the service and the key file; the skill's [report.md](../skills/patching-hosts/references/report.md) is the procedure. Here:

- **The unit** is a root `oneshot`, installed as [§ The patching units](#the-patching-units) says. The timer fires at the knob's `at 11:40` UTC, plus a fixed offset under 5 min (#181): 20 min before the operator's 12:00Z launch.
- **The key** is root's, `0600`, installed by the owner. Nothing here creates, reads or prints it: `sudo test -s /etc/patching-hosts/inventory-key` is the one check.

```bash
sudo systemctl start patching-hosts-report.service   # blocks; exit 0 is a 201 (or 200, the same bytes)
journalctl -u patching-hosts-report.service -n 20 --no-pager
sudo systemctl enable --now patching-hosts-report.timer
```

A failed start exits 1; report.md's code is the unit's `ExecMainStatus` (`systemctl show -p ExecMainStatus patching-hosts-report.service`): 2 is no key or a malformed one, 3 a 4xx, 4 a 5xx or transport error after one retry. **To remove it:** `disable --now` the timer, remove both unit files, `daemon-reload`, and drop the knob line.

## Node.js (agent tooling only)

Node 24 LTS from NodeSource's apt repo, for `using-mayfly-chat` and SocratiCode (`npx`). The `processor` unit never runs it. The cohort survey and the reasons for NodeSource and for 24 are in #6.

```bash
sudo bash deploy/nodesource.sh install   # key, source, pin, nodejs; ends with check
bash deploy/nodesource.sh check          # exit 0 in sync (a pending update is a note, not drift); 3, naming each drift
```

| Installed | From | Why |
|---|---|---|
| `/etc/apt/keyrings/nodesource.gpg` | `https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key`, refused unless its fingerprint is `6F71 F525 2828 41EE DAF8 51B4 2F59 B5F9 9B1B E0B4` | `Signed-By:` binds the key to this one source |
| `/etc/apt/sources.list.d/nodesource.sources` | [deploy/apt/nodesource.sources](../deploy/apt/nodesource.sources) | `node_24.x`: the major line is pinned |
| `/etc/apt/preferences.d/nodesource.pref` | [deploy/apt/nodesource.pref](../deploy/apt/nodesource.pref) | `nodejs` from NodeSource at 600: above universe's 18 (500), never a downgrade. Everything else the host serves (`nsolid`) at 100, so the lane's `site=` takes only Node |

`node` is the package's `/usr/bin/node`, so it is on every PATH: hooks, systemd user units, VS Code sessions. Installed 2026-09-30: 24.21.0, with npm 11.19.0 bundled (no Ubuntu `npm`); nothing restarted.

**SocratiCode** (#5) runs as `exedev`, pinned to `socraticode@1.16.0` with a capped pre-install under `~/.socraticode/pin`, against co-index's shared store; it never touches the release, and the service can't read `exedev`'s home (`ProtectHome=yes`). They share 7.7 GiB with no swap, and `processor.service` carries no `MemoryLow=`: inert on this host, and the unit's `OOMScoreAdjust=-500` is the protection that counts. Pin, link stubs, memory reasoning: [docs/SOCRATICODE.md](SOCRATICODE.md#repo-specific-notes).

### Patching Node

Nothing updates Node between runs ([§ Patching](#patching)). NodeSource ships security fixes in its own repo, never `noble-security`, so its policy is **follow**: `nodejs` rides the weekly maintenance lane. Never a bare `apt-get upgrade`.

**Select it by host, not by origin.** NodeSource's Release file says `Origin: . nodistro`, aptly's default, which every aptly-published `nodistro` repo shares. So the knob names the site, `origin deb.nodesource.com follow` (a value holding a dot is read as a site: the skill's knob.md), and the lane's `APT_CONFIG` takes:

```
Unattended-Upgrade::Origins-Pattern {
  "origin=Ubuntu,archive=${distro_codename}-updates";
  "site=deb.nodesource.com";
};
```

Proven 2026-09-30, with `nodejs` stepped back to 24.20.0: `unattended-upgrade --dry-run` selected it under `site=deb.nodesource.com` and not under the stock security-lane config. `origin=. nodistro` also selects it, but can't tell NodeSource from any other aptly repo. The skill's policy.md cites `nodesource.pref` as its example of scoping a followed origin (gregoryfoster/skills#344).

**An out-of-cycle fix** (a Node security release): `sudo bash deploy/nodesource.sh install`. It refreshes the package lists first, which nothing does between runs, so a bare `apt-get install nodejs` can answer "already the newest version" while the release sits unfetched. It then takes the newest `nodejs` candidate, at adj 0 with needrestart listing only, and ends with `check`. `check` alone reads the lists as of the last update.

### Moving the major line

In one commit, edit `node_<N>.x` in `deploy/apt/nodesource.sources`, `EXPECTED_MAJOR` in `tests/test_nodesource.py`, this section's "Node <N> LTS" and table row, and AGENTS.md's Node.js row; the test fails until all of them agree. Then `sudo bash deploy/nodesource.sh install`. Read `init-socraticode`'s preflight first: Node 26 crashes SocratiCode older than 1.13.

### Removing it

```bash
sudo apt-get purge nodejs
sudo rm /etc/apt/keyrings/nodesource.gpg /etc/apt/sources.list.d/nodesource.sources /etc/apt/preferences.d/nodesource.pref
sudo apt-get update
```
