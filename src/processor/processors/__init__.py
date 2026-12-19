"""Transforms, keyed by ``command.processor`` (spec §3).

Each entry names a pure, importable function (the spawn child imports it by name),
the outcome type the child must return, the output's media type, and how many
``extra_inputs`` its command carries. The media type is the registry's, never the
child's: ``processing_complete`` names no processor (cannobserv#861), so pairing each
processor with its output type is Processor's to keep. The names are co-core's
``ProcessorName`` vocabulary; ``extract``'s issuer is Watcher, the media transforms'
is Archiver (#197). Org adapters join later as entries here or as spec-selected
variants.
"""

from collections.abc import Callable
from dataclasses import dataclass

from co_core.pure.align import ALIGNMENT_MEDIA_TYPE, AUDIO_ENVELOPE_MEDIA_TYPE
from co_core.pure.extract.canonical import CANONICAL_TEXT_MEDIA_TYPE

from processor.processors.align import MediaOutcome, align, audio_features
from processor.processors.extract import ExtractOutcome, extract


@dataclass(frozen=True)
class Transform:
    """One processor: ``fn(input, media_type, source_spec, *extra_inputs)``."""

    fn: Callable[..., ExtractOutcome | MediaOutcome]
    outcome: type
    output_media_type: str
    extra_inputs: int


TRANSFORMS: dict[str, Transform] = {
    "extract": Transform(extract, ExtractOutcome, CANONICAL_TEXT_MEDIA_TYPE, 0),
    "audio_features": Transform(audio_features, MediaOutcome, AUDIO_ENVELOPE_MEDIA_TYPE, 0),
    "align": Transform(align, MediaOutcome, ALIGNMENT_MEDIA_TYPE, 1),
}
