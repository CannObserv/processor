# scripts/deploy_hooks.sh — Processor's half of its release deploy (#273).
#
# Sourced by scripts/deploy.sh, the deploying-releases core
# (gregoryfoster/skills#372), which is installed and never edited here. This file is
# ours: the configuration, and the hooks that differ from the core's defaults. The
# contract is deploying-releases' references/hook-contract.md; the runbook is
# docs/DEPLOYMENT.md; the tests are tests/deploy/.
#
# A hook runs in a subshell with errexit on. It may define functions only inside
# itself (tests/deploy/test_deploy_contract.py).
#
# shellcheck shell=bash
# shellcheck disable=SC2034,SC2154 # the core reads these variables, and sets the ones used here

# --- configuration -------------------------------------------------------------

PROJECT=processor

CI=github
CI_AUTH=anonymous
CI_WORKFLOW=ci.yml
GITHUB_REPO=CannObserv/processor
# A floor: every other job the run lists must pass too.
CI_JOBS=(lint test)

# co-core is private: the wrapper hands the co-pypi reader's token to one uv (#121).
UV_WRAPPER=scripts/co-pypi.sh
# Non-editable, which the core has no setting for: sys.path, and so the extraction
# child's Landlock allowlist, then holds the stdlib and site-packages alone (#2).
# uv reads it, and scripts/co-pypi.sh lets UV_* through. post_build_check proves it.
export UV_NO_EDITABLE=1
# src/ is therefore not what runs; uv compiles site-packages itself.
SOURCE_DIRS=()
IMPORT_MODULES=(processor.__main__ co_core lxml)

# Root's patch-due check and daily report run the release's copy of the skill (#272),
# from the submodule, which `git archive` leaves out: build_extra adds it.
SKILLS=skills-vendor/gregoryfoster-skills
PATCHING=$SKILLS/skills/patching-hosts/scripts
# Not in REQUIRED_ARTIFACTS: that would refuse a rollback to a build whose skill is older
# than a script. post_verify says when one is missing.

# The core's 120 s is short for a start whose GCS preflight retries.
: "${PROCESSOR_DEPLOY_VERIFY_SECONDS:=300}"

# Compared after every deploy, never installed. tests/test_units.py holds every file
# under deploy/ to being a unit, one of these, or a script.
HOST_CONFIGS=(
  "tailscaled.service.d/90-processor-oom.conf=/etc/systemd/system/tailscaled.service.d/90-processor-oom.conf"
  "apt/nodesource.sources=/etc/apt/sources.list.d/nodesource.sources"
  "apt/nodesource.pref=/etc/apt/preferences.d/nodesource.pref"
  "apt/tailscale.pref=/etc/apt/preferences.d/tailscale.pref"
  "needrestart.conf.d/processor.conf=/etc/needrestart/conf.d/processor.conf"
  "disk-gc/disk-gc.conf=/etc/cannobserv/disk-gc/disk-gc.conf"
)
# Enabled once the deploy that adds it verifies (#35). Name each new timer here.
ENABLE_NEW=(processor-drift.timer)

# --- hooks -------------------------------------------------------------------

# In the release: the patching skill, at the commit this build pins, never the one the
# checkout is on. Its SKILL_COMMIT names that commit to the daily report.
build_extra() {
  local checkout pin
  checkout="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
  pin="$(git -C "$checkout" rev-parse "$sha:$SKILLS")"
  # Without its own .git, git there would answer as this repo.
  [[ -e "$checkout/$SKILLS/.git" ]] || {
    note "the skills submodule is not initialised in $checkout:" \
      "git submodule update --init -- $SKILLS"
    return 1
  }
  # As the core fetches origin: a pull alone may not bring the commit. Never checked out.
  git -C "$checkout/$SKILLS" cat-file -e "$pin^{commit}" 2>/dev/null ||
    git -C "$checkout/$SKILLS" fetch --quiet origin "$pin" || {
    note "cannot fetch skills commit $pin, which $build pins"
    return 1
  }
  mkdir -p "$release/$SKILLS"
  git -C "$checkout/$SKILLS" archive "$pin" skills/patching-hosts | tar -x -C "$release/$SKILLS"
}

# In the release, before the switch: uv installed the package, and did not link src/.
post_build_check() {
  local package
  package="$(.venv/bin/python -I -B -c 'import processor; print(processor.__file__)')"
  [[ "$package" == "$release"/.venv/lib/python*/site-packages/processor/__init__.py ]] || {
    note "$build runs processor from $package, not from its site-packages: UV_NO_EDITABLE did not hold"
    return 1
  }
}

