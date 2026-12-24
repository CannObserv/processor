"""The co-core pin is exact, and Processor owns it (spec D5, amended 2026-10-10; §5).

A bump changes ``processor_version`` on every fact, and Watcher re-baselines on it, so
it must be a deliberate act: edit ``EXPECTED`` here, in the same commit as the pin
and its ``uv lock`` through ``scripts/co-pypi.sh`` (#121), with the goldens
regenerated co-core-direct and every moved digest in the bump note.

Whether a bump is notice or coordination turns on the contract (§5). Essence
resolution is outside it only because Processor never calls co-core's resolvers
(``resolve_dispatch_essence``, ``extension_media_type``), and a test holds that
premise (processor#57).

``processor_version`` is blind to everything else in the lock, so a fact is a pure
function of (bytes, spec, ``processor_version``) only while the extraction stack holds
still between co-core bumps. ``EXTRACTION_STACK`` makes moving it deliberate too: a
re-lock that moves it outside a co-core bump also bumps ``LOCAL_GENERATION`` (§5,
amended 2026-10-24, processor#71). ``ALIGN_STACK`` holds the media transforms' stack
(co-core's ``align`` extra: numpy, soundfile with the libsndfile it bundles) the same
way (processor#197).
"""

import ast
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest

from processor.processors.extract import LOCAL_GENERATION, PROCESSOR_VERSION

EXPECTED = "0.60.0"
ROOT = Path(__file__).resolve().parent.parent
PINNED = ("co-core", "co-core-aio", "co-core-sync")
SRC = ROOT / "src" / "processor"
RESOLVERS = frozenset({"resolve_dispatch_essence", "extension_media_type"})
# 1 was Watcher's LOCAL_EXTRACTION_GENERATION at the cutover; 2: #71; 3: #112; 4: #138.
GENERATION = 4
# The transitive closure of co-core's ``extract`` extra in uv.lock: what turns bytes
# into text beside co-core itself. Moved together with GENERATION (#71: pypdf 6.21.2;
# #112: pypdf 6.21.4; #138: soupsieve 4.1.1, by override past co-core's cap; #140:
# soupsieve 4.1.3 with co-core 0.51.1, which floors it at 4.1 itself; #246: pypdf 7.4.2
# with co-core 0.58.0, whose own floor is 7.2.0; #245: cryptography with co-core 0.59.0,
# whose extra asks for pypdf[crypto], and it decrypts what pypdf reads).
EXTRACTION_STACK = {
    "beautifulsoup4": "4.15.0",
    "cffi": "2.1.1",
    "cryptography": "50.0.1",
    "et-xmlfile": "2.0.0",
    "html5lib": "1.1",
    "lxml": "6.1.3",
    "openpyxl": "3.1.5",
    "pycparser": "3.0",
    "pypdf": "7.4.2",
    "python-jsonpath": "2.2.2",
    "six": "1.17.0",
    "soupsieve": "4.1.3",
    "typing-extensions": "4.16.0",
    "webencodings": "0.6.1",
}
# The transitive closure of co-core's ``align`` extra in uv.lock: what turns an analysis
# copy into an envelope and two envelopes into a document (#197). soundfile bundles
# libsndfile and numpy its BLAS, so their versions cover the native code too.
ALIGN_STACK = {
    "cffi": "2.1.1",
    "numpy": "2.5.5",
    "pycparser": "3.0",
    "soundfile": "0.14.0",
    "typing-extensions": "4.16.0",
}
STACK_MOVED = (
    "The extraction stack moved: {moved}. processor_version can't see it, and Watcher "
    "reads a moved fingerprint under an unchanged version as a content change. Outside "
    "a co-core bump, bump LOCAL_GENERATION and GENERATION; either way update "
    "EXTRACTION_STACK, and give each issuer notice (spec §5; DEPENDENCIES.md, Extraction "
    "dependencies; processor#71)."
)


def _resolver_uses(source: str) -> list[str]:
    # Code, not text: an import, a name or an attribute. A docstring may quote them.
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.alias):
            name = node.name.rsplit(".", 1)[-1]
        elif isinstance(node, ast.Name):
            name = node.id
        elif isinstance(node, ast.Attribute):
            name = node.attr
        else:
            continue
        if name in RESOLVERS:
            found.append(f"line {node.lineno}: {name}")
    return found


