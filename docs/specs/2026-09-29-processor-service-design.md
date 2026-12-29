# Processor — the cohort's discrete-transform service — design

**Status:** design approved section by section 2026-09-29 (brainstorming in an
Observo session); this document is the founding spec for `CannObserv/processor`.
**Issue:** CannObserv/processor#1, recreated from observo#629 (observo is
private; GitHub refuses a private → public transfer). **Supersedes:** #629's
premise that Observo is the processor.
**Contract of record:** co-core `docs/CHANGE_BUS.md` § *Watcher-issued processing
— the `content.process` pair* (cannobserv v0.19.4; by v0.19.7, the pinned version,
`docs/change_bus/process.md`), and Watcher's
`docs/plans/2026-09-24-observo-extraction-and-diff-design.md` Section 1. The
co-core deltas that shaped the wire types:
cannobserv `docs/plans/2026-09-24-content-process-contract-co-core-deltas.md`.

Written for the agent that builds Processor on `co-processor`, who has not seen
the conversation that produced it. Every co-core name below was checked against
co-core 0.19.5 in Observo's venv, then against tags `v0.19.4` and `v0.19.7`
on `co-processor`.

**Amended 2026-09-29 (`co-processor` review, processor#1):**
- The pin moves from 0.19.4 to **0.19.7**, Watcher's locked version (D5,
  Sections 2, 5 and 7).
- The child process is a fresh interpreter per command (Section 3).
- The parity corpus adds real samples (Section 7).
- Open Questions 2 and 3 are answered.

