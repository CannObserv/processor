"""Does live lag origin/main in code that runs, and is it proved? The drift check (#35).

Since #2, a merge changes nothing that runs until ``scripts/deploy.sh``, and
nothing else reports a merge that was never deployed. ``processor drift``, hourly
from ``processor-drift.timer``, asks GitHub how far the live release's
``REVISION`` is behind ``main``, and checks in to Status's ``co-processor-drift``
monitor (:mod:`processor.checkin`; CannObserv/status#24):

- **ok** while live is ``main``, behind only in paths that never run
  (:func:`counts`), or behind in code for no longer than :data:`GRACE`;
- **alert** once code has waited longer than that since the push that brought
  it, naming ``main``'s CI result (#34's gate refuses a red one); and at once
  when live is not on ``main``, or is unstamped;
- **alert** at once, too, while a deploy has left ``live.unproved`` behind
  (:func:`check_host`, #284), GitHub silent or not;
- **nothing** when GitHub cannot say, or the host cannot be read. A long outage goes
  silent, and the monitor's grace turns that into ``missing``: never a false ok.

One check-in carries one kind, the first of ``unstamped``, ``off_main``, ``unproved``,
``lag`` that applies. The body names the mark whichever it is.

Ported from CannObserv/status's ``src/core/drift.py`` (status#12), its CR
numbers kept. Where it differs: what runs is an allowlist, the verdict is a
check-in rather than a healthchecks.io ping, and the calls are synchronous.

The clock starts at the push, never the commit: a CI run's ``created_at`` is
when its push landed, and a commit can be days older than that. Unauthenticated,
like the deploy gate: the repo is public, and GitHub allows an address 60
requests an hour, shared with ``scripts/deploy.sh``. A run costs 1 in sync or
behind in docs, 2 behind in code, and at most 2 + :data:`WALK_LIMIT` past the
grace (status CR 15). Behind a skills bump, it costs one more for each skills
commit compared (:func:`bumps`): 2 for one bump, :data:`WALK_LIMIT` + 2 at most.
Past the walk limit the clock is a bound: the body says "or later", and the
variable ``clock`` (:data:`Clock`) says how the clock's push was found (#210,
upstream drift version 3).

The look at the host is the shared check's (gregoryfoster/skills#925, drift version
5), ported: read under the deploy's own lock, so there is no grace to wait out.
"""

import fcntl
import functools
import logging
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import requests

logger = logging.getLogger(__name__)

#: How long code may sit on ``main`` undeployed. Deploys are by hand; CI takes
#: about three minutes.
GRACE = timedelta(hours=8)
GITHUB_API = "https://api.github.com/repos/CannObserv/processor"
#: CI's push runs on main, newest first: when each push landed (#34's gate asks the same).
RUNS_PATH = "actions/workflows/ci.yml/runs?event=push&branch=main&per_page=100"
#: At most this many extra compares to find the push that brought code. Past
#: it, the first push left unchecked starts the clock: the earliest the code
#: can have come, so an alert sooner, never later (status CR 1). The body says
#: so, "or later", and ``clock`` is ``walk_limit`` (#210).
WALK_LIMIT = 8
#: No call to GitHub starts past this. Each call is bounded per socket read by
#: ``REQUEST_TIMEOUT_SECONDS`` (requests' timeout is per read, not per request), so
#: one answer trickling in can run past it. The hard stop is the unit's
#: ``TimeoutStartSec=90``; a kill there sends no check-in: silence, never a false ok.
CHECK_TIMEOUT_SECONDS = 60.0
REQUEST_TIMEOUT_SECONDS = 10.0
#: GitHub lists at most this many files in a compare; a list this long may be
#: cut short, and what was cut could be anything.
COMPARE_FILES_LIMIT = 300

#: What a release runs: the package, the units, the deploy, the dependencies, and
#: the patching knob, which root's patch-due check and daily report read from it
#: (#272). AGENTS.md's rule for when a merge needs ``scripts/deploy.sh``, defined
#: here once, with :data:`UNIT_FILES`. Everything else (docs, tests, CI, the other
#: knobs, the other scripts) never runs.
RUNTIME_DIRS = ("src/", "deploy/")
RUNTIME_FILES = frozenset(
    {
        "scripts/deploy.sh",
        "scripts/deploy_hooks.sh",
        "pyproject.toml",
        "uv.lock",
        ".skills/patching-hosts",
    }
)

