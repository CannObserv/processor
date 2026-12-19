"""Smoke test: the media transforms through Processor's consumer loop on the scratch bus (#197).

Run it on ``co-processor`` as ``exedev``, with two analysis copies (``analysis-audio/1``:
Ogg Opus, mono, 16 kHz) of one event, a reference and a target:

    .venv/bin/python scripts/smoke_align.py REFERENCE.opus TARGET.opus [--segment-s 180]

What is real, and what is not:

- **Bus:** the scratch ``valkey-server`` (``redis://localhost:6379/14``), never the
  broker, as in ``smoke_scratch_bus.py``: any other host is refused, and so is a db
  already holding the streams. The script deletes its streams afterwards.
- **Loop:** the real ``Consumer`` and the real child, contained (``required`` unless
  ``--containment off``). Three commands, shaped as Archiver issues them
  (``ContentProcessCommandEmit``): ``audio_features`` for each copy, then ``align`` of the
  two envelopes, its Segments every ``--segment-s`` seconds of the reference.
- **Stores:** local, in a temporary directory: the copies in a permanent store (as
  ``co-gcs-replicator``), the envelopes and the document in an output store (as
  ``co-gcs-processor``), which ``align`` reads back. No bucket is touched: the reader
  grant on ``co-gcs-replicator`` is the operator's (CannObserv/cli#1558), and the output
  bucket keeps whatever it is given, forever.

It passes when all three facts are ``complete`` with their processor's media type, every
entry is acked, each stored object hashes to its digest, and each output is byte for
byte what ``co_core.pure.align`` computes in-process on the same bytes (the CannObserv/
cli#1557 harness's own call). It prints the document's summary as JSON.
"""

import argparse
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from co_core.pure.adapters.bus.envelope import from_wire, to_wire
from co_core.pure.adapters.bus.streams import CONTENT_DERIVED, CONTENT_PROCESS, dlq_name
from co_core.pure.align import (
    ALIGNMENT_MEDIA_TYPE,
    ANALYSIS_AUDIO_MEDIA_TYPE,
    AUDIO_ENVELOPE_MEDIA_TYPE,
    AlignSpec,
    FeaturesSpec,
    read_header,
)
from co_core.pure.align.alignment import align as co_core_align
from co_core.pure.align.features import audio_features as co_core_features
from co_core.pure.models.changes import ContentProcessCommandEmit, ProcessingCompleteEvent
from co_core.pure.util.hashing import bare_sha256
from co_core_aio.bus import AsyncBusPublisher
from co_core_sync.drivers.blobstore.local import LocalBlobStore

from processor._contain import Containment
from processor.build import build_id
from processor.child import run_in_child
from processor.consumer import Consumer, redis_client
from processor.handler import Deps
from processor.processors.align import alignment_bytes
from processor.processors.extract import PROCESSOR_VERSION
from processor.settings import GiB
from processor.stores import Stores

SCRATCH_URL = "redis://localhost:6379/14"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_STREAMS = (CONTENT_PROCESS, CONTENT_DERIVED, dlq_name(CONTENT_PROCESS))
# The production defaults (settings.py): the smoke runs under the timeouts it ships.
TIMEOUTS = {"extract": 120, "audio_features": 120, "align": 240}


def segments(duration_s: float, every_s: int) -> list[dict]:
    """Segment spans every ``every_s`` seconds over ``duration_s``, in microseconds."""
    end_us = int(duration_s * 1_000_000)
    starts = range(0, end_us, every_s * 1_000_000)
    return [
        {
            "key": f"seg{i:03d}",
            "start_us": start,
            "end_us": min(start + every_s * 1_000_000, end_us),
        }
        for i, start in enumerate(starts)
    ]


async def smoke(
    redis_url: str,
    reference: bytes,
    target: bytes,
    root: Path,
    *,
    containment: Containment,
    segment_s: int = 180,
) -> dict:
    """Run both copies through the consumer on ``redis_url``; return the verified summary."""
    if urlparse(redis_url).hostname not in _LOCAL_HOSTS:
        raise ValueError(f"not the scratch bus: {redis_url!r}")
    client = redis_client(redis_url, read_block_ms=1000)
    try:
        if await client.exists(*_STREAMS):
            raise RuntimeError(f"scratch db not empty: it already holds {_STREAMS}")
        try:
            return await _round_trip(client, reference, target, root, containment, segment_s)
        finally:
            await client.delete(*_STREAMS)
    finally:
        await client.aclose()


