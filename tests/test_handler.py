"""The per-message handler: spec §4's failure table, one test per row, plus ordering."""

import hashlib
import importlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from co_core.effects.bus import BusMessage, BusPublish
from co_core.pure.adapters.bus.envelope import from_wire
from co_core.pure.adapters.bus.streams import CONTENT_DERIVED, CONTENT_PROCESS
from co_core.pure.align import (
    ALIGN_ALGORITHM_VERSION,
    ALIGNMENT_MEDIA_TYPE,
    ANALYSIS_AUDIO_MEDIA_TYPE,
    AUDIO_ENVELOPE_MEDIA_TYPE,
    AlignSpec,
    FeaturesSpec,
)
from co_core.pure.extract.canonical import CANONICAL_TEXT_MEDIA_TYPE
from co_core.pure.extract.spec_fingerprint import spec_fingerprint
from co_core.pure.models.changes import (
    BlobAvailableEvent,
    ContentProcessCommand,
    ProcessingCompleteEvent,
    ProcessingFailedEvent,
)
from co_core.pure.util.hashing import bare_sha256
from co_core_sync.drivers.blobstore.local import LocalBlobStore
from google.api_core import exceptions as gapi
from google.auth import exceptions as gauth
from google.cloud.storage.exceptions import DataCorruption
from redis import exceptions as rx

from processor._contain import Containment, strongest_available
from processor.child import ChildResult, run_in_child
from processor.handler import Deps, Disposition, handle, publish_gave_up
from processor.processors.align import MediaOutcome, audio_features
from processor.processors.extract import PROCESSOR_VERSION, ExtractOutcome, extract
from processor.stores import Stores

CORPUS = Path(__file__).resolve().parent / "fixtures" / "parity"
HTML = (CORPUS / "inputs" / "agenda.html").read_bytes()
BLANK_PDF = (CORPUS / "inputs" / "scanned.pdf").read_bytes()
SCAN_PDF = (CORPUS / "inputs" / "scanned_3_pages.pdf").read_bytes()
SPEC = {"extraction": {"algorithm": "css", "selector": "#main"}}
NOW = datetime(2026, 9, 30, 12, 0, tzinfo=UTC)
GiB = 1024**3
MEDIA = Path(__file__).resolve().parent / "fixtures" / "align"
ANALYSIS_COPY = (MEDIA / "reference.opus").read_bytes()
REF_ENVELOPE = (MEDIA / "reference.envelope").read_bytes()
TGT_ENVELOPE = (MEDIA / "reference_aac.envelope").read_bytes()
ALIGN_SPEC = AlignSpec(
    segments=[{"key": "s1", "start_us": 5_000_000, "end_us": 120_000_000}]
).to_spec()
TIMEOUTS = {"extract": 120.0, "audio_features": 111.0, "align": 222.0}


async def inprocess_child(target: str, args: tuple, **_: object) -> ChildResult:
    """The child's contract without the process: fast, for every row but the child's own."""
    module, _, name = target.partition(":")
    try:
        return ChildResult(kind="ok", value=getattr(importlib.import_module(module), name)(*args))
    except Exception as exc:
        return ChildResult(kind="raised", detail=f"{type(exc).__name__}: {exc}")


def fixed_child(result: ChildResult):
    async def run(*_a: object, **_k: object) -> ChildResult:
        return result

    return run


class FakePublisher:
    def __init__(self) -> None:
        self.effects: list[BusPublish] = []
        self.fail: BaseException | None = None
        self.before: list = []

    async def __call__(self, effect: BusPublish) -> None:
        for hook in self.before:
            hook(effect)
        if self.fail is not None:
            raise self.fail
        self.effects.append(effect)

    @property
    def facts(self) -> list:
        assert all(e.topic == CONTENT_DERIVED for e in self.effects)
        return [from_wire(dict(e.fields), topic=CONTENT_DERIVED).payload for e in self.effects]


class FlakyStore:
    """A store whose named method raises ``exc`` (or returns ``returns`` from ``open``)."""

    def __init__(self, inner, *, method: str, exc=None, returns: bytes | None = None) -> None:
        self._inner, self._method, self._exc, self._returns = inner, method, exc, returns

    def __getattr__(self, name: str):
        attr = getattr(self._inner, name)
        if name != self._method:
            return attr

        def replaced(*args, **kwargs):
            if self._exc is not None:
                raise self._exc
            return self._returns

        return replaced