#: The skills submodule. A bump counts only when it changes one of :data:`UNIT_FILES`
#: (#272, the owner, 2026-12-28): most bumps change nothing that runs here.
SKILLS = "skills-vendor/gregoryfoster-skills"
SKILLS_API = "https://api.github.com/repos/gregoryfoster/skills"
#: What root's two patching units run, by its path in the skills repo: the scripts
#: they start, those these load, and the units' own templates. ``tests/test_drift.py``
#: follows the vendored scripts, so a bump that adds one fails until it is here. Not
#: the installers: what they render reaches the units by a re-install, and each deploy
#: ends with their ``--check`` (``scripts/deploy_hooks.sh``).
UNIT_FILES = frozenset(
    f"skills/patching-hosts/{name}"
    for name in (
        "scripts/patch-due.sh",
        "scripts/report.sh",
        "scripts/probe.sh",
        "scripts/read-knob.sh",
        "scripts/_knob-lib.sh",
        "scripts/_probe-lib.sh",
        "scripts/_report-lib.sh",
        "scripts/_span-lib.sh",
        "assets/due/patching-hosts-due.service.tmpl",
        "assets/due/patching-hosts-due.timer.tmpl",
        "assets/report/patching-hosts-report.service.tmpl",
        "assets/report/patching-hosts-report.timer.tmpl",
    )
)
#: A submodule's patch: the commit it left, and the one it moved to.
BUMP = re.compile(r"^-Subproject commit ([0-9a-f]{40})\n\+Subproject commit ([0-9a-f]{40})$", re.M)

UNSTAMPED = "dev"

#: ``silent`` sends no check-in; ``ok`` sends ``ok``; every other kind an ``alert``.
Kind = Literal["ok", "lag", "off_main", "unstamped", "unproved", "test", "silent"]
Get = Callable[[str], Mapping]
#: Whether a compare's entry for :data:`SKILLS` changes what runs (:func:`bumps`).
Bumped = Callable[[Mapping], bool]
#: How the clock's push was found (#210): ``measured``, the push known to have
#: brought code; ``within_grace``, a push inside the grace, never walked to one
#: that counts, so the verdict is ok either way; ``walk_limit``, the first push
#: past :data:`WALK_LIMIT`, which brought the code then "or later"; ``""``, no clock.
Clock = Literal["measured", "within_grace", "walk_limit", ""]


@dataclass(frozen=True)
class Verdict:
    """What to tell ``co-processor-drift``, and the variables its template renders."""

    kind: Kind
    body: str
    live: str
    main: str = "unknown"
    #: How the clock's push was found, so a template need not parse the body (#210).
    clock: Clock = ""
    #: What the look at the host found (:func:`check_host`), for the log record alone;
    #: ``""``, no look.
    host: str = ""

    @property
    def status(self) -> Literal["ok", "alert"] | None:
        """The check-in's ``status``; ``None``: send none."""
        if self.kind == "silent":
            return None
        return "ok" if self.kind == "ok" else "alert"

    def variables(self) -> dict[str, str]:
        """Every variable on every check-in, so the monitor's template always renders."""
        return {
            "kind": self.kind,
            "live": self.live,
            "main": self.main,
            "body": self.body,
            "clock": self.clock,
        }

    def metadata(self) -> dict[str, str] | None:
        """An alert's fault, its kind; ``None`` on an ``ok``, so the key is absent (#58).

        co-status compares ``metadata.fault`` and opens a new fault, reported at
        once, when it changes (status#28). The kind token only: never ``body``.
        """
        return {"fault": self.kind} if self.status == "alert" else None


@dataclass(frozen=True)
class Push:
    """A push to ``main``: its newest commit, and when it landed."""

    sha: str
    at: datetime


def counts(path: str) -> bool:
    """Whether a change to *path* changes what a release runs.

    ``False`` for :data:`SKILLS`: a bump counts by what it changed (:func:`bumps`).
    """
    return path in RUNTIME_FILES or path.startswith(RUNTIME_DIRS)


