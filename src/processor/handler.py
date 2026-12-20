"""One ``content.process`` command → at most one ``content.derived`` fact (spec §3, §4).

Route → validate and read the inputs → transform in the child → store → publish. The
handler decides; the consumer loop acts on the returned ``Disposition``:

- ``ack`` — a fact was published (complete, or a terminal failure).
- ``dead_letter`` — the frame is not a ``content_process`` command.
- ``leave_pending`` — infrastructure failed (``errors.is_transient``), the publish
  included: nothing published, the reclaim re-runs it. Uncapped. A non-transient
  publish failure escapes instead, and the consumer caps it: at the cap it
  publishes ``publish_gave_up``'s terminal ``dead_lettered``, then dead-letters
  (#17, #21).
- ``strike`` — the child timed out, crashed or returned something malformed, or
  something unexpected raised: nothing published, counted toward ``max_attempts``;
  on the last attempt the handler publishes ``attempts_exhausted`` instead and
  returns ``ack`` (cannobserv#887, #224). A give-up, not a verdict: it depends on
  host load and memory as well as the bytes. Not ``dead_lettered``, which is the
  consumer's escape cap, with a DLQ entry. ``extraction_error`` is the verdict
  only: the child ran the transform and it raised.

Every failure fact carries ``processor_version`` (#225), and its outcome record
logs it, as a complete fact's does.

A download that fails its checksum (``DataCorruption``) is ``input_unreadable``.

**Inputs (#197).** The command's input and each of its ``extra_inputs`` (one for
``align``, none otherwise, as the registry says) are read alike: a valid bare-hex
digest, a URI equal to one allowlisted store's ``uri_for(digest)`` (the input store,
Replicator's permanent tier, or Processor's own output store; cannobserv#861), the
bytes re-hashed. An extra input's failure says so in its ``detail``. Each transform
runs under its own timeout, and its output's media type is the registry's, by
processor, never the child's.

Order is store → publish → ack. A publish failure after a store leaves the entry
pending; the re-run finds the object already stored (write-if-absent) and publishes.
The store goes through ``store_reporting`` (cannobserv#530, #140), and the outcome
record says whether this call created the object (``output_created``; not
``created``, which is a ``LogRecord`` attribute). A log signal, never a
branch: each backend is exact one way only (GCS's ``True``, the filesystem's
``False``).
"""

import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from co_core.effects.bus import BusMessage, BusPublish
from co_core.pure.adapters.bus.envelope import to_wire
from co_core.pure.adapters.bus.streams import CONTENT_DERIVED
from co_core.pure.models.changes import (
    ContentProcessCommand,
    ProcessingCompleteEmit,
    ProcessingFailedEmit,
    ProcessingFailureReason,
)
from co_core.pure.util.blobstore import validate_fingerprint
from co_core.pure.util.hashing import bare_sha256
from google.cloud.storage.exceptions import DataCorruption

from processor._contain import Containment
from processor.child import ChildResult, transform_target
from processor.errors import is_transient
from processor.processors import TRANSFORMS, Transform
from processor.processors.extract import PROCESSOR_VERSION
from processor.stores import Stores

Action = Literal["ack", "dead_letter", "leave_pending", "strike"]

_DETAIL_MAX = 1000


@dataclass(frozen=True)
class Disposition:
    """What the consumer does with the entry, and what it logs."""

    action: Action
    reason: str  # "complete", a failure token, "transient", "strike", or a DLQ reason
    detail: str = ""
    command_id: str | None = None
    info_source_id: str | None = None
    timings: dict[str, float] = field(default_factory=dict)
    # What the command read and published, in wire form (#26): ``input_digest`` once
    # valid, and ``extra_input_digests`` once all are (#197); from a complete fact,
    # ``output_digest`` (absent when empty), ``output_size_bytes``, ``empty`` and
    # ``processor_version``; and from the store, ``output_created`` (absent when
    # empty: nothing stored; #140).
    log_fields: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Deps:
    """Everything the handler touches, injected."""

    stores: Stores
    publish: Callable[[BusPublish], Awaitable[object]]
    run_child: Callable[..., Awaitable[ChildResult]]
    clock: Callable[[], datetime]
    timeouts_s: Mapping[str, float]  # by command.processor (#197)
    rlimit_as_bytes: int
    max_attempts: int
    containment: Containment


