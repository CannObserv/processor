"""The media transforms' pure core: ``audio_features`` and ``align`` (#197, spec §3, §7).

The goldens come from co-core's align API directly (``scripts/gen_align_goldens.py``),
never from Processor's code. Their bytes are ``co-processor``'s: an envelope can move
in its last bits across CPUs (co-core pins its own golden within 2e-4), so the byte
pins run there, and elsewhere the outputs are compared within that tolerance.
"""

import hashlib
import json
import re
import socket
from pathlib import Path

import numpy as np
import pytest
from co_core.pure.align import (
    ALIGN_ALGORITHM_VERSION,
    ALIGNMENT_MEDIA_TYPE,
    AUDIO_ENVELOPE_MEDIA_TYPE,
    FEATURES_ALGORITHM_VERSION,
    AlignmentDocument,
    AlignSpec,
    FeaturesSpec,
)
from co_core.pure.align.errors import FeaturesFormatError, FeaturesInputError
from co_core.pure.align.features import decode_envelope, encode_envelope
from co_core.pure.extract.spec_fingerprint import spec_fingerprint

from processor.processors import TRANSFORMS
from processor.processors.align import (
    MediaOutcome,
    UnsupportedSpecError,
    align,
    alignment_bytes,
    audio_features,
)
from processor.processors.extract import PROCESSOR_VERSION

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "align"
GOLDENS = json.loads((FIXTURES / "goldens.json").read_text())
SCHEMA = json.loads((ROOT / "docs" / "schemas" / "alignment" / "1.json").read_text())
REFERENCE = (FIXTURES / "reference.opus").read_bytes()
TARGET = (FIXTURES / "reference_aac.opus").read_bytes()
SPEC = GOLDENS["spec"]
ON_HOST = socket.gethostname() == GOLDENS["host"]
# co-core's own tolerance for its features golden (tests/co_core/pure/align/test_features.py).
ENVELOPE_ATOL = 2e-4
# What each algorithm version added to a Segment, absent from older documents:
# cannobserv#906 at version 3, cannobserv#938 at version 4.
SINCE_V3 = {"start_reason", "end_reason", "start_located", "end_located"}
SINCE_V4 = {"start_method", "end_method"}
OPTIONAL = SINCE_V3 | SINCE_V4
# The goldens of the versions before today's, verbatim: the fields and values of
# documents stored under them, which the bucket keeps forever as canonical JSON, not
# indented. Never regenerated; the generator doesn't know them. Each with its sha256
# and the fields it lacks: version 2 is co-core 0.59.0's (#239), 3 is 0.60.1's (#275).
STORED = {
    2: ("d45b50ec672875bc0a7515b5daa297dceddae9e06a43c555c5ab2cae6e12098f", OPTIONAL),
    3: ("e16094781a78587e163049ba02e0746287148b35738095c5d6d4b6a8114d5b6a", SINCE_V4),
}


