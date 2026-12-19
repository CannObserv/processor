"""The media transforms ``audio_features`` and ``align`` (#197, spec §3).

Archiver issues both (cannobserv#861) for media offset calibration (CannObserv/cli#1175);
each wraps co-core's pure algorithm (``co_core.pure.align``), as ``extract`` wraps
``co_core.pure.extract``:

- ``audio_features``: one analysis copy (``analysis-audio/1``, Ogg Opus, 16 kHz mono)
  → its 100 Hz speech envelope (``AUDIO_ENVELOPE_MEDIA_TYPE``).
- ``align``: the reference's envelope (the command's input) and the target's (its one
  extra input) under an ``AlignSpec`` → the alignment document
  (``ALIGNMENT_MEDIA_TYPE``), serialized here as canonical JSON. Processor owns its JSON
  Schema, ``docs/schemas/alignment/1.json``; co-core's model is the mirror.

Pure: no I/O. ``media_type`` is accepted for the registry's one signature and ignored:
nothing dispatches on it (``audio/ogg`` for ``audio_features``, ``None`` for ``align``).

**The spec is checked here, not trusted.** co-core's model refuses an unknown key, a
float, or a bad span (``ValidationError``, a ``ValueError``). It does not hold
``algorithm_version`` to the algorithm it runs, so a spec naming another version
would run this one and report that one's fingerprint, a wrong cache key for Archiver:
:class:`UnsupportedSpecError` refuses it. Every refusal, co-core's
``AlignError`` included, is a ``ValueError``, which the child reports ``raised``: a
terminal ``extraction_error`` (spec §4).

**Two fingerprints.** The outcome's ``spec_fingerprint`` (the fact's) hashes the
command's ``source_spec`` as sent, the contract's rule. The document's hashes the
parsed spec, defaults filled in. They agree when the issuer sends ``to_spec()`` whole.
Only then does the fact's carry the algorithm version: both models default it, so a
spec that omits it (``{}``) fingerprints the same under every version.
"""

import hashlib
import json
from dataclasses import dataclass

from co_core.pure.align import (
    ALIGN_ALGORITHM_VERSION,
    FEATURES_ALGORITHM_VERSION,
    AlignmentDocument,
    AlignSpec,
    FeaturesSpec,
)
from co_core.pure.align.alignment import align as _align
from co_core.pure.align.features import audio_features as _audio_features
from co_core.pure.extract.spec_fingerprint import spec_fingerprint, spec_schema_version
from pydantic import BaseModel, ValidationError

from processor.processors.extract import PROCESSOR_VERSION


class UnsupportedSpecError(ValueError):
    """A spec this Processor cannot honour: invalid, or another algorithm version."""


@dataclass(frozen=True)
class MediaOutcome:
    """What a ``processing_complete`` fact reports, plus the bytes to store.

    The media type is not here: the parent takes it from the registry, by processor,
    never from the child.
    """

    output: bytes
    output_digest: str  # sha256:<hex>
    spec_fingerprint: str
    spec_schema_version: int
    processor_version: str

    @property
    def empty(self) -> bool:
        """Never: an envelope or a document always has bytes (its header, its fields)."""
        return False


def audio_features(raw: bytes, media_type: str | None, source_spec: dict) -> MediaOutcome:
    """An analysis copy's envelope, under a ``FeaturesSpec``."""
    _spec(FeaturesSpec, source_spec, FEATURES_ALGORITHM_VERSION)
    return _outcome(_audio_features(raw), source_spec)


def align(
    reference: bytes, media_type: str | None, source_spec: dict, target: bytes
) -> MediaOutcome:
    """The alignment document of two envelopes, under an ``AlignSpec``."""
    spec = _spec(AlignSpec, source_spec, ALIGN_ALGORITHM_VERSION)
    return _outcome(alignment_bytes(_align(reference, target, spec)), source_spec)


def alignment_bytes(document: AlignmentDocument) -> bytes:
    """Canonical JSON: sorted keys, no whitespace, UTF-8, every field written."""
    return json.dumps(
        document.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _spec[M: BaseModel](model: type[M], source_spec: dict, runs: int) -> M:
    try:
        spec = model.model_validate(source_spec)
    except ValidationError as exc:
        raise UnsupportedSpecError(f"source_spec is not a valid {model.__name__}: {exc}") from exc
    if spec.algorithm_version != runs:
        raise UnsupportedSpecError(
            f"source_spec asks {model.__name__} algorithm_version {spec.algorithm_version}; "
            f"this processor runs {runs}"
        )
    return spec


def _outcome(output: bytes, source_spec: dict) -> MediaOutcome:
    return MediaOutcome(
        output=output,
        output_digest=f"sha256:{hashlib.sha256(output).hexdigest()}",
        # Derivable: the model admitted only ints, strings and their lists.
        spec_fingerprint=spec_fingerprint(source_spec),
        spec_schema_version=spec_schema_version(source_spec),
        processor_version=PROCESSOR_VERSION,
    )
