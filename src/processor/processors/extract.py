"""The ``extract`` transform: raw bytes + one ``source_spec`` → canonical text (spec §3).

Pure: no I/O. The golden-digest parity target against co-core's pure extract API
(``tests/fixtures/parity``, #47). Extractor exceptions propagate unclassified, a spec
co-core refuses (``UnsupportedExtractionError``, #29) among them; the child runner
reports them as ``extraction_error``.
"""

from dataclasses import dataclass

from co_core.pure.extract.canonical import (
    canonical_text,
    canonical_text_fingerprint,
    processor_version,
)
from co_core.pure.extract.dispatch import extractor_for_config
from co_core.pure.extract.extraction_defaults import extraction_config_from_spec
from co_core.pure.extract.media_type import extraction_overrides_for_essence
from co_core.pure.extract.spec_fingerprint import spec_fingerprint, spec_schema_version

# Bump by hand when output can move in a way co-core's version cannot see (spec §5):
# Processor's own logic (config merging, dispatch), or the locked extraction stack
# moving outside a co-core bump (tests/test_pin.py's EXTRACTION_STACK). 1 matched
# Watcher's LOCAL_EXTRACTION_GENERATION at the cutover; 2 is pypdf 6.19.0 -> 6.21.2 (#71);
# 3 is pypdf 6.21.2 -> 6.21.4 (#112); 4 is soupsieve 2.10 -> 4.1.1 (#138).
LOCAL_GENERATION = 4
PROCESSOR_VERSION = processor_version(LOCAL_GENERATION)


@dataclass(frozen=True)
class ExtractOutcome:
    """What a ``processing_complete`` fact reports, plus the bytes to store."""

    text: bytes
    output_digest: str | None  # sha256:<hex>; None when empty
    empty: bool  # canonical_text(chunks) == b"", not "no chunks": a jsonpath can match ""
    spec_fingerprint: str | None  # None when co-core cannot derive one
    spec_schema_version: int
    processor_version: str

    @property
    def output(self) -> bytes:
        """The bytes to store: ``text``, by the name every outcome shares (#197)."""
        return self.text


def extract(raw: bytes, media_type: str | None, source_spec: dict) -> ExtractOutcome:
    """Extract canonical text from ``raw`` under one spec, dispatched on the spec's
    config, then ``media_type``.

    ``raw_bytes`` is the spec's choice, whatever the type: the text is the input's own
    ``sha256:<hex>`` (#245). ``media_type`` is the essence the issuer already resolved
    (cannobserv#486 D1): never re-resolved or sniffed here. Unknown or ``None``
    dispatches to HTML; a type co-core knows holds no text, such as a Word file, is
    empty.
    """
    config = {
        **extraction_config_from_spec(source_spec),
        **extraction_overrides_for_essence(media_type),
    }
    chunks = extractor_for_config(config, media_type).extract(raw, config=config).chunks
    text = canonical_text(chunks)
    empty = text == b""
    return ExtractOutcome(
        text=text,
        output_digest=None if empty else canonical_text_fingerprint(chunks),
        empty=empty,
        spec_fingerprint=_spec_fingerprint_or_none(source_spec),
        spec_schema_version=spec_schema_version(source_spec),
        processor_version=PROCESSOR_VERSION,
    )


def _spec_fingerprint_or_none(source_spec: dict) -> str | None:
    """co-core's spec identity, or ``None`` if it raises (``SpecFingerprintError`` is a
    ``ValueError``) — the field is a diagnostic, as on Watcher's side."""
    try:
        return spec_fingerprint(source_spec)
    except ValueError:
        return None