@dataclass
class Harness:
    input: LocalBlobStore
    output: LocalBlobStore
    permanent: LocalBlobStore
    publisher: FakePublisher = field(default_factory=FakePublisher)
    run_child: object = inprocess_child
    containment: Containment = field(default_factory=strongest_available)
    input_override: object = None
    output_override: object = None
    permanent_override: object = None

    @property
    def deps(self) -> Deps:
        return Deps(
            stores=Stores(
                input=self.input_override or self.input,
                output=self.output_override or self.output,
                permanent=self.permanent_override or self.permanent,
            ),
            publish=self.publisher,
            run_child=self.run_child,
            clock=lambda: NOW,
            timeouts_s=TIMEOUTS,
            rlimit_as_bytes=3 * GiB,
            max_attempts=3,
            containment=self.containment,
        )

    def message(self, raw: bytes = HTML, *, store: bool = True, **overrides) -> BusMessage:
        digest = hashlib.sha256(raw).hexdigest()
        if store:
            self.input.store(raw, digest, "text/html")
        fields = {
            "occurred_at": NOW,
            "command_id": "cmd-1",
            "info_source_id": "src-1",
            "input_uri": self.input.uri_for(digest),
            "input_digest": digest,
            "processor": "extract",
            "source_spec": SPEC,
            "media_type": "text/html",
        } | overrides
        command = ContentProcessCommand(**fields)
        return BusMessage(topic=CONTENT_PROCESS, message_id="1-0", fields={}, payload=command)

    def features_message(self, raw: bytes = ANALYSIS_COPY, **overrides) -> BusMessage:
        """An Archiver ``audio_features`` command: the analysis copy, in the permanent store."""
        digest = hashlib.sha256(raw).hexdigest()
        self.permanent.store(raw, digest, ANALYSIS_AUDIO_MEDIA_TYPE)
        return self.message(
            store=False,
            **{
                "input_uri": self.permanent.uri_for(digest),
                "input_digest": digest,
                "processor": "audio_features",
                "source_spec": FeaturesSpec().to_spec(),
                "media_type": ANALYSIS_AUDIO_MEDIA_TYPE,
            }
            | overrides,
        )

    def align_message(self, **overrides) -> BusMessage:
        """An Archiver ``align`` command: both envelopes, in Processor's own output store."""
        ref, tgt = (hashlib.sha256(b).hexdigest() for b in (REF_ENVELOPE, TGT_ENVELOPE))
        self.output.store(REF_ENVELOPE, ref, AUDIO_ENVELOPE_MEDIA_TYPE)
        self.output.store(TGT_ENVELOPE, tgt, AUDIO_ENVELOPE_MEDIA_TYPE)
        return self.message(
            store=False,
            **{
                "input_uri": self.output.uri_for(ref),
                "input_digest": ref,
                "processor": "align",
                "source_spec": ALIGN_SPEC,
                "media_type": None,
                "extra_inputs": [{"uri": self.output.uri_for(tgt), "digest": tgt}],
            }
            | overrides,
        )

    async def run(self, message: BusMessage, attempt: int = 1) -> Disposition:
        return await handle(message, attempt=attempt, deps=self.deps)

    def only_failure(self) -> ProcessingFailedEvent:
        (fact,) = self.publisher.facts
        assert isinstance(fact, ProcessingFailedEvent)
        assert fact.terminal is True
        assert (fact.command_id, fact.info_source_id) == ("cmd-1", "src-1")
        return fact


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(
        input=LocalBlobStore(tmp_path / "in"),
        output=LocalBlobStore(tmp_path / "out"),
        permanent=LocalBlobStore(tmp_path / "permanent"),
    )


# --- success -------------------------------------------------------------------------


async def test_complete_stores_then_publishes_then_acks(h: Harness) -> None:
    expected = extract(HTML, "text/html", SPEC)
    key = bare_sha256(expected.output_digest)

    def stored_before_publish(_effect: BusPublish) -> None:
        assert h.output.exists(key), "published before stored"

    h.publisher.before.append(stored_before_publish)

    disposition = await h.run(h.message())

    assert disposition.action == "ack"
    (fact,) = h.publisher.facts
    assert isinstance(fact, ProcessingCompleteEvent)
    assert fact.command_id == "cmd-1" and fact.info_source_id == "src-1"
    assert fact.empty is False
    assert fact.output_digest == expected.output_digest
    assert fact.output_uri == h.output.uri_for(key)
    assert fact.output_size_bytes == len(expected.text)
    assert fact.output_media_type == CANONICAL_TEXT_MEDIA_TYPE
    assert fact.spec_fingerprint == expected.spec_fingerprint
    assert fact.spec_schema_version == 1
    assert fact.processor_version == PROCESSOR_VERSION
    assert fact.occurred_at == NOW
    assert h.output.open(key) == expected.text
    assert h.publisher.effects[0].fields["key"] == f"cmd-1:{NOW.isoformat()}"