def _lock_packages() -> dict[str, dict]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    return {p["name"]: p for p in lock["package"]}


def _lock_versions() -> dict[str, str]:
    return {name: p["version"] for name, p in _lock_packages().items()}


def _extraction_stack(extra: str = "extract") -> dict[str, str]:
    # Walk the lock from a co-core extra, so a new transitive dependency counts, one
    # behind a dependency's own extra included (pypdf[crypto], #245).
    packages = _lock_packages()
    todo = list(packages["co-core"]["optional-dependencies"][extra])
    seen: set[tuple[str, str | None]] = set()
    while todo:
        dep = todo.pop()
        package = packages[dep["name"]]
        for part in (None, *dep.get("extra", [])):
            if (dep["name"], part) not in seen:
                seen.add((dep["name"], part))
                todo.extend(
                    package.get("dependencies", [])
                    if part is None
                    else package["optional-dependencies"][part]
                )
    return {name: packages[name]["version"] for name in sorted({n for n, _ in seen})}


def _moved(
    actual: dict[str, str | None], held: dict[str, str] = EXTRACTION_STACK
) -> dict[str, tuple[str | None, str | None]]:
    names = held.keys() | actual.keys()
    return {n: (held.get(n), actual.get(n)) for n in sorted(names) if held.get(n) != actual.get(n)}


@pytest.mark.parametrize("name", PINNED)
def test_pyproject_pins_exactly(name: str) -> None:
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    (spec,) = [d for d in deps if d.split("[")[0].split("=")[0] == name]
    assert spec.endswith(f"=={EXPECTED}"), spec


@pytest.mark.parametrize("name", PINNED)
def test_lock_resolves_the_pin(name: str) -> None:
    assert _lock_versions()[name] == EXPECTED


@pytest.mark.parametrize("name", PINNED)
def test_installed_matches_the_pin(name: str) -> None:
    assert version(name) == EXPECTED


def test_processor_version_is_co_core_plus_generation() -> None:
    assert LOCAL_GENERATION == GENERATION
    assert PROCESSOR_VERSION == f"{EXPECTED}+{GENERATION}"


def test_the_lock_holds_the_extraction_stack() -> None:
    moved = _moved(dict(_extraction_stack()))
    assert not moved, STACK_MOVED.format(moved=moved)


def test_the_venv_holds_the_extraction_stack() -> None:
    moved = _moved({name: version(name) for name in EXTRACTION_STACK})
    assert not moved, STACK_MOVED.format(moved=moved)


def test_the_lock_holds_the_align_stack() -> None:
    moved = _moved(_extraction_stack("align"), ALIGN_STACK)
    assert not moved, STACK_MOVED.format(moved=moved)


def test_the_venv_holds_the_align_stack() -> None:
    moved = _moved({name: version(name) for name in ALIGN_STACK}, ALIGN_STACK)
    assert not moved, STACK_MOVED.format(moved=moved)


def test_pyproject_installs_the_align_extra() -> None:
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    (spec,) = [d for d in deps if d.split("[")[0] == "co-core"]
    assert "align" in spec.split("[")[1].split("]")[0].split(","), spec


def test_the_stack_walk_sees_the_extract_extra_and_its_dependencies() -> None:
    # Control: the walk reaches co-core's direct extras, a dependency of theirs
    # (html5lib -> webencodings) and one behind their extras (pypdf[crypto] ->
    # cryptography -> cffi), and leaves co-core's base deps (dateparser) out.
    stack = _extraction_stack()
    assert {"pypdf", "lxml", "html5lib", "webencodings"} <= stack.keys()
    assert {"cryptography", "cffi"} <= stack.keys()
    assert "dateparser" not in stack


@pytest.mark.parametrize(
    ("source", "caught"),
    [
        ("from co_core.pure.extract import resolve_dispatch_essence", True),
        ("from co_core.pure.extract.media_type import extension_media_type as ext", True),
        ("import co_core.pure.extract.media_type as m\nm.resolve_dispatch_essence(t, u)", True),
        ("essence = resolve_dispatch_essence", True),
        ('"""Watcher calls ``resolve_dispatch_essence``; Processor never does."""', False),
        ("# resolve_dispatch_essence is the issuer's", False),
        ("from co_core.pure.extract.dispatch import extractor_for_essence", False),
    ],
    ids=[
        "from-import",
        "from-import-as",
        "attribute",
        "name",
        "docstring",
        "comment",
        "dispatch-call",
    ],
)
def test_the_guard_catches_code_not_text(source: str, caught: bool) -> None:
    assert bool(_resolver_uses(source)) is caught


