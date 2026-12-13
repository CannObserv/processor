"""The vendored agent-skill layout holds (docs/SKILLS.md).

Two discovery paths read one set: ``.claude/skills/<n>`` -> ``../../skills/<n>`` ->
``../skills-vendor/<owner>-<repo>/skills/<n>``, so a committed override in ``skills/``
shadows its vendor copy in both. The auto-refresh hook is two artifacts, a vendor
symlink and its ``SessionStart`` registration; the symlink alone refreshes nothing.
So is ``using-github-cli``'s ``gh-env.sh`` (#182), which hands each Bash call
``GH_TOKEN`` without writing its value; upstream tests the hook itself.

Every vendor link dangles until the submodules are initialised (fresh clone,
``git worktree add``): run ``bash .skills/doctor.sh``.
"""

import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
CLAUDE_SKILLS = ROOT / ".claude" / "skills"
VENDOR = ROOT / "skills-vendor"
HOOK = ROOT / ".claude" / "hooks" / "skills-submodule-update.sh"
INSTALL_REFRESH = SKILLS / "managing-skills" / "scripts" / "install-refresh.sh"
GH_ENV = ROOT / ".claude" / "hooks" / "gh-env.sh"
INSTALL_HOOK = SKILLS / "managing-skills" / "scripts" / "install-hook.sh"
# using-github-cli/scripts/gh-env.install: the line its SKILL.md says to run.
GH_ENV_ARGS = [
    *("--hook", "gh-env.sh", "--skill", "using-github-cli", "--marker", "gh-env"),
    *("--copy-fallback", "--timeout", "5"),
]
SETTINGS = ROOT / ".claude" / "settings.json"
DOCTOR_HINT = "dangling: run `bash .skills/doctor.sh`"
# using-mayfly-chat's leak pattern (references/security.md): the 22-char ID and the
# 43-char key, so it matches a live URL and not the keyless view URL. Character
# classes cannot match their own text.
CHANNEL_URL = re.compile(r"/c/[A-Za-z0-9_-]{22}#[A-Za-z0-9_-]{43}")
# #193's retired idiom: GH_TOKEN set from an expanded GH_TOKEN_<REPO>, quoted or braced.
# Never quote it literally here: this file is one the test reads.
SIBLING_TOKEN = re.compile(r"GH_TOKEN=\"?\$\{?GH_TOKEN_")