async def test_empty_stores_nothing(h: Harness) -> None:
    disposition = await h.run(h.message(BLANK_PDF, media_type="application/pdf", source_spec={}))
    assert disposition.action == "ack"
    (fact,) = h.publisher.facts
    assert fact.empty is True
    assert (fact.output_digest, fact.output_uri, fact.output_size_bytes) == (None, None, 0)
    assert not any(h.output.root.rglob("*.bin"))


async def test_a_scan_is_empty_under_full_page_and_stores_its_digest_under_raw_bytes(
    h: Harness,
) -> None:
    # #245's done-when, a [full_page, raw_bytes] spec list as its issuer walks it, through
    # the real child.
    h.run_child = run_in_child
    for algorithm in ("full_page", "raw_bytes"):
        message = h.message(
            SCAN_PDF,
            media_type="application/pdf",
            source_spec={"extraction": {"algorithm": algorithm}},
        )
        assert (await h.run(message)).action == "ack"
    text, digest = h.publisher.facts
    assert (text.empty, text.output_uri) == (True, None)
    assert digest.empty is False
    (stored,) = h.output.root.rglob("*.bin")
    assert stored.read_text() == "sha256:" + hashlib.sha256(SCAN_PDF).hexdigest()
    assert digest.output_digest == "sha256:" + hashlib.sha256(stored.read_bytes()).hexdigest()


async def test_underivable_spec_fingerprint_is_none(h: Harness) -> None:
    await h.run(h.message(source_spec={"extraction": {"algorithm": "full_page"}, "w": 0.5}))
    (fact,) = h.publisher.facts
    assert fact.spec_fingerprint is None and fact.empty is False


async def test_the_real_child_runs_the_transform(h: Harness) -> None:
    h.run_child = run_in_child
    assert (await h.run(h.message())).action == "ack"
    (fact,) = h.publisher.facts
    assert fact.output_digest == extract(HTML, "text/html", SPEC).output_digest


# --- terminal failures: publish processing_failed, ack -------------------------------


async def test_a_foreign_event_type_is_dead_lettered(h: Harness) -> None:
    foreign = BlobAvailableEvent.model_construct(event_type="blob_available")
    message = BusMessage(topic=CONTENT_PROCESS, message_id="1-0", fields={}, payload=foreign)
    disposition = await h.run(message)
    assert disposition.action == "dead_letter"
    assert h.publisher.effects == []


async def test_unsupported_processor(h: Harness) -> None:
    assert (await h.run(h.message(processor="ocr"))).action == "ack"
    assert h.only_failure().reason == "unsupported_processor"


@pytest.mark.parametrize("digest", ["AB" * 32, "sha256:" + "ab" * 32, "nothex"])
async def test_malformed_digest_is_invalid_input(h: Harness, digest: str) -> None:
    assert (await h.run(h.message(input_digest=digest, store=False))).action == "ack"
    assert h.only_failure().reason == "invalid_input"


async def test_an_input_uri_the_store_does_not_recognize_is_invalid_input(h: Harness) -> None:
    message = h.message(input_uri="gs://someone-elses-bucket/blobs/x.bin")
    assert (await h.run(message)).action == "ack"
    assert h.only_failure().reason == "invalid_input"


async def test_input_bytes_gone(h: Harness) -> None:
    assert (await h.run(h.message(store=False))).action == "ack"
    assert h.only_failure().reason == "input_unreadable"


async def test_a_checksum_mismatch_on_download_is_input_unreadable(h: Harness) -> None:
    # The storage read failed, not the document: Watcher's re-fetch rewrites a temp
    # blob that really is corrupt, and costs one cheap fetch if it was only in transit.
    h.input_override = FlakyStore(h.input, method="open", exc=DataCorruption(None, "crc32c"))
    assert (await h.run(h.message(), attempt=1)).action == "ack"
    failure = h.only_failure()
    assert failure.reason == "input_unreadable" and "checksum" in failure.detail