def test_processor_never_resolves_a_dispatch_essence() -> None:
    # The premise of §5's rule: the issuer resolves on its own pin, Processor dispatches
    # what arrives. If this fails, a change to essence resolution is a contract change
    # again, and the coordination rule comes back with it.
    files = sorted(SRC.rglob("*.py"))
    assert SRC / "processors" / "extract.py" in files
    uses = {str(f.relative_to(ROOT)): u for f in files if (u := _resolver_uses(f.read_text()))}
    assert not uses, (
        f"Processor resolves a dispatch essence itself: {uses}. A change to essence "
        "resolution is then a contract change, coordinated with Watcher, not notice: "
        "restore it to the contract (spec §5, D5; AGENTS.md; DEPENDENCIES.md step 4; "
        "processor#57)."
    )


# Each processor's issuer (processor#227). A bump moves ``processor_version`` on every
# fact, so every issuer hears of it: Watcher re-baselines on it, and Archiver caches
# successes without it in the key (CannObserv/cli#1556). A new processor names its
# issuer here, and the notice steps below must then name that issuer too.
ISSUER_OF = {"extract": "Watcher", "audio_features": "Archiver", "align": "Archiver"}
DEPENDENCIES = ROOT / "docs" / "DEPENDENCIES.md"
SPEC = ROOT / "docs" / "specs" / "2026-09-29-processor-service-design.md"


def _section(text: str, heading: str) -> str:
    # The body under ``heading`` (a whole line), up to the next heading of its level.
    level = heading.split(" ", 1)[0]
    lines = text.splitlines()
    start = lines.index(heading) + 1
    end = next(
        (i for i in range(start, len(lines)) if lines[i].startswith(f"{level} ")), len(lines)
    )
    return "\n".join(lines[start:end])


def _notice_steps(section: str) -> list[str]:
    # Each numbered "**Notice …**" step, with its indented continuation lines.
    steps: list[list[str]] = []
    current: list[str] | None = None
    for line in section.splitlines():
        if line[:1].isdigit() and "**Notice" in line:
            current = [line]
            steps.append(current)
        elif current is not None and line.startswith("   "):
            current.append(line)
        else:
            current = None
    return ["\n".join(step) for step in steps]


def test_every_processor_names_its_issuer() -> None:
    from processor.processors import TRANSFORMS

    assert ISSUER_OF.keys() == TRANSFORMS.keys(), (
        "A processor was added or removed: name its issuer in ISSUER_OF, and make every "
        "bump notice reach it (DEPENDENCIES.md; spec §5; processor#227)."
    )


@pytest.mark.parametrize("heading", ["## Bumping co-core", "## Extraction dependencies"])
def test_every_bump_notice_reaches_every_issuer(heading: str) -> None:
    steps = _notice_steps(_section(DEPENDENCIES.read_text(), heading))
    assert len(steps) == 1, f"{heading}: expected one numbered **Notice** step, got {steps}"
    missing = sorted({i for i in ISSUER_OF.values() if i not in steps[0]})
    assert not missing, (
        f"{heading}'s notice step names no {missing}: every issuer hears of a "
        "processor_version move (processor#227)."
    )


def test_the_bump_notice_names_moved_media_goldens() -> None:
    (step,) = _notice_steps(_section(DEPENDENCIES.read_text(), "## Bumping co-core"))
    assert "media golden" in step, (
        "Archiver's notice names every moved media golden: it keeps processor_version "
        "out of its cache key (CannObserv/cli#1556; processor#227)."
    )


def test_the_spec_gives_every_issuer_notice() -> None:
    section = _section(SPEC.read_text(), "## Section 5 — versioning and the co-core pin")
    bullets = [b for b in section.split("\n  - ") if b.startswith("**gives each issuer notice**")]
    assert len(bullets) == 1, "spec §5: expected one '**gives each issuer notice**' bullet"
    missing = sorted({i for i in ISSUER_OF.values() if i not in bullets[0]})
    assert not missing, f"spec §5's notice bullet names no {missing} (processor#227)."
