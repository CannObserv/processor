"""co-core resolves from the co-pypi index, and only from it (#121, after
CannObserv/watcher#358).

``co-core``, ``co-core-aio`` and ``co-core-sync`` are private: they are in the
co-pypi Artifact Registry index and nowhere public. cannobserv's RELEASING.md →
*Path C* states the rules a consumer keeps, and each is a test here, because each
one breaks quietly:

* **The URL is the org registry's byte for byte**, trailing slash included.
  Dependabot's updater matches it to the org's registry by string; a near miss
  sends it without credentials.
* **``explicit = true``, plus a ``[tool.uv.sources]`` entry per co-core name.**
  An explicit index serves only the names pinned to it, so co-core never comes
  from PyPI, where the names are unclaimed (the dependency-confusion shape), and
  nothing else comes from co-pypi.
* **Every co-core package is declared directly.** uv binds a source to a direct
  dependency only; one reached transitively goes to PyPI.
* **The lock carries each file's sha256.** That is what retired #87's digest
  table: ``uv sync --locked`` refuses a file that misses the lock's hash.

The wrapper's own dependency, the ``co-pypi`` group, needs no co-pypi file: it
runs before anything from the index is installed.

The wrapper and its minter are the cohort's shared set (#202), held to their
markers by ``tests/test_co_pypi.py`` and tested upstream. Here is only what this
repo adds: where its key is, and what ``scripts/deploy.sh`` needs let through.

No network and no real key: file reads, and the wrapper run on a stub ``uv``.
"""

import importlib.util
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((REPO / "pyproject.toml").read_text())
LOCK = tomllib.loads((REPO / "uv.lock").read_text())

INDEX = "co-pypi"
URL = "https://us-west1-python.pkg.dev/co-gcs/co-pypi/simple/"
HOST = "us-west1-python.pkg.dev"
CO_CORE = {"co-core", "co-core-aio", "co-core-sync"}
KEY = "/etc/processor-deploy/co-pypi-reader.json"


def _is_co_core(name: str) -> bool:
    return canonicalize_name(name).startswith("co-core")


def _locked_co_core() -> list[dict]:
    return [p for p in LOCK["package"] if _is_co_core(p["name"])]


def _uv() -> dict:
    return PYPROJECT["tool"]["uv"]


class TestTheIndex:
    def test_one_co_pypi_index_at_the_org_registrys_url(self):
        indexes = [i for i in _uv().get("index", []) if i.get("name") == INDEX]
        assert len(indexes) == 1, f"want one [[tool.uv.index]] named {INDEX!r}"
        assert indexes[0]["url"] == URL, "byte for byte, trailing slash included"

    def test_the_index_is_explicit(self):
        [index] = [i for i in _uv()["index"] if i["name"] == INDEX]
        assert index.get("explicit") is True, (
            "an implicit index would serve every name, and co-core would be one"
            " lookup away from PyPI's unclaimed namesake"
        )

    def test_no_find_links_and_no_other_index(self):
        assert "find-links" not in _uv(), "#121 retired the wheelhouse; one source per name"
        assert [i["name"] for i in _uv()["index"]] == [INDEX]

    def test_no_digest_table(self):
        """#87's table is the lock's job now. Its 0.38.0 rows equalled the lock's
        sha256, and the host's built files, before it went (#121's one-shot proof,
        commit bfc6311)."""
        assert "wheelhouse-sha256" not in PYPROJECT.get("tool", {}).get("processor", {})


class TestEveryCoCorePackage:
    def test_the_sweep_finds_all_three(self):
        """Guard the guard: a rename would leave every test below vacuous."""
        assert {p["name"] for p in _locked_co_core()} == CO_CORE

    @pytest.mark.parametrize("package", _locked_co_core(), ids=lambda p: p["name"])
    def test_is_declared_directly(self, package: dict):
        declared = {
            canonicalize_name(Requirement(r).name) for r in PYPROJECT["project"]["dependencies"]
        }
        assert canonicalize_name(package["name"]) in declared, (
            f"{package['name']} is locked but not declared: uv binds sources to direct"
            " dependencies only, so a transitive co-core resolves from PyPI"
        )

    @pytest.mark.parametrize("package", _locked_co_core(), ids=lambda p: p["name"])
    def test_is_pinned_to_the_index(self, package: dict):
        assert _uv()["sources"][package["name"]] == {"index": INDEX}

    @pytest.mark.parametrize("package", _locked_co_core(), ids=lambda p: p["name"])
    def test_locks_from_the_index_with_a_sha256_per_file(self, package: dict):
        assert package["source"] == {"registry": URL}
        files = [*([package["sdist"]] if "sdist" in package else []), *package.get("wheels", [])]
        assert files, "no file locked"
        for dist in files:
            assert dist["url"].startswith(f"https://{HOST}/"), dist["url"]
            assert dist["hash"].startswith("sha256:") and len(dist["hash"]) == 7 + 64

    @pytest.mark.parametrize("package", _locked_co_core(), ids=lambda p: p["name"])
    def test_is_locked_to_a_wheel(self, package: dict):
        """CI's ``prune-cache`` drops downloaded wheels and keeps wheels built from
        source: it keeps private co-core out of the cache a fork's PR can restore
        only while each co-core installs from a wheel (#80)."""
        assert package.get("wheels"), f"{package['name']} would build from its sdist"


