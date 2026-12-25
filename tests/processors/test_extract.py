"""The pure ``extract`` core against goldens computed outside Processor (spec §7).

``tests/fixtures/parity/goldens.json`` is produced by ``scripts/gen_parity_goldens.py``.
That script drives co-core's pure extract API directly, over the same bytes, spec and
essence, and imports nothing from Processor. So a pass here is cross-implementation
parity, not a self-check. The v1 set was Watcher's (``_extract_and_fingerprint`` at
``a5d6f34``), and the generator reproduced it byte for byte (#47). The real corpus is
Watcher's recorded fingerprints.
"""

import builtins
import gzip
import hashlib
import io
import json
import socket
from importlib.metadata import version
from pathlib import Path

import pytest
from co_core.pure.extract.canonical import CANONICAL_TEXT_MEDIA_TYPE
from co_core.pure.extract.dispatch import EXTRACTOR_BY_ESSENCE, extractor_for_config
from co_core.pure.extract.errors import UnsupportedExtractionError
from co_core.pure.extract.extraction_defaults import extraction_config_from_spec
from co_core.pure.extract.media_type import extraction_overrides_for_essence
from pypdf import PdfReader

from processor.processors import TRANSFORMS
from processor.processors.extract import (
    LOCAL_GENERATION,
    PROCESSOR_VERSION,
    ExtractOutcome,
    extract,
)

CORPUS = Path(__file__).resolve().parent.parent / "fixtures" / "parity"
CASES = json.loads((CORPUS / "cases.json").read_text())
GOLDENS = json.loads((CORPUS / "goldens.json").read_text())
# Real inputs: Watcher's export (watcher#325 issuecomment-5958475061), verbatim, and
# the raw blobs it names, copied from gs://co-gcs-blobs before Replicator's TTL took
# them (#16). Fingerprints are Watcher's recorded ones, re-extracted by Watcher at
# 0e14f39 (0.19.7+1) — never Processor's.
REAL = CORPUS / "real"
REAL_EXPORT = json.loads((REAL / "export.json").read_text())
REAL_ITEMS = REAL_EXPORT["items"]
EMPTY_SHA256 = "sha256:" + hashlib.sha256(b"").hexdigest()
REFUSED = {i for i, g in GOLDENS["goldens"].items() if "refused" in g}
EXTRACTED = [c for c in CASES if c["id"] not in REFUSED]
# co-core's own test pins this digest for the same fixture, worked out by hand from the
# feed-line contract (cannobserv v0.32.0, tests/co_core/pure/extract/test_canonical.py).
TAILSCALE_FEED_SHA256 = "sha256:78e284978faf41fbe8ccd8dc06e6d2803d9788097fca633486dfbbbdc024be09"


def _run(case: dict) -> ExtractOutcome:
    raw = (CORPUS / "inputs" / case["input"]).read_bytes()
    return extract(raw, case["media_type"], case["source_spec"])


def test_goldens_were_generated_on_the_pinned_co_core() -> None:
    # A co-core bump must regenerate the goldens, co-core-direct, on the new version.
    assert GOLDENS["co_core"] == version("co-core")


def test_every_case_has_a_golden() -> None:
    assert {c["id"] for c in CASES} == set(GOLDENS["goldens"])


def test_processor_version_is_the_goldens_co_core_plus_generation() -> None:
    assert PROCESSOR_VERSION == f"{GOLDENS['co_core']}+{LOCAL_GENERATION}"


@pytest.mark.parametrize("case", EXTRACTED, ids=[c["id"] for c in EXTRACTED])
def test_parity_with_goldens(case: dict) -> None:
    golden = GOLDENS["goldens"][case["id"]]
    outcome = _run(case)

    assert outcome.empty is (golden["content_size_bytes"] == 0)
    assert len(outcome.text) == golden["content_size_bytes"]
    if outcome.empty:
        # The golden fingerprints b"" (Watcher's did, then refused it); the fact carries none.
        assert golden["content_fingerprint"] == EMPTY_SHA256
        assert outcome.text == b""
        assert outcome.output_digest is None
    else:
        assert outcome.output_digest == golden["content_fingerprint"]
    assert outcome.spec_fingerprint == golden["spec_fingerprint"]
    assert outcome.spec_schema_version == golden["spec_schema_version"]
    assert outcome.processor_version == PROCESSOR_VERSION


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_parity_with_refusals(case: str) -> None:
    # co-core refused the spec when the goldens were generated (#29, cannobserv#523):
    # the core must raise too, never fall back to the whole page.
    (spec,) = [c for c in CASES if c["id"] == case]
    assert GOLDENS["goldens"][case] == {"refused": "UnsupportedExtractionError"}
    with pytest.raises(UnsupportedExtractionError):
        _run(spec)