def bumps(get: Get) -> Bumped:
    """Whether a skills bump changes a file the units run (#272), asked through *get*.

    By each commit's own tree, one request a commit and never twice, not by a
    compare: that lists 300 files at most, and a week of that repo passes it. An
    entry that names no two commits, or a commit GitHub does not know or lists only
    in part, counts: it may.
    """

    @functools.cache
    def files(commit: str) -> dict[str, tuple[str, str]] | None:
        try:
            answer = get(f"{SKILLS_API}/git/trees/{commit}?recursive=1")
        except GitHubNotFound:
            return None
        if answer["truncated"]:
            return None
        return {f["path"]: (f["mode"], f["sha"]) for f in answer["tree"] if f["path"] in UNIT_FILES}

    def bumped(entry: Mapping) -> bool:
        commits = BUMP.search(entry.get("patch", ""))
        if entry.get("status") != "modified" or commits is None:
            return True
        old, new = files(commits[1]), files(commits[2])
        return old is None or old != new

    return bumped


def diff_counts(compare: Mapping, bumped: Bumped = lambda entry: True) -> bool:
    """Whether a GitHub compare touches a path that :func:`counts`, or may.

    A rename counts by either name: a file moved out of ``src/`` left the release.
    *bumped* is asked of a skills bump, and only when no other path counts.
    """
    files = compare.get("files")
    if files is None or len(files) >= COMPARE_FILES_LIMIT:
        return True
    if len(compare["commits"]) < compare["total_commits"]:
        return True
    names = [(f, {f["filename"], f.get("previous_filename", "")}) for f in files]
    if any(counts(name) for _, both in names for name in both):
        return True
    return any(bumped(f) for f, both in names if SKILLS in both)


def first_look(live: str, compare: Mapping, bumped: Bumped = lambda entry: True) -> Verdict | None:
    """The verdict from ``compare/<live>...main``, or ``None`` if it needs the clock."""
    if live == UNSTAMPED:
        return Verdict("unstamped", "live is unstamped (dev): its release has no REVISION", live)
    status = compare["status"]
    if status == "identical":
        return Verdict("ok", f"live {live} is main", live, live)
    main = _main(compare)
    if status != "ahead":
        return Verdict("off_main", f"live {live} is not on main (GitHub: {status})", live, main)
    if not diff_counts(compare, bumped):
        return Verdict("ok", f"{_ahead(live, compare)}, none that runs", live, main)
    return None


def pushes(compare: Mapping, runs: Mapping) -> list[Push]:
    """The pushes to ``main`` since live, oldest first, from CI's push runs.

    GitHub runs CI once per push, on its newest commit. A ``main`` with no run
    (``[skip ci]``) falls back to its commit date, the only clock left, but no
    earlier than any push under it: it landed after them, and the walk needs
    ``main``'s push last (status CR 10).

    ``main`` is the compare's last commit, up to the 250 commits a compare lists;
    past that the diff already counts (:func:`diff_counts`), but the tip named,
    its date and its CI may be an older commit's (status CR 6).
    """
    undeployed = {c["sha"] for c in compare["commits"]}
    landed: dict[str, datetime] = {}
    for run in runs["workflow_runs"]:
        if run["event"] != "push" or run["head_branch"] != "main":
            continue
        if run["head_sha"] not in undeployed:
            continue
        at = _parse(run["created_at"])
        landed[run["head_sha"]] = min(at, landed.get(run["head_sha"], at))
    tip = compare["commits"][-1]
    if tip["sha"] not in landed:
        committed = _parse(tip["commit"]["committer"]["date"])
        landed[tip["sha"]] = max([committed, *landed.values()])
    return sorted((Push(s, at) for s, at in landed.items()), key=lambda p: p.at)


def tip_ci(runs: Mapping, tip: str) -> str:
    """``main``'s CI result: its newest push run's conclusion, else its status."""
    mine = [
        r
        for r in runs["workflow_runs"]
        if r["head_sha"] == tip and r["event"] == "push" and r["head_branch"] == "main"
    ]
    if not mine:
        return "no run"
    newest = max(mine, key=lambda r: r["created_at"])
    if newest["status"] != "completed":
        return newest["status"]
    return newest["conclusion"] or "nothing"