async def test_bytes_that_hash_differently(h: Harness) -> None:
    h.input_override = FlakyStore(h.input, method="open", returns=b"tampered")
    assert (await h.run(h.message())).action == "ack"
    assert h.only_failure().reason == "input_digest_mismatch"


@pytest.mark.parametrize("detail", ["ValueError: bad xref", "MemoryError: "])
async def test_extractor_raises(h: Harness, detail: str) -> None:
    h.run_child = fixed_child(ChildResult(kind="raised", detail=detail))
    assert (await h.run(h.message())).action == "ack"
    failure = h.only_failure()
    assert failure.reason == "extraction_error"
    assert detail.split(":")[0] in failure.detail


# --- the child's timeout / crash: strikes, then a terminal failure -------------------


@pytest.mark.parametrize(
    "result",
    [
        ChildResult(kind="timeout", detail="no result after 120s"),
        ChildResult(kind="crashed", detail="exit status -9", returncode=-9),
        ChildResult(kind="ok", value=object()),  # not the transform's outcome type
    ],
    ids=["timeout", "crash", "malformed"],
)
async def test_child_failures_strike_then_give_up_on_the_last_attempt(
    h: Harness, result: ChildResult
) -> None:
    h.run_child = fixed_child(result)
    for attempt in (1, 2):
        disposition = await h.run(h.message(), attempt=attempt)
        assert disposition.action == "strike"
        assert h.publisher.effects == []
    assert (await h.run(h.message(), attempt=3)).action == "ack"
    failure = h.only_failure()
    # A give-up, not a verdict: it depends on host load and memory (cannobserv#887, #224).
    assert failure.reason == "attempts_exhausted"
    assert "gave up on attempt 3" in failure.detail


async def test_an_unexpected_error_strikes_rather_than_looping(h: Harness) -> None:
    h.input_override = FlakyStore(h.input, method="open", exc=KeyError("bug"))
    assert (await h.run(h.message(), attempt=1)).action == "strike"
    assert (await h.run(h.message(), attempt=3)).action == "ack"
    assert h.only_failure().reason == "attempts_exhausted"


async def test_a_raise_in_the_child_is_a_verdict_on_any_attempt(h: Harness) -> None:
    # The parser ran and raised: extraction_error, never attempts_exhausted (#224).
    h.run_child = fixed_child(ChildResult(kind="raised", detail="ValueError: bad xref"))
    assert (await h.run(h.message(), attempt=3)).action == "ack"
    assert h.only_failure().reason == "extraction_error"


# --- every failure fact names the build (cannobserv#887, #225) -------------------------


def _unsupported(h: Harness) -> BusMessage:
    return h.message(store=False, processor="no-such-transform")


def _invalid(h: Harness) -> BusMessage:
    return h.message(store=False, input_uri="gs://elsewhere/blob.bin")


def _unreadable(h: Harness) -> BusMessage:
    return h.message(store=False)


def _mismatch(h: Harness) -> BusMessage:
    h.input_override = FlakyStore(h.input, method="open", returns=b"tampered")
    return h.message()


def _raised(h: Harness) -> BusMessage:
    h.run_child = fixed_child(ChildResult(kind="raised", detail="ValueError: bad xref"))
    return h.message()


def _gave_up(h: Harness) -> BusMessage:
    h.run_child = fixed_child(ChildResult(kind="timeout", detail="no result after 120s"))
    return h.message()


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (_unsupported, "unsupported_processor"),
        (_invalid, "invalid_input"),
        (_unreadable, "input_unreadable"),
        (_mismatch, "input_digest_mismatch"),
        (_raised, "extraction_error"),
        (_gave_up, "attempts_exhausted"),
    ],
    ids=lambda v: v if isinstance(v, str) else None,
)
async def test_every_failure_fact_names_the_build(h: Harness, make, reason: str) -> None:
    disposition = await h.run(make(h), attempt=3)
    fact = h.only_failure()
    assert fact.reason == reason
    assert fact.processor_version == PROCESSOR_VERSION
    # The record says what was published, as a complete fact's does (spec §4).
    assert disposition.log_fields["processor_version"] == PROCESSOR_VERSION


# --- infrastructure: publish nothing, leave pending -----------------------------------


