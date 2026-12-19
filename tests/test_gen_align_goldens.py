"""``scripts/gen_align_goldens.py``: the media goldens, from co-core's align API (#197).

As for ``extract``, the oracle is co-core itself, driven by a script that shares no
code with Processor. Its bytes are the host's (an envelope can move in its last bits
across CPUs), so it reproduces the committed goldens byte for byte on the host that
recorded them, ``co-processor``.
"""

import ast
import importlib.util
import json
import shutil
import socket
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "gen_align_goldens.py"
FIXTURES = ROOT / "tests" / "fixtures" / "align"
GOLDENS = json.loads((FIXTURES / "goldens.json").read_text())
_spec = importlib.util.spec_from_file_location("gen_align_goldens", SCRIPT)
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def _imported_modules() -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(SCRIPT.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import"
            names.add(node.module)
    return names


def test_imports_nothing_from_processor() -> None:
    modules = _imported_modules()
    assert not any(m == "processor" or m.startswith("processor.") for m in modules)
    assert {m for m in modules if m.startswith("co_core")} <= {
        "co_core.pure.align",
        "co_core.pure.align.alignment",
        "co_core.pure.align.features",
    }


def test_the_committed_spec_is_the_generators() -> None:
    assert GOLDENS["spec"] == gen.SPEC


@pytest.mark.skipif(socket.gethostname() != GOLDENS["host"], reason="the bytes are the host's")
def test_reproduces_the_committed_goldens(tmp_path: Path) -> None:
    for name in gen.INPUTS:
        shutil.copy(FIXTURES / name, tmp_path / name)
    produced = gen.generate(tmp_path)
    assert produced["sha256"] == GOLDENS["sha256"]
    for name in GOLDENS["sha256"]:
        assert (tmp_path / name).read_bytes() == (FIXTURES / name).read_bytes(), name