def lagging(
    live: str, compare: Mapping, since: Push, *, ci: str, now: datetime, clock: Clock = ""
) -> Verdict:
    """The verdict for live behind in code, the clock started at the push *since*.

    Within the grace nothing is walked, so *since* is the oldest push since live,
    which may be docs only: the body names the clock, never "the code since"
    (status CR 4). Past the walk limit (*clock* ``walk_limit``), the code came
    with *since* or later, and the body says so: its age is the most the code
    can have waited (#210).
    """
    age = now - since.at
    hour = timedelta(hours=1)
    bound = clock == "walk_limit"
    body = (
        f"{_ahead(live, compare)}, the clock started at the push of {_stamp(since.at)}"
        f"{' or later' if bound else ''} ({age / hour:.1f} h ago; grace {GRACE / hour:.0f} h"
        f"{f'; walk limit {WALK_LIMIT} reached' if bound else ''})"
    )
    main = _main(compare)
    if age <= GRACE:
        return Verdict("ok", body, live, main, clock=clock)
    remedy = "scripts/deploy.sh" if ci == "success" else "deploy.sh refuses it until CI passes"
    return Verdict("lag", f"{body}. main's CI: {ci} — {remedy}", live, main, clock=clock)


class GitHubSilent(Exception):
    """GitHub gave no answer this check can use."""


class GitHubNotFound(GitHubSilent):
    """GitHub answered 404."""


def assess(live: str, *, now: datetime, get: Get) -> Verdict:
    """Ask GitHub, through *get*, about *live*, the live release's build id. Never raises
    for anything GitHub does."""
    try:
        return _assess(get, live, now)
    except GitHubSilent as exc:
        return Verdict("silent", f"GitHub did not answer: {exc}", live)
    except (KeyError, TypeError, IndexError, ValueError, AttributeError):
        # GitHub's shape changed, or this module has a bug: the traceback says which
        # (status CR 3).
        logger.warning("drift check: GitHub's answer is not the JSON expected", exc_info=True)
        return Verdict("silent", "GitHub's answer is not the JSON expected", live)


def _assess(get: Get, live: str, now: datetime) -> Verdict:
    if live == UNSTAMPED:
        return first_look(live, {})
    try:
        compare = get(f"compare/{live}...main")
    except GitHubNotFound as exc:
        # A base GitHub does not know is live off main, not GitHub silent (status CR 2).
        return Verdict(
            "off_main",
            f"GitHub does not know live {live} ({exc}): main rewritten since the deploy, "
            "or the repo is no longer public",
            live,
        )
    bumped = bumps(get)
    verdict = first_look(live, compare, bumped)
    if verdict is not None:
        return verdict
    runs = get(RUNS_PATH)
    found = pushes(compare, runs)
    # One push is main's own, which first_look found to count.
    since = found[0]
    clock: Clock = "measured" if len(found) == 1 else "within_grace"
    if now - since.at > GRACE:
        since, clock = _first_counting(get, bumped, live, found, now)
    ci = tip_ci(runs, compare["commits"][-1]["sha"])
    return lagging(live, compare, since, ci=ci, now=now, clock=clock)


def _first_counting(
    get: Get, bumped: Bumped, live: str, found: list[Push], now: datetime
) -> tuple[Push, Clock]:
    """The oldest push whose diff from *live* counts; ``main``'s (the last) is known to.

    Past :data:`WALK_LIMIT`, the first push not asked about (``walk_limit``):
    every one before it is known not to count, so the code came with it at the
    earliest. A push inside the grace ends the walk too (``within_grace``): it,
    or a newer one, brought the code, and the verdict is ok either way (status
    CR 14).
    """
    for push in found[:-1][:WALK_LIMIT]:
        if now - push.at <= GRACE:
            return push, "within_grace"
        if diff_counts(get(f"compare/{live}...{push.sha}"), bumped):
            return push, "measured"
    if len(found) - 1 > WALK_LIMIT:
        return found[WALK_LIMIT], "walk_limit"
    return found[-1], "measured"