@pytest.mark.parametrize(
    "exc",
    [gapi.ServiceUnavailable("503"), gapi.TooManyRequests("429"), gauth.RefreshError("auth")],
    ids=["5xx", "429", "auth"],
)
@pytest.mark.parametrize("where", ["input", "output"])
async def test_gcs_failures_leave_the_entry_pending(h: Harness, exc, where: str) -> None:
    if where == "input":
        h.input_override = FlakyStore(h.input, method="open", exc=exc)
    else:
        h.output_override = FlakyStore(h.output, method="store_reporting", exc=exc)
    disposition = await h.run(h.message(), attempt=3)  # uncapped: even the last attempt
    assert disposition.action == "leave_pending"
    assert h.publisher.effects == []


async def test_a_missing_permanent_grant_leaves_media_commands_pending(h: Harness) -> None:
    # Until cli#1558 grants objectViewer on co-gcs-replicator, its reads are 403: the
    # command waits for the grant, uncapped, rather than failing terminally (#197).
    message = h.features_message()
    h.permanent_override = FlakyStore(h.permanent, method="open", exc=gapi.Forbidden("403"))
    assert (await h.run(message, attempt=3)).action == "leave_pending"
    assert h.publisher.effects == []


@pytest.mark.parametrize(
    "exc",
    [
        rx.NoPermissionError(
            "NOPERM this user has no permissions to access the 'content.derived' key"
        ),
        rx.OutOfMemoryError("OOM command not allowed when used memory > 'maxmemory'."),
        rx.ConnectionError("Connection reset by peer"),
    ],
    ids=["NOPERM", "OOM", "connection"],
)
async def test_publish_failure_leaves_pending_and_the_rerun_converges(h: Harness, exc) -> None:
    h.publisher.fail = exc
    assert (await h.run(h.message(), attempt=3)).action == "leave_pending"
    stored = list(h.output.root.rglob("*.bin"))
    assert len(stored) == 1  # the store ran; the reclaim's re-run finds it there

    h.publisher.fail = None
    rerun = await h.run(h.message())
    assert rerun.action == "ack"
    (fact,) = h.publisher.facts
    assert fact.empty is False
    assert list(h.output.root.rglob("*.bin")) == stored
    assert rerun.log_fields["output_created"] is False  # found, not written (#140)


async def test_a_non_transient_publish_failure_escapes_to_be_counted(h: Harness) -> None:
    # WRONGTYPE, or a bug in to_wire: retrying forever would never help. The consumer
    # counts the escape as a strike and dead-letters at the cap.
    h.publisher.fail = rx.ResponseError("WRONGTYPE Operation against a key holding the wrong kind")
    with pytest.raises(rx.ResponseError, match="WRONGTYPE"):
        await h.run(h.message())


async def test_every_disposition_carries_what_the_log_needs(h: Harness) -> None:
    disposition = await h.run(h.message())
    assert (disposition.command_id, disposition.info_source_id) == ("cmd-1", "src-1")
    assert disposition.reason == "complete"
    assert {"read_ms", "extract_ms", "store_ms", "publish_ms", "total_ms"} <= set(
        disposition.timings
    )


# --- what the outcome record says it read and published (#26) ------------------------


async def test_a_complete_record_names_its_input_and_the_published_output(h: Harness) -> None:
    expected = extract(HTML, "text/html", SPEC)
    disposition = await h.run(h.message())
    assert disposition.log_fields == {
        "input_digest": hashlib.sha256(HTML).hexdigest(),  # bare hex, as on the wire
        "output_digest": expected.output_digest,  # sha256:<hex>, as on the wire
        "output_size_bytes": len(expected.text),
        "empty": False,
        "processor_version": PROCESSOR_VERSION,
        "output_created": True,  # this call wrote the object (#140)
    }


async def test_a_record_for_an_output_already_stored_says_it_was_not_created(
    h: Harness,
) -> None:
    # A re-delivery, or another command whose output is the same text: store_reporting
    # finds the key taken. A log signal only (#140): exact this way on the local store,
    # but on GCS a False may be the SDK retrying this call's own create.
    expected = extract(HTML, "text/html", SPEC)
    h.output.store(expected.text, bare_sha256(expected.output_digest), CANONICAL_TEXT_MEDIA_TYPE)
    disposition = await h.run(h.message())
    assert disposition.action == "ack"
    assert disposition.log_fields["output_created"] is False
    (fact,) = h.publisher.facts
    assert fact.output_uri == h.output.uri_for(bare_sha256(expected.output_digest))