async def _round_trip(client, reference, target, root, containment, segment_s) -> dict:
    permanent, output = LocalBlobStore(root / "permanent"), LocalBlobStore(root / "output")
    consumer = Consumer(
        client,
        Deps(
            stores=Stores(input=LocalBlobStore(root / "input"), output=output, permanent=permanent),
            publish=AsyncBusPublisher(client).execute,
            run_child=run_in_child,
            clock=lambda: datetime.now(UTC),
            timeouts_s=TIMEOUTS,
            rlimit_as_bytes=3 * GiB,
            max_attempts=3,
            containment=containment,
        ),
        consumer_name="smoke",
        read_block_ms=1000,
        reclaim_min_idle_ms=600_000,
        reclaim_interval_s=3600,
    )
    await consumer.start()
    timings: dict[str, float] = {}

    async def issue(name: str, **fields) -> ProcessingCompleteEvent:
        command = ContentProcessCommandEmit(
            occurred_at=datetime.now(UTC),
            command_id=f"smoke-{name}-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}",
            info_source_id="smoke",
            **fields,
        )
        await client.xadd(CONTENT_PROCESS, to_wire(command))
        started = time.monotonic()
        await consumer.step()
        timings[name] = round(time.monotonic() - started, 3)
        fact = (await _facts(client))[-1]
        if not isinstance(fact, ProcessingCompleteEvent) or fact.command_id != command.command_id:
            raise RuntimeError(f"{name}: expected its complete fact, got {fact!r}")
        stored = output.open(bare_sha256(fact.output_digest))
        if hashlib.sha256(stored).hexdigest() != bare_sha256(fact.output_digest):
            raise RuntimeError(f"{name}: stored object does not hash to its digest")
        return fact

    envelopes = []
    for name, copy in (("features_reference", reference), ("features_target", target)):
        digest = hashlib.sha256(copy).hexdigest()
        permanent.store(copy, digest, ANALYSIS_AUDIO_MEDIA_TYPE)
        fact = await issue(
            name,
            input_uri=permanent.uri_for(digest),
            input_digest=digest,
            processor="audio_features",
            source_spec=FeaturesSpec().to_spec(),
            media_type=ANALYSIS_AUDIO_MEDIA_TYPE,
        )
        _expect(fact, AUDIO_ENVELOPE_MEDIA_TYPE, name)
        envelope = output.open(bare_sha256(fact.output_digest))
        if envelope != co_core_features(copy):
            raise RuntimeError(f"{name}: the envelope differs from co-core's in-process")
        envelopes.append(envelope)

    header, _ = read_header(envelopes[0])
    spec = AlignSpec(segments=segments(header.duration_s, segment_s))
    ref, tgt = (hashlib.sha256(e).hexdigest() for e in envelopes)
    fact = await issue(
        "align",
        input_uri=output.uri_for(ref),
        input_digest=ref,
        processor="align",
        source_spec=spec.to_spec(),
        media_type=None,
        extra_inputs=[{"uri": output.uri_for(tgt), "digest": tgt}],
    )
    _expect(fact, ALIGNMENT_MEDIA_TYPE, "align")
    document = output.open(bare_sha256(fact.output_digest))
    if document != alignment_bytes(co_core_align(*envelopes, spec)):
        raise RuntimeError("align: the document differs from co-core's in-process")

    (group,) = await client.xinfo_groups(CONTENT_PROCESS)
    if group["pending"] != 0:
        raise RuntimeError(f"entries not acked: {group['pending']} pending")
    return _summary(json.loads(document), fact, timings)


def _expect(fact: ProcessingCompleteEvent, media_type: str, name: str) -> None:
    if fact.output_media_type != media_type or fact.processor_version != PROCESSOR_VERSION:
        raise RuntimeError(
            f"{name}: {fact.output_media_type} / {fact.processor_version}, expected "
            f"{media_type} / {PROCESSOR_VERSION}"
        )


async def _facts(client) -> list:
    entries = await client.xrange(CONTENT_DERIVED)
    return [from_wire(_decode(fields), topic=CONTENT_DERIVED).payload for _id, fields in entries]


def _decode(fields: dict) -> dict[str, str]:
    return {
        (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
        for k, v in fields.items()
    }


def _summary(document: dict, fact: ProcessingCompleteEvent, timings: dict) -> dict:
    statuses: dict[str, int] = {}
    for segment in document["segments"]:
        statuses[segment["status"]] = statuses.get(segment["status"], 0) + 1
    return {
        "result": "pass",
        "processor_version": fact.processor_version,
        "alignment_digest": fact.output_digest,
        "spec_fingerprint": fact.spec_fingerprint,
        "reference_audio_digest": document["reference_audio_digest"],
        "target_audio_digest": document["target_audio_digest"],
        "durations_s": [document["reference_duration"], document["target_duration"]],
        "windows_located": f"{document['windows_located']}/{document['windows']}",
        "segments": statuses,
        "offsets": {
            s["key"]: [s["start_offset"], s["end_offset"], s["start_uncertainty"]]
            for s in document["segments"]
        },
        "steps": [[s["ref_time"], s["size"]] for s in document["steps"]],
        "target_coverage": document["target_coverage"],
        "timings_s": timings,
    }


def main() -> int:
    """CLI: two analysis copies, the scratch bus, local stores."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reference", type=Path, help="the reference's analysis copy")
    parser.add_argument("target", type=Path, help="the target's analysis copy")
    parser.add_argument("--segment-s", type=int, default=180, help="Segment length, seconds")
    parser.add_argument("--bus-url", default=SCRATCH_URL, help="the scratch valkey-server")
    parser.add_argument("--containment", choices=["required", "off"], default="required")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        summary = asyncio.run(
            smoke(
                args.bus_url,
                args.reference.read_bytes(),
                args.target.read_bytes(),
                Path(tmp),
                containment=args.containment,
                segment_s=args.segment_s,
            )
        )
    print(json.dumps(summary | {"build": build_id(), "child_containment": args.containment}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