def github(api: str | None = None) -> Get:
    """A ``get`` for :func:`assess`: GitHub's REST API, no call started past one deadline.

    A path is this repo's; a whole URL (the skills repo's) is asked as given.

    Raises :class:`GitHubSilent` for anything but a JSON object: a refusal (with
    GitHub's message), an error page, a timeout, an empty or wrong-shaped 200.
    """
    base = (api or GITHUB_API).rstrip("/")
    deadline = time.monotonic() + CHECK_TIMEOUT_SECONDS

    def get(path: str) -> Mapping:
        left = deadline - time.monotonic()
        if left <= 0:
            raise GitHubSilent(f"Timeout: no GitHub call starts past {CHECK_TIMEOUT_SECONDS:.0f} s")
        try:
            response = requests.get(
                path if "://" in path else f"{base}/{path}",
                headers={"Accept": "application/vnd.github+json"},
                timeout=min(REQUEST_TIMEOUT_SECONDS, left),
            )
        except requests.RequestException as exc:
            raise GitHubSilent(f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)
        if not response.ok:
            try:
                message = response.json().get("message", "")
            except (ValueError, AttributeError):
                message = ""
            error = GitHubNotFound if response.status_code == 404 else GitHubSilent
            raise error(f"{response.status_code} {message}".strip())
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if not isinstance(answer, Mapping):
            raise GitHubSilent(f"{response.status_code}, not a JSON object")
        return answer

    return get


@dataclass(frozen=True)
class Mark:
    """``live.unproved``: the last switch of ``live`` was never proved (#280)."""

    #: What ``live`` names now; ``""``, no link.
    build: str
    #: The last build proved there, or ``none``. Its release may be pruned.
    proved: str
    since: datetime


def read_mark(root: Path) -> Mark | None:
    """The mark in the deploy root, read under a shared hold on the deploy's lock.

    ``scripts/deploy.sh`` holds ``flock`` on *root* itself for its whole run, and marks
    every switch until it verifies. Free lock and mark: a deploy left it. Held for the
    read alone, since a deploy that starts then is refused as "another deploy is running".

    Raises :class:`BlockingIOError` while a deploy holds the lock, and any other
    :class:`OSError` when the host cannot be read.
    """
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        mark = root / "live.unproved"
        try:
            since = datetime.fromtimestamp(mark.lstat().st_mtime, UTC)
        except FileNotFoundError:
            return None
        return Mark(_link_name(root / "live"), _link_name(mark), since)
    finally:
        os.close(fd)


def _link_name(link: Path) -> str:
    """The last part of what *link* names, never followed; ``""`` with no link there."""
    try:
        return os.path.basename(os.readlink(link))
    except FileNotFoundError:
        return ""


def check_host(verdict: Verdict, root: Path) -> Verdict:
    """GitHub's *verdict* with the host's: a mark left in *root* is an alert (#284).

    The command names the build ``live`` names now, not the check's own: a deploy may
    have ended since the check started, and ``--verify`` with the old build would switch
    back to it. With live off ``main``, or unstamped, there is no such command: the
    deploy refuses to verify a commit that is not on ``main``.
    """
    try:
        mark = read_mark(root)
    except BlockingIOError:
        return replace(verdict, host="not read: a deploy holds the lock")
    except OSError as exc:
        host = f"not read: {type(exc).__name__}: {exc}"
        kind = "silent" if verdict.kind == "ok" else verdict.kind
        return replace(verdict, kind=kind, body=f"{verdict.body}. The host: {host}", host=host)
    if mark is None:
        return replace(verdict, host="proved")
    build = mark.build or verdict.live
    found = (
        f"live {build} is unproved since {_stamp(mark.since)} (last proved: {mark.proved}), "
        "so processor may be down, or on another build"
    )
    if verdict.kind in ("unstamped", "off_main"):
        return replace(verdict, body=f"{verdict.body}. Also, {found}", host="unproved")
    remedy = f"scripts/deploy.sh --verify {build} restarts and proves it"
    return replace(
        verdict, kind="unproved", body=f"{found}: {remedy}. {verdict.body}", host="unproved"
    )


def deliberate_alert(live: str) -> Verdict:
    """The deliberate alert ``processor drift --test-alert`` sends: proves the channels."""
    return Verdict(
        "test", f"a test alert from co-processor's drift check, sent by hand; live {live}", live
    )


def _main(compare: Mapping) -> str:
    return compare["commits"][-1]["sha"][:12]


def _ahead(live: str, compare: Mapping) -> str:
    n = compare["total_commits"]
    return f"live {live}, main {_main(compare)}: {n} commit{'' if n == 1 else 's'} ahead"


def _parse(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")