async def test_no_record_field_shadows_a_log_record_attribute(h: Harness) -> None:
    # The consumer logs these as ``extra``, and logging raises KeyError on a name the
    # LogRecord already has: ``created`` is its timestamp, hence ``output_created`` (#140).
    reserved = set(vars(logging.LogRecord("x", logging.INFO, "x", 0, "", (), None)))
    reserved |= {"message", "asctime"}
    disposition = await h.run(h.message())
    assert disposition.reason == "complete"
    assert not reserved & disposition.log_fields.keys()


async def test_the_handler_stores_through_the_reporting_twin(h: Harness) -> None:
    # Plain store is store_reporting(...).uri; calling both would write twice over, and
    # a FlakyStore that injects on store would no longer reach the handler (#140).
    h.output_override = FlakyStore(h.output, method="store", exc=AssertionError("plain store"))
    disposition = await h.run(h.message())
    assert (disposition.action, disposition.reason) == ("ack", "complete")


async def test_an_empty_record_has_no_output_digest(h: Harness) -> None:
    disposition = await h.run(h.message(BLANK_PDF, media_type="application/pdf", source_spec={}))
    assert disposition.log_fields == {
        "input_digest": hashlib.sha256(BLANK_PDF).hexdigest(),
        "output_size_bytes": 0,
        "empty": True,
        "processor_version": PROCESSOR_VERSION,
    }


async def test_a_terminal_failure_record_names_its_input(h: Harness) -> None:
    disposition = await h.run(h.message(store=False))  # input_unreadable
    assert (disposition.action, disposition.reason) == ("ack", "input_unreadable")
    assert disposition.log_fields == {
        "input_digest": hashlib.sha256(HTML).hexdigest(),
        "processor_version": PROCESSOR_VERSION,  # from the fact (#225)
    }


async def test_an_input_digest_that_fails_validation_is_not_logged(h: Harness) -> None:
    disposition = await h.run(h.message(store=False, input_digest="../" + "a" * 61))
    assert disposition.reason == "invalid_input"
    assert disposition.log_fields == {"processor_version": PROCESSOR_VERSION}
    assert "../" in disposition.detail  # the rejected value is still in the record


async def test_an_invalid_input_with_a_valid_digest_still_names_it(h: Harness) -> None:
    # invalid_input for a foreign input_uri: the digest itself passed validation.
    disposition = await h.run(h.message(store=False, input_uri="gs://elsewhere/blob.bin"))
    assert disposition.reason == "invalid_input"
    assert disposition.log_fields == {
        "input_digest": hashlib.sha256(HTML).hexdigest(),
        "processor_version": PROCESSOR_VERSION,
    }


async def test_a_strike_record_names_the_input_that_struck(h: Harness) -> None:
    h.run_child = fixed_child(ChildResult(kind="timeout", detail="120 s"))
    disposition = await h.run(h.message(), attempt=1)
    assert disposition.action == "strike"
    assert disposition.log_fields == {"input_digest": hashlib.sha256(HTML).hexdigest()}


async def test_a_publish_failure_record_names_the_stored_output(h: Harness) -> None:
    h.publisher.fail = rx.ConnectionError("Connection reset by peer")
    disposition = await h.run(h.message())
    assert disposition.action == "leave_pending"
    assert disposition.log_fields["output_digest"] == extract(HTML, "text/html", SPEC).output_digest
    assert disposition.log_fields["input_digest"] == hashlib.sha256(HTML).hexdigest()
    assert disposition.log_fields["output_created"] is True


# --- the consumer's cap (#17) -----------------------------------------------------------


async def test_publish_gave_up_publishes_one_terminal_dead_lettered(h: Harness) -> None:
    # The processor's fault, not the spec's: cannobserv#536's token, not extraction_error.
    command = h.message(store=False).payload
    await publish_gave_up(command, h.deps, "dead-lettered: gave up on attempt 3: " + "x" * 2000)

    fact = h.only_failure()
    assert (fact.reason, fact.terminal) == ("dead_lettered", True)
    assert fact.occurred_at == NOW
    assert fact.detail.startswith("dead-lettered: gave up on attempt 3: x")
    assert fact.processor_version == PROCESSOR_VERSION  # every failure fact (#225)
    assert len(fact.detail) == 1000  # the same cap as every failure fact