def _golden(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- the goldens ---------------------------------------------------------------------


def test_goldens_are_the_pinned_co_core_and_algorithms() -> None:
    # A co-core bump or an algorithm version bump regenerates them, deliberately.
    from importlib.metadata import version

    assert GOLDENS["co_core"] == version("co-core")
    assert GOLDENS["features_algorithm_version"] == FEATURES_ALGORITHM_VERSION
    assert GOLDENS["align_algorithm_version"] == ALIGN_ALGORITHM_VERSION


def test_golden_files_are_the_recorded_bytes() -> None:
    for name, digest in GOLDENS["sha256"].items():
        assert _sha256(_golden(name)) == digest, name


def test_the_reference_envelope_is_co_cores_own_golden() -> None:
    # cannobserv tests/co_core/pure/align/test_features.py, GOLDEN_DIGESTS[1].
    assert GOLDENS["sha256"]["reference.envelope"] == (
        "e4831b6450c8765702e414e90a8f7e1c34a7bf2abf24b55b73d2acc5eeda70e1"
    )


@pytest.mark.parametrize("name", ["reference", "reference_aac"])
def test_features_reproduce_the_golden(name: str) -> None:
    outcome = audio_features((FIXTURES / f"{name}.opus").read_bytes(), "audio/ogg", {})
    golden = _golden(f"{name}.envelope")
    if ON_HOST:
        assert outcome.output == golden
        return
    header, series = decode_envelope(outcome.output)
    golden_header, golden_series = decode_envelope(golden)
    assert header == golden_header
    assert float(np.abs(series - golden_series).max()) <= ENVELOPE_ATOL


def test_align_reproduces_the_golden() -> None:
    outcome = align(_golden("reference.envelope"), None, SPEC, _golden("reference_aac.envelope"))
    golden = AlignmentDocument.model_validate_json(_golden("alignment.json"))
    if ON_HOST:
        assert outcome.output == alignment_bytes(golden)
        return
    document = AlignmentDocument.model_validate_json(outcome.output)
    assert [s.status for s in document.segments] == [s.status for s in golden.segments]
    for ours, theirs in zip(document.segments, golden.segments, strict=True):
        assert ours.start_offset == pytest.approx(theirs.start_offset, abs=1e-3)
        assert ours.end_offset == pytest.approx(theirs.end_offset, abs=1e-3)
        for name in OPTIONAL:
            assert getattr(ours, name) == getattr(theirs, name), name


@pytest.mark.skipif(not ON_HOST, reason="the byte pin is co-processor's")
def test_the_whole_chain_from_analysis_copies_is_pinned() -> None:
    reference = audio_features(REFERENCE, "audio/ogg", {}).output
    target = audio_features(TARGET, "audio/ogg", {}).output
    document = align(reference, None, SPEC, target).output
    assert _sha256(document) == _sha256(
        alignment_bytes(AlignmentDocument.model_validate_json(_golden("alignment.json")))
    )


# --- the outcome ---------------------------------------------------------------------


def test_features_outcome_reports_what_a_fact_needs() -> None:
    spec = FeaturesSpec().to_spec()
    outcome = audio_features(REFERENCE, "audio/ogg", spec)
    assert isinstance(outcome, MediaOutcome)
    assert outcome.empty is False
    assert outcome.output_digest == f"sha256:{_sha256(outcome.output)}"
    assert outcome.spec_fingerprint == spec_fingerprint(spec) == FeaturesSpec().fingerprint()
    assert outcome.spec_schema_version == 1
    assert outcome.processor_version == PROCESSOR_VERSION
    header, _ = decode_envelope(outcome.output)
    assert header.input_digest == _sha256(REFERENCE)


def test_align_outcome_is_canonical_json_of_the_document() -> None:
    outcome = align(_golden("reference.envelope"), None, SPEC, _golden("reference_aac.envelope"))
    text = outcome.output.decode("utf-8")
    parsed = json.loads(text)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert text == canonical
    assert outcome.output == alignment_bytes(AlignmentDocument.model_validate_json(text))
    assert outcome.output_digest == f"sha256:{_sha256(outcome.output)}"
    assert parsed["reference_digest"] == _sha256(_golden("reference.envelope"))
    assert parsed["target_digest"] == _sha256(_golden("reference_aac.envelope"))


def test_the_fact_fingerprints_the_commands_spec_and_the_document_the_parsed_one() -> None:
    # The contract: the fact names the spec on the command. A partial spec is valid,
    # and its defaults are filled in only for the document's own fingerprint.
    partial = {"segments": SPEC["segments"]}
    outcome = align(_golden("reference.envelope"), None, partial, _golden("reference_aac.envelope"))
    assert outcome.spec_fingerprint == spec_fingerprint(partial)
    document = json.loads(outcome.output)
    assert document["spec_fingerprint"] == AlignSpec.model_validate(partial).fingerprint()
    assert document["spec_fingerprint"] != outcome.spec_fingerprint


# --- refusals: ValueErrors, so the child reports them raised (terminal) ---------------


@pytest.mark.parametrize(
    "spec",
    [{"algorithm_version": FEATURES_ALGORITHM_VERSION + 1}, {"algorithm_version": 0}],
    ids=["newer", "older"],
)
def test_features_refuse_an_algorithm_version_they_do_not_run(spec: dict) -> None:
    with pytest.raises(UnsupportedSpecError, match="algorithm_version"):
        audio_features(REFERENCE, "audio/ogg", spec)


@pytest.mark.parametrize(
    "delta",
    [1, -1],
    # Older: at a version bump, the issuer that has not moved yet (#233).
    ids=["newer", "older"],
)
def test_align_refuses_an_algorithm_version_it_does_not_run(delta: int) -> None:
    spec = SPEC | {"algorithm_version": ALIGN_ALGORITHM_VERSION + delta}
    with pytest.raises(UnsupportedSpecError, match="algorithm_version"):
        align(_golden("reference.envelope"), None, spec, _golden("reference_aac.envelope"))


@pytest.mark.parametrize(
    "spec",
    [{"unknown": 1}, {"algorithm_version": 1.0}, {"algorithm_version": "1"}],
    ids=["extra-key", "float", "string"],
)
def test_features_refuse_a_spec_the_model_refuses(spec: dict) -> None:
    with pytest.raises(ValueError, match="FeaturesSpec"):
        audio_features(REFERENCE, "audio/ogg", spec)


@pytest.mark.parametrize(
    "spec",
    [
        {"segments": [{"key": "a", "start_us": 5.0, "end_us": 10_000_000}]},
        {"segments": [{"key": "a", "start_us": 10, "end_us": 5}]},
        {"window_ms": 10_000, "hop_ms": 20_000},
        {"min_similarity_pct": 0.5},
    ],
    ids=["float-span", "reversed", "hop-over-window", "float-pct"],
)
def test_align_refuses_a_spec_the_model_refuses(spec: dict) -> None:
    with pytest.raises(ValueError, match="AlignSpec"):
        align(_golden("reference.envelope"), None, spec, _golden("reference_aac.envelope"))


def test_features_refuse_bytes_that_are_not_audio() -> None:
    with pytest.raises(FeaturesInputError):
        audio_features(b"<html>not audio</html>", "audio/ogg", {})


def test_align_refuses_inputs_that_are_not_envelopes() -> None:
    with pytest.raises(FeaturesFormatError):
        align(REFERENCE, None, SPEC, _golden("reference_aac.envelope"))
    with pytest.raises(FeaturesFormatError):
        align(_golden("reference.envelope"), None, SPEC, b"COEV")


def test_refusals_are_value_errors() -> None:
    # The child reports any raise as `raised`, a terminal extraction_error; the type
    # matters to co-core's contract (spec §4), which classifies refusals as ValueError.
    assert issubclass(UnsupportedSpecError, ValueError)


# --- the schema Processor owns -------------------------------------------------------


def _validate(instance: object, schema: dict, path: str = "$") -> None:
    """The JSON Schema subset ``docs/schemas/alignment/1.json`` uses."""
    if "$ref" in schema:
        schema = SCHEMA["$defs"][schema["$ref"].rsplit("/", 1)[-1]]
    if "anyOf" in schema:
        errors = []
        for option in schema["anyOf"]:
            try:
                _validate(instance, option, path)
                return
            except AssertionError as exc:
                errors.append(str(exc))
        raise AssertionError(f"{path}: no anyOf branch matched: {errors}")
    if "const" in schema:
        assert instance == schema["const"], path
    if "enum" in schema:
        assert instance in schema["enum"], path
    types = schema.get("type")
    if types is not None:
        types = [types] if isinstance(types, str) else types
        checks = {
            "string": lambda v: isinstance(v, str),
            "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
            "null": lambda v: v is None,
            "array": lambda v: isinstance(v, list),
            "object": lambda v: isinstance(v, dict),
        }
        assert any(checks[t](instance) for t in types), f"{path}: {instance!r} is not {types}"
    if "pattern" in schema:
        assert re.search(schema["pattern"], instance), f"{path}: {instance!r}"
    if isinstance(instance, dict) and "properties" in schema:
        assert set(schema["required"]) <= instance.keys(), f"{path}: missing fields"
        if schema.get("additionalProperties") is False:
            assert instance.keys() <= schema["properties"].keys(), f"{path}: extra fields"
        for key, value in instance.items():
            _validate(value, schema["properties"][key], f"{path}.{key}")
    if isinstance(instance, list) and "items" in schema:
        for i, item in enumerate(instance):
            _validate(item, schema["items"], f"{path}[{i}]")


def _fields(model: type) -> set[str]:
    return set(model.model_fields)


def test_co_cores_reading_model_mirrors_the_schema() -> None:
    # Processor owns the schema; co-core's model is its mirror (the charter's Specs
    # rule). Field for field, both ways, at every level. The schema's only optional
    # fields are those versions 3 and 4 added, which stored documents lack, so
    # co-core's model must default them.
    from co_core.pure.align import Piece, SegmentAlignment, Step, TargetCoverage

    levels = [(AlignmentDocument, SCHEMA)] + [
        (model, SCHEMA["$defs"][model.__name__])
        for model in (Piece, SegmentAlignment, Step, TargetCoverage)
    ]
    for model, schema in levels:
        assert _fields(model) == set(schema["properties"]), model
        optional = set(schema["properties"]) - set(schema["required"])
        assert optional == (OPTIONAL if model is SegmentAlignment else set()), model
    defaults = {name: SegmentAlignment.model_fields[name].default for name in OPTIONAL}
    assert defaults == dict.fromkeys(OPTIONAL)


def test_every_older_version_has_its_document() -> None:
    # An algorithm version bump keeps the outgoing golden as alignment.v<n>.json, before
    # it regenerates alignment.json. Version 1's was not kept (#233).
    assert set(STORED) == set(range(2, ALIGN_ALGORITHM_VERSION))


@pytest.mark.parametrize("version", STORED)
def test_an_older_document_still_validates_and_reads(version: int) -> None:
    # Outputs are never deleted, so stored ones stay readable under the same schema.
    raw, (digest, absent) = _golden(f"alignment.v{version}.json"), STORED[version]
    assert _sha256(raw) == digest
    document = json.loads(raw)
    assert document["algorithm_version"] == version
    for segment in document["segments"]:
        assert OPTIONAL - segment.keys() == absent
    _validate(document, SCHEMA)
    read = AlignmentDocument.model_validate_json(raw)
    assert [s.start_offset for s in read.segments] == [
        s["start_offset"] for s in document["segments"]
    ]
    assert all(getattr(s, name) is None for s in read.segments for name in absent)


def test_the_golden_document_validates() -> None:
    outcome = align(_golden("reference.envelope"), None, SPEC, _golden("reference_aac.envelope"))
    _validate(json.loads(outcome.output), SCHEMA)


def _aligned(series: np.ndarray, *spans: tuple[str, int, int]) -> dict:
    """The document of the reference against ``series``, for spans in seconds."""
    header, _ = decode_envelope(_golden("reference_aac.envelope"))
    series = series.astype("<f4")
    target = encode_envelope(series, samples=series.size * 160, input_digest=header.input_digest)
    segments = [
        {"key": key, "start_us": start * 1_000_000, "end_us": end * 1_000_000}
        for key, start, end in spans
    ]
    spec = SPEC | {"segments": segments}
    return json.loads(align(_golden("reference.envelope"), None, spec, target).output)


def _noisy(series: np.ndarray, start: float, end: float) -> np.ndarray:
    """``series`` with seeded noise from ``start`` to ``end`` (s): sound no slice matches."""
    first, last = round(start * 100), round(end * 100)
    noise = np.random.default_rng(0).random(last - first)
    out = series.copy()
    out[first:last] = noise * float(series.std()) + float(series.mean())
    return out


def _boundaries(document: dict) -> dict[str, tuple[str, str | None]]:
    """Each boundary's status, and the method that gave its offset or why it has none.

    Holds what version 4 promises of every boundary on the way: a method exactly when
    it has an offset, a reason exactly when it doesn't, and no peak ratio on a fine
    match, whose counts are slices (cannobserv#938).
    """
    boundaries = {}
    for segment in document["segments"]:
        for side in ("start", "end"):
            of = {
                name: segment[f"{side}_{name}"]
                for name in ("status", "offset", "method", "reason", "windows", "peak_ratio")
            }
            key = f"{segment['key']}.{side}"
            refused = of["status"] == "refused"
            assert (of["offset"] is None) == (of["method"] is None) == refused, key
            assert (of["reason"] is not None) == refused, key
            if of["method"] == "fine":
                assert of["peak_ratio"] is None and of["windows"] <= 12, key
            if of["method"] == "windows":
                assert of["peak_ratio"] is not None, key
            boundaries[key] = (of["status"], of["reason"] if refused else of["method"])
    return boundaries


FINE = ("measured", "fine")


def _target() -> tuple[np.ndarray, np.ndarray]:
    """The target's envelope, whole and with 20 s cut out at 120 s."""
    _, series = decode_envelope(_golden("reference_aac.envelope"))
    return series, np.concatenate([series[:12_000], series[14_000:]])


def test_a_document_with_steps_and_refusals_validates() -> None:
    # The golden has neither steps nor refusals, so no reason appears in it.
    _, cut = _target()

    # Inside b, whose end has no matching sound of its own, and meets no Segment.
    inside = _aligned(_noisy(cut, 124, 125), ("a", 5, 118), ("b", 118, 145), ("e", 146, 235))
    assert inside["steps"], "the cut should show as a step"
    assert _boundaries(inside) == {
        "a.start": FINE,
        "a.end": FINE,
        "b.start": FINE,
        "b.end": ("refused", "cut_short"),
        "e.start": FINE,
        "e.end": FINE,
    }
    _validate(inside, SCHEMA)

    # In the cut itself, where the target has no sound to match.
    across = _aligned(cut, ("c", 5, 130), ("d", 130, 235))
    assert _boundaries(across) == {
        "c.start": FINE,
        "c.end": ("refused", "blind"),
        "d.start": ("refused", "blind"),
        "d.end": FINE,
    }
    _validate(across, SCHEMA)


def test_a_document_with_inherited_boundaries_validates() -> None:
    # Noise beside a boundary stops its fine match, which would otherwise measure it.
    series, cut = _target()

    # b is short and wholly in the noise, between two neighbours that agree.
    between = _aligned(_noisy(series, 114, 126), ("a", 5, 116), ("b", 116, 124), ("c", 124, 235))
    assert _boundaries(between) == {
        "a.start": FINE,
        "a.end": ("measured", "windows"),
        "b.start": ("inherited", "neighbours"),
        "b.end": ("inherited", "neighbours"),
        "c.start": ("measured", "windows"),
        "c.end": FINE,
    }
    _validate(between, SCHEMA)

    # Where a and b meet, before the cut, only a's side has sound that matches.
    shared = _aligned(_noisy(cut, 118.3, 120), ("a", 5, 118), ("b", 118, 145), ("e", 145, 235))
    assert _boundaries(shared) == {
        "a.start": FINE,
        "a.end": FINE,
        "b.start": ("inherited", "shared"),
        "b.end": FINE,
        "e.start": FINE,
        "e.end": FINE,
    }
    a, b, _ = shared["segments"]
    assert b["start_offset"] == a["end_offset"]
    _validate(shared, SCHEMA)


def test_a_boundary_the_target_never_reaches_says_so_and_validates() -> None:
    # The target stops at 200 s, the last Segment at 235 s.
    series, _ = _target()
    document = _aligned(series[:20_000], ("a", 5, 100), ("b", 100, 180), ("c", 180, 235))
    refused = {k: v for k, v in _boundaries(document).items() if v[0] == "refused"}
    assert refused == {"c.end": ("refused", "outside")}
    last = document["segments"][-1]
    assert last["end_offset"] is None and last["end_located"] == 0
    _validate(document, SCHEMA)


@pytest.mark.parametrize("name", ["reason", "method"])
def test_the_schema_admits_a_value_it_does_not_know(name: str) -> None:
    # A later version may add one (cannobserv#906, cannobserv#938): a string, not an enum.
    document = json.loads(_golden("alignment.v2.json"))
    segment = document["segments"][0]
    for side in ("start", "end"):
        for value in ("something_new", None):
            new = segment | {f"{side}_{name}": value}
            _validate(document | {"segments": [new]}, SCHEMA)
        with pytest.raises(AssertionError):
            _validate(document | {"segments": [segment | {f"{side}_{name}": 1}]}, SCHEMA)


def test_the_schema_refuses_a_count_that_is_not_an_integer() -> None:
    document = json.loads(_golden("alignment.v2.json"))
    segment = document["segments"][0]
    for wrong in ("3", 1.5):
        with pytest.raises(AssertionError):
            _validate(document | {"segments": [segment | {"end_located": wrong}]}, SCHEMA)


def test_what_processor_writes_always_carries_the_optional_fields() -> None:
    # Optional for a reader of old documents, never for the writer.
    outcome = align(_golden("reference.envelope"), None, SPEC, _golden("reference_aac.envelope"))
    for segment in json.loads(outcome.output)["segments"]:
        assert OPTIONAL <= segment.keys()


def test_the_validator_refuses_what_the_schema_refuses() -> None:
    # Control: the hand-rolled validator is not vacuous.
    document = json.loads(
        align(_golden("reference.envelope"), None, SPEC, _golden("reference_aac.envelope")).output
    )
    for broken in (
        document | {"extra": 1},
        {k: v for k, v in document.items() if k != "windows"},
        document | {"reference_digest": "sha256:" + document["reference_digest"]},
        document | {"schema_version": 2},
        document | {"segments": [document["segments"][0] | {"status": "guessed"}]},
    ):
        with pytest.raises(AssertionError):
            _validate(broken, SCHEMA)


# --- the registry --------------------------------------------------------------------


def test_registry_pairs_each_media_processor_with_its_output_type() -> None:
    # The fact names no processor (#861): the pairing is Processor's, kept here.
    features, aligner = TRANSFORMS["audio_features"], TRANSFORMS["align"]
    assert (features.fn, features.outcome, features.extra_inputs) == (
        audio_features,
        MediaOutcome,
        0,
    )
    assert features.output_media_type == AUDIO_ENVELOPE_MEDIA_TYPE
    assert (aligner.fn, aligner.outcome, aligner.extra_inputs) == (align, MediaOutcome, 1)
    assert aligner.output_media_type == ALIGNMENT_MEDIA_TYPE


def test_the_registry_is_co_cores_processor_vocabulary() -> None:
    from typing import get_args

    from co_core.pure.models.changes import ProcessorName

    assert set(TRANSFORMS) == set(get_args(ProcessorName))


def test_the_media_core_does_no_io(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins
    import socket as socket_module

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("the pure core did I/O")

    reference, target = _golden("reference.envelope"), _golden("reference_aac.envelope")
    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(socket_module, "socket", refuse)
    audio_features(REFERENCE, "audio/ogg", {})
    align(reference, None, SPEC, target)