def test_the_corpus_covers_the_refusals_and_the_dispatched_essences() -> None:
    # The #523 and cannobserv#354 surface: every XML and JSON essence dispatched, and a
    # spec refused at each layer.
    essences = {c["media_type"] for c in EXTRACTED}
    assert {"text/xml", "application/xml", "application/rss+xml", "application/atom+xml"} <= (
        essences
    )
    assert {"application/json", "application/vnd.api+json"} <= essences
    # extraction_config_from_spec refuses these whatever the essence...
    assert {
        "refused_regex",
        "refused_empty_xpath",
        "refused_empty_jsonpath",
        "refused_unknown_algorithm",
    } <= REFUSED
    # ...and the dispatched extractor these. An unlisted +json essence goes to HTML.
    assert {
        "refused_xpath_on_csv",
        "refused_css_on_xml",
        "refused_css_on_pdf",
        "refused_css_on_csv",
        "refused_css_on_json",
        "refused_invalid_xpath",
        "refused_jsonpath_on_html",
        "refused_jsonpath_on_unlisted_plus_json",
    } <= REFUSED
    # Refused until 0.38.0: jsonpath (cannobserv#354) and xpath on HTML (cannobserv#557).
    assert {"json_jsonpath", "json_jsonpath_titles", "html_xpath"}.isdisjoint(REFUSED)
    # Refused since 0.51.0 (cannobserv#559, #140); each extracted silently before.
    assert {
        "refused_include_description_not_bool",
        "refused_include_description_on_css",
        "refused_include_description_on_html",
        "refused_include_description_on_non_feed_xml",
    } <= REFUSED
    # 0.59.0 (cannobserv#914, #245): a type with no text honours no selector, and
    # raw_bytes takes nothing that narrows it.
    assert {
        "refused_css_on_docx",
        "refused_raw_bytes_with_selector",
        "refused_raw_bytes_with_ignore_selectors",
    } <= REFUSED


@pytest.mark.parametrize(
    "case_id",
    [
        "refused_include_description_not_bool",
        "refused_include_description_on_css",
        "refused_include_description_on_html",
        "refused_include_description_on_non_feed_xml",
    ],
)
def test_each_include_description_refusal_is_for_that_key(case_id: str) -> None:
    # A refused golden records only the type, so this pins the reason: on an HTML body
    # css is honoured, so the key alone can refuse (#140).
    (case,) = [c for c in CASES if c["id"] == case_id]
    with pytest.raises(UnsupportedExtractionError, match="include_description"):
        _run(case)


def test_include_description_appends_each_item_s_description() -> None:
    # cannobserv#559: true adds the description field; false is the plain feed line.
    def text(case_id: str) -> bytes:
        (case,) = [c for c in CASES if c["id"] == case_id]
        return _run(case).text

    description = b"Insufficient validation of 4via6 subnet router destinations"
    assert description in text("feed_rss_include_description")
    assert description not in text("feed_rss_include_description_false")
    assert text("feed_rss_include_description_false") == text("feed_rss")


def test_the_fallback_case_uses_an_essence_co_core_does_not_map() -> None:
    # application/json was this case's "unknown" essence until cannobserv#354 mapped it.
    (case,) = [c for c in CASES if c["id"] == "unknown_essence_is_html"]
    assert case["media_type"] not in EXTRACTOR_BY_ESSENCE


def test_jsonpath_narrows_to_the_selected_nodes() -> None:
    # #37 Ask 2: one chunk per selected node, not the whole document.
    (case,) = [c for c in CASES if c["id"] == "json_jsonpath_titles"]
    assert _run(case).text == b"Agenda item one\nItem two"


def test_ignore_selectors_removes_the_matched_elements() -> None:
    # cannobserv#570: the sidebar goes, the rest of the page stays.
    (case,) = [c for c in CASES if c["id"] == "html_ignore_selectors"]
    text = _run(case).text
    assert b"Sidebar text" not in text
    assert b"Work session on cannabis retail licensing" in text


def _case(case_id: str) -> dict:
    (case,) = [c for c in CASES if c["id"] == case_id]
    return case