class _Terminal(Exception):
    """A deterministic failure: publish ``processing_failed`` with this reason, ack."""

    def __init__(self, reason: ProcessingFailureReason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class _Strike(Exception):
    """A failure that may not recur: count it; fail terminally on the last attempt."""


class _Timer:
    def __init__(self) -> None:
        self.start = time.monotonic()
        self.timings: dict[str, float] = {}

    def lap(self, name: str, since: float) -> float:
        now = time.monotonic()
        self.timings[name] = round((now - since) * 1000, 1)
        return now

    def total(self) -> dict[str, float]:
        self.lap("total_ms", self.start)
        return self.timings


async def handle(message: BusMessage, *, attempt: int, deps: Deps) -> Disposition:
    """Decide one delivery. ``attempt`` is 1-based, counted by the consumer."""
    command = message.payload
    if not isinstance(command, ContentProcessCommand):
        return Disposition(
            action="dead_letter",
            reason=f"event_type {command.event_type!r} is not a content_process command",
        )

    timer = _Timer()
    ids = {"command_id": command.command_id, "info_source_id": command.info_source_id}
    log_fields = input_log_fields(command)
    created = None
    try:
        fact, created = await _derive(command, deps, timer)
    except _Terminal as exc:
        fact = _failed(command, deps, exc.reason, exc.detail)
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        if is_transient(exc):
            return Disposition(
                "leave_pending",
                "transient",
                detail,
                timings=timer.total(),
                log_fields=log_fields,
                **ids,
            )
        if attempt < deps.max_attempts:
            return Disposition(
                "strike", "strike", detail, timings=timer.total(), log_fields=log_fields, **ids
            )
        # A give-up, not a verdict: it depends on host load and memory as well as the
        # bytes (cannobserv#887, #224). A raise in the child is the verdict.
        fact = _failed(
            command, deps, "attempts_exhausted", f"gave up on attempt {attempt}: {detail}"
        )

    if isinstance(fact, ProcessingCompleteEmit):
        log_fields = {**log_fields, **_output_log_fields(fact, created)}
    else:
        log_fields = {**log_fields, "processor_version": fact.processor_version}

    since = time.monotonic()
    try:
        await deps.publish(BusPublish(topic=CONTENT_DERIVED, fields=to_wire(fact)))
    except Exception as exc:
        if not is_transient(exc):
            # WRONGTYPE, or a bug in to_wire: a retry never helps. It escapes, and
            # the consumer counts it like a strike and dead-letters at the cap.
            raise
        # Nothing published; the reclaim re-runs the command. Never a strike: the
        # work succeeded, and the broker is what failed.
        detail = f"publish failed: {type(exc).__name__}: {exc}"
        return Disposition(
            "leave_pending",
            "transient",
            detail,
            timings=timer.total(),
            log_fields=log_fields,
            **ids,
        )
    timer.lap("publish_ms", since)

    reason = "complete" if isinstance(fact, ProcessingCompleteEmit) else fact.reason
    detail = "" if isinstance(fact, ProcessingCompleteEmit) else (fact.detail or "")
    return Disposition("ack", reason, detail, timings=timer.total(), log_fields=log_fields, **ids)


def input_log_fields(command: ContentProcessCommand) -> dict[str, object]:
    """``input_digest`` for an outcome record, once it is a valid fingerprint (#26).

    Before validation it is untrusted input. A malformed one is left out, and its
    ``invalid_input`` record's ``detail`` quotes it. ``extra_input_digests`` likewise,
    only when every one is valid (#197).
    """
    fields: dict[str, object] = {}
    try:
        fields["input_digest"] = validate_fingerprint(command.input_digest)
    except ValueError:
        pass
    if command.extra_inputs:
        try:
            fields["extra_input_digests"] = [
                validate_fingerprint(extra.digest) for extra in command.extra_inputs
            ]
        except ValueError:
            pass
    return fields


def _output_log_fields(fact: ProcessingCompleteEmit, created: bool | None) -> dict[str, object]:
    # From the fact, so the record says what was published. An empty one has no digest,
    # and stored nothing, so no ``output_created`` either.
    digest = {} if fact.output_digest is None else {"output_digest": fact.output_digest}
    stored = {} if created is None else {"output_created": created}
    return (
        digest
        | {
            "output_size_bytes": fact.output_size_bytes,
            "empty": fact.empty,
            "processor_version": fact.processor_version,
        }
        | stored
    )


async def _derive(
    command: ContentProcessCommand, deps: Deps, timer: _Timer
) -> tuple[ProcessingCompleteEmit, bool | None]:
    # The fact, and whether the store created its output (None: empty, nothing stored).
    transform = TRANSFORMS.get(command.processor)
    if transform is None:
        raise _Terminal("unsupported_processor", f"no transform named {command.processor!r}")
    if len(command.extra_inputs) != transform.extra_inputs:
        raise _Terminal(
            "invalid_input",
            f"processor {command.processor!r} takes {transform.extra_inputs} extra_inputs, "
            f"got {len(command.extra_inputs)}",
        )

    since = time.monotonic()
    raw = await _read_input(command.input_uri, command.input_digest, deps, "input")
    extras = [
        await _read_input(extra.uri, extra.digest, deps, f"extra input {i}")
        for i, extra in enumerate(command.extra_inputs)
    ]
    since = timer.lap("read_ms", since)

    result = await deps.run_child(
        transform_target(transform.fn),
        (raw, command.media_type, command.source_spec, *extras),
        timeout_s=deps.timeouts_s[command.processor],
        rlimit_as_bytes=deps.rlimit_as_bytes,
        containment=deps.containment,
    )
    # "extract_ms" for every transform: the child's time (a log field since #26).
    since = timer.lap("extract_ms", since)
    if result.kind == "raised":
        raise _Terminal("extraction_error", result.detail)
    if result.kind != "ok":
        raise _Strike(f"child {result.kind}: {result.detail}")
    outcome = result.value
    if not isinstance(outcome, transform.outcome):
        raise _Strike(f"child returned {type(outcome).__name__}, not {transform.outcome.__name__}")
    return await _publishable(command, transform, outcome, deps, timer, since)


async def _publishable(
    command: ContentProcessCommand,
    transform: Transform,
    outcome: object,
    deps: Deps,
    timer: _Timer,
    since: float,
) -> tuple[ProcessingCompleteEmit, bool | None]:
    # Store (unless empty), then the fact. The media type is the registry's.
    output_uri = created = None
    if not outcome.empty:
        stored = await asyncio.to_thread(
            deps.stores.output.store_reporting,
            outcome.output,
            bare_sha256(outcome.output_digest),
            transform.output_media_type,
        )
        output_uri, created = stored.uri, stored.created
    timer.lap("store_ms", since)

    fact = ProcessingCompleteEmit(
        occurred_at=deps.clock(),
        command_id=command.command_id,
        info_source_id=command.info_source_id,
        empty=outcome.empty,
        output_digest=outcome.output_digest,
        output_uri=output_uri,
        output_size_bytes=len(outcome.output),
        output_media_type=transform.output_media_type,
        spec_fingerprint=outcome.spec_fingerprint,
        spec_schema_version=outcome.spec_schema_version,
        processor_version=outcome.processor_version,
    )
    return fact, created


async def _read_input(uri: str, digest: str, deps: Deps, which: str) -> bytes:
    """One input's bytes: a valid digest, an allowlisted store's URI, re-hashed."""
    try:
        digest = validate_fingerprint(digest)
    except ValueError as exc:
        raise _Terminal("invalid_input", f"{which}: {exc}") from exc
    # Resolved by digest, never by treating the URI as a path (cannobserv#486); the URI
    # only selects the store (cannobserv#861).
    store = next((s for s in deps.stores.readable if s.uri_for(digest) == uri), None)
    if store is None:
        raise _Terminal("invalid_input", f"{which}: uri {uri!r} is not an allowed store's")
    try:
        raw = await asyncio.to_thread(store.open, digest)
    except FileNotFoundError as exc:
        raise _Terminal("input_unreadable", f"{which}: no blob for {digest}") from exc
    except DataCorruption as exc:
        # The storage read failed its checksum, not the document: Watcher's re-fetch
        # rewrites a temp blob that really is corrupt, and is cheap if it was in transit.
        raise _Terminal(
            "input_unreadable", f"{which}: checksum mismatch on download: {exc}"
        ) from exc
    actual = hashlib.sha256(raw).hexdigest()
    if actual != digest:
        raise _Terminal("input_digest_mismatch", f"{which}: bytes hash to {actual}")
    return raw


async def publish_gave_up(command: ContentProcessCommand, deps: Deps, detail: str) -> None:
    """Publish a terminal ``dead_lettered`` for a command about to be dead-lettered.

    Without a fact, Watcher waits on the command: its reaper re-issues only once a
    later command is answered, and its health reads the silence as Processor down
    (#17, #20). ``dead_lettered`` (cannobserv#536, #21) says the fault is Processor's,
    not the spec's or the bytes'. The handler's own cap is ``attempts_exhausted``,
    with no DLQ entry (#224).
    Raises whatever the publish raises; the consumer decides.
    """
    fact = _failed(command, deps, "dead_lettered", detail)
    await deps.publish(BusPublish(topic=CONTENT_DERIVED, fields=to_wire(fact)))


def _failed(
    command: ContentProcessCommand, deps: Deps, reason: ProcessingFailureReason, detail: str
) -> ProcessingFailedEmit:
    return ProcessingFailedEmit(
        occurred_at=deps.clock(),
        command_id=command.command_id,
        info_source_id=command.info_source_id,
        reason=reason,
        terminal=True,
        detail=detail[:_DETAIL_MAX],
        # Every failure names the build, so an issuer can tie a cached one to it (#225).
        processor_version=PROCESSOR_VERSION,
    )