**Amended 2026-10-02 (watcher#325's answers, processor#16):**
- Open Question 1 is answered: yes, Watcher refreshes the baseline's `processor_version`.
- Watcher accepts D5's lockstep and pins `==0.19.7` when #325 lands.
- Watcher's reader is `co-gcs-blob-reader` (Section 2).
- Watcher no longer re-issues while Processor is down (Section 4).
- The real parity samples are in the corpus: 9 HTML inputs, 9/9 (Section 7).
- A command dead-lettered at the cap still gets a terminal fact first (Section 4,
  processor#17).

**Amended 2026-10-03 (Watcher's consumer rules, processor#20):**
- Watcher re-issues a stuck command only once Processor has answered a command
  published after it, not on any fact (Section 4).
- The first terminal fact per `command_id` decides; later ones are logged and
  dropped (Section 4).
- A command that gets no fact is bounded by Watcher's 24 h hard limit (Section 4).
- How Watcher's re-issue threshold and Processor's PEL retry interact (Section 4).
- A command dead-lettered at the cap can get a failure fact, then a success;
  the failure stands (Section 4, processor#17).

**Amended 2026-10-10 (the cutover closed and watcher#350, processor#47):**
- The cutover is done (Section 6, step 5). Watcher deleted its local extraction
  in watcher#350, so Processor is the only extractor.
- D5 is restated: Processor owns the co-core pin. It coordinates with Watcher only
  on a contract change, and gives notice whenever `processor_version` moves
  (Section 5).
- The goldens come from co-core's pure extract API directly. Watcher's v1 set is
  frozen as the record, and the new generator reproduces it byte for byte
  (Section 7).

**Amended 2026-10-12 (co-core 0.32.0, processor#29):**
- The pin moves from 0.19.7 to **0.32.0**: the catch-up jump, carrying
  cannobserv#523 (Sections 2 and 5). The four XML essences dispatch to co-core's
  `XmlExtractor`. A spec the dispatched extractor can't honour raises
  `UnsupportedExtractionError`, a terminal `extraction_error` (Section 4).
- The bump changes `resolve_dispatch_essence`, so it is coordinated with Watcher
  on watcher#366: Processor posted on 2026-10-12, and Watcher's acknowledgement
  gates the deploy (Section 5).
- The corpus covers the XML essences, and a refusal is a golden (Section 7).

**Amended 2026-10-17 (co-core 0.37.0, processor#21):**
- The pin moves from 0.32.0 to **0.37.0** (Sections 2 and 5). It carries
  cannobserv#536: `ProcessingFailureReason` gains `dead_lettered`, terminal, with
  no re-fetch.
- A command dead-lettered at the cap now gets `dead_lettered`, not
  `extraction_error`. The handler's own cap (every attempt timed out, crashed or
  raised) stays `extraction_error` (Section 4).
- The new token changes the `content.derived` model, so Watcher gets notice
  before the deploy, on watcher#386. The change is additive: an un-upgraded
  Watcher decodes the token, since `reason` is a `str` on the consumer class
  (Section 5).

**Amended 2026-10-20 (co-core 0.38.0, processor#37):**
- The pin moves from 0.37.0 to **0.38.0** (Sections 2 and 5). It carries
  cannobserv#354: `application/json`, `application/ld+json` and
  `application/vnd.api+json` dispatch to co-core's `JsonExtractor`, which
  honours `jsonpath`. It also carries `xpath` on HTML (cannobserv#557) and
  `ignore_selectors` on HTML (cannobserv#570).
- A JSON body co-core can't parse is a `ValueError`, a PDF parse failure's path:
  `extraction_error`, terminal (Section 4).
- `resolve_dispatch_essence` maps a `.json` path to `application/json`. That is
  the contract, but Processor never calls it, so either adoption order is safe:
  notice to Watcher on watcher#368, not coordination (Section 5).
- The corpus covers the JSON essences, `jsonpath` narrowing, and the new
  refusals (Section 7).

**Amended 2026-10-21 (the bump rule, processor#57):**
- Essence resolution leaves the contract (D5, Section 5). Processor never
  calls `resolve_dispatch_essence` or `extension_media_type`; the issuer
  resolves on its own pin. A change to them is notice, with the either-order
  reasoning and the moved digests, not coordination. A test holds the premise.
- So #29's coordination on watcher#366 was more than the rule needed, and #37's
  notice on watcher#368 was what it needed. The entries above stand as written.

**Amended 2026-10-24 (the extraction stack, processor#71):**
- `processor_version` also moves when the locked extraction stack moves outside a
  co-core bump: `LOCAL_GENERATION` 1 → **2** for pypdf 6.19.0 → 6.21.2 (11
  advisories), so facts report `0.38.0+2` (Section 5). Watcher compares the
  version as an opaque string, so an unmarked move reads as a content change.
- A test holds the stack, the transitive closure of co-core's `extract` extra
  in the lock, so moving it is deliberate (Section 7).

**Amended 2026-10-24 (journald priority, processor#76):**
- A record reaches journald at its level's priority: an sd-daemon `<N>` prefix,
  only when stderr is the journal stream (Section 3). `processor_version` does
  not move.

**Amended 2026-10-31 (the bucket's readers, processor#106):**
- The Grants table gains two readers of `gs://co-gcs-processor`, both
  `objectViewer`, bucket-level (Section 2): Archiver's
  `archiver-processor-text-reader` (CannObserv/archiver#367, its D4) and
  Provisioner's `co-gcs-provisioner-reader` (CannObserv/provisioner's spec, D6).
  Provisioner's grant dates from its go-live; this table missed it until now.
- Written from the operator's `gcloud storage buckets get-iam-policy`, read
  2026-10-31: `gs://co-gcs-processor` at etag `CAY=`,
  `gs://co-gcs-blobs` at etag `CAk=`. Archiver's reader has no binding on
  `gs://co-gcs-blobs`. The bucket's project convenience bindings are recorded
  under the table.
- Watcher, Archiver and Provisioner all read `blobs/`, so a prefix split names
  all three (Sections 1 and 2).

**Amended 2026-11-03 (the extraction stack again, processor#112):**
- pypdf 6.21.2 → 6.21.4 for 7 advisories, so `LOCAL_GENERATION` 2 → **3** and
  facts report `0.38.0+3` (Sections 5 and 7). Over the same two sample corpora as
  #71 (110 PDFs at HEAD), no fingerprint moved. The bump follows the rule, not a
  measured move: the corpora can't show that no Watcher PDF moves.
- pyasn1 0.6.4 → 0.6.5 (4 advisories) is a floor only: it isn't in the stack.

**Amended 2026-11-06 (where co-core comes from, processor#121):**
- co-core resolves from the `co-pypi` Artifact Registry index, not the
  wheelhouse (Section 2). The versions stay `==0.38.0`, so `processor_version`
  stays `0.38.0+3`. No behaviour changes: the same wheel bytes, which the lock
  holds to their sha256.

**Amended 2026-11-15 (Watcher's reader retired, processor#130):**
- Watcher no longer reads `gs://co-gcs-processor` (CannObserv/watcher#379). Its
  `co-gcs-blob-reader` binding is removed and the account deleted
  (CannObserv/watcher#420, read back 2026-11-15). Its Grants row is gone; D4
  names no reader; Section 1 and the prefix note name only Archiver and
  Provisioner (Decisions, Sections 1 and 2).

**Amended 2026-11-16 (soupsieve past co-core's cap, processor#138):**
- soupsieve 2.10 → 4.1.1 for 3 selector DoS advisories. co-core 0.38.0's
  `extract` extra caps it `<3`, so `[tool.uv] override-dependencies` replaces
  that requirement until the co-core bump to ≥ 0.46.1 removes it.
  `LOCAL_GENERATION` 3 → **4**, and facts report `0.38.0+4` (Sections 5 and 7).
- Results:
  - the goldens and the real corpus held;
  - over 289 HTML files × 34 selector configs, no fingerprint moved;
  - one selector shape now refuses: soupsieve 3.0's strict `:has()` refuses a
    complex or nested `:has()` (`div:has(p a)`, `div:has(div:has(p))`). A spec
    with one moves from a fact to a terminal `processing_failed`;
  - a trailing combinator's refusal reason is reworded; it was refused before too.
- opentelemetry-api 1.45.1 → 1.45.2 (1 advisory) is a floor only: it isn't in the
  stack.

**Amended 2026-11-16 (the consume loop logs its recovery, processor#134):**
- The first good step after a run of failed steps logs one INFO `consumer loop
  recovered` with `after_failures` (the run's length), so the journal shows when
  the loop came back, not only when failures stopped. None follows a stop during
  a backoff. A log record only: no change to backoff, liveness or the wire
  (Section 3, Health).

**Amended 2026-11-23 (co-core 0.51.1, processor#140):**
- The pin moves from 0.38.0 to **0.51.1** for all three packages (Sections 2 and 5).
  Facts report `0.51.1+4`: the version moved, so `LOCAL_GENERATION` stays 4
  (Sections 5 and 7). The contract is unchanged, so Watcher gets notice, not
  coordination (D5).
- co-core ≥ 0.46.1 declares `soupsieve>=4.1,<5` itself, so #138's
  `override-dependencies` is removed. soupsieve 4.1.1 → 4.1.3 rides along. That
  is upstream's further quadratic-time fixes. Over 311 HTML files × 34 selector
  configs, no result moved (Section 5).
- co-core 0.51.0 maps `extraction.include_description` (cannobserv#559). A
  `true` on `full_page` appends each RSS or Atom item's description to its feed
  line. Absent or `false`, the extracted text is byte-identical, and no existing
  golden moved. An explicit `false` still moves `spec_fingerprint`, which hashes
  the whole spec (the `feed_rss_include_description_false` golden). It brings
  new refusals, each one extracted silently before: a
  non-bool value; `true` on any algorithm but `full_page`; `true` on an HTML,
  PDF, CSV/Excel or JSON body; `true` on a non-feed XML root (Section 4).
- The output store is written through co-core's `store_reporting`
  (cannobserv#530, v0.41.0). The outcome record of a stored output logs
  `output_created` as a log signal only (Section 4).

**Amended 2026-11-27 (the broker's engine is Valkey 7.2.14, processor#54):**
- The broker moved from Redis 7.0.15 to Valkey 7.2.14 (CannObserv/broker#85).
  redis-py sends `CLIENT SETINFO` on every connect; 7.2 is the first engine
  that has the command, so the ACL checks it, and the broker grants `processor`
  `+client|setinfo` with the engine (Section 2's grants).
  Processor's code is unchanged.
- The scratch bus on `co-processor` is `valkey-server` 7.2.14, and CI's service
  image is `mirror.gcr.io/valkey/valkey:7.2.14` (Section 8).

**Amended 2026-12-18 (the media transforms, processor#197):**
- Archiver becomes a second issuer (CannObserv/cannobserv#861, for
  CannObserv/cli#1175). It issues two new processors, which wrap
  `co_core.pure.align` as `extract` wraps `co_core.pure.extract` (D1, Sections 1
  and 3):
  - `audio_features` turns an analysis copy into its speech envelope;
  - `align` turns two envelopes and the Segment spans into an alignment document.
    Processor owns that document's JSON Schema, `docs/schemas/alignment/1.json`.
- The pin moves from 0.51.1 to **0.54.10**, with co-core's `align` extra (numpy,
  soundfile). `co_core.pure.extract` is byte-identical, so `extract` facts report
  `0.54.10+4` and no golden moved. The `content.process` models gain
  `extra_inputs` and the processor values, additively: coordinated with Watcher on
  CannObserv/watcher#504 (D5, Section 5).
- **Inputs come from an allowlist of stores** (Section 2):
  - `co-gcs-blobs`, as before;
  - `co-gcs-replicator`, Replicator's permanent tier, where the analysis copies
    live. It is new, and its reader grant is the operator's
    (CannObserv/cli#1558, granted 2026-12-19);
  - `co-gcs-processor`, Processor's own output store, where `align`'s envelopes
    live.

  The command's input and each of its extra inputs are read alike (Sections 3
  and 4).
- **Each transform has its own timeout:** `extract` and `audio_features` 120 s,
  `align` 240 s. They are bounded by Watcher's 1,800 s line at Archiver's throttle
  (Section 4).
- **Each output's media type comes from the registry,** by processor, never from
  the child.
- **The spec is checked.** A spec the model refuses, or one naming an
  `algorithm_version` co-core doesn't run, is a terminal `extraction_error`
  (Section 4).
- **At boot:**
  - the child canary also runs `audio_features`;
  - the `co-gcs-replicator` preflight warns rather than refusing to start
    (Section 3).
- **Containment holds for the new transforms,** measured on `co-processor`:
  - numpy, and the libsndfile soundfile bundles, load inside the allowlist after
    `contain()`;
  - Landlock's `EXECUTE` covers `execve` only;
  - lxml's extension modules already proved the path in production.
- **Tests** (Section 7):
  - the media goldens come from co-core directly, with byte pins on
    `co-processor`;
  - the schema is mirrored by co-core's model, field for field;
  - `scripts/smoke_align.py` runs the transforms on the scratch bus.

**Amended 2026-12-19 (a reader for alignment documents, processor#221):**
- The Grants table gains a reader of `gs://co-gcs-processor`: Archiver's
  `archiver-alignment-reader`, `objectViewer`, bucket-level, for the alignment
  documents its processing requests read (CannObserv/archiver#662). It is its own
  identity, not the notification composer's `archiver-processor-text-reader`
  (Section 2). The operator bound it on 2026-12-19 (CannObserv/cli#1558).
- The table now records `gs://co-gcs-processor` as read on 2026-12-19, after
  this binding, at etag `CAg=`. Each of the other buckets keeps its own read.
- No key has been minted, and nothing has read as this identity yet:
  CannObserv/archiver#662 slice C does both. No behaviour changes, and
  `processor_version` does not move.

**Amended 2026-12-20 (Archiver's cap is a total, processor#226):**
- Section 4's bound on Watcher's wait (N × `max_attempts` × T_max, plus one
  extraction) now says what N counts: every outstanding Archiver command, across
  every processor. Archiver confirmed its cap is total (CannObserv/archiver#693).
- No behaviour changes, and `processor_version` does not move.

**Amended 2026-12-20 (bump notice reaches every issuer, processor#227):**
- A move of `processor_version` gives notice to **each issuer**, Archiver as
  well as Watcher (D5, Section 5). Archiver caches successes without
  `processor_version` in its key (CannObserv/cli#1556), so the notice is how
  it learns that a media output moved: it names every moved media golden, or
  says none moved (CannObserv/archiver#693).
- `tests/test_pin.py` names each processor's issuer and holds both notice
  steps in `docs/DEPENDENCIES.md`, and Section 5's bullet, to every one.
- No behaviour changes, and `processor_version` does not move.

**Amended 2026-12-20 (a give-up is not a verdict, and failures name the build, processor#224, #225):**
- The pin moves from 0.54.10 to **0.54.13** (D5, Sections 2, 5 and 7):
  `processor_version` is `0.54.13+4`, and no golden moved, text or media.
- A give-up at the handler's cap is now `attempts_exhausted`, not
  `extraction_error` (cannobserv#887). It covers every attempt timing out,
  crashing, returning something malformed, or raising outside the child.
  `extraction_error` is the verdict only: the child ran the transform and it
  raised. This revisits the 2026-10-17 boundary: a timeout still can't be told
  from a document that defeats the parser, which is why the token says
  "not known to be deterministic" rather than blaming either. An unmatched
  `align` past 240 s is a give-up too (Section 4).
- Every failure fact carries `processor_version`, and its outcome record logs
  it from the fact (Section 4).
- Notice to Watcher (CannObserv/watcher#535) and Archiver, not coordination:
  both changes are additive (Section 5).

**Amended 2026-12-22 (co-core 0.55.0, `align` algorithm version 2, processor#233):**
- The pin moves from 0.54.13 to **0.55.0** (D5, Sections 2, 5 and 7):
  `processor_version` is `0.55.0+4`. No text golden moved, and neither
  envelope did. `alignment.json` moved in `algorithm_version` and
  `spec_fingerprint` only (Section 5).
- `ALIGN_ALGORITHM_VERSION` is 2 (cannobserv#894). Processor still runs one
  version, so from this deploy until Archiver adopts (CannObserv/archiver#712),
  an `align` spec naming version 1 is refused, a terminal `extraction_error`
  (Section 4). Processor moves first so that those refusals are cached under
  the version-1 fingerprint, which nothing asks for afterwards.
- Notice to Watcher (CannObserv/watcher#394) and Archiver
  (CannObserv/archiver#712), not coordination: the contract didn't move.

**Amended 2026-12-23 (co-core 0.58.0, pypdf 7.4.2, processor#246):**
- The pin moves from 0.55.0 to **0.58.0** (D5, Sections 2, 5 and 7):
  `processor_version` is `0.58.0+4`. It brings pypdf 7, whose 7.2.0 fixes
  GHSA-vxwm-8m4v-3m2w (high): a crafted PDF's CMap entries make text
  extraction use excessive memory.
- **PDF text can move, in whitespace only** (Section 5). No golden moved, text
  or media, but the PDF goldens can't show this change.
- A page pypdf can't read stays an `extraction_error` (Section 4).
- Notice to Watcher (CannObserv/watcher#394) and Archiver
  (CannObserv/archiver#723), not coordination: the contract didn't move.

**Amended 2026-12-23 (co-core 0.59.0, `raw_bytes`, processor#245):**
- The pin moves from 0.58.0 to **0.59.0** (D5, Sections 2, 5 and 7):
  `processor_version` is `0.59.0+4`. No existing golden moved, text or media.
- **`extract` honours `raw_bytes`** (cannobserv#914): the text is the input's own
  `sha256:<hex>`, for any type. The spec picks it, not the type, so dispatch is
  `extractor_for_config(config, media_type)` (Section 3).
- **A document with no text is `empty`:** a Word, PowerPoint, zip or image type,
  and a PDF with no text on any page. A selector on one of those types is
  refused, as on a PDF (Section 4). So a `[full_page, raw_bytes]` spec list
  compares a document by its text when it has any, by its bytes when it doesn't.
- `application/x-pdf` and `application/csv` reach the PDF and CSV extractors, so
  a body that doesn't parse as its type is an `extraction_error`.
- **`cryptography` joins the extraction stack** (cannobserv#918): co-core's extra
  asks for `pypdf[crypto]`, so an AES-encrypted PDF that opens without a password
  no longer depends on `google-auth` (Section 5).
- Notice to Watcher (CannObserv/watcher#394) and Archiver
  (CannObserv/archiver#714), not coordination: the contract didn't move.

**Amended 2026-12-24 (line N of a PDF's text is page N, processor#253):**
- What `extract` already did for a PDF is now a contract: `text.split("\n")` has one
  entry per page, so a search result can cite `#page=N` (Section 3, step 4; the quick
  reference). Tests hold it, in process and through the contained child (Section 7).
- No behaviour changes, and `processor_version` does not move.

**Amended 2026-12-24 (co-core 0.60.0, `align` algorithm version 3, processor#239):**
- The pin moves from 0.59.0 to **0.60.0** (D5, Sections 2, 5 and 7):
  `processor_version` is `0.60.0+4`. No text golden moved, and neither
  envelope did. `alignment.json` moved in `algorithm_version`,
  `spec_fingerprint` and four new Segment fields only (Section 5).
- `ALIGN_ALGORITHM_VERSION` is 3 (cannobserv#906): fewer boundaries are
  refused at a recording's edges, and a refused one says why. As at version 2,
  Processor moves first: from this deploy until Archiver adopts
  (CannObserv/archiver#718), an `align` spec naming version 2 is refused, a
  terminal `extraction_error` (Section 4).
- **`docs/schemas/alignment/1.json` gains four optional fields** on a Segment:
  `start_reason`, `end_reason`, `start_located` and `end_located`.
  `schema_version` stays 1 (the owner's decision): the change only adds fields,
  and stored version 2 documents, which lack them, still validate (Section 7).
- Notice to Watcher (CannObserv/watcher#394) and Archiver
  (CannObserv/archiver#718), not coordination: the contract didn't move.

**Amended 2026-12-25 (co-core 0.60.1, matches without text are `empty`, processor#262):**
- The pin moves from 0.60.0 to **0.60.1** (D5, Sections 2, 5 and 7):
  `processor_version` is `0.60.1+4`. No golden digest moved, text or media;
  the goldens' `co_core` is 0.60.1.
- **An `xpath` or `jsonpath` whose matches all have no text gives no chunks**
  (cannobserv#924), so the result is `empty` and the next spec runs. Two or more
  such matches gave newlines before, stored as text: the limit Section 5 named
  under 0.59.0 is gone. Five parity cases hold the rule and what it leaves
  alone (Section 7).
- The damaged-PDF case Section 3 leaves out is wider than #253 said: any
  page-list entry that isn't a page, as co-core now documents (cannobserv#929).
- Notice to Watcher (CannObserv/watcher#394) and Archiver
  (CannObserv/archiver#718), not coordination: no model or `canonical_text`
  moved. `align` stays at version 3, so the two deploys can come in either order.

**Amended 2026-12-26 (CI's Valkey has a second registry, processor#261):**
- `scripts/ci_service.sh` starts CI's `valkey/valkey:7.2.14` in place of
  `services:`. It pulls from `mirror.gcr.io`, then ECR Public. The engine and
  its version are unchanged.

**Amended 2026-12-28 (the shared deploy core, processor#273):**
- `scripts/deploy.sh` is the cohort's core (`deploying-releases`, version 3),
  installed and never edited. What is Processor's is in
  `scripts/deploy_hooks.sh` (Sections 2 and 7).
- Releases are root's (Section 3).
- Restarts back off, from 5 s up to every 60 s, under a cap of 10 starts in
  300 s, which automatic restarts alone never reach. So a GCS outage still ends
  in a restart, never in a stopped service (Section 2).

**Amended 2026-12-28 (root's patching units run the release, processor#272):**
- Each release carries the `patching-hosts` skill at the commit it pins, and
  root's patch-due check and daily report run it through `live` (Section 2).
- The drift check also counts the patching knob, and a skills bump that changes
  a file those units run (Sections 2 and 7).

**Amended 2026-12-28 (co-core 0.61.0, `align` algorithm version 4, processor#275):**
- The pin moves from 0.60.1 to **0.61.0** (D5, Sections 2, 5 and 7):
  `processor_version` is `0.61.0+4`. No text golden moved, and neither
  envelope did. `alignment.json` moved: all 8 boundaries, by at most 0.229 ms,
  with no status changed (Section 5).
- `ALIGN_ALGORITHM_VERSION` is 4 (cannobserv#938): every boundary is also
  matched on the sound right beside it, and fewer are refused. As at versions 2
  and 3, Processor moves first: from this deploy until Archiver adopts
  (CannObserv/archiver#741), an `align` spec naming version 3 is refused, a
  terminal `extraction_error` (Section 4).
- **`docs/schemas/alignment/1.json` gains two optional fields** on a Segment,
  `start_method` and `end_method`: which rule gave the offset. `schema_version`
  stays 1, as for version 3, and stored version 2 and 3 documents still validate
  (Section 7).
- Notice to Watcher (CannObserv/watcher#394) and Archiver
  (CannObserv/archiver#741), not coordination: the contract didn't move.

**Amended 2026-12-29 (the deploy core's version 4, processor#280):**
- `scripts/deploy.sh` is version 4 of the cohort's core. A deploy marks `live`
  unproved before the switch, and unmarks it once the build verifies. While the
  mark is there, the next deploy restarts and proves `processor`, even on the
  build `live` already names. Version 3 restarted nothing there and exited 0.
- The hooks, the units and the grants don't change.

**Amended 2026-12-29 (the drift check reads the deploy's mark, processor#284):**
- A deploy that leaves `live` unproved raises an alert, kind `unproved`, at the
  next hourly check, whether or not GitHub answers (Sections 2 and 7). The check
  reads the mark under the deploy's own lock, so a running deploy never raises it.
- A host the check can't read sends nothing in place of an `ok`.

---

## Why a new service

Watcher needs a processor for `content.process` commands: read a raw blob,
extract text from one `source_spec`, store the canonical text permanently by
hash, publish `content.derived` (#629, Watcher design Section 3). The design
first named Observo. Reviewing it showed a mismatch of shape, not of capability.

- **Observo is a stream engine.** Its Job machinery — N+1 processes per Job,
  scheduler, completion fan-in, fleet placement, a 6 GiB service cgroup — is
  sized for hours-long media work. Its one discrete path, the #488 `asset` Job
  (`pdf_extract_text`), pays that whole cost for a sub-second PDF parse, and its
  consumer deliberately biases itself as the OOM victim beside the video
  consumers.
- **Discrete transforms are a class, not a one-off.** Watcher's text extraction
  is first; Observo's own event work needs agendas and meeting materials
  transformed next; JSON extraction (cannobserv#354, taken in processor#37), OCR and
  similar follow.
- **Transformation separates cleanly from interpretation.** Taking agendas as
  the example: a generic transform (any agenda → chronological item list) and
  an org adapter (TVW's agenda format → precise items) are both
  transformation, owned here; applying the result to events, timelines and
  speakers is interpretation, owned by the issuer (Observo). The TVW agenda
  adapter belongs to Processor, not Observo.
- **Headless.** Spec authoring stays with the issuer (Watcher edits its specs
  today); human correction happens at interpretation. Processor has no UI.

Considered and rejected: a headless tier inside the Observo repo, extractable
later (cheaper now, but the cohort is heading to a separate service, and it ties
extraction to Observo's co-core bump cadence — Section 5); a `transform`
JobKind in Observo (makes Watcher's commands Observo Jobs, and gives the tier
state and UI it should not have).

## Decisions

| # | Decision |
|---|---|
| D1 | The service is **Processor**: repo `CannObserv/processor`, VM `co-processor`. `command.processor` names a transform *within* it (`"extract"` in v1; since processor#197 also Archiver's `"audio_features"` and `"align"`). |
| D2 | **Headless and stateless in v1**: no UI, no database. Idempotency is the write-if-absent store; correlation and dedupe are the issuer's (by `command_id`). |
| D3 | **Own identities**: broker ACL user, GCS service account, bucket, tailnet tag. Observo's broker#62 `observo` user is stripped. |
| D4 | **Own bucket** `gs://co-gcs-processor`, derived outputs only, so each reader's grant is a plain bucket-level `objectViewer`. *Amended 2026-11-15 (processor#130): was "Watcher's read grant"; Watcher's reader retired on watcher#420.* |
| D5 | **co-core pinned exactly; Processor owns the pin** (0.61.0 today, processor#275). Bumps are deliberate (Section 5). Processor coordinates with Watcher only when a bump changes the contract: the `content.process` / `content.derived` models or `canonical_text` semantics. It **gives each issuer notice whenever `processor_version` moves**: Watcher re-baselines on it, and Archiver caches successes without it (amended 2026-12-20, processor#227). Watcher still pins co-core for contracts and the bus (`==0.19.7` on 2026-10-10), and that pin no longer has to equal Processor's. *Amended 2026-10-10 (processor#47, after watcher#350). Until then: matched to Watcher, in lockstep, since both sides extracted during shadow. Watcher agreed to that on 2026-10-02 (watcher#325), and neither side deployed a bump until the parity corpus passed on it unchanged. Amended 2026-10-21 (processor#57): essence resolution left the contract, so a change to it is notice (Section 5).* |
| D6 | **Extraction runs in a killable child process** with a timeout and an address-space limit, never a thread. |
| D7 | Broker `NOPERM` and `OOM` are **transient**; a reclaim **re-runs** the extraction (no dedupe key). |
| D8 | **v1 scope is #629's requirements only.** |

Observability: each issuer sees its own work (Watcher through its
`process_commands`; Observo, once it issues, likewise); Processor's health is
an ops concern (logs, the broker probe, lag); a cohort-wide plane is later work.

---

## Section 1 — role, boundaries, v1 scope

**Role:** the cohort's headless discrete-transform service. A command is a pure
function of (input bytes, spec, `processor_version`). Consumes
`content.process`, publishes `content.derived`.

**Owns:** the transforms (co-core's generic HTML/PDF/CSV/XML/JSON extractors now; org
adapters later, selected by `command.processor` + spec); its bucket; draining
`content.process.dlq` (the writer of a queue is its drainer).

**Does not own:** spec authoring (issuer), interpretation (issuers), fetching
bytes (Replicator), change detection and diffing (Watcher), the durable registry
(Archiver), what readers do with its output. Archiver and Provisioner each read
`blobs/` with their own `objectViewer` (Section 2).

**v1:** Watcher's text extraction — #629's requirements 1–7 as amended here.
**Since processor#197:** Archiver's media transforms for offset calibration
(CannObserv/cli#1175): `audio_features` (an analysis copy to its envelope) and
`align` (two envelopes and Segment spans to an alignment document). Interpreting
the document, break attribution and the writes stay with the issuers.
**Later, each its own spec:** agenda adapters; Observo as an issuer; migrating
Observo's #488 `asset` Jobs; the cohort observability plane.

**Non-requirements (from #629):** no diff computation; no `source_spec` lists
(one spec per command — Watcher chains fallbacks as new commands); no
processor-version pin on the command; no job API — the bus is the interface.

## Section 2 — identities and infrastructure

| Thing | Value |
|---|---|
| Repo | `CannObserv/processor` — Python 3.12, uv, hatchling src layout |
| Dependencies | `co-core[extract,align]`, `co-core-aio[bus]`, `co-core-sync[gcs]`, all `==0.61.0` (Section 5; `align` since processor#197), from the private `co-pypi` Artifact Registry index (amended 2026-11-06, #121) |
| CI | the index's token minted through WIF as `co-pypi-reader` (org var `GCP_WIF_PROVIDER`), as in the other cohort repos (amended 2026-11-06, #121) |
| VM | exe.dev `co-processor`, 8 GB, default `exeuntu` image, tag `processor` |
| Service | systemd unit `processor`: `MemoryMax` below VM RAM, `Restart=on-failure`, retried for ever with a backoff up to 60 s (amended 2026-12-28, #273), `OOMPolicy=continue` (Section 4). Runs as its own user `processor` (no sudo, not in `docker`, no home), from a read-only release at `/srv/processor/live` that `scripts/deploy.sh` builds from a commit on `origin/main` (amended 2026-10-06, #2: the cohort's release standard, broker#22 / status#9; 2026-12-28, #273: by its shared core) |
| Env | `/etc/processor/.env` (root 600, read by systemd before it switches users), `CO_PROCESSOR_*` via pydantic-settings — never `os.getenv`. The GCS key reaches the service by `LoadCredential=` (amended 2026-10-06, #2) |
| Tailnet | `tag:processor`; policy `tag:processor` → `tag:broker` on 6379, and → `tag:status` on 9000 (amended 2026-10-07, #35: the drift check; since 2026-10-08 also the liveness check-in, #39) |
| Drift check | `processor-drift.timer` → `processor-drift.service`, hourly, as `processor`: `processor drift` asks GitHub (unauthenticated) whether live's `REVISION` lags `origin/main` in code that runs, and checks in to Status's monitor `co-processor-drift` at `http://status:9000`; `alert` once code has waited past 8 h, nothing when GitHub can't say. Apart from `processor run`: an outage of either costs only the check. Its key is a `LoadCredential=` from `/etc/processor/status-checkin.key`; it reads no `.env` (amended 2026-10-07, #35; CannObserv/status#24). What runs includes the `patching-hosts` skill each release carries and its knob, for root's two patching units; a skills bump counts only when it changes a file they run (amended 2026-12-28, #272). It also alerts, GitHub silent or not, while a deploy has left `/srv/processor/live.unproved` behind (amended 2026-12-29, #284) |
| Liveness | `processor run` checks in `ok` to Status's monitor `co-processor-live` every 5 min, only while its consume loop is making progress (a finished read, message or backoff within 605 s). Never `alert`: silence past the monitor's grace (900 s) is the page. Each check-in runs in a daemon thread, bounded at 10 s, one attempt per tick, so a Status outage never touches consumption. The same key as the drift check, by `LoadCredential=` (amended 2026-10-08, #39; CannObserv/status#24) |
| Bus URL | `redis://processor:<pw>@broker:6379/0` — the MagicDNS name, never the address, which a broker rebuild changes; the VM runs Tailscale with `--accept-dns=true`, as the cohort does (amended 2026-10-01, #8) |

**Grants.**

| Principal | Resource | Grant |
|---|---|---|
| ACL user `processor` | `content.process` | `+xreadgroup +xack +xautoclaim +xgroup\|create +xlen +xrange +xinfo\|stream +info +client\|setinfo +ping` |
| ACL user `processor` | `content.derived`, `content.process.dlq` | selector `(+xadd ~content.derived ~content.process.dlq)` |
| ACL user `processor` | `content.process.dlq` | selector `(+xdel ~content.process.dlq)` |
| `co-gcs-processor-writer` | `gs://co-gcs-processor` | `objectCreator` + `objectViewer`; **no delete** — append-only, never deleted |
| `co-gcs-processor-writer` | `gs://co-gcs-blobs` | `objectViewer` (Replicator's raw blobs — the input) |
| `co-gcs-processor-writer` | `gs://co-gcs-replicator` | `objectViewer`, bucket-level (Replicator's permanent tier: the analysis copies `audio_features` reads). Done 2026-12-19, the operator's (CannObserv/cli#1558, processor#197). The boot preflight's one-object listing, run as this identity on `co-processor`, passed the same day |
| Status tenant `co-processor` (production key, `/etc/processor/status-checkin.key`) | Status monitors `co-processor-drift` and `co-processor-live` | check-in only (`POST /api/v1/monitors/{id}/checkin`); Status's operator owns the monitors and their channels (CannObserv/status#24, #35, #39) |
| Archiver's `archiver-processor-text-reader@co-gcs.iam.gserviceaccount.com` (its notification composer: a size check, a ranged read and a hash check of `blobs/<sha256>.bin`; CannObserv/archiver#367 D4). No binding on `gs://co-gcs-blobs`, read 2026-10-31 | `gs://co-gcs-processor` | `objectViewer`, bucket-level |
| Archiver's `archiver-alignment-reader@co-gcs.iam.gserviceaccount.com` (reads alignment documents for its processing requests, CannObserv/archiver#662). Its own identity, not the text reader's. Bound 2026-12-19, the operator's (CannObserv/cli#1558). No key yet, and no read proven: both go to Archiver's host with archiver#662 slice C | `gs://co-gcs-processor` | `objectViewer`, bucket-level |
| Provisioner's `co-gcs-provisioner-reader@co-gcs.iam.gserviceaccount.com` (`provisioner-consumer`, by `LoadCredential=`: the current text by `extracted_fingerprint`; CannObserv/provisioner's spec D6). Bound since Provisioner's go-live, recorded here 2026-10-31 (processor#106) | `gs://co-gcs-processor` | `objectViewer`, bucket-level |

The GCP rows match each bucket's IAM policy as the operator last read it:
- `gs://co-gcs-processor`: 2026-12-19, after `archiver-alignment-reader`'s
  binding, at etag `CAg=` (CannObserv/cli#1558, processor#221). It had been read
  on 2026-10-31 at `CAY=` (processor#106). Watcher's `co-gcs-blob-reader` binding
  came off between the two reads, on 2026-11-15 (read back on
  CannObserv/watcher#420, no etag recorded).
- `gs://co-gcs-blobs`: 2026-10-31, at etag `CAk=` (processor#106).
- `gs://co-gcs-replicator`: its row's own record (CannObserv/cli#1558,
  processor#197), with no etag recorded.

`gs://co-gcs-processor` also carries the defaults GCS gives a new bucket, for
project `co-gcs`: Owner and Editor hold
`legacyBucketOwner` and `legacyObjectOwner`, Viewer holds `legacyBucketReader`
and `legacyObjectReader`. So anyone with Viewer on `co-gcs` can read our objects.

The ACL shape copies broker#62's `observo` user. Withheld on purpose, as there:
`+xpending`, `+xclaim`, `+xread`, `+xtrim`, and `+set`/`+exists` — Processor
keeps no Redis keys (idempotency is the content-addressed store). A command the
consumer needs but lacks surfaces as `NOPERM`; `ACL LOG` on the broker names it,
and the broker widens grants live.

**The read allowlist** (processor#197; cannobserv#861 leaves it to the
processor):
- `co-gcs-blobs`;
- `co-gcs-replicator`, prefix `blobs` (`CO_PROCESSOR_PERMANENT_BUCKET` /
  `_PREFIX`);
- `co-gcs-processor` itself, whose envelopes `align` reads back.

A command's `input_uri`, and each extra input's `uri`, must equal one of these
stores' `uri_for(digest)`. One allowlist serves every processor, as the contract
has it: each read is by digest and re-hashed, so a cross-store read is harmless.

Bucket: uniform bucket-level access, public access prevention, no lifecycle
rules, key scheme `blobs/<sha256>.bin` (co-core's cohort scheme,
`DEFAULT_PREFIX = "blobs"`). Every reader's grant is bucket-level, so Archiver
and Provisioner read every prefix, and both read `blobs/` today. A later
processor whose output either must not read gets its own prefix then, and the
split names, for each of the two, whether its grant narrows to `blobs/`. The
envelopes and alignment documents (processor#197) go to `blobs/` too. Archiver
reads its alignment documents there, as `archiver-alignment-reader`
(processor#221). Neither reader is harmed by the other's
objects, so no split.

## Section 3 — runtime and code structure

One async process, one consumer: co-core-aio's `AsyncBusConsumer` on group
`group_name(CONTENT_PROCESS, "processor")` = `processor.process`, created with
`ensure_group` from `$` **before Watcher issues its first command** (Section 6).
Serial: one command at a time.

**Per message:**

1. **Decode** — `from_wire(fields, topic=CONTENT_PROCESS, message_id=…)` into the
   canonical `ContentProcessCommand` (its `processor` is `str`, so an unknown
   processor decodes and can be refused). Undecodable → DLQ.
2. **Route** — `command.processor` through a small registry: `"extract"`, and
   since processor#197 `"audio_features"` and `"align"`. Each entry names the
   function, the outcome type the child must return, the output's media type,
   and how many `extra_inputs` the command carries (0, 0 and 1). A wrong count
   is `invalid_input`.
3. **Read inputs** — `validate_fingerprint(command.input_digest)` (bare hex).
   `input_uri` must equal one allowlisted store's `uri_for(input_digest)`
   (Section 2), else `invalid_input`; never resolve `input_uri` as a path. Read
   with that store's `open(input_digest)`; re-hash the bytes and compare to
   `input_digest`. Each extra input, `{uri, digest}`, is read the same way, and
   its failure says `extra input <i>` in the detail (processor#197).
4. **Extract** — in the child process (below), the pure core: config =
   `extraction_config_from_spec(source_spec)` with
   `extraction_overrides_for_essence(command.media_type)` merged over it;
   `extractor_for_config(config, command.media_type)`, which reads `raw_bytes`
   from the config before it looks at the type (amended 2026-12-23,
   processor#245); `bytes = canonical_text(result.chunks)`. The command's `media_type` is
   already resolved by the issuer (cannobserv#486 D1) — do not re-resolve or
   sniff.
   **The page contract (added 2026-12-24, processor#253).** For an
   `application/pdf` or `application/x-pdf` input under `full_page`, when the
   output isn't `empty`, line N of the text is page N:
   - **Reading it.** `text.split("\n")` has one entry per page, and entry N - 1 is
     page N's text. Not `splitlines()`, which drops an empty last page.
   - **N is the page's position in the file,** counted from 1, not the number
     printed on it. `#page=N` in a URL means the same (RFC 8118, section 3).
   - **An empty entry is a page with no text pypdf can read:** a blank page, or a
     picture or scan of one.
   - **Why it holds.** co-core's `PdfExtractor` gives one chunk per page, in order,
     blank ones included, and turns every run of whitespace inside a page into one
     space. `canonical_text` joins the chunks with `\n`.
   - **If a co-core bump breaks it,** the tests in Section 7 fail. That is a contract
     change, not a test to update: agree it with whoever cites pages before deploying.
   - **Checked** on 40 public agendas, minutes, rules and reports, 1,085 pages,
     against PDFium's reading of the same files: no exception (processor#253).
   - **Not covered:** a PDF with no text on any page, which is `empty`; a
     `raw_bytes` output, which is a digest; line breaks within a page, which are
     gone; and every other type, whose lines aren't pages.
   - **Nor a damaged PDF whose page list has an entry that isn't a page:** a
     reference to an object missing from the file, `null`, an empty dictionary, or
     not a dictionary. pypdf skips the entry, and any pages under it, without
     raising, while a viewer may count them. Each later line is then too low by the
     number of pages skipped, not always by one. co-core documents the case since
     0.60.1 (cannobserv#929). No real document checked does this.
   The media transforms (processor#197) run the same way, in the child:
   `audio_features(raw, media_type, spec)` and `align(reference, media_type,
   spec, target)` in `processors/align.py`.
   - **The spec.** Each validates the spec with co-core's model (`FeaturesSpec`,
     `AlignSpec`). It refuses an `algorithm_version` other than the one co-core
     runs: co-core doesn't check it, and a mismatch would report a fingerprint
     for an algorithm that didn't run.
   - **The co-core call.** Then it calls `co_core.pure.align`.
   - **The document.** `align` writes it as canonical JSON: sorted keys, no
     whitespace, UTF-8, every field. From algorithm version 3 a refused boundary
     carries its reason (processor#239), and from version 4 any other carries the
     method that gave its offset (processor#275). The schema leaves the six fields
     those versions added optional, since stored documents never change. The reason
     and the method are any string: a later version may add one.
   - **Ignored.** `media_type` is ignored, because nothing dispatches on it.
   - **The fact's fingerprint.** The fact's `spec_fingerprint` hashes the
     command's spec as sent, which is the contract. The document's hashes the
     parsed spec, defaults filled in, so the two agree when the issuer sends
     `to_spec()` whole.
5. **Store** — unless `bytes == b""`: output store `store(bytes,
   bare_sha256(output_digest), <the registry's media type>)`, write-if-absent:
   `CANONICAL_TEXT_MEDIA_TYPE`, `AUDIO_ENVELOPE_MEDIA_TYPE` or
   `ALIGNMENT_MEDIA_TYPE`. The fact names no processor (cannobserv#861), so the
   pairing is kept here, never taken from the child.
6. **Publish** `ProcessingCompleteEmit`, then **ack**.

**The child process.** Each command gets a fresh interpreter (`python -I -m
processor._child`, over asyncio's subprocess API), killed on timeout. On a crash, the child's exit code tells the parent. The
child sets `RLIMIT_AS` on itself before it imports the extractors, so a
memory-hungry document raises `MemoryError` in the child instead of drawing
the OOM killer. A thread cannot be killed; one PDF that wedges pypdf would
stall the consumer forever.

Not a `ProcessPoolExecutor`: it cannot kill a running task on timeout
without private internals. On 3.12 it also forks from the asyncio parent
with its GCS client, and the child inherits that address space, which makes
`RLIMIT_AS` hard to size.

Not `multiprocessing` spawn either: spawn re-imports the parent's `__main__`,
with its redis and GCS clients, in every child. The child parses untrusted
documents, so it gets a scrubbed environment (no broker credential, no GCS
key). The parent decodes its result with an unpickler that allows no global
but `ExtractOutcome` and, since processor#197, `MediaOutcome`. At ≤ ~100 commands/day the start-up cost is noise
(amended 2026-09-29/30).

**Containment (amended 2026-10-06, #2).** The child is assumed to be
compromised by the document it parses. Until 2026-10-06 it ran as the
operator's user, with sudo and the `docker` group, and could read the env
file, the GCS key, the parent's `/proc/<pid>/environ`, and open any
connection. Now, in layers:

1. **The child contains itself** (`processor._contain`, stdlib `ctypes`, no
   binding) after `RLIMIT_AS` and before it reads its request:
   - *Landlock* (ABI ≥ 6): read only on a derived allowlist, and no program
     run from it (no `execve`, not even the dynamic loader; CR 2) (each
     `sys.path` entry, the stdlib, the directories of the shared libraries
     already loaded (the loader's, so libgcc_s beside libc is found; Python's
     `LIBDIR` is not the system's on CI), `/etc/ld.so.cache`, and the
     mime-types files co-core reads at import).
     It writes nothing, and reads nothing under `/proc`, `/etc/processor`,
     `/run/credentials` or a home directory. No TCP bind or connect. Abstract
     unix sockets and signals are scoped to its own domain. An allowlist
     entry that would widen the set (`/`, `/etc`, `/home`, a home directory,
     a directory holding `.env`) is refused.
   - *seccomp*: `socket`, `socketpair` and `io_uring_*` fail with EPERM;
     another arch's syscalls kill it. Landlock on 6.12 does not cover a
     connect to an existing pathname unix socket (tailscaled's is 0666;
     docker's meant root), so the child opens no socket at all.

   `CO_PROCESSOR_CHILD_CONTAINMENT` is `required` by default: `processor
   run` refuses to start where the kernel cannot contain the child, or
   where one real extraction through the contained child fails at boot (the
   canary; CR 1). Since processor#197 the canary also runs `audio_features`
   on 1 s of Opus silence, so numpy and libsndfile are proven inside the
   allowlist too. Its failure refuses the start, while the `co-gcs-replicator`
   preflight only warns: a failing canary is the release's defect, which the
   deploy's verify rolls back, and a missing grant is the operator's. Measured there: both load after `contain()`. soundfile 0.14
   loads the libsndfile it bundles under `site-packages`, never through
   `find_library` (which would `execve`). Landlock's `EXECUTE` covers `execve`,
   not a library mapped after containment, as lxml's extension modules showed
   first. A child that fails to contain itself exits 70 before
   reading its request
   (a crash, never a verdict). `off` is for dev and CI kernels only; the
   test suite's header says which mode it ran.
2. **The parent is undumpable** (`PR_SET_DUMPABLE` 0, first thing in
   `processor run`), so no same-uid process reads its environment, which
   holds the broker credential.
3. **A dedicated user, `processor`**, owns nothing it runs: the release is
   root's and read-only (amended 2026-12-28, #273; `exedev`'s before),
   `/etc/processor` is root's, and the keys (GCS's,
   and since #39 Status's) come through `LoadCredential=`. `ProtectHome=yes` and `ProtectSystem=strict`.

What stays reachable from a compromised child: the kernel's other syscalls;
its own code, the stdlib and the shared libraries; CPU to the timeout and
memory to `RLIMIT_AS`; and the output of its own command, which only
Watcher's comparison checks.

**Layout:**

- `processors/extract.py` — the pure core: `(raw, media_type, source_spec) →
  outcome` (canonical bytes, `output_digest`, `empty`, `spec_fingerprint`,
  `spec_schema_version`, `processor_version`). No I/O; the golden-digest parity
  target.
- `processors/align.py` — the media transforms' pure core (processor#197):
  `MediaOutcome` (bytes, `output_digest`, `spec_fingerprint`,
  `spec_schema_version`, `processor_version`; never `empty`). No I/O; the
  media goldens' target.
- Thin shells: bus wiring, the input/output store builders (`GcsBlobStore` from
  `co_core_sync.drivers.blobstore.gcs`), settings, `__main__`, the DLQ CLI.
- A processor registry keyed by `command.processor`; org adapters later join as
  registry entries or spec-selected variants without touching the shells.

**Health (no HTTP server in v1):** systemd restarts a crash. **The liveness
check-in** (amended 2026-10-08, #39; `processor.liveness`) is a task beside the
consume loop on the same event loop. The loop stamps `last_progress` after every
step, backoff included, and after every message, reclaimed ones included. A
reclaim walk over a backlog takes one command's time per entry, so it is not a
wedge. The heartbeat checks in `ok` to `co-processor-live` every
`live_interval_s` while that stamp is no older than `reclaim_min_idle_ms +
read_block_ms`, the reclaim's own bound for a dead command plus one read.
Otherwise it stays silent:
- an idle queue still turns the loop, so it never reads as an outage;
- a broker outage backs off and counts as alive. Its end is logged: the first
  good step after it logs `consumer loop recovered` with `after_failures`
  (amended 2026-11-16, #134);
- a wedged loop goes silent while the process stays up.

The check-in is blocking `requests`, so it runs in a daemon thread, not the
default executor. The handler's GCS calls use that executor, and `asyncio.run`
waits for it at exit. Each check-in is awaited for at most
`live_checkin_timeout_s`. A tick whose predecessor is still in flight is
skipped, and nothing raises into the loop. The broker probe and
`XINFO GROUPS` cover lag and a missing group; structured JSON logs in the cohort
schema (`timestamp` ISO 8601 UTC, `level`, `logger`, `message` — the fields
Observo adopted in #395/#407) so the later plane can ingest them unchanged. When
an entry point's stderr is the journal, as under both units (`processor run`,
`processor drift`; systemd's `JOURNAL_STREAM` names stderr's own device and
inode), each line carries its level as an sd-daemon `<N>` prefix (CRITICAL 2,
ERROR 3, WARNING 4, INFO 6, DEBUG 7), which journald strips into `PRIORITY`: the
stored message is the same JSON, and `journalctl -p warning` finds WARNING and
above. Elsewhere (a terminal, `systemd-run --pipe`) there is no prefix
(processor#76). Logging is not output: `processor_version` does not move.

## Section 4 — failure handling

| Condition | Publish | Ack |
|---|---|---|
| Undecodable frame, or a well-formed frame that is not a `content_process` command | — (DLQ) | yes |
| `processor` not in the registry (`extract`, `audio_features`, `align`; amended 2026-12-18) | `unsupported_processor`, terminal | yes |
| Malformed digest, or an `input_uri` no allowlisted store recognizes; the same for an extra input; or the wrong number of `extra_inputs` for the processor (amended 2026-12-18, processor#197) | `invalid_input`, terminal (issuer does not re-fetch) | yes |
| Input bytes gone, or the download fails its checksum (`DataCorruption`, amended 2026-09-30) | `input_unreadable`, terminal for the command (issuer re-fetches, capped) | yes |
| Bytes hash ≠ `input_digest` | `input_digest_mismatch`, terminal | yes |
| Extractor raises, including `MemoryError` under `RLIMIT_AS`, a JSON body co-core can't parse (`ValueError`, as for PDF and XML), and a spec co-core refuses (`UnsupportedExtractionError` since 0.32.0, cannobserv#523; on 0.51.1: `regex`, an empty `xpath` or `jsonpath`, an invalid `xpath`, `jsonpath` or CSS selector, an unknown algorithm, `xpath` on PDF / CSV / JSON, `css` on XML / PDF / CSV / JSON, `jsonpath` on anything but JSON, `ignore_selectors` on anything but HTML, an `include_description` that isn't a bool, and a true one on any algorithm but `full_page` or on any body but an RSS or Atom feed; since 0.59.0, any selector on a type with no text, and a `selector` or `ignore_selectors` beside `raw_bytes`), amended 2026-10-12, 2026-10-20, 2026-11-23 and 2026-12-23. For the media transforms (amended 2026-12-18, processor#197): a spec `FeaturesSpec` / `AlignSpec` refuses or one naming another `algorithm_version` (`UnsupportedSpecError`), bytes libsndfile can't decode or not 16 kHz mono (`FeaturesInputError`), an input that isn't an envelope (`FeaturesFormatError`), envelopes of different versions or rates (`AlignInputError`); all `ValueError`s | `extraction_error`, terminal | yes |
| Child timeout (its transform's: `extract` and `audio_features` 120 s, `align` 240 s; amended 2026-12-18) or crash, a child that exits before reading its request (70, an import failure), a malformed result, or a non-transient raise inside the handler (the read, the store); amended 2026-12-20, processor#224 | — | no; the 3rd attempt publishes `attempts_exhausted`, terminal, and acks (`extraction_error` before co-core 0.54.13) |
| A non-transient exception escaping the handler (a bug, or an ack or dead-letter refused), amended 2026-09-30, 2026-10-02, 2026-10-05 and 2026-10-17 | at the cap, `dead_lettered`, terminal, unless this entry's fact already went out (a fact published before a refused ack stands) | no; counted like a strike, and the 3rd attempt publishes, then dead-letters the entry with the exception as its reason. A dead-letter that does not land is retried alone, without running the command again (#28) |
| GCS 5xx / 429 / timeout / auth; broker `NOPERM`; broker `OOM command not allowed`; broker `MISCONF` / `BUSY` / `MASTERDOWN` / `TRYAGAIN` / `CLUSTERDOWN` / `NOREPLICAS` (amended 2026-09-30) | — | no; the entry is reclaimed |
| A non-transient publish failure (e.g. `WRONGTYPE`, or a bug in serialization), amended 2026-09-30, 2026-10-02, 2026-10-05 and 2026-10-17 | at the cap, `dead_lettered`, terminal, best effort (the same refusal usually refuses it too) | no; counted like a strike, and the 3rd attempt dead-letters the entry (retried alone if it does not land, #28) |

- **`unsupported_media_type` is never emitted in v1** — `extractor_for_config`
  is total (HTML for anything unknown; no text for a type known to hold none).
- **The retry cap is counted in memory**, per stream entry id: `+xpending` is
  withheld and `XAUTOCLAIM` returns no delivery count. A parent restart resets
  it; with the child's `RLIMIT_AS`, parent restarts are rare and a poison
  command gets at most three more attempts. Too loose in practice → ask the
  broker for `+xpending`.
- **Infrastructure failures are uncapped.** Publish nothing; the reclaim retries.
  Watcher's reaper re-issues a stale command under a fresh id only once
  Processor has answered a command published after it (watcher#325, amended
  2026-10-02 and 2026-10-03). A fact for just any command is not enough: a
  Processor draining a backlog after an outage would trigger re-issues of
  everything queued behind its first answer. While Processor is down, commands
  queue in `processor.process`; Watcher reports one signal, `processor has not
  reached held process commands — down, or draining its backlog`, and items as
  *processing delayed*. On restart, Processor works through the backlog,
  superseded commands included. Watcher discards a fact for a superseded or
  expired command, so they need no special handling. An outage longer than
  Replicator's blob TTL yields `input_unreadable`, then Watcher's capped
  re-fetch. v1 never publishes the `transient` token.
  - **The two timers** (measured with Watcher, watcher#325, 2026-10-03).
    Watcher re-issues after 1800 s (`WATCHER_PROCESS_COMMAND_TIMEOUT_SECONDS`,
    its default). Processor retries a failed attempt from the PEL 10–11 min
    after it was delivered (`reclaim_min_idle_ms` 600 s, plus a walk every
    `reclaim_interval_s` 60 s). So for a command Processor reaches promptly,
    one failed attempt never triggers a re-issue. Only a command failing
    transiently for over 30 min, or reached late (say behind a backlog), can
    be answered twice; the original's fact then lands on an expired row and is
    dropped as `late`: duplicate work, not a wrong verdict.
- **Order is store → publish → ack.** A transient publish failure leaves the entry
  unacked; the reclaim re-runs, the store write is a no-op, the publish lands.
  An ack failure after a successful publish yields a duplicate fact. Watcher
  dedupes on its `process_commands` row: the first terminal fact per
  `command_id` decides, and later ones are logged and dropped (watcher#325,
  amended 2026-10-03). So a success then a failure leaves the success standing,
  and a duplicate success sends Archiver no second renewal.
- **Reclaim idle time exceeds the longest transform timeout** (plus 60 s), so a
  slow command is not reclaimed from under itself.
- **The per-transform timeouts and Watcher's line** (amended 2026-12-18,
  processor#197).
  - **What was measured on `co-processor`,** contained, under 3 GiB:
    - a 6-hour analysis copy's `audio_features`: 27 s, at a 388 MB peak RSS;
    - a matched `align`, 35 min against 6 h: 0.94 s;
    - an `align` whose reference the target lacks: 0.15 s per window against
      a 6-hour target, each falling back to a full search. Unmatched, 3 h
      against 6 h, it took 650 s.
  - **Why the bound is N × `max_attempts` × T_max.** Watcher holds a command
    silent past 1,800 s (CannObserv/watcher#504). The consumer is serial, and a
    timeout is a strike, retried up to `max_attempts`. So a Watcher command can
    wait behind Archiver's N outstanding commands for up to N ×
    `max_attempts` × T_max, plus its own extraction.
  - **The bound at Archiver's throttle** (N=2, CannObserv/archiver#662): 2 × 3
    × 240 + 120 = 1,560 s. `tests/test_settings.py` holds the defaults to it.
  - **N is Archiver's total, across every processor** (amended 2026-12-20,
    processor#226). It counts every outstanding Archiver command on
    `content.process`, whatever its `processor`. A cap per processor would break
    the bound at the third processor. Archiver's cap is total today: its
    `open_command_count` counts every open `processing_commands` row, under
    `ARCHIVER_PROCESSING_MAX_IN_FLIGHT` (CannObserv/archiver#693).
    - Processor holds its half: the defaults, in `tests/test_settings.py`.
    - Archiver holds the cap. Its test and ceiling citing this section are
      CannObserv/archiver#693's.
    - Triggered or recurring processing stays inside the bound only under that
      total cap. More throughput is a separate stream with its own consumer, a
      spec amendment, not a priority lane on this one.
  - **A third outstanding command, or a longer `align`,** breaks the bound.
    That needs a lower throttle, or co-core bounding the full-search fallback.
  - **An unmatched `align` longer than 240 s** fails terminally after three
    timeouts: `attempts_exhausted` (amended 2026-12-20, processor#224), a
    give-up, not the verdict "no alignment". Archiver's cache holds only
    `extraction_error`, so a repeat issues again.
- **The permanent store's grant** (amended 2026-12-18). Without
  `objectViewer` on `co-gcs-replicator` (CannObserv/cli#1558; granted
  2026-12-19, and the rule still holds if it is ever withdrawn):
  - an `audio_features` read gets 403. That is transient (the GCS row above),
    so the command stays pending and runs once the grant lands;
  - the boot preflight of that store warns rather than refusing to start, so
    Watcher's extraction never waits on a media grant.
- **`OOMPolicy=continue`** on the unit: systemd's default stops the whole unit
  when any process in it is OOM-killed.
- **DLQ CLI:** `processor dlq list | show | drop` over `XRANGE`/`XDEL`
  (`dlq_name(CONTENT_PROCESS)` = `content.process.dlq`). No replay — an
  undecodable frame has nothing to replay, and a command dead-lettered after
  escaping exceptions is a bug to fix.
- **A dead-lettered command still gets a fact** (amended 2026-10-02, #17, and
  2026-10-17, #21). Before dead-lettering a decodable command at the cap,
  Processor publishes `processing_failed` with `terminal=true`,
  `reason=dead_lettered`, and `detail` = `dead-lettered: <the DLQ reason>`.
  Without it Watcher would wait on the command. Its reaper re-issues only once Processor answers a later command
  (watcher#325, amended 2026-10-03), and its health reads a quiet Processor as
  down. Watcher closes the command instead: in shadow only an audit entry,
  after cutover the item's failure path.
  - **The token** (cannobserv#536, co-core 0.37.0). Until 0.37.0 it was
    `extraction_error`, which reads as a bad spec when the fault is
    Processor's. `dead_lettered` is published only here. The handler's own cap
    stayed `extraction_error` until co-core 0.54.13: a timeout or crash can't be
    told from a document that defeats the parser, and a raise outside the
    parser reads the same (upstream's accepted limit). Since then it is
    `attempts_exhausted` (cannobserv#887, processor#224), which says the
    outcome isn't known to be deterministic, and carries the accepted limit. A Watcher that predates the token routes it
    as it routes a give-up today; its processor-blaming route is watcher#386.
  - **No second failure fact.** It is skipped when this entry's fact already
    went out: a refused ack, or a dead-letter retried after the fact landed.
    That memory is per process: after a restart, a re-run that reaches the cap
    again publishes another, which Watcher drops (first fact wins).
  - **A transient refusal** leaves the entry pending (uncapped); a non-transient
    one is logged, and the entry is dead-lettered anyway. That command gets no
    fact, but it is not left open. Watcher re-issues it once it is past the
    re-issue threshold and Processor has answered a later command. In a quiet
    period, Watcher's hard limit (24 h, `WATCHER_PROCESS_COMMAND_HARD_LIMIT_SECONDS`)
    expires it instead; after cutover that fails the fetch with
    `processing_timeout` and sets the item to ERROR, and the next scheduled
    fetch starts a fresh lineage.
  - **No re-run after giving up** (amended 2026-10-05, #28). If the give-up
    does not finish (the failure fact refused transiently, or the dead-letter
    refused either way), the entry stays pending and the next reclaim retries
    the give-up only: the failure fact if it has not gone out, then the
    dead-letter, with the original reason and traceback. The command does not
    run again, so no success fact can follow the failure, and the untrusted
    parser (#2) never sees that input again. A dead-letter refused every time
    (say `WRONGTYPE` on `content.process.dlq`) leaves the entry pending: each
    reclaim, about every 11 min, logs one `dead-lettering` record at ERROR
    (`handle_skipped` true) and runs nothing. That memory is per process, like
    the strikes: after a restart the command runs again from attempt 1, and a
    run that now succeeds publishes a success fact and acks. Under
    first-fact-wins the failure stands.
  - **Frames that are not commands** (undecodable, or foreign events) carry no
    `command_id`, so they get no fact.
- **Every outcome logs** `command_id`, `info_source_id`, reason and timings. It also logs
  `input_digest` once it is a valid fingerprint; a malformed one is left out, and its
  `invalid_input` detail quotes it. Likewise `extra_input_digests` once every one is
  valid (processor#197). `extract_ms` times the child, whatever the transform.
  Once a complete fact exists, it adds `output_digest` (absent when `empty`),
  `output_size_bytes`, `empty` and `processor_version`, taken from that fact (#26).
  A failure fact's record logs its `processor_version` too (amended 2026-12-20,
  processor#225).
  A stored output also logs `output_created`: whether this call created the
  object, from co-core's `store_reporting` (cannobserv#530, #140; not `created`,
  a `LogRecord` attribute). It's a log signal, never a branch, because each
  backend is exact one way only. A GCS `true` is exact, but a `false` may be
  the SDK retrying this call's own create into the 412. A local `false` is
  exact, but a `true` may be a race. An empty output stores nothing and logs
  no `output_created`. *Amended 2026-11-23 (processor#140). Until then the
  write wasn't logged, because co-core's write-if-absent swallowed the 412.*

These answer the two points broker#62 left for the consumer to state: `NOPERM`
is transient, and under `maxmemory` a refused `XADD` is transient, with the
reclaim re-running (not re-publishing) the extraction.

## Section 5 — versioning and the co-core pin

- `processor_version = processor_version(LOCAL_GENERATION)` (co-core,
  `co_core.pure.extract.canonical`), spelled `"<co-core version>+<generation>"`.
  **`LOCAL_GENERATION = 1`**, which matched Watcher's `LOCAL_EXTRACTION_GENERATION =
  1` at the cutover: the dispatch Processor runs is Watcher's, lifted into
  co-core. Since watcher#350 nothing on Watcher's side has to match. Bump it by
  hand when output can move in a way co-core's version cannot see: Processor's
  own logic (config merging, dispatch) changes, or the **extraction stack**
  moves outside a co-core bump (amended 2026-10-24, processor#71).
  - The extraction stack is the transitive closure of co-core's `extract` extra
    in `uv.lock`: beautifulsoup4, cffi, cryptography, et-xmlfile, html5lib, lxml,
    openpyxl, pycparser, pypdf, python-jsonpath, six, soupsieve,
    typing-extensions, webencodings. co-core floors them loosely
    (`pypdf[crypto]>=7.2.0,<8`), so a re-lock can move output under
    an unchanged `processor_version`, and Watcher's Option A reads a moved
    fingerprint under an unchanged version as a content change, notified.
    `tests/test_pin.py` holds the stack's versions in the lock and the venv.
  - A move gives each issuer notice, as a co-core bump does, with the evidence of
    what moved. At a co-core bump the stack may move with it; the version moves
    anyway, so the generation stays.
  - **`LOCAL_GENERATION = 4`** since processor#138: soupsieve 2.10 → 4.1.1 for
    its advisories, by `override-dependencies` past co-core 0.38.0's `<3`. No
    fingerprint moved over 289 HTML files × 34 selector configs, and the goldens
    and the real corpus held. A complex or nested `:has()` now refuses
    (soupsieve 3.0's strict `:has()`). The override went at processor#140: co-core
    0.51.1 floors soupsieve at 4.1 itself. soupsieve 4.1.3 rode along with that
    bump, so the generation stayed 4. On co-core 0.51.1, over 311 HTML files × 34
    selector configs (the same input classes), 4.1.1 and 4.1.3 gave identical
    results run for run. Nothing moved: the same strict-`:has()` refusals, and the
    same 2 timeouts on one 10 MB page.
  - 3 was processor#112: pypdf 6.21.2 → 6.21.4 for its advisories. Over the same
    corpora at HEAD, 0 of 110 PDFs extracted differently; the goldens and the
    real corpus held.
  - 2 was processor#71: pypdf 6.19.0 → 6.21.2 for its advisories. Over pypdf's
    and py-pdf's sample corpora, 4 of 106 PDFs extracted differently (word
    spacing); the goldens and the real corpus held.
- **The align stack** (amended 2026-12-18, processor#197). This is the closure of
  co-core's `align` extra: numpy, soundfile (which bundles libsndfile), cffi,
  pycparser and typing-extensions.
  - It is held in `tests/test_pin.py` as `ALIGN_STACK`, under the extraction
    stack's rule: moving it outside a co-core bump bumps `LOCAL_GENERATION`.
  - The media goldens' byte pins on `co-processor` (Section 7) catch a move that
    changes an envelope.
  - Archiver keys its cache on `spec_fingerprint`, not on `processor_version`.
    So the generation is Processor's purity claim, not Archiver's cache key.
  - **The fingerprint carries the algorithm version only when the spec names
    it.** `algorithm_version` has a default in both co-core models, and the
    fact hashes the spec as sent. So `{}` fingerprints the same under every
    version. `to_spec()` names it, which is why the issuer sends it whole. A
    spec that omits it is accepted, as co-core's model accepts it; refusing it
    would be a contract change, raised on CannObserv/archiver#662.
- **co-core `==0.61.0`** since processor#275 (2026-12-28). Before it, `==0.60.1`
  since processor#262 (2026-12-25), `==0.60.0`
  since processor#239 (2026-12-24), `==0.59.0`
  since processor#245 (2026-12-23), `==0.58.0`
  since processor#246 (2026-12-23), `==0.55.0`
  since processor#233 (2026-12-22), `==0.54.13`
  since processor#224 (2026-12-20), `==0.54.10`
  since processor#197 (2026-12-18), `==0.51.1`
  since processor#140 (2026-11-23), `==0.38.0`
  since processor#37 (2026-10-20), `==0.37.0` since processor#21 (2026-10-17),
  and `==0.32.0` since processor#29 (2026-10-12), the catch-up jump from 0.19.7,
  the version Watcher's `uv.lock` resolved at the cutover (Watcher's
  `pyproject.toml` allowed `>=0.19.6,<0.20`), so both sides reported `"0.19.7+1"`
  from the first shadow command. Since D5's 2026-10-10 amendment, Watcher's lock
  no longer constrains this pin. Processor needs `GcsBlobStore` (0.19.3+), the
  `content.process` types (0.19.4) and `store_reporting` (0.41.0).
  - **Across 0.60.1 → 0.61.0,** code moves in `pure/align/` only: `alignment.py`,
    `models.py` and `spec.py` (the import-closure diff, processor#202).
    `ALIGN_ALGORITHM_VERSION` is 4 (cannobserv#938); `FEATURES_ALGORITHM_VERSION`
    stays 1.
    - **Offsets move.** Slices of 0.6 to 2.5 s beside every boundary are searched
      for near the offsets already known there. Where at least 6 of the 12 agree, their
      median replaces the windows' answer, a `measured` one included (method
      `fine`). Over 12 production recordings, cannobserv#938 found 232 settled
      offsets moved by more than 1 ms, 38 by more than 20 ms and 6 by more than
      100 ms, the largest 349 ms.
    - **Fewer refusals.** There, refused Segments go from 27 to 6, and nothing
      settled becomes refused. A boundary still refused can take the offset of the
      Segment it meets, as `inherited` (method `shared`).
    - **Counts change meaning by method.** With `fine`, `*_windows`, `*_located`
      and `*_agreeing` count slices, `*_peak_ratio` is null, and the uncertainty is
      smaller than a `windows` one for the same quality of match. Don't compare
      them across methods.
    - **Known limits.** Two Segments that meet can disagree, where only one has a
      fine match. An offset that moves by more than 1 s for a few seconds and comes
      back can still be measured wrong, and so can a boundary past a jump near a
      recording's edge, both as before.
    - **The goldens show the fine match only.** All 8 boundaries of
      `alignment.json` are `fine`, moved by at most 0.229 ms. No text golden and
      neither envelope moved, and the real corpus held.
    - **The cost is small:** 1.54 s against 1.39 s, at the same peak memory, on a
      synthetic 4-hour pair of 240 Segments.
    - Archiver's version-3 specs are refused until it adopts
      (CannObserv/archiver#741). Notice, not coordination: no model on the bus and
      no `canonical_text` moved. The lock moves the three co-core packages only,
      and the generation stays 4.
  - **Across 0.60.0 → 0.60.1,** code moves in `pure/extract/` only:
    `_xpath.py` and `json_.py` (the import-closure diff, processor#202). Six
    files move in docstrings, `canonical.py` and `models/changes.py` among them.
    `ALIGN_ALGORITHM_VERSION` stays 3.
    - **Matches that all have no text give no chunks** (cannobserv#924): an
      `xpath` on XML, an `xpath` on HTML attributes, text nodes or comments, and a
      `jsonpath`. One such match was `empty` already. Two or more were newlines,
      and are now `empty`.
    - **Unchanged:** a result with text in any match keeps its empty ones, byte
      for byte. An `xpath` function such as `string(//a)` still gives one chunk,
      even an empty one, so `empty` is still a test of the bytes. `css`, and an
      `xpath` on HTML elements, already skipped a region with no text.
    - **Still not `empty`:** a feed whose items have every field empty gives tabs
      (two such items, `\t\t\t\n\t\t\t`).
    - The five new parity cases are the only added goldens, and none moved, text
      or media; the real corpus held. Notice, not coordination: no model or
      `canonical_text` moved. The lock moves the three co-core packages only, and
      the generation stays 4.
  - **Across 0.59.0 → 0.60.0,** code moves in `pure/align/` only: `alignment.py`,
    `models.py` and `spec.py` (the import-closure diff, processor#202).
    `ALIGN_ALGORITHM_VERSION` is 3 (cannobserv#906); `FEATURES_ALGORITHM_VERSION`
    stays 1.
    - **Offsets can move.** A short Segment's search now starts at the nearest
      piece's offset. Over the 12 production documents, cannobserv#906 found 26
      `measured` and 4 `inherited` offsets moved, by at most 0.108 ms, and 8 of
      46 refused boundaries given one. Segment 112710 went from `inherited` to
      `measured`, by at most 0.191 ms.
    - **A new way to be wrong.** A short first or last Segment can now inherit
      from its one neighbour, so it can take a wrong offset across a cut within
      about 2 s of the recording's edge (25 of 1,080 boundaries on
      cannobserv#906's hostile grid, 0 at version 2).
    - **Two counts change meaning.** `*_windows` leaves out windows past the
      reference's end, and those outside the target where a trusted offset places
      them there, and `*_agreeing` is 0 when no cluster formed. Don't
      compare them across versions.
    - **The goldens show little of it.** Their four Segments are measured and none
      is short, so `alignment.json` moved in `algorithm_version`,
      `spec_fingerprint` and the four new fields only. No text golden and neither
      envelope moved, and the real corpus held.
    - Archiver's version-2 specs are refused until it adopts
      (CannObserv/archiver#718). Notice, not coordination: no model on the bus and
      no `canonical_text` moved. The lock moves the three co-core packages only,
      and the generation stays 4.
  - **Across 0.58.0 → 0.59.0,** code moves under `pure/extract/` only (the
    import-closure diff, processor#202). `models/changes.py` and `canonical.py`
    move in docstrings.
    - **`raw_bytes`** (cannobserv#914) was refused before, so no fact carries one.
      Empty input is `empty`, never the digest of nothing.
    - **Types with no text** were HTML garbage before: Word, PowerPoint, zip and
      image types. SVG still extracts, and so does `application/vnd.ms-excel`,
      which servers also send for a CSV. An HTML page served as
      `application/msword` had text, and is now `empty`.
    - **A PDF with no text on any page** gives no chunks. A scan of two or more
      pages was newlines before, not `empty`. A PDF with text on any page is
      unchanged, blank pages included. Over #246's 107 sample PDFs, 1 moved: 3
      blank pages, to `empty`.
    - **Still not `empty`:** an `xpath` or `jsonpath` matching several nodes, all
      without text, gives newlines. That held until 0.60.1 (cannobserv#924).
    - **`application/x-pdf` and `application/csv`** went to HTML before. A valid
      one's text therefore moves, and one that doesn't parse (a CSV that isn't
      UTF-8, say) is an `extraction_error`.
    - **`cryptography`** (cannobserv#918) comes through `pypdf[crypto]`, with
      `cffi` and `pycparser`. The lock already held all three, so no version
      moved. It decrypts, so a move outside a co-core bump is a generation bump,
      a security fix included.
    - No existing golden moved, text or media, and the real corpus held. Notice,
      not coordination: no model or `canonical_text` moved. The lock moves the
      three co-core packages only, and the generation stays 4: Processor's
      change of dispatch lands with the release.
  - **Across 0.55.0 → 0.58.0,** `pure/extract/pdf.py` is the only code that moves
    in what Processor loads (the import-closure diff, processor#202).
    - **pypdf 6.21.4 → 7.4.2,** for GHSA-vxwm-8m4v-3m2w. co-core's extra now
      declares `>=7.2.0,<8`. Processor's own constraint is `>=7.4.2`, the version
      co-core locks, because text also differs between the two
      (cannobserv#916). It moves with the bump, so the generation stays 4.
    - **pypdf 7 spaces words differently.** Over pypdf's and py-pdf's sample
      corpora, 18 of 107 distinct PDFs extracted differently, every one in
      whitespace only, and none went between text and failure. cannobserv#916
      found 31 of 119. The same bytes can therefore fingerprint differently
      under the new version. `input_digest` doesn't move.
    - **The goldens can't show it.** 0 moved, text or media: each line of
      `minutes.pdf` is one string, and `scanned.pdf` has no text. The real
      corpus is all HTML, and held.
    - **An unreadable page** raises `ValueError` (`Failed to extract PDF text: …`)
      where pypdf's own error came through. The child already caught both, so
      the fact stays `extraction_error`.
    - **AES-encrypted PDFs need `cryptography`,** which only `google-auth` brought
      in: 7 of the 22 encrypted samples fail without it. That predated this bump.
      co-core's extra declares it since 0.59.0 (cannobserv#918).
    - Notice, not coordination: no model or `canonical_text` moved. The lock
      moves the three co-core packages and pypdf only.
  - **Across 0.54.13 → 0.55.0,** co-core's code moves in `pure/align` only:
    step 9 (a short Segment's inheritance) checks for a step within a guard
    of the gap between its neighbours, not `boundary_span_ms` beyond them,
    and `ALIGN_ALGORITHM_VERSION` is 2 (cannobserv#894). `FEATURES_ALGORITHM_VERSION`
    stays 1. No text golden moved, the real corpus held, and both envelopes
    held. `alignment.json` moved in `algorithm_version` and `spec_fingerprint`
    only: its four Segments are measured, none short. Archiver's version-1
    specs are refused until it adopts (CannObserv/archiver#712). Notice, not
    coordination: no model or `canonical_text` moved. The lock moves the
    three co-core packages only.
  - **Across 0.54.10 → 0.54.13,** co-core's code moves in `models/changes.py`
    and `streams.py` only (comments). No golden moved, text or media, and the
    real corpus held. `processing_failed` gains `attempts_exhausted` and an
    optional `processor_version` (cannobserv#887, processor#224, #225), both
    additive: a consumer on an older co-core decodes the token as an opaque
    terminal reason and drops the field. As with `dead_lettered`
    (cannobserv#536), that is notice to Watcher, not coordination
    (CannObserv/watcher#535). The media command gains `keep_originals` /
    `kept_uri` (cannobserv#884), which Processor doesn't read. The lock moves
    the three co-core packages only.
  - **Across 0.51.1 → 0.54.10,** what changes for `extract`:
    - **Unchanged.** `co_core.pure.extract`, `co_core_aio.bus` and the blob
      store drivers are byte-identical, so no golden moved and the real corpus
      held.
    - **The `content.process` models** gain `ProcessInput` / `extra_inputs`, the
      processor vocabulary `ProcessorName`, and the media output types on
      `ProcessingCompleteEmit` (cannobserv#861), all additively. That is the
      contract, coordinated with Watcher on CannObserv/watcher#504.
    - **`validate_fingerprint`** no longer accepts a trailing newline (it
      `fullmatch`es now).
    - **The bus.** `envelope.py` and `streams.py` gain `content.media` and its
      facts, which Processor doesn't read.
    - **The lock** adds numpy 2.5.5 and soundfile 0.14.0 only.
  - Across 0.38.0 → 0.51.1, the `content.process` / `content.derived` models are
    AST-identical, docstrings included. So are `canonical_text`,
    `spec_fingerprint`, `dispatch`, `media_type`, the envelope and
    `co_core_aio.bus`. `streams.py` changes only in its docstring. The extract
    package changes only by `include_description` (cannobserv#559, +105/−32 over
    8 files). The blob store gains `Stored` and the reporting twins
    (cannobserv#530); plain `store` is now `store_reporting(...).uri`, with the
    same checks and writes. `changes.py` grows its fetch, replicate, capture and
    registry models, none of which Processor reads. The child loads no new
    module. The goldens did not move; seven cases were added for
    `include_description`. Notice, on watcher#394 (processor#140).
  - Across 0.37.0 → 0.38.0 (0.37.1 between), the `content.process` /
    `content.derived` models (docstrings aside), `canonical_text`, the stores
    and `co_core_aio.bus` are unchanged in code. `spec_fingerprint` moves its
    serialization into a shared `_canonical_json` with the same `json.dumps`
    arguments, so `spec1:` is unchanged. The extract package gains
    `JsonExtractor` (cannobserv#354, with `python-jsonpath`), `xpath` on HTML
    (cannobserv#557) and `ignore_selectors` (cannobserv#570). `envelope.py` and
    `streams.py` gain the `content.capture` pair and move
    `info_item_primary_changed`'s key, none of which Processor reads.
    `resolve_dispatch_essence` maps `.json` to `application/json`: Processor
    never re-resolves an essence, so an old Watcher's ambiguous essence still
    reaches HTML, and a new Watcher's `application/json` reaches HTML before the
    bump and `JsonExtractor` after it. Notice, on watcher#368. Three goldens
    moved on the existing corpus, each a case 0.38.0 newly honours or dispatches
    (processor#37).
  - Across 0.32.0 → 0.37.0, the extract package, `canonical_text`,
    `spec_fingerprint`, `resolve_dispatch_essence`, the stores and
    `co_core_aio.bus` are unchanged in code. `ProcessingFailureReason` gains
    `dead_lettered` (cannobserv#536). `envelope.py` and `streams.py` gain the
    `info.watch-events` / `info.watch-check` streams and their payloads, which
    Processor doesn't read. The goldens did not move.
  - Across 0.19.7 → 0.32.0, the bus, the stores, `canonical_text`,
    `spec_fingerprint` and the `content.process` / `content.derived` models are
    unchanged in code (a `changes.py` docstring and `streams.py` comments aside).
    The extract package gains `XmlExtractor` and the refusals (cannobserv#523),
    and `resolve_dispatch_essence` maps `.xml` / `.rss` / `.atom` to the XML
    essences: a contract change, coordinated on watcher#366. Processor never
    re-resolves the essence, so either side moving first keeps such a URL behind
    an ambiguous header on the HTML path, as before.
  - Between 0.19.4 and 0.19.7, `co_core.pure.extract` and `co_core_aio.bus` are
    byte-identical, and the `content.process` types did not change. 0.19.6 only
    added the `content.persist` pair.
  - 0.19.6 does change one thing Processor relies on: a store checks the
    fingerprint against the bytes it writes, and raises `FingerprintMismatch`.
  - This section named 0.19.4 until the 2026-09-29 amendment. That pin would
    have reported `"0.19.4+1"` against Watcher's `"0.19.7+1"`, which is Open
    Question 1's hazard from the first command.
- **Bumps are deliberate, and Processor decides them** (D5, amended 2026-10-10).
  `processor_version` moves on every co-core release whether or not output
  moves. No automatic lock refresh; dependency bots skip co-core. A bump:
  - regenerates the goldens from co-core's pure extract API directly
    (`scripts/gen_parity_goldens.py`, never through `processors/extract.py`).
    Every moved digest is listed in the bump note, as a deliberate re-baseline;
  - passes the real corpus (`real/`) unchanged, or the bump note says which
    fingerprints moved;
  - **gives each issuer notice**, because `processor_version` moves (amended
    2026-12-20, processor#227):
    - Watcher's Option A re-baselines silently on a processor change alone and
      audits it as `check.rebaselined`;
    - Archiver caches successes without `processor_version` in the key
      (CannObserv/cli#1556), so its notice names every moved media golden, or
      says none moved;
  - **is coordinated with Watcher** only when it changes the contract: the
    `content.process` / `content.derived` models or `canonical_text`
    semantics.
- **Essence resolution is not in the contract** (amended 2026-10-21,
  processor#57). The issuer resolves the dispatch essence
  (`resolve_dispatch_essence`, with `extension_media_type`) on its own co-core
  pin and puts it on the command. Processor dispatches the essence that arrives
  and never re-resolves it (Section 3). So either adoption order is safe when a
  bump changes resolution: an old issuer keeps sending the essence it sent,
  which reaches the same extractor as before; a new issuer's essence reaches the
  old extractor on an old Processor, and the new one on a new Processor. Such a
  bump is **notice**: it carries that reasoning and the moved digests, which
  already show any dispatch change for an essence Watcher sends today. It
  becomes coordination again only if Processor starts calling co-core's
  resolvers itself, and `tests/test_pin.py` fails if it does. (Resolving any
  other way is Section 3's to forbid, and a co-core bump wouldn't move it.)
- Until watcher#350 (2026-10-10) both sides extracted, so the pin was in
  lockstep with Watcher's, and both repos moved together or neither did.

## Section 6 — cross-repo changes and cutover

Every item is external: drafted, then approved and posted one at a time.
Status re-checked against each repo on 2026-10-05 (#23).

| Where | Change | Status |
|---|---|---|
| observo | #629 recreated as processor#1 (body plus its co-core and broker comments) and closed with a pointer — a private → public transfer is refused. This spec is committed there as the decision record. Remove `CO_OBSERVO_BROKER_TOKEN` from `/etc/observo/.env` once the broker strips `observo`. No code change. | **Done.** observo#629 closed 2026-09-29; the token removed 2026-10-01 (observo#652). |
| processor | Founding spec (this file, at the same path), `AGENTS.md`, #1 (from observo#629). | **Done.** |
| broker | New issue: ACL user `processor` (Section 2); strip `observo`'s grants; probe watches `processor.process`; participants table and `docs/STREAMS.md`; `docs/NETWORK-PATHS.md` client cells from `co-processor`. | **Done:** broker#75, closed 2026-10-05. |
| watcher | On #325 or a design-doc PR: Section 3's processor is Processor; output root `gs://co-gcs-processor`; the reader grant; the `WATCHER_EXTRACT_MODE` value `observo` (rename is Watcher's call); the Section 5 question below; the lockstep bump policy. | **Done:** watcher#325, closed 2026-10-03. |
| cannobserv | Doc-only issue: `CHANGE_BUS.md` names Observo / `observo.process` as the processor. | **Resolved upstream:** cannobserv#503 (closed 2026-10-05) names the group `processor.process` (released in 0.24.3; the pin carries it since 0.32.0, processor#29). No issue filed from here. The row named the wrong file. The stale text was co-core's, not `CHANGE_BUS.md`: `streams.py` (module docstring, `CONTENT_PROCESS` comment) and `test_streams.py`. |
| replicator | New issue amending #69's roles charter (closed): "Observo transforms" becomes Observo = stream transforms and interpretation, Processor = discrete transforms. | **Moot, no post.** The quoted "Observo transforms" is in no Replicator file. The committed charter (`docs/contracts/replicator-boundaries.md`, "The successor question left this repo") keeps Replicator out of processing, points to archiver#179 and names no home. "Leaning Observo" survives only in #69's closing comment, which points to archiver#179, so the archiver comment corrects the chain. |
| archiver | Informational comment on #179: the processor is Processor. | **Done:** [archiver#179 comment](https://github.com/CannObserv/archiver/issues/179#issuecomment-6002156775), 2026-10-05. |
| GCP / tailnet | Bucket, service account and grants (Section 2); the tailnet rule. Operator acts. | **Done.** GCP: #14; the tailnet rule 2026-09-29 ([DEPLOYMENT.md](../DEPLOYMENT.md) prerequisites). |

**Cutover order:**

1. This spec approved; the external drafts approved.
2. Infra: VM, bucket, service account, grants, broker ACL, tailnet rule.
3. Processor v1 built on `co-processor`, deployed, group created, smoke-tested on
   a scratch Redis there (`processor` cannot and should not `XADD
   content.process` on the real broker). **Done 2026-10-02:**
   - group created 22:09:41Z on 2026-10-01;
   - deployed 23:27:27Z;
   - `scripts/smoke_scratch_bus.py` passed 23:45:29Z: the scratch bus,
     the production output store, and the digest equal to Watcher's recorded
     fingerprint.
4. Watcher #325 ships and runs **shadow**: Processor stores texts; Watcher's
   comparator counts mismatches. **Done:** watcher#325, closed 2026-10-03.
5. Watcher #326 switches on zero mismatches across a window with at least one
   real change event — Watcher's gate, unchanged. **Done:**
   - [the gate verdict](https://github.com/CannObserv/watcher/issues/326#issuecomment-6026345941): 87 of 87 shadow
     comparisons matched, 2026-10-03T18:39Z → 2026-10-06T21:07Z, including one
     real change. The switch to `processor` happened at 2026-10-06T21:35:24Z;
   - [the soak verdict](https://github.com/CannObserv/watcher/issues/326#issuecomment-6090059341): the 3-day soak
     passed, and watcher#326 closed 2026-10-09T22:07Z;
   - [watcher#350](https://github.com/CannObserv/watcher/issues/350) (closed 2026-10-10T01:52Z) deleted Watcher's local
     extraction, `WATCHER_EXTRACT_MODE`, the shadow leg and its
     `co-core[extract]` extra. Processor is the only extractor.

**Hard ordering:** `processor.process` exists before Watcher's first command. A
group created from `$` afterwards skips earlier entries — Watcher's reaper
recovers them, noisily, and the broker probe reports `group-missing` meanwhile. **Satisfied 2026-10-01 22:09:41Z:** `processor ensure-group`
from `$` on an empty stream, ahead of Watcher's first command.

## Section 7 — testing

TDD, red first.

- **Pure core — golden-digest parity.** A corpus of HTML / PDF / CSV / XML
  fixtures, each with a spec and resolved `media_type`, asserting `output_digest`
  and `empty`, or the refusal. Include: a one-page scanned PDF (`empty`,
  not a failure); an unknown essence (→ HTML); a spec whose
  `spec_fingerprint` raises (→ `None`).
  - **XML and refusals (amended 2026-10-12, processor#29).** Each XML essence:
    an RSS feed (co-core's own trimmed copy of Tailscale's security bulletins,
    whose digest co-core pins by hand), an Atom feed, a feed with no items
    (`empty`), a generic document, and an `xpath`. A spec co-core refuses is
    recorded by the generator as `{"refused": "UnsupportedExtractionError"}`;
    the core must raise it, and through the child it comes back `raised`. One
    refusal at each layer: `extraction_config_from_spec` (`regex`, an empty
    `xpath` or `jsonpath`, an unknown algorithm) and each extractor (`xpath` on
    CSV; `css` on XML, PDF, CSV and JSON; `jsonpath` on HTML and on an unlisted
    `+json` essence; an invalid `xpath` on XML).
  - **JSON (amended 2026-10-20, processor#37).** Each mapped JSON essence but
    `ld+json` (the same extractor), `full_page` (one `$` chunk of canonical
    JSON) and `jsonpath`, one of whose cases asserts the text narrows to the
    selected nodes. `xpath` on HTML and `ignore_selectors` on HTML extract. The
    HTML-fallback case uses `application/x-unknown`, and a test holds it outside
    `EXTRACTOR_BY_ESSENCE`. JSON parse failures come back `raised` through the
    child, as a PDF parse failure does.
  - **No text, and `raw_bytes` (amended 2026-12-23, processor#245).** A scan of
    three pages and a Word file are `empty`, and `css` on the Word file is
    refused. `raw_bytes` gives each input's digest, worked out in the test, for a
    scan, a Word file, a spreadsheet and no type at all; a `selector` or
    `ignore_selectors` beside it is refused. `application/x-pdf`,
    `application/csv` and an AES-encrypted copy of `minutes.pdf` give the text
    their plain counterparts give. The encrypted PDF also extracts through the
    contained child, and one that needs a password comes back `raised`.
  - **The page contract (amended 2026-12-24, processor#253).** A PDF made in the
    test, not a golden: pages of several lines, and blank pages first, between them
    and last. Its text splits into exactly its pages, in process under both PDF
    types and through the contained child. It fails if a page's own line break
    leaks or a blank page is dropped, which no golden shows.
  - **Matches without text (amended 2026-12-25, processor#262).** A `jsonpath`,
    an XML `xpath` and an `xpath` on HTML attributes, each matching two nodes
    without text, are `empty`. Two must not move: one empty match beside one with
    text keeps its line (`\nx`), and `string(//missing)` is one empty chunk, still
    `empty`.
  - **The golden source (amended 2026-10-10, processor#47).** The v1 goldens
    were Watcher's: `_extract_and_fingerprint` at Watcher `a5d6f34`, on co-core
    0.19.7. watcher#350 deleted that code. `scripts/gen_parity_goldens.py` now
    drives co-core's pure extract API directly (`extractor_for_config`,
    `extraction_config_from_spec`, `extraction_overrides_for_essence`,
    `canonical_text`, `spec_fingerprint`), and imports nothing from Processor,
    which a test checks. On 0.19.7 it reproduced every v1 golden byte for byte
    (2026-10-10). A standing test holds the committed goldens equal to its output
    on the pinned co-core, so after a bump they are the bump's re-baseline, not
    v1. `goldens.json` keeps the v1 provenance (`v1_provenance`) across
    regenerations. It is regenerated only at a bump, never to make a
    failing parity test pass.
  - Watcher's only file fixture is `tests/fixtures/sample.html`, so the corpus
    starts synthetic.
  - Before shadow it adds real samples: per watched item, the raw digest,
    `source_spec`, resolved `media_type` and Watcher's recorded fingerprint.
    **Done 2026-10-02 (#16):** Watcher exported 9 real inputs (watcher#325),
    all `text/html`, since production has 4 watched items, all HTML.
    `tests/fixtures/parity/real/` keeps the export verbatim and the raw blobs,
    copied before Replicator's 7-day TTL. Processor reproduces every recorded
    fingerprint and `spec_fingerprint`, 9/9, including two revisions from before
    fetch commands existed and one recorded under `0.19.4+1`. PDF, CSV, XLSX and
    XML still rest on the synthetic corpus.
  - Parity with Watcher's local path should be proven before shadow, not
    discovered in it.
- **The media goldens (amended 2026-12-18, processor#197).**
  - **The generator.** `scripts/gen_align_goldens.py` imports nothing from
    Processor. It runs co-core's `audio_features` and `align` over co-core's
    own fixtures, copied verbatim from cannobserv v0.54.10 to
    `tests/fixtures/align/`: `reference.opus`, and the same 4 minutes through
    AAC.
  - **The byte pins.** An envelope can move in its last bits across CPUs, so
    the bytes are pinned by sha256 on `co-processor`, the host that recorded
    them. Elsewhere they are compared within co-core's 2e-4. On `co-processor`
    the reference envelope equals co-core's own golden byte for byte.
  - **The schema.** The documents validate against
    `docs/schemas/alignment/1.json`, and co-core's reading model mirrors it
    field for field. Exactly six fields are optional, those versions 3 and 4
    added.
  - **The older documents.** `alignment.v2.json` and `alignment.v3.json` are
    those versions' goldens, kept verbatim and never regenerated. Each has a
    stored document's fields and values, though indented: it still validates, and
    co-core's model still reads it (processor#239, processor#275).
  - **Refused and inherited boundaries.** Every golden boundary is measured by a
    fine match. So the tests cut or shorten the target's envelope, or put noise in
    it, to get `cut_short`, `blind` and `outside`, and the methods `windows`,
    `neighbours` and `shared`, from `align` itself.
  - **The handler.** It has one test per new failure row.
  - **The contained child.** It reproduces both transforms byte for byte.
  - **The smoke run.** `scripts/smoke_align.py` runs two `audio_features` and
    one `align`, shaped as Archiver issues them, through the real consumer and
    contained child on the scratch bus, with local stores. Each output is
    compared with `co_core.pure.align` in-process. Its first run, on a real
    pair, is on processor#197.
- **Pin test.** The lock's co-core equals the expected exact version and
  `processor_version(LOCAL_GENERATION) == "0.61.0+4"` — a bump is a deliberate,
  test-failing act. So is moving the extraction stack (Section 5, processor#71,
  processor#112, processor#138, processor#140).
- **Shells — one test per Section 4 row.** Input/output stores: a local co-core
  store on a temp dir behind the same interface, plus fakes raising GCS 5xx /
  429 / `NotFound`. Bus: fakeredis (or co-core-aio's test double, if it ships
  one) — decode → DLQ, store → publish → ack order, publish failure leaves the
  entry unacked, ack failure yields a duplicate fact. Child process: a fixture
  sleeping past the timeout (pool recycled, 3-strike cap), one exceeding
  `RLIMIT_AS` (→ `extraction_error`), one exiting hard.
- **Containment (amended 2026-10-06, #2).** Each layer alone, in a
  subprocess (`tests/test_contain.py`). Landlock alone still lets a pathname
  unix socket through, and that test fails if a kernel closes the gap. Then
  the contained child (`tests/test_child.py`): every denial is paired with an
  uncontained control, and the whole corpus, `cases.json` plus `real/`, gives
  results identical to the in-process `extract`. The suite runs `required`
  where the kernel allows it, says which mode in its header, and never skips
  on `co-processor`. The deploy's hooks run end to end through the shared core
  against a throwaway root with stubs (`tests/deploy/`; amended 2026-12-28, #273).
- **The drift check (amended 2026-10-07, #35).** Its verdicts come from
  GitHub's answer shapes through a fake `get` (`tests/test_drift.py`); the
  getter, the Status check-in (`tests/test_checkin.py`) and `processor drift`
  end to end run against local HTTP stubs, never GitHub or Status. A runtime
  lag past the grace sends `alert`, a docs-only one `ok`, a silent GitHub
  nothing. A new timer enabled only once the deploy verifies has its own cases
  in `tests/deploy/`. A skills bump is told by the files it changed; the list of
  files root's units run is held to the vendored scripts (amended 2026-12-28, #272).
  The mark's cases run on a deploy root of the test's own, never `/srv/processor`,
  and one runs the real deploy core to leave the mark and to hold its lock
  (`tests/deploy/`; amended 2026-12-29, #284).
- **The liveness check-in (amended 2026-10-08, #39).** The heartbeat's rules
  (fresh or stale, a refusal, an unreachable or hung Status, a tick that
  raises, cancel mid-check-in) run against local HTTP stubs and a socket that
  takes the connection and never answers (`tests/test_liveness.py`). Beside the
  real consumer on the scratch Redis, a hung Status never delays a command, and
  a wedged loop goes silent while the event loop keeps ticking
  (`tests/test_consumer.py`). `processor run` checking in end to end, and
  starting with liveness off on a missing key, is in `tests/test_main.py`. The
  smoke run's credential fallback is in `tests/deploy/`.
- **Integration.** A scratch Valkey with the real stream names, private to each
  test session on `co-processor` (amended 2026-12-24, #252);
  a test issuer `XADD`s real commands; assert facts, stored bytes, and `XINFO
  GROUPS` lag, against a scratch GCS prefix or the local store.
- **Production acceptance** was Watcher's shadow mismatch count: 87 of 87
  matched, and the cutover followed (Section 6, step 5).

## Section 8 — standup and handoff

**From the Observo session** (each outward step approved individually):

1. Commit this spec to observo `docs/specs/`.
2. Draft the Section 6 externals, a gcloud block for the bucket / service account
   / grants, and the tailnet rule.
3. Provision `new --name co-processor --tag processor --memory 8GB --disk 20GB`
   (default `exeuntu` image, which ships Claude Code) through exe.dev with
   `EXE_API_TOKEN`. **Never the `observo-worker` tag**: Observo's rowless-VM
   orphan sweep reaps by it (`exe.ls(tag=observo-worker)`).
4. First-boot setup: uv + Python 3.12, `valkey-server` (scratch bus), the
   Tailscale package, `/etc/processor/` (700). No secrets in the setup script,
   and no backslashes — `/exec` unescapes them.
5. Join the tailnet with the one-time key, piped over SSH stdin (never argv or
   the setup script), advertising `tag:processor`.
6. A write deploy key for `CannObserv/processor`, generated on the VM.
7. The handoff brief as a comment on processor#1: spec link, what is
   done, what is outstanding, the first task.

**Human steps:** Claude Code login on the VM; the broker credential (`pw
PROCESSOR` on the broker node) into `/etc/processor/.env`; the
`co-gcs-processor-writer` key and a `co-pypi-reader` key (the private index,
as Observo's `CO_PYPI_KEY_FILE`) onto the VM; the GCP / tailnet console acts.

**Then the switch:** the `co-processor` agent reads processor#1 and this spec
(already committed to the repo at the same path), writes `AGENTS.md`, and runs
writing-plans for v1 there. Implementation happens on `co-processor`.

---

## Contract quick reference (co-core 0.19.4–0.61.0, unchanged across them but the refusal, added in 0.32.0, `dead_lettered`, in 0.37.0, `store_reporting`, in 0.41.0, the media transforms' additions, in 0.54.10, `attempts_exhausted` with the failure fact's `processor_version`, in 0.54.13, `extractor_for_config`, in 0.59.0, the alignment document's reasons, in 0.60.0, and its methods, in 0.61.0)

| Need | Name | Module |
|---|---|---|
| Stream / group / DLQ | `CONTENT_PROCESS`, `CONTENT_DERIVED`, `group_name`, `dlq_name` | `co_core.pure.adapters.bus.streams` |
| Decode | `from_wire` | `co_core.pure.adapters.bus.envelope` |
| Command / facts | `ContentProcessCommand`, `ProcessingCompleteEmit`, `ProcessingFailedEmit`, `ProcessingFailureReason` (`dead_lettered` since 0.37.0, `attempts_exhausted` since 0.54.13); `ProcessingFailedEmit.processor_version` (since 0.54.13) | `co_core.pure.models.changes` |
| Dispatch | `extractor_for_config` (since 0.59.0; `extractor_for_essence` refuses `raw_bytes`) | `co_core.pure.extract.dispatch` (needs the `extract` extra) |
| Config | `extraction_config_from_spec` | `co_core.pure.extract.extraction_defaults` |
| Refusal (0.32.0+) | `UnsupportedExtractionError` (a `ValueError`) | `co_core.pure.extract.errors` |
| Essence overrides | `extraction_overrides_for_essence` | `co_core.pure.extract.media_type` |
| Canonical bytes | `canonical_text`, `canonical_text_fingerprint`, `CANONICAL_TEXT_MEDIA_TYPE`, `processor_version` | `co_core.pure.extract.canonical` |
| Spec identity | `spec_fingerprint`, `spec_schema_version` | `co_core.pure.extract.spec_fingerprint` |
| Digests | `bare_sha256`; `validate_fingerprint` | `co_core.pure.util.hashing`; `co_core.pure.util.blobstore` |
| Stores | `BlobStore` (`open`, `store_reporting` → `Stored(uri, created)` since 0.41.0, `exists`, `uri_for`); `GcsBlobStore` | `co_core.pure.util.blobstore`; `co_core_sync.drivers.blobstore.gcs` |
| Bus client | `AsyncBusConsumer`, producer | `co-core-aio[bus]` |
| Extra inputs, processors (0.54.10) | `ProcessInput` (`uri`, `digest`), `ContentProcessCommand.extra_inputs`, `ProcessorName` | `co_core.pure.models.changes` |
| Media transforms (0.54.10) | `audio_features`; `align`; `FeaturesSpec`, `AlignSpec`, `FEATURES_ALGORITHM_VERSION`, `ALIGN_ALGORITHM_VERSION` (4 since 0.61.0); `AlignmentDocument`; `AUDIO_ENVELOPE_MEDIA_TYPE`, `ALIGNMENT_MEDIA_TYPE`, `ANALYSIS_AUDIO_MEDIA_TYPE`; `AlignError` and its subclasses (all `ValueError`) | `co_core.pure.align.features`; `co_core.pure.align.alignment`; `co_core.pure.align` (needs the `align` extra for the first two) |

Field rules the Emit classes enforce: `output_digest` is `sha256:<hex>`
(`canonical_text_fingerprint`), `input_digest` is bare hex; `empty ⇔
canonical_text(chunks) == b""` — bytes, not chunk count (an `xpath`
`string(//a)` with no match is one empty chunk); when `empty`, `output_digest` and `output_uri` are `None`
and `output_size_bytes` is `0`; `output_media_type` must be
`CANONICAL_TEXT_MEDIA_TYPE` (since 0.54.10, one of the three processors' types:
the registry pairs each with its processor); `spec_fingerprint` is `None` if the derivation
raises; a failure's `terminal` must agree with its reason. Idempotency keys:
`command_id` (command), `command_id:occurred_at` (facts; duplicates differ in
`occurred_at`, so this key does not merge them, and Watcher settles on the
first terminal fact per `command_id`, Section 4). `info_source_id` is
echoed, reporting only.

**A PDF's pages (processor#253).** Under `full_page`, line N of a non-empty PDF's
text is page N, counted from 1: `text.split("\n")[N - 1]`, never `splitlines()`. What
that covers, and what it doesn't: Section 3, step 4.

## Open questions

1. ~~**Watcher (#325):** when a derived fact's fingerprint equals the latest
   revision's but `processor_version` differs, is the baseline's
   `processor_version` refreshed?~~ **Answered 2026-10-02: yes** (watcher#325).
   Watcher compares the fact's `processor_version` with
   `WatchedItem.processor_version`, read before the fact updates it. An
   equal-digest fact records the new version and does nothing else, so a
   co-core bump costs nothing unless a real change coincides with it.
   `ChangeRevision.processor_version` is never rewritten. `spec_fingerprint`
   gets the same treatment.
2. ~~**co-core-aio:** does `AsyncBusConsumer` expose a delivery count or a
   max-deliveries hook?~~ **Answered, no (0.19.4 through 0.51.1).** It offers
   primitives only: `ensure_group`, `read`, `ack`, `claim_stale` /
   `claim_stale_page`, and `dead_letter`. It has no delivery count, no hook
   and no run loop. The in-memory counter stays, and Processor owns its loop.
   It reclaims with `claim_stale_page`, which returns malformed frames for
   `dead_letter`; `claim_stale` raises instead.
3. ~~**Merge order** of `extraction_overrides_for_essence` over
   `extraction_config_from_spec`~~ **Answered: the overrides win.**
   - Watcher's `_extract_with_spec` builds `{**config_from_spec,
     **extra_config}` (`src/workers/pipeline.py`, Watcher `main` on
     2026-09-29).
   - Watcher's `_DEFAULT_EXTRACTOR_MAP` is entry-for-entry co-core's
     `EXTRACTOR_BY_ESSENCE`, with the same HTML fallback.
   - The parity corpus still pins both.