@pytest.mark.parametrize(
    "case_id",
    ["raw_bytes_scanned_pdf", "raw_bytes_docx", "raw_bytes_xlsx", "raw_bytes_none_essence"],
)
def test_raw_bytes_is_the_input_s_digest_whatever_the_type(case_id: str) -> None:
    # Worked out here, not by co-core (cannobserv#914, #245). The spec picks the
    # extractor, so a dispatch on media_type alone refuses these.
    case = _case(case_id)
    raw = (CORPUS / "inputs" / case["input"]).read_bytes()
    assert _run(case).text == b"sha256:" + hashlib.sha256(raw).hexdigest().encode()


def test_raw_bytes_of_nothing_is_empty() -> None:
    assert extract(b"", "application/pdf", {"extraction": {"algorithm": "raw_bytes"}}).empty


@pytest.mark.parametrize("case_id", ["pdf_scanned_three_pages", "docx_full_page"])
def test_a_document_with_no_text_is_empty_so_the_next_spec_runs(case_id: str) -> None:
    # Until 0.59.0 the scan was two newlines and the Word file HTML garbage (#245).
    assert _run(_case(case_id)).empty


@pytest.mark.parametrize(
    "case_id", ["json_jsonpath_all_empty", "xml_xpath_all_empty", "html_xpath_empty_attributes"]
)
def test_matches_that_all_have_no_text_are_empty_so_the_next_spec_runs(case_id: str) -> None:
    # Until 0.60.1 two such matches were one newline, stored as text (cannobserv#924, #262).
    outcome = _run(_case(case_id))
    assert outcome.empty
    assert outcome.text == b""


def test_an_empty_match_beside_one_with_text_keeps_its_line() -> None:
    # The fix's other half: text with empty matches is byte-identical (cannobserv#924).
    assert _run(_case("json_jsonpath_one_empty_one_text")).text == b"\nx"


def test_empty_is_a_test_of_the_bytes_not_of_the_chunk_count() -> None:
    # An xpath function gives one chunk, even an empty one: still empty (cannobserv#924).
    case = _case("xml_xpath_string_no_match")
    raw = (CORPUS / "inputs" / case["input"]).read_bytes()
    config = {
        **extraction_config_from_spec(case["source_spec"]),
        **extraction_overrides_for_essence(case["media_type"]),
    }
    chunks = extractor_for_config(config, case["media_type"]).extract(raw, config=config).chunks
    assert len(chunks) == 1
    assert _run(case).empty


@pytest.mark.parametrize(
    ("case_id", "same_as"),
    [("pdf_aes256", "pdf_text"), ("pdf_x_pdf", "pdf_text"), ("csv_application_csv", "csv")],
)
def test_the_same_document_gives_the_same_text(case_id: str, same_as: str) -> None:
    # Encrypted without a password to open it (cannobserv#918), or under an alias type.
    assert _run(_case(case_id)).text == _run(_case(same_as)).text != b""


@pytest.mark.parametrize(
    ("media_type", "body"),
    [("application/x-pdf", b"not a pdf"), ("application/csv", "a,\xe9\n".encode("latin-1"))],
    ids=["x_pdf", "csv_latin1"],
)
def test_an_alias_type_that_does_not_parse_is_a_value_error(media_type: str, body: bytes) -> None:
    # HTML text until 0.59.0; now an extraction_error, as under the usual type (#245).
    with pytest.raises(ValueError) as raised:
        extract(body, media_type, {"extraction": {"algorithm": "full_page"}})
    assert not isinstance(raised.value, UnsupportedExtractionError)


@pytest.mark.parametrize("media_type", ["application/pdf", "application/x-pdf"])
def test_line_n_of_a_pdf_s_text_is_page_n(paged_pdf, media_type: str) -> None:
    # The page contract (spec §3, #253): a reader cites #page=N from line N, so a page's
    # own line breaks must go and a blank page must stay, wherever it is.
    own = [page.extract_text() for page in PdfReader(io.BytesIO(paged_pdf.raw)).pages]
    assert [text.count("\n") for text in own] == [0, 2, 0, 1, 0]  # breaks there to leak

    outcome = extract(paged_pdf.raw, media_type, {"extraction": {"algorithm": "full_page"}})
    text = outcome.text.decode()

    assert text.split("\n") == paged_pdf.pages
    assert text.splitlines() == paged_pdf.pages[:-1]  # why the contract says split("\n")


