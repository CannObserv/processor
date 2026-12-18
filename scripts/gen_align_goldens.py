"""Generate the media transforms' goldens from **co-core's align API, directly** (#197).

As ``gen_parity_goldens.py`` does for ``extract``, this imports nothing from Processor:
the stdlib and ``co_core.pure.align`` only. Processor's tests then assert that its pure
core (``processors/align.py``) reproduces these bytes.

The inputs are co-core's own Gate A fixtures, copied verbatim from cannobserv
``tests/co_core/pure/align/fixtures`` at ``v0.54.10``: ``reference.opus`` (4 minutes of
the 2026-12-01 Board Caucus reference, as ``analysis-audio/1``) and
``reference_aac.opus`` (the same 4 minutes, through AAC first). It writes, beside them:

- ``reference.envelope`` and ``reference_aac.envelope``: ``audio_features`` of each;
- ``alignment.json``: ``align`` of the two under ``SPEC``, the document as co-core's
  model dumps it, indented for review;
- ``goldens.json``: the versions and sha256 of every file, and ``SPEC``.

**The bytes are this host's.** Across CPUs an envelope can move in its last bits
(co-core pins its own golden within 2e-4 for that reason), so the tests pin sha256 on
``co-processor`` only, and compare within tolerance elsewhere. Run it here, at a co-core
bump or an algorithm version bump only, never to make a failing test pass. It prints
what moved.

    uv run python scripts/gen_align_goldens.py tests/fixtures/align
"""

import hashlib
import json
import socket
import sys
from importlib.metadata import version
from pathlib import Path

from co_core.pure.align import ALIGN_ALGORITHM_VERSION, FEATURES_ALGORITHM_VERSION, AlignSpec
from co_core.pure.align.alignment import align
from co_core.pure.align.features import audio_features

GENERATED_BY = "scripts/gen_align_goldens.py (co-core's align API, direct; #197)"
INPUTS = ("reference.opus", "reference_aac.opus")
# Four Segments over the 240 s fixture, in reference microseconds.
SPEC = AlignSpec(
    segments=[
        {"key": "s1", "start_us": 5_000_000, "end_us": 60_000_000},
        {"key": "s2", "start_us": 60_000_000, "end_us": 120_000_000},
        {"key": "s3", "start_us": 120_000_000, "end_us": 180_000_000},
        {"key": "s4", "start_us": 180_000_000, "end_us": 235_000_000},
    ]
).to_spec()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def generate(root: Path) -> dict:
    """Write the goldens under ``root``; return the new ``goldens.json`` content."""
    envelopes = {}
    for name in INPUTS:
        envelope = audio_features((root / name).read_bytes())
        out = name.removesuffix(".opus") + ".envelope"
        (root / out).write_bytes(envelope)
        envelopes[name] = envelope
    document = align(*envelopes.values(), AlignSpec.model_validate(SPEC))
    text = json.dumps(document.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    (root / "alignment.json").write_text(text)
    files = (*INPUTS, *(n.removesuffix(".opus") + ".envelope" for n in INPUTS), "alignment.json")
    return {
        "generated_by": GENERATED_BY,
        "host": socket.gethostname(),
        "co_core": version("co-core"),
        "numpy": version("numpy"),
        "soundfile": version("soundfile"),
        "features_algorithm_version": FEATURES_ALGORITHM_VERSION,
        "align_algorithm_version": ALIGN_ALGORITHM_VERSION,
        "inputs_from": "cannobserv tests/co_core/pure/align/fixtures at v0.54.10, verbatim",
        "spec": SPEC,
        "sha256": {name: _sha256((root / name).read_bytes()) for name in files},
    }


def main(argv: list[str]) -> int:
    """Regenerate and print every digest that moved."""
    root = Path(argv[0])
    path = root / "goldens.json"
    before = json.loads(path.read_text())["sha256"] if path.exists() else {}
    goldens = generate(root)
    path.write_text(json.dumps(goldens, indent=2, sort_keys=True) + "\n")
    moved = {n: d for n, d in goldens["sha256"].items() if before.get(n) != d}
    print(f"co-core {goldens['co_core']} on {goldens['host']}: {len(moved)} moved")
    for name, digest in sorted(moved.items()):
        print(f"  {name}: {before.get(name)} -> {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
