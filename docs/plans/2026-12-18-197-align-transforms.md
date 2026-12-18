# #197 — transforms `audio_features` and `align`

Issue: CannObserv/processor#197 (epic CannObserv/cli#1567, design Step 7). Pre-build
review with the measurements: [#197 comment](https://github.com/CannObserv/processor/issues/197#issuecomment-7856716625).
Amends the spec (header entry 2026-12-18; D1, D5, Sections 1–5, 7, the quick reference).

## Problem

Archiver becomes a second `content.process` issuer (cannobserv#861, co-core 0.54.10).
It asks for two transforms wrapping `co_core.pure.align`: an analysis copy to its
speech envelope, and two envelopes plus Segment spans to an alignment document.
Processor today routes only `extract`, reads only `co-gcs-blobs`, runs every child
under one 120 s timeout, and decodes only `ExtractOutcome` from the child.

## Approach

- **Pin** `co-core[extract,align]`, `co-core-aio`, `co-core-sync` `==0.54.10`. The
  extract package is byte-identical to 0.51.1, so `processor_version` moves to
  `0.54.10+4` with the generation unchanged. `ALIGN_STACK` (closure of the `align`
  extra: numpy, soundfile, cffi, pycparser, typing-extensions) is held in
  `tests/test_pin.py` beside `EXTRACTION_STACK`.
- **Registry** (`processors/__init__.py`): `Transform(fn, outcome, output_media_type,
  extra_inputs)` per processor. The output media type comes from here, never from the
  child.
- **`processors/align.py`** (pure): validate the spec with co-core's model and refuse an
  `algorithm_version` other than the one co-core runs (`UnsupportedSpecError`, a
  `ValueError` → terminal `extraction_error`); run the co-core transform; serialize the
  document as canonical JSON. Returns `MediaOutcome` (allowed by the child unpickler).
- **Stores:** `permanent` (`co-gcs-replicator`, prefix `blobs`) joins `input` and
  `output` in the read allowlist. `input_uri` and each extra input's `uri` must equal
  one allowed store's `uri_for(digest)`. Its boot preflight warns, never refuses: a
  403 before the grant is transient, so a media command waits for it.
- **Timeouts:** `extraction_timeout_s` 120 (extract), `audio_features_timeout_s` 120,
  `align_timeout_s` 240. Bound: N × `max_attempts` × T_max < Watcher's 1,800 s at
  Archiver's N=2. `reclaim_min_idle_ms` must exceed the largest + 60 s.
- **Canary:** `processor run` also proves `audio_features` in the contained child at
  boot, on 1 s of Opus silence written by libsndfile.
- **Schema:** Processor's JSON Schema for the alignment document,
  `docs/schemas/alignment/1.json`; a test holds co-core's reading model to it, field
  for field, and validates the goldens.
- **Goldens:** co-core's `reference.opus` / `reference_aac.opus` fixtures (v0.54.10)
  copied under `tests/fixtures/align/`. Envelope and document bytes are pinned by
  sha256 on `co-processor` (co-core: the last bits move across CPUs), and within
  co-core's 2e-4 tolerance elsewhere.
- **Smoke:** `scripts/smoke_align.py`: two `audio_features` and one `align` through the
  real consumer and contained child on the scratch bus, local stores, compared byte
  for byte with `co_core.pure.align` in-process.

## Tradeoffs

- One allowlist for every processor (the contract's words), not per processor: every
  read is by digest and re-hashed, so a cross-store read is harmless.
- The fact's `spec_fingerprint` hashes the command's dict (contract); the document's
  hashes the parsed spec. They agree when the issuer sends `to_spec()` whole.
- The parent imports numpy through the registry (as it imports lxml today).

## Steps

1. Pin bump, lock, parity goldens regenerated (expect no move), pin test.
2. `processors/align.py` + goldens + schema, red first.
3. Registry, child unpickler, handler (routing, extra inputs, allowlist, per-transform
   timeout, media type), settings, stores, `__main__` (preflight, canary).
4. Smoke script + its test; run it on the real pair; post the result on #197.
5. Spec amendment, AGENTS.md, DEPENDENCIES.md.

## Open questions

- The 1 ms comparison against the cli#1557 harness needs its cache (cli host), or
  falls to Gate C.