def test_the_feed_golden_is_co_cores_own_pin() -> None:
    # Independent of the generator: co-core worked this digest out by hand.
    assert GOLDENS["goldens"]["feed_rss"]["content_fingerprint"] == TAILSCALE_FEED_SHA256
    assert GOLDENS["goldens"]["feed_rss_rss_essence"]["content_fingerprint"] == (
        TAILSCALE_FEED_SHA256
    )


@pytest.mark.parametrize("case", EXTRACTED, ids=[c["id"] for c in EXTRACTED])
def test_digest_covers_the_returned_bytes(case: dict) -> None:
    outcome = _run(case)
    if not outcome.empty:
        assert outcome.output_digest == "sha256:" + hashlib.sha256(outcome.text).hexdigest()


def test_extractor_errors_propagate() -> None:
    # The core does not classify; the child reports a raise as extraction_error.
    with pytest.raises(Exception):
        extract(b"this is not a pdf", "application/pdf", {"extraction": {}})


# Bodies JsonExtractor can't extract: a ValueError, the PDF and XML parse failures' shape.
UNEXTRACTABLE_JSON = {
    "nan": b'{"a": NaN}',
    "infinity": b'{"a": Infinity}',
    "float_overflow": b'{"a": 1e400}',
    "too_deep": b"[" * 100_000 + b"]" * 100_000,
    "unpaired_surrogate": b'["\\ud800"]',
    "not_json": b"<html>not json</html>",
}


@pytest.mark.parametrize("body", UNEXTRACTABLE_JSON.values(), ids=UNEXTRACTABLE_JSON)
def test_a_json_parse_failure_is_a_value_error_not_a_refusal(body: bytes) -> None:
    with pytest.raises(ValueError) as raised:
        extract(body, "application/json", {"extraction": {"algorithm": "full_page"}})
    assert not isinstance(raised.value, UnsupportedExtractionError)


def test_a_descendant_query_past_the_depth_limit_is_a_value_error() -> None:
    # python-jsonpath stops ``..`` at 100 levels; co-core turns its RecursionError into
    # a ValueError, so it is an extraction_error, never a crash.
    body = b'{"a":' * 150 + b"1" + b"}" * 150
    spec = {"extraction": {"algorithm": "jsonpath", "selector": "$..a"}}
    with pytest.raises(ValueError) as raised:
        extract(body, "application/json", spec)
    assert not isinstance(raised.value, UnsupportedExtractionError)


def _extract_or_refuse(raw: bytes, case: dict) -> None:
    try:
        extract(raw, case["media_type"], case["source_spec"])
    except UnsupportedExtractionError:
        assert case["id"] in REFUSED


def test_no_io(monkeypatch: pytest.MonkeyPatch) -> None:
    inputs = [(CORPUS / "inputs" / c["input"]).read_bytes() for c in CASES]
    for case, raw in zip(CASES, inputs, strict=True):  # warm lazy imports first
        _extract_or_refuse(raw, case)

    def refuse(*_a, **_k):
        raise AssertionError("the pure core performed I/O")

    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(socket, "socket", refuse)
    for case, raw in zip(CASES, inputs, strict=True):  # a refusal does no I/O either
        _extract_or_refuse(raw, case)


def test_registry_routes_extract() -> None:
    entry = TRANSFORMS["extract"]
    assert (entry.fn, entry.outcome, entry.extra_inputs) == (extract, ExtractOutcome, 0)
    assert entry.output_media_type == CANONICAL_TEXT_MEDIA_TYPE


def _real_raw(item: dict) -> bytes:
    return gzip.decompress((REAL / f"{item['input_digest']}.bin.gz").read_bytes())


def test_real_corpus_is_the_whole_export() -> None:
    # No processor_version check: the export is history, and the pin test owns the
    # version. A co-core bump must pass these unchanged, not edit the export.
    assert len(REAL_ITEMS) == 9
    blobs = {p.name.removesuffix(".bin.gz") for p in REAL.glob("*.bin.gz")}
    assert blobs == {item["input_digest"] for item in REAL_ITEMS}


@pytest.mark.parametrize("item", REAL_ITEMS, ids=[i["input_digest"][:12] for i in REAL_ITEMS])
def test_parity_with_watcher_on_real_inputs(item: dict) -> None:
    raw = _real_raw(item)
    assert hashlib.sha256(raw).hexdigest() == item["input_digest"]

    outcome = extract(raw, item["media_type"], item["source_spec"])

    assert not outcome.empty
    assert outcome.output_digest == item["recorded_fingerprint"]
    assert outcome.spec_fingerprint == item["spec_fingerprint"]