def _names(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def _frontmatter(skill_md: Path) -> dict[str, str]:
    block = skill_md.read_text().split("---", 2)[1]
    pairs = (re.match(r"\s*([\w-]+):\s*(.*)", line) for line in block.splitlines())
    return {m[1]: m[2].strip().strip('"') for m in pairs if m}


def test_both_discovery_paths_list_the_same_skills() -> None:
    assert _names(SKILLS) == _names(CLAUDE_SKILLS)


def test_claude_skills_route_through_skills() -> None:
    wrong = [
        n
        for n in _names(CLAUDE_SKILLS)
        if not (CLAUDE_SKILLS / n).is_symlink()
        or (CLAUDE_SKILLS / n).readlink() != Path("../../skills") / n
    ]
    assert not wrong, wrong


def test_skills_are_vendor_links_or_declared_overrides() -> None:
    for name in _names(SKILLS):
        entry = SKILLS / name
        if entry.is_symlink():
            assert str(entry.readlink()).startswith("../skills-vendor/"), (name, entry.readlink())
            assert entry.readlink().name == name, (name, entry.readlink())
            assert (entry / "SKILL.md").is_file(), (name, DOCTOR_HINT)
            continue
        meta = _frontmatter(entry / "SKILL.md")
        assert meta.get("name") == name, (name, meta.get("name"))
        target = meta.get("overrides", "")
        assert (VENDOR / target.replace("/", "/skills/", 1) / "SKILL.md").is_file(), (name, target)
        assert re.search(r"\([0-9a-f]{7,40}\)", meta.get("synced-from", "")), (name, "synced-from")


def test_override_links_resolve() -> None:
    overrides = [e for e in SKILLS.iterdir() if not e.is_symlink()]
    for top, dirs, files in (w for e in overrides for w in os.walk(e)):
        for link in (Path(top) / n for n in dirs + files):
            if link.is_symlink():
                assert link.exists(), (str(link.relative_to(ROOT)), DOCTOR_HINT)


def test_refresh_hook_is_a_vendor_symlink_and_registered() -> None:
    assert HOOK.is_symlink(), "a copy freezes at install time; re-run install-refresh.sh"
    assert "skills-vendor/" in str(HOOK.readlink()), HOOK.readlink()
    assert HOOK.exists(), DOCTOR_HINT
    check = subprocess.run(
        ["bash", str(INSTALL_REFRESH), "--check"], cwd=ROOT, capture_output=True, text=True
    )
    assert check.returncode == 0, check.stdout + check.stderr


def _session_start() -> list[dict]:
    return [
        h for g in json.loads(SETTINGS.read_text())["hooks"]["SessionStart"] for h in g["hooks"]
    ]


def test_gh_env_hook_is_a_vendor_symlink_and_registered_once() -> None:
    """#182: the vendored hook replaced ours, which wrote the token's value (skills#748)."""
    assert GH_ENV.is_symlink(), "a local copy wrote the value; re-run install-hook.sh"
    assert "skills-vendor/" in str(GH_ENV.readlink()), GH_ENV.readlink()
    assert GH_ENV.exists(), DOCTOR_HINT
    entries = [h for h in _session_start() if h["command"].endswith("# gh-env")]
    assert len(entries) == 1, entries
    assert ".claude/hooks/gh-env.sh" in entries[0]["command"]
    check = subprocess.run(
        ["bash", str(INSTALL_HOOK), *GH_ENV_ARGS, "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr


def test_gh_env_args_are_the_skills_own() -> None:
    """The arguments above are the manifest's, so a changed install line fails here."""
    manifest = SKILLS / "using-github-cli" / "scripts" / "gh-env.install"
    lines = [ln for ln in manifest.read_text().splitlines() if ln and not ln.startswith("#")]
    assert lines[0].split() == GH_ENV_ARGS


def test_the_refresh_registration_hands_its_hook_no_token(tmp_path: Path) -> None:
    """The registered command, run as the harness runs it, against a stand-in hook.

    Since gregoryfoster/skills#576 the hook finds the token itself, and hands it to its
    ``gh`` and git calls only. A registration that exported it would reach the bumped
    pointer's own installer before anyone reviewed the bump. #115's prefix
    (``GH_TOKEN="${GH_TOKEN:-$(bash scripts/env-value.sh GH_TOKEN)}"``) is retired.
    """
    (entry,) = [h for h in _session_start() if "skills-submodule-update.sh" in h["command"]]
    assert "env-value.sh" not in entry["command"]
    assert "GH_TOKEN" not in entry["command"]
    project = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(project)], check=True)
    (project / ".env").write_text("GH_TOKEN=t\n")
    stand_in = project / ".claude" / "hooks" / "skills-submodule-update.sh"
    stand_in.parent.mkdir(parents=True)
    stand_in.write_text(
        '#!/usr/bin/env bash\nprintf %s "${GH_TOKEN-unset}" > "$CLAUDE_PROJECT_DIR/seen"\n'
    )
    env = {k: v for k, v in os.environ.items() if k != "GH_TOKEN"}
    env["CLAUDE_PROJECT_DIR"] = str(project)
    subprocess.run(["bash", "-c", entry["command"]], env=env, cwd=project, check=True)
    assert (project / "seen").read_text() == "unset"


def _committable_files() -> list[Path]:
    """Tracked and unignored untracked files, regular files only (no links, no gitlinks)."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    files = [ROOT / f for f in listed if f]
    return [f for f in files if f.is_file() and not f.is_symlink()]


def test_doctor_is_a_committed_copy() -> None:
    doctor = ROOT / ".skills" / "doctor.sh"
    assert doctor.is_file() and not doctor.is_symlink()


def test_no_mayfly_channel_url_is_committable() -> None:
    """A channel URL is read, write and delete access; it never reaches a durable store."""
    leaks = [
        str(f.relative_to(ROOT))
        for f in _committable_files()
        if CHANNEL_URL.search(f.read_text(errors="ignore"))
    ]
    assert not leaks, leaks


def test_nothing_expands_a_sibling_token_variable() -> None:
    """#193: no session exports ``GH_TOKEN_<REPO>``, so expanding one runs ``gh`` bare.

    ``gh`` then asks for ``gh auth login``. A sibling token is read per call, as data:
    ``env-value.sh GH_TOKEN_<REPO>`` (AGENTS.md § Cross-repo Policy). The warrant files
    quote the retired idiom as the line they judged; every other file is scanned,
    code as well as docs, since a script expanding it is as broken as a doc.
    """
    quoted = {ROOT / ".skills" / "context-loss-ok", ROOT / ".skills" / "context-claims-ok"}
    hits = [
        str(f.relative_to(ROOT))
        for f in _committable_files()
        if f not in quoted and SIBLING_TOKEN.search(f.read_text(errors="ignore"))
    ]
    assert not hits, hits


def test_skills_md_inventory_matches_the_links() -> None:
    doc = (ROOT / "docs" / "SKILLS.md").read_text()
    heads = re.findall(
        r"^\*\*(gregoryfoster-skills|obra-superpowers) \((\d+)[^)]*\):\*\*(.*)$", doc, re.M
    )
    names = {repo: set(re.findall(r"`([\w-]+)`", line)) for repo, _, line in heads}
    assert set().union(*names.values()) == set(_names(SKILLS))
    for repo, count, _ in heads:
        assert int(count) == len(names[repo]), (repo, count, sorted(names[repo]))
    (not_linked,) = re.findall(r"^Not linked: (.*)$", doc, re.M)
    assert not set(re.findall(r"`([\w-]+)`", not_linked)) & set(_names(SKILLS))


def _vendor_of(name: str) -> str:
    """The ``<owner>-<repo>`` a ``skills/`` entry links into, or that its override names."""
    entry = SKILLS / name
    if entry.is_symlink():
        return entry.readlink().parts[2]
    return _frontmatter(entry / "SKILL.md")["overrides"].split("/")[0]


#: Names upstream writes to show the ``superpowers:<n>`` syntax, never to invoke a
#: skill: superpowers v7.1.0's ``using-superpowers/references/hermes-tools.md`` (#187).
PLACEHOLDERS = frozenset({"skill-name"})


def _invocations(text: str) -> set[str]:
    """The skills ``text`` invokes as ``superpowers:<n>``, placeholders aside."""
    return set(re.findall(r"superpowers:([\w-]+)", text)) - PLACEHOLDERS


def test_a_placeholder_is_no_invocation() -> None:
    """superpowers v7.1.0's ``hermes-tools.md`` shows the syntax with
    ``superpowers:skill-name`` (#187): an example, not a skill. A real name still
    counts, resolvable or not."""
    text = (
        '| Invoke a skill | `skill_view("superpowers:skill-name")` |\n'
        "Use superpowers:brainstorming, then superpowers:no-such-skill."
    )
    assert _invocations(text) == {"brainstorming", "no-such-skill"}


def test_superpowers_invocations_resolve_here() -> None:
    """A superpowers skill's ``superpowers:<n>`` is ``skills/<n>``; AGENTS.md maps strays."""
    agents = (ROOT / "AGENTS.md").read_text()
    ours = [n for n in _names(SKILLS) if _vendor_of(n) == "obra-superpowers"]
    # A dangling link globs nothing, and an empty scan passes: fail on it instead.
    for n in ours:
        assert (SKILLS / n / "SKILL.md").is_file(), (n, DOCTOR_HINT)
    invoked = {
        m for n in ours for md in (SKILLS / n).rglob("*.md") for m in _invocations(md.read_text())
    }
    missing = sorted(n for n in invoked if not (SKILLS / n).exists())
    assert not missing, missing
    unmapped = sorted(
        n
        for n in invoked
        if _vendor_of(n) != "obra-superpowers" and f"`superpowers:{n}`" not in agents
    )
    assert not unmapped, unmapped