def test_nothing_else_resolves_from_the_index():
    others = [
        p["name"]
        for p in LOCK["package"]
        if not _is_co_core(p["name"]) and p.get("source", {}).get("registry") == URL
    ]
    assert others == []


def test_the_wrappers_group_is_locked_and_needs_nothing_from_the_index():
    """``scripts/co-pypi.sh`` installs the ``co-pypi`` group before any co-core
    file can be fetched (#79's rule, as the wheelhouse group was). Its spec is the
    project's own google-auth, so it locks the version the service runs."""
    (own,) = [d for d in PYPROJECT["project"]["dependencies"] if d.startswith("google-auth")]
    assert PYPROJECT["dependency-groups"][INDEX] == [
        own.replace("google-auth", "google-auth[requests]")
    ]
    [project] = [p for p in LOCK["package"] if p["name"] == "processor"]
    assert [d["name"] for d in project["dev-dependencies"][INDEX]] == ["google-auth"]
    # A list per name: a forked lock can hold two versions of one.
    by_name: dict[str, list[dict]] = {}
    for package in LOCK["package"]:
        by_name.setdefault(package["name"], []).append(package)
    closure, todo = set(), ["google-auth"]
    while todo:
        name = todo.pop()
        if name in closure:
            continue
        closure.add(name)
        for package in by_name[name]:
            todo += [d["name"] for d in package.get("dependencies", [])]
            todo += [
                d["name"] for d in package.get("optional-dependencies", {}).get("requests", [])
            ]
    assert "requests" in closure, "the extra the mint's transport needs"
    assert not closure & CO_CORE
    assert all(p["source"].get("registry") != URL for n in closure for p in by_name[n])


@pytest.fixture
def minter():
    """The installed ``scripts/co_pypi_token.py``, loaded from its path."""
    spec = importlib.util.spec_from_file_location(
        "co_pypi_token_here", REPO / "scripts" / "co_pypi_token.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestTheSharedWrapperHere:
    def test_the_minter_reads_the_deploy_hosts_key(self, minter):
        """root:exedev 640 in a root:exedev 750 directory (operator, 2026-11-06).
        The set's default would be /etc/processor/, which is root 700, the
        service's: exedev, who deploys, can't read there."""
        assert minter.key_path({}) == KEY
        assert minter.key_path({"GOOGLE_APPLICATION_CREDENTIALS": "/other.json"}) == KEY

    def test_an_inherited_pair_is_replaced(self, minter):
        """Both allowlists pass ``UV_*``, so a pair left in the shell reaches the
        minter: the fresh token must win over it."""
        calls = []
        stale = {minter.USERNAME_VAR: "someone", minter.PASSWORD_VAR: "stale"}
        minter.main(
            ["uv", "lock"],
            stale,
            mint=lambda path: "fresh",
            execvpe=lambda file, args, env: calls.append(env),
        )
        assert calls == [{minter.USERNAME_VAR: "oauth2accesstoken", minter.PASSWORD_VAR: "fresh"}]

    def test_a_deploys_uv_settings_pass_both_allowlists(self, minter, tmp_path):
        """The deploy runs the wrapper in a release with these two set. Dropped,
        UV_NO_EDITABLE's default puts the release's ``src/`` on ``sys.path``, and so
        in the child's allowlist (#273). A secret beside them is dropped.
        Two filters: the shell's, then the minter's for the uv it execs."""
        core = (REPO / "scripts" / "deploy.sh").read_text()
        assert "UV_PYTHON_DOWNLOADS=never \\\n" in core
        # Never uv's default, a hardlink: the release would share the cache's inodes (CR 11).
        assert "--link-mode copy" in core
        hooks = (REPO / "scripts" / "deploy_hooks.sh").read_text()
        assert re.search(r"^export UV_NO_EDITABLE=1$", hooks, re.M)
        stubs, release = tmp_path / "bin", tmp_path / "release"
        stubs.mkdir()
        release.mkdir()
        log = tmp_path / "uv.log"
        (stubs / "uv").write_text(f'#!/bin/bash\n{{ pwd; echo "$@"; env; }} >{log}\n')
        (stubs / "uv").chmod(0o755)
        given = {
            "PATH": f"{stubs}:/usr/bin:/bin",
            "UV_NO_EDITABLE": "1",
            "UV_PYTHON_DOWNLOADS": "never",
            "GH_TOKEN": "not-for-uv",
        }
        result = subprocess.run(
            ["bash", str(REPO / "scripts" / "co-pypi.sh"), "uv", "sync", "--locked"],
            env=given,
            capture_output=True,
            text=True,
            cwd=release,
        )
        assert result.returncode == 0, result.stderr
        cwd, argv, *environ = log.read_text().splitlines()
        assert cwd == str(release)
        assert argv.startswith(f"run --project {REPO} --frozen --only-group co-pypi python ")
        assert argv.endswith(" uv sync --locked")
        assert {"UV_NO_EDITABLE=1", "UV_PYTHON_DOWNLOADS=never"} <= set(environ)
        assert not [line for line in environ if line.startswith("GH_TOKEN=")]
        kept = {k: v for k, v in given.items() if k != "GH_TOKEN"}
        assert minter.child_environment(given) == kept