# processor.service proves itself twice: its own start records, then the smoke run.
# Runs on a switch back too, so everything comes from <want>, never from $release,
# which is then the build that failed. The drift check has no verify: it watches the
# deploy and never decides one (#35).
verify() { # <unit> <want>
  local unit="$1" want="$2" pid="" dir="$ROOT/releases/$2" smoke_unit=processor-smoke
  [[ "$unit" == processor.service ]] || return 2

  # `starting` on <want> under required containment, then `consuming`, from the
  # process running now. By invocation as well as pid: an older process that had the
  # same pid never counts (CR 5 of #2).
  started() {
    local key value id records deadline=$((SECONDS + PROCESSOR_DEPLOY_VERIFY_SECONDS))
    while :; do
      pid="" id=""
      while IFS='=' read -r key value; do
        case "$key" in MainPID) pid="$value" ;; InvocationID) id="$value" ;; esac
      done < <(systemctl show -p MainPID -p InvocationID "$unit" 2>/dev/null)
      if [[ -n "$id" && -n "$pid" && "$pid" != 0 ]] &&
        records="$(journalctl "_SYSTEMD_INVOCATION_ID=$id" "_PID=$pid" -o cat --no-pager 2>/dev/null)" &&
        [[ "$(jq -rR 'fromjson? | select(.message == "starting")
            | "\(.build) \(.child_containment)"' <<<"$records" | tail -n 1)" == "$want required" ]] &&
        jq -eR 'fromjson? | select(.message == "consuming")' <<<"$records" >/dev/null; then
        return 0
      fi
      ((SECONDS < deadline)) || break
      sleep 1
    done
    note "processor did not log starting on $want (child_containment required), then consuming," \
      "within ${PROCESSOR_DEPLOY_VERIFY_SECONDS}s: journalctl -u processor -n 50"
    return 1
  }

  # One real command through the scratch bus and the production bucket, as the unit
  # runs: its user, environment, credentials (with their SetCredential= fallbacks:
  # #39 CR 1) and sandboxing, read from <want>'s own unit. systemd-run does not
  # expand %d, so the credentials directory is spelled out. /dev/null: the core calls
  # this in a loop that reads its units from stdin, which --pipe would hand on. From
  # version 4 the core empties a hook's stdin too.
  smoke() {
    local key value out props=()
    while IFS='=' read -r key value; do
      case "$key" in
        User | Group | EnvironmentFile | LoadCredential | SetCredential | Environment | \
          NoNewPrivileges | PrivateTmp | ProtectSystem | ProtectHome)
          props+=(-p "$key=${value//%d//run/credentials/$smoke_unit.service}")
          ;;
      esac
    done < <(grep -E '^[A-Za-z]+=' "$dir/deploy/$unit")
    if out="$(sudo -n systemd-run --quiet --pipe --wait --collect --unit="$smoke_unit" \
      "${props[@]}" -p "WorkingDirectory=$dir" \
      "$dir/.venv/bin/python" scripts/smoke_scratch_bus.py 2>&1 </dev/null)" &&
      [[ "$(jq -rR 'fromjson? | select(.result == "pass") | "\(.build) \(.child_containment)"' \
        <<<"$out" | tail -n 1)" == "$want required" ]]; then
      return 0
    fi
    note "the smoke run failed on $want: ${out:-no output}"
    return 1
  }

  started || return 1
  smoke || return 1
  # Journaled, before the core's own "live is on <build>" (#93).
  say "processor runs $want: pid $pid logged starting (child_containment required)," \
    "then consuming; the smoke run passed"
}

# After every deploy that exits 0: say, journaled, what the core does not. A non-zero
# return is a note, never a rollback.
post_verify() { # <target>
  local rc=0

  # The core verifies only what it restarted: a deploy of a build live already names and
  # an earlier deploy proved (live.unproved is gone), or of a unit nobody enabled,
  # restarts nothing and still says "live is on <build>".
  service_runs() {
    local VERIFY_SECONDS=0 # one look, no wait: a restarted service has just proved itself
    verify_started_on processor.service "$build" && return 0
    say "processor is NOT running $build, whatever live names. Restart and prove it:" \
      "scripts/deploy.sh --verify $build (a new host first: sudo systemctl enable --now processor)"
    return 1
  }

  # Root's patching units (#272) are the skill's installers', not deploy/'s: a release may
  # bring new templates, and only an install puts them in /etc. --check writes nothing. A
  # difference in comments alone ([]) can wait (gregoryfoster/skills#849).
  patching_units_match() {
    local name out why rc=0 scripts="$ROOT/live/$PATCHING"
    for name in patch-due report install-due install-report; do
      [[ -f "$scripts/$name.sh" ]] && continue
      say "$build has no $name.sh (an older skill, or built before #272): root's patching units" \
        "fail until a deploy brings it (docs/PATCHING.md § The patching units)"
      return 1
    done
    for name in due report; do
      out="$(sudo -n bash "$scripts/install-$name.sh" --host co-processor \
        --scripts-dir "$scripts" --config "$ROOT/live/.skills/patching-hosts" --check \
        2>&1 </dev/null)" && continue
      why="$(jq -cR 'fromjson? | .directives // empty | with_entries(select(.value != []))' \
        <<<"$out")" || why=""
      [[ "$why" == "{}" ]] && continue
      rc=1
      if [[ -n "$why" ]]; then
        say "patching-hosts-$name is not as $build's install-$name.sh would have it:" \
          "$why. Re-install it: docs/PATCHING.md § The patching units"
      else
        say "patching-hosts-$name cannot be checked by $build's install-$name.sh: $out"
      fi
    done
    return "$rc"
  }

  service_runs || rc=1
  patching_units_match || rc=1
  return "$rc"
}