async def test_publish_gave_up_raises_what_the_publish_raises(h: Harness) -> None:
    h.publisher.fail = rx.ResponseError("WRONGTYPE Operation against a key")
    with pytest.raises(rx.ResponseError):
        await publish_gave_up(h.message(store=False).payload, h.deps, "dead-lettered: x")


async def test_the_child_runs_under_the_configured_containment(h: Harness) -> None:
    seen: list[object] = []

    async def recording_child(target: str, args: tuple, **kwargs: object) -> ChildResult:
        seen.append(kwargs["containment"])
        return await inprocess_child(target, args)

    h.run_child, h.containment = recording_child, "off"
    await h.run(h.message())
    assert seen == ["off"]


# --- the media transforms (#197) -----------------------------------------------------


async def test_audio_features_reads_the_permanent_store_and_stores_an_envelope(
    h: Harness,
) -> None:
    disposition = await h.run(h.features_message())
    assert disposition.action == "ack", disposition
    (fact,) = h.publisher.facts
    assert isinstance(fact, ProcessingCompleteEvent)
    assert fact.output_media_type == AUDIO_ENVELOPE_MEDIA_TYPE
    assert fact.empty is False
    key = bare_sha256(fact.output_digest)
    assert fact.output_uri == h.output.uri_for(key)
    expected = audio_features(ANALYSIS_COPY, ANALYSIS_AUDIO_MEDIA_TYPE, {}).output
    assert h.output.open(key) == expected
    assert fact.output_size_bytes == len(expected)
    assert fact.spec_fingerprint == FeaturesSpec().fingerprint()
    assert fact.processor_version == PROCESSOR_VERSION


async def test_align_reads_both_envelopes_from_the_output_store(h: Harness) -> None:
    disposition = await h.run(h.align_message())
    assert disposition.action == "ack", disposition
    (fact,) = h.publisher.facts
    assert isinstance(fact, ProcessingCompleteEvent)
    assert fact.output_media_type == ALIGNMENT_MEDIA_TYPE
    assert fact.spec_fingerprint == spec_fingerprint(ALIGN_SPEC)
    document = h.output.open(bare_sha256(fact.output_digest))
    assert b'"status":"measured"' in document
    assert disposition.log_fields["extra_input_digests"] == [
        hashlib.sha256(TGT_ENVELOPE).hexdigest()
    ]


@pytest.mark.parametrize(
    ("processor", "timeout"), [("extract", 120.0), ("audio_features", 111.0), ("align", 222.0)]
)
async def test_each_transform_runs_under_its_own_timeout(
    h: Harness, processor: str, timeout: float
) -> None:
    seen: list[float] = []

    async def recording_child(target: str, args: tuple, **kwargs) -> ChildResult:
        seen.append(kwargs["timeout_s"])
        return await inprocess_child(target, args)

    h.run_child = recording_child
    message = {
        "extract": h.message,
        "audio_features": h.features_message,
        "align": h.align_message,
    }[processor]()
    await h.run(message)
    assert seen == [timeout]


@pytest.mark.parametrize(
    ("processor", "extra"),
    [("extract", 1), ("audio_features", 1), ("align", 0), ("align", 2)],
)
async def test_the_wrong_number_of_extra_inputs_is_invalid_input(
    h: Harness, processor: str, extra: int
) -> None:
    digest = hashlib.sha256(TGT_ENVELOPE).hexdigest()
    h.output.store(TGT_ENVELOPE, digest, AUDIO_ENVELOPE_MEDIA_TYPE)
    extras = [{"uri": h.output.uri_for(digest), "digest": digest}] * extra
    build = {"extract": h.message, "audio_features": h.features_message, "align": h.align_message}
    assert (await h.run(build[processor](extra_inputs=extras))).action == "ack"
    failure = h.only_failure()
    assert failure.reason == "invalid_input" and "extra_inputs" in failure.detail


async def test_every_store_in_the_allowlist_is_an_input_and_nothing_else(h: Harness) -> None:
    # The URI selects the store (#861); each is addressed by digest, never as a path.
    for store in (h.input, h.permanent, h.output):
        h.publisher.effects.clear()
        digest = hashlib.sha256(HTML).hexdigest()
        store.store(HTML, digest, "text/html")
        assert (await h.run(h.message(store=False, input_uri=store.uri_for(digest)))).reason == (
            "complete"
        )
    h.publisher.effects.clear()
    await h.run(h.message(input_uri="gs://co-gcs-somewhere-else/blobs/x.bin"))
    assert h.only_failure().reason == "invalid_input"


