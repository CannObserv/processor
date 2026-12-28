# Agent Skills

Vendored by [`managing-skills`](../skills/managing-skills/SKILL.md): one git submodule per upstream, one symlink per skill. [agentskills.io](https://agentskills.io) layout. Adopted in #3; broker#15 is the cohort precedent.

## Layout

| Path | What it is |
|---|---|
| `skills-vendor/gregoryfoster-skills/` | Submodule of [gregoryfoster/skills](https://github.com/gregoryfoster/skills). Read-only: change upstream, bump the pointer |
| `skills-vendor/obra-superpowers/` | Submodule of [obra/superpowers](https://github.com/obra/superpowers). Same rule |
| `skills/<name>` | agentskills.io discovery: a symlink `../skills-vendor/<owner>-<repo>/skills/<name>`, or a committed override |
| `.claude/skills/<name>` | Claude Code discovery: always `../../skills/<name>`, so an override shadows the vendor copy in both systems |
| `.skills/doctor.sh` | A real file, not a symlink (it would dangle exactly when needed). Re-links dangling vendor symlinks by initialising the submodules; `reviewing-*` / `shipping-*` run it as preflight |
| `.skills/merge_mode`, `deploy_command`, `doc-sensitive-paths`, `doc-sections`, `gate-stamp-inputs`, `attest-local-gate` | `shipping-work`'s knobs (#115, #147): [§ Shipping](#shipping-shipping-work). [tests/test_shipping_knobs.py](../tests/test_shipping_knobs.py) reads `merge_mode`, `deploy_command` and `attest-local-gate` through the skill's own readers |
| `.claude/hooks/gh-env.sh` | `using-github-cli`'s hook, a vendor symlink (#182): each Bash call reads `GH_TOKEN` from the primary checkout's `.env`, as data, so the value is never on a command line ([gregoryfoster/skills#748](https://github.com/gregoryfoster/skills/issues/748)). Read other tokens per call with the skill's `env-value.sh`, never by sourcing `.env`. The refresh hook finds its own: [§ Refresh](#refresh). Our replica (#115) wrote the value and is retired |
| `.claude/hooks/context-budget-guard.sh`, `.github/workflows/context-cadence.yml`, `.gitattributes`, `.skills/context-*` | `curating-context`'s write guard, weekly measurement and ledger (#126): [§ Context budget](#context-budget) |
| `.skills/worktree_venv` | `none`: each worktree provisions its own `.venv` (`using-git-worktrees` → *Venv linking*). Set when this checkout was the unit's `WorkingDirectory=`; since #2 the unit runs a release, and the knob stays only so worktrees never share the checkout's venv |

Every vendor symlink dangles until the submodules are initialised: a clone without `--recurse-submodules`, a fresh `git worktree add`. Run `bash .skills/doctor.sh`. Adding a skill means both entries. [tests/test_skills.py](../tests/test_skills.py) pins the chain, the override frontmatter and both hook halves.

Ruff `extend-exclude`s `skills-vendor/`: upstream's Python fails our lint, and the refresh hook moves it unreviewed. Pytest's `testpaths` never reaches it.

## Refresh

A `SessionStart` hook refreshes `skills-vendor/` at most once per UTC day, **on `main` only**. Since #115 `.skills/merge_mode` is `pr`, and the hook reads it ([gregoryfoster/skills#560](https://github.com/gregoryfoster/skills/issues/560)), so it **never pushes to `main`**. It builds the bump (`skills-vendor/` and `.skills/doctor.sh`) in a private index, pushes it to `skills/submodule-refresh`, and opens or updates one PR with `gh`. That PR merges like any other ([§ Merging under `pr`](#merging-under-pr)). Local `main` never moves, and the content is put back on `main`'s pointer. A refusal (no `gh`, `gh` unauthenticated, a rejected push) is reported once and spends the day. It never pulls, never force-pushes, never blocks a session. Log: `.git/skills-update.log`.

**Its token.** The hook finds `gh`'s token itself ([gregoryfoster/skills#576](https://github.com/gregoryfoster/skills/issues/576), fixed in `38f378dc`): `GH_TOKEN` in its environment, else `GH_TOKEN` in the primary checkout's `.env` (parsed as data, never sourced), else `gh`'s stored login. A token from the `.env` goes to its `gh` calls and the https remote's git calls only, never into its environment, so the bumped pointer's own `install-doctor.sh` never sees it. SessionStart hooks run in parallel, so `gh-env.sh`'s export never reaches it either. Its registration is the canonical command, with no token ([tests/test_skills.py](../tests/test_skills.py)); #115's prefix (`GH_TOKEN="${GH_TOKEN:-$(bash scripts/env-value.sh GH_TOKEN)}"`) bridged the old hook and is retired: don't put it back. Each run that reaches the PR path logs `pr: gh's token comes from <primary checkout>/.env; --repo github.com/CannObserv/processor`. If `.skills/doctor.sh` prints `the refresh hook may have no token` at session start, the `.env` and `gh`'s login both came up empty. There is no stored `gh` login and no second copy of the token, as #334 decides.

**Its remote.** The hook passes `gh --repo <host>/<owner>/<repo>`, built from the configured `remote.origin.url`; an SSH host goes through `ssh -G` to its `HostName` (#576), so the deploy-key alias `github-processor` gives `--repo github.com/CannObserv/processor`, with or without a user part. This checkout's origin stays `github-processor:CannObserv/processor.git`, without the user (operator, 2026-11-05 and 2026-11-06, #115). The old hook needed that, and nothing depends on it now: `~/.ssh/config`'s `Host github-processor` sets `User git`, so git still pushes over the deploy key. A `set-url` back to `git@github-processor:…` would also work, but no real run has used that form. Check with `git config --get remote.origin.url`.

Two artifacts, and only the second makes it run: the `.claude/hooks/skills-submodule-update.sh` symlink and its entry in `.claude/settings.json`. The symlink alone looks installed and refreshes nothing (gregoryfoster/skills#167).

| To | Run |
|---|---|
| Check both halves | `bash skills/managing-skills/scripts/install-refresh.sh --check` |
| Remove both | `bash skills/managing-skills/scripts/install-refresh.sh --uninstall` |
| Refresh by hand | on a branch in a worktree, landed as a PR (`merge_mode pr`): `git submodule update --init --remote --merge -- skills-vendor/` (`--init` is load-bearing: without it an unregistered submodule is skipped with exit 0) |
| Hold one submodule | a `<submodule-path> <commit-ish>` line in `.skills/skills-pin`; never suspend the hook |
| After a bump merges | in this checkout, `git submodule update -- skills-vendor/gregoryfoster-skills`: the pull leaves it behind, and root's daily report and hourly patch-due check and `gh-env.sh`'s per-call reader run this copy (a link the bump adds dangles until then: no `GH_TOKEN`). Then each install's `--check` ([PATCHING.md § The daily report](PATCHING.md#the-daily-report), [§ The patch-due check](PATCHING.md#the-patch-due-check)), and the installed copies', below |

The first session in a fresh clone or worktree fails each vendored hook with exit 127 (hooks run in parallel; nothing inits the submodule first). `bash .skills/doctor.sh` once fixes it.

**The co-pypi set** (#202). `scripts/co-pypi.sh`, `co_pypi_token.py`, `co_pypi_wheels.py` and `co_pypi_closure_diff.py` are `deploying-releases`' copies, under a version and sha256 marker. Never edit one: raise it on gregoryfoster/skills. `S=skills-vendor/gregoryfoster-skills/skills/deploying-releases/scripts/install.sh`; `bash $S --co-pypi --check` reads `current`, or `drift` after a bump that moves the set. Then `bash $S --co-pypi` on a branch, as its own PR. It never overwrites the set's three tests (`tests/test_co_pypi*.py`): `--check` names one that lags.

**The deploy core and its harness** (#273): `scripts/deploy.sh` and `tests/deploy/deploy_harness.py`, the same way, with `bash $S --check` and `bash $S --harness --check`. A core update is a production change: review its diff, and deploy it.

## Selection

**gregoryfoster-skills (16):** `auditing-ci-cost` (CI since #12), `coordinating-epics` (#24 since #52), `curating-context`, `enforcing-architecture` (`reviewing-architecture` delegates to it), `init-socraticode`, `maintaining-host-disk` (the host's disk GC and headroom sensor since #82: [MONITORING.md § Disk GC](MONITORING.md#disk-gc)), `managing-skills`, `orchestrating-issue-backlog`, `patching-hosts` (the host's patch posture since #77: `.skills/patching-hosts`, [PATCHING.md § Patching](PATCHING.md#patching)), `reviewing-architecture`, `reviewing-code` (CR since #208; linked in #77), `shipping-work` (since #115; was its FastAPI variant), `using-git-worktrees`, `using-github-cli` (the token hook since #182), `using-mayfly-chat`, `writing-plans`.

**obra-superpowers (12):** `brainstorming`, `dispatching-parallel-agents`, `executing-plans`, `finishing-a-development-branch`, `receiving-code-review`, `requesting-code-review`, `subagent-driven-development`, `systematic-debugging`, `test-driven-development`, `using-superpowers`, `verification-before-completion`, `writing-skills`.

- **Review is the folded `reviewing-code`** ([gregoryfoster/skills#536](https://github.com/gregoryfoster/skills/issues/536), #208): `CR` here. Its `gather-context.sh` detects the stack and loads `stack-python.md` (uv; ruff and an `import processor` check, no pytest) and `stack-service.md` (tracked systemd units), and no framework's: processor isn't FastAPI. The doctor removes a stale `reviewing-code-python-fastapi` link (the vendor's `retired-skills`).
- **Ship is the unified `shipping-work`** ([gregoryfoster/skills#537](https://github.com/gregoryfoster/skills/issues/537)): [§ Shipping](#shipping-shipping-work).
- **`using-mayfly-chat` needs Node ≥ 18**; its wrapper exits 4 without it. co-processor has Node 24 LTS from NodeSource apt, installed 2026-09-30 (#6). Linked because the cohort adopts it together (gregoryfoster/skills#302). A channel URL is read/write/delete access: never commit one.
- **Superpowers' `using-git-worktrees` and `writing-plans` are not linked**: gregoryfoster's own, same-named, win. So brainstorming's hand-off to `superpowers:writing-plans` lands plans in `docs/plans/` (AGENTS.md → *Brainstorming* maps the name; a test holds every `superpowers:<name>` to a link or a mapping). Its filename is `YYYY-MM-DD-<topic-slug>.md`: start the topic with the issue number, so the slug is AGENTS.md's `<issue>-<slug>` (e.g. `2026-09-29-1-processor-v1.md`).

Not linked: `init-project-fastapi` (scaffolder), `vendoring-openapi-client` (no sibling HTTP API called), `deploying-releases` (its core, harness and co-pypi set are installed copies: [§ Refresh](#refresh)), the deprecated `reviewing-code-*` and `shipping-work-*` variants, `diagnosing-superpowers` (no sibling links it). The daily refresh never adds symlinks, so a newly published skill is a manual link: diff `ls skills-vendor/*/skills/` against this list.

## Overrides

None since #62. `brainstorming` was one, synced from v6.4.2 to move the design doc to `docs/specs/`, until v7 deferred that path to the partner's preferences; AGENTS.md → *Brainstorming* states them. Where upstream defers, a stated preference beats an override: it needs no re-sync.

An override is a regular directory in `skills/` whose `SKILL.md` names `overrides:` and `synced-from:` (tests/test_skills.py holds it to both). The doctor warns when the vendor moves past `synced-from:`. Re-sync by reapplying the delta onto the new upstream text (never the reverse), then bump `synced-from:`: `managing-skills` → *Updating a local override*. Kept minimal on purpose: the heavier cohort forks each needed re-sync issues.

## Worktrees

A new worktree has no venv (`worktree_venv` is `none`) and no submodules. co-core comes from the co-pypi index (#121): uv's cache is shared, so a sync usually needs no token, and when it needs to download, the wrapper mints one. `worktree-create.sh --new` also cuts from local `HEAD`, which lags `origin/main` between pulls. From this checkout:

```bash
git fetch origin && git branch <n>-<slug> origin/main
cd "$(bash skills/using-git-worktrees/scripts/worktree-create.sh <n>-<slug>)"
bash .skills/doctor.sh                                   # initialises both submodules
bash scripts/co-pypi.sh uv sync
```

After the first `uv sync` in a fresh checkout, `uv sync --reinstall-package processor` if `import processor` fails.

Suites in two worktrees can run at once (#252): each starts its own `valkey-server` (`scratch_bus` in `tests/conftest.py`), and pytest's header says so. In CI the suite uses the service container on `localhost:6379`. A branch cut before #252 still flushes `localhost:6379`, so don't run its suite during a smoke run or a deploy.

Destroying one needs `--force` once its submodules are initialised (git refuses otherwise); check `git status` is clean first.

## Shipping: `shipping-work`

One skill since #115, which detects the stack: `Detected: toolchain uv`, with no framework, since `pyproject.toml` declares neither FastAPI nor Click. Its gate runs what the old variant's did (`ruff check`, `ruff format --check`, `pytest` minus `integration`, here by the per-run plugin), plus an import of `processor` (row 7 of upstream's `references/gate-topology.md`) and `--no-cov` (row 13). It has no `-x` (row 10) and runs serial on 2 vCPU (row 14; no xdist here, so `.skills/test-workers` stays uncommitted). A pass is stamped on the exact tree (row 15). Integration tests are CI's: the gate never runs them.

| Knob | Value | Why |
|---|---|---|
| `merge_mode` | `pr` | Work lands through a PR, never a local merge. Steps 2.5–8 take their `pr` lines, and `using-git-worktrees` Phase 4 is skipped |
| `pr_merge` | `on-green` | A ship merges its own PR once every check on the pushed head is green, then runs the post-merge pass (#191): [§ Merging under `pr`](#merging-under-pr). Absent is `review`: the ship stops at the open PR |
| `deploy_command` | `setsid -w scripts/deploy.sh` | The release deploy (#2). `-w` keeps the deploy's exit code (broker#123). The skill appends the pushed SHA |
| `doc-sensitive-paths`, `doc-sections` | tailored | Committed together, or every hit says which half is the default. A dead entry, a missing doc or a missing heading fails `tests/test_shipping_knobs.py` |
| `gate-stamp-inputs` | `.env` | Replaces the default, so `.env` is named again (`tests/test_child.py` probes it). `.wheelhouse/*` left with #121: no untracked file decides which co-core installs |
| `attest-local-gate` | `on` | `push.sh` gates the exact tree, then posts `gate/local` on the pushed SHA (#147). An attested PR's CI skips the suite but not the integration tier: [DEPENDENCIES.md § Local-gate attestation](DEPENDENCIES.md#local-gate-attestation). Ship from a clean tree, submodules included |
| `import-targets`, `pre-ship-uv-args` | absent | The default `processor` (`[project] name`) is right, for the gate's import and review's (#208), and CI's `uv run pytest` takes no group |

### Merging under `pr`

The PR pass (Steps 1–7) opens the PR. `Closes #<n>` goes in the PR body, or `Refs #<n>` while a live check remains (the rule since #35, which upstream's `pr-mode.md` now writes for production-facing issues). **The merge is GitHub's, as a merge commit** (#184). `main`'s ruleset, with no bypass, refuses any push to it (`GH013`). It requires `lint` and `test` on the PR's head, not strict (below), and allows only merge commits. Never squash or rebase:
- squashing loses the `CR N` commits (#9) and the ancestry the weekly measurement reads;
- rebase-and-merge rewrites the SHAs, so CI's tested SHA wouldn't be what ships.

A merge commit keeps the PR's head as a parent. Its tree is the head's plus whatever landed on `main` since, which the PR's CI didn't test. `ci.yml`'s push run on `main` tests it in full, and that's the run `deploy.sh` requires before it deploys a SHA. `processor` runs from `/srv/processor/live`, not this checkout, so the service never runs a merged tree before that run passes. This checkout can: a hand merge's pull lands the tree first, and `deploy.sh` and the session hooks run from it.

**Required checks, not strict** (#209, as broker#182 and status#195). *Require branches to be up to date* is off (`strict_required_status_checks_policy: false`). With it on, each merge put every other open PR `BEHIND`, which `pr-merge.sh` refuses, so each PR took an update, another gate and another CI run. Strict tested the PR combined with the current `main` before the merge, and that's all it bought. These still hold:
- each PR's head must pass `lint` and `test`;
- every merge commit gets the push run above, which a ship's `wait-main` waits for before its pull;
- a conflict (`DIRTY`) still blocks.

Change the ruleset by API only, as an admin, never with the Settings checkbox (on broker, unticking it removed the whole `required_status_checks` rule): GET it, edit its `rules`, then `gh api -X PUT repos/CannObserv/processor/rulesets/29393633 --input <file>` with `{"rules": [...]}` alone as the body. Diff a GET from before against one from after (#209). A Dependabot PR gets `@dependabot rebase` only on a conflict.

**A ship merges on green** (`.skills/pr_merge`, #191; upstream's `pr-mode.md` § Merge on green). After Step 6 it runs `pr-merge.sh merge <m> <head>`. That waits until every check run and status on the pushed head is green, `uv audit (report-only)` included, not only the required two. Then it merges with `--merge --match-head-commit <head>`, and the post-merge pass runs in the same ship. The wait defaults to 30 minutes, and a Bash tool call stops at 10: run it in the background, or with `--timeout 540` and again on exit 4. On exits 1, 3, 4 and 5 nothing is merged and the PR stays open:
- **exit 1, a red check.** Read the job's log. Re-run or fix it only with the operator (a `uv audit (report-only)` failure too), then "ship it" again;
- **exit 4, still pending.** "ship it" again resumes the wait;
- **exit 5, refused,** for the reason printed. On a conflict: in the worktree, `git fetch origin && git merge origin/main`, then "ship it" (gated, attested, pushed). Not `gh pr update-branch`: the worktree's head would lag the PR's, so the next ship's push and merge are both refused. A `BEHIND` refusal means strict is back on the ruleset (above): ask the operator;
- **exit 3, no check on the head.** Ask the operator; never pass `--allow-no-checks` unasked.

Exit 2 is no verdict: `gh` or the knob failed, and after a failed `gh pr merge` whether it merged is unknown. Fix what it names and run it again: it answers 0 if the PR merged.

**By hand,** for the PRs no ship carries: the refresh PR, the weekly cadence PR (its workflow starts its CI: [§ Context budget](#context-budget); if a check still waits, close and reopen it, measured here on #157 and #177, or approve each held run with `gh api -X POST repos/CannObserv/processor/actions/runs/<id>/approve`, measured on #203), and Dependabot's. Run `bash skills/shipping-work/scripts/pr-merge.sh merge <n> <head>`, `<head>` from `gh pr view <n> --json headRefOid -q .headRefOid` (the refresh PR #190 merged that way), or `gh pr merge <n> --merge` once `lint` and `test` are green. Being behind `main` needs nothing. On a conflict, merge `origin/main` into the branch (a Dependabot PR: `@dependabot rebase`), then wait for the checks again.

The post-merge pass runs as written. On a ship it follows the merge; after a hand merge, "ship it" starts it once `gh pr view` shows `MERGED`. Its `git pull --ff-only` brings the merge into this checkout (after a ship's merge, also `git submodule update --init --recursive`). Step 8 then offers `run-deploy-command.sh`, which runs only on `main` equal to `origin/main`. **It offers after every merge, whatever it touched.** Decline unless the merge touched a `processor.drift.RUNTIME_*` path (AGENTS.md → Workflow). A needless deploy is safe, but it restarts `processor`. The deploy can outlast a 10-minute tool call (it waits up to 600 s on CI), so run it in the background and read `journalctl -t processor-deploy` for the verdict. `scripts/deploy.sh` uses a bare `sudo`: exedev's is passwordless, and under `setsid` with no tty it fails rather than prompts. `worktree-destroy.sh` accepts the merged branch by ancestry.

## Context budget

`curating-context` holds `AGENTS.md` to 6,000 tokens and each live doc under `docs/` (not `plans/`, `specs/`) to 10,000 (`.skills/context-budget`, `.skills/context-doc-budget`). Two surfaces keep a curation's ground, installed by #126 (operator, 2026-11-08):

- **The write guard.** A `PostToolUse` hook on `Edit|Write|MultiEdit`, symlinked into the vendored skill. It never blocks. It speaks only when an edit grows a file past its budget (`WARN`), or into its last 10% (`NEAR`). Every decision goes to `$(git rev-parse --absolute-git-dir)/context-budget.log`, one per worktree. A shell redirect (`cat >>`, `sed -i`) escapes it; `reviewing-code`'s *Context budget* block (`curating-context`'s `context-delta.sh`) sees the branch whole.
- **The weekly measurement.** `context-cadence.yml`, Tuesdays 16:14 UTC and on dispatch. It measures and never curates. It records one `baseline:scheduled` row in `.skills/context-metrics.jsonl`, and warns (`::warning::`) when a file is over budget, or seams or counts accrued. Under `merge_mode pr` it pushes `context/weekly-measurement` and keeps one standing PR open, merged like any other ([§ Merging under `pr`](#merging-under-pr)). A PR opened with `GITHUB_TOKEN` gets its CI runs, but GitHub holds them for a maintainer's approval ([gregoryfoster/skills#751](https://github.com/gregoryfoster/skills/issues/751)), and until they run the required checks never report. So a second job, `start-checks`, approves the runs held on the commit just pushed (#243, [gregoryfoster/skills#803](https://github.com/gregoryfoster/skills/issues/803)). It runs once the row is on the PR, even if a later step fails `measure` (#259, [gregoryfoster/skills#865](https://github.com/gregoryfoster/skills/issues/865)). It alone holds `actions: write`, which can approve any held run (a fork's too) and dispatch workflows, so it has no checkout and no secret. A refused approval, or no successful listing, fails the run: start the checks [*by hand*](#merging-under-pr). If no held run shows up within a minute it passes with a notice, so its green doesn't prove the checks started: read `lint` and `test` on the PR. Left held, the runs expire as `failure` when the PR closes. The workflow runs on `main` only: dispatched on another branch it fails before measuring ([gregoryfoster/skills#683](https://github.com/gregoryfoster/skills/issues/683)). If that PR is merged (a merge commit) during a run, the branch restarts at the new row. Any other end (squash, close, deleted branch) fails the run: dispatch it again, never *Re-run jobs*, which reuses the commit from before the merge. It needs the `ANTHROPIC_API_KEY` repository secret, and *Allow GitHub Actions to create and approve pull requests* (Settings → Actions → General). Without the secret it fails at its first step and records nothing.

The workflow is generated: re-run `install-cadence.sh`, don't edit it. A re-render keeps the `actions/checkout` SHA pin ([DEPENDENCIES.md § CI pins and Dependabot](DEPENDENCIES.md#ci-pins-and-dependabot)), and Dependabot moves it. Its `runs-on: ubuntu-latest` is the template's, and a re-render writes it back. The `measure` job reads Markdown with bash, curl and python3, `start-checks` only calls `gh`, and neither builds anything, so the node's image doesn't apply.

`.gitattributes` merges the ledger by `union`, the ratio file by `ours`, and the counts file by `context-counts` (newest row wins). The last two name drivers in git config, which doesn't travel with a clone: the installer sets them, from the main checkout only (worktrees share its config).

| To | Run |
|---|---|
| Check the guard / the cadence | `bash skills/curating-context/scripts/install-guard.sh --check` / `install-cadence.sh --check` |
| Measure by hand | `bash skills/curating-context/scripts/measure-context.sh --exact --no-write` |
| Run the week's job now | `gh workflow run context-cadence.yml` |
| Remove either | `--uninstall` on its installer; the ledger stays |

## Not installed

Separate decisions, as in broker#15: SocratiCode indexing and its two hooks (#5), and processor's row on upstream's `.skills/cohort` roster ([gregoryfoster/skills#343](https://github.com/gregoryfoster/skills/issues/343)). The tailored doc-check lists were one until #115.