async def test_without_a_permanent_store_its_uris_are_refused(h: Harness) -> None:
    message = h.features_message()
    h.permanent_override = None
    h.permanent = None
    assert (await h.run(message)).action == "ack"
    assert h.only_failure().reason == "invalid_input"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"digest": "sha256:" + "ab" * 32}, "invalid_input"),
        ({"uri": "gs://co-gcs-somewhere-else/blobs/x.bin"}, "invalid_input"),
        ({"digest": "cd" * 32, "uri": None}, "input_unreadable"),
    ],
    ids=["malformed-digest", "unknown-store", "gone"],
)
async def test_an_extra_input_follows_the_inputs_rules(
    h: Harness, change: dict, reason: str
) -> None:
    extra = {"uri": h.output.uri_for("cd" * 32), "digest": "cd" * 32} | {
        k: v for k, v in change.items() if v is not None
    }
    assert (await h.run(h.align_message(extra_inputs=[extra]))).action == "ack"
    failure = h.only_failure()
    assert failure.reason == reason
    assert "extra input" in failure.detail


async def test_an_extra_input_whose_bytes_hash_differently(h: Harness) -> None:
    message = h.align_message()
    tgt = hashlib.sha256(TGT_ENVELOPE).hexdigest()

    class TamperTarget:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

        def open(self, digest: str) -> bytes:
            return b"tampered" if digest == tgt else self._inner.open(digest)

    h.output_override = TamperTarget(h.output)
    assert (await h.run(message)).action == "ack"
    failure = h.only_failure()
    assert failure.reason == "input_digest_mismatch" and "extra input" in failure.detail


async def test_a_spec_the_transform_refuses_is_a_terminal_extraction_error(h: Harness) -> None:
    runs = f"this processor runs {ALIGN_ALGORITHM_VERSION}"
    for message, detail in (
        (
            h.features_message(source_spec={"algorithm_version": 2}),
            "FeaturesSpec algorithm_version 2",
        ),
        (h.align_message(source_spec=ALIGN_SPEC | {"window_ms": 1.5}), "not a valid AlignSpec"),
        (
            h.align_message(source_spec=ALIGN_SPEC | {"algorithm_version": 2}),
            f"asks AlignSpec algorithm_version 2; {runs}",
        ),
        # What Archiver sends until it adopts co-core 0.61.0 (#275, archiver#741).
        (
            h.align_message(source_spec=ALIGN_SPEC | {"algorithm_version": 3}),
            f"asks AlignSpec algorithm_version 3; {runs}",
        ),
    ):
        h.publisher.effects.clear()
        assert (await h.run(message)).action == "ack"
        failure = h.only_failure()
        assert failure.reason == "extraction_error" and detail in failure.detail


async def test_bytes_that_are_not_an_analysis_copy_are_a_terminal_extraction_error(
    h: Harness,
) -> None:
    assert (await h.run(h.features_message(HTML))).action == "ack"
    failure = h.only_failure()
    assert failure.reason == "extraction_error" and "FeaturesInputError" in failure.detail


@pytest.mark.parametrize(
    ("processor", "wrong"),
    [
        ("extract", MediaOutcome(b"x", "sha256:" + "ab" * 32, "s", 1, "v")),
        ("audio_features", ExtractOutcome(b"x", "sha256:" + "ab" * 32, False, None, 1, "v")),
    ],
)
async def test_an_outcome_of_another_transforms_type_strikes(
    h: Harness, processor: str, wrong: object
) -> None:
    # The media type comes from the registry by processor, never from the child: an
    # outcome of the wrong type is a broken child, not a document's verdict.
    h.run_child = fixed_child(ChildResult(kind="ok", value=wrong))
    message = h.message() if processor == "extract" else h.features_message()
    disposition = await h.run(message)
    assert disposition.action == "strike" and "not" in disposition.detail
    assert h.publisher.effects == []


async def test_the_real_child_runs_both_media_transforms(h: Harness) -> None:
    h.run_child = run_in_child
    assert (await h.run(h.features_message())).reason == "complete"
    assert (await h.run(h.align_message())).reason == "complete"
    features, alignment = h.publisher.facts
    expected = audio_features(ANALYSIS_COPY, ANALYSIS_AUDIO_MEDIA_TYPE, {}).output
    assert h.output.open(bare_sha256(features.output_digest)) == expected
    assert alignment.output_media_type == ALIGNMENT_MEDIA_TYPE
