"""The ``BlobStore``s: what a command may read, and where its output goes (spec §2, §3).

Input: Replicator's raw blobs, read-only. Permanent: Replicator's permanent tier,
read-only, where an analysis copy lives (#197). Output: derived outputs,
write-if-absent, never deleted, and readable too: an ``align`` command's envelopes
are Processor's own. All are co-core stores behind the same Protocol, so the handler
is tested against ``LocalBlobStore`` and runs against ``GcsBlobStore``.
"""

from dataclasses import dataclass

from co_core.pure.util.blobstore import BlobStore
from co_core_sync.drivers.blobstore.gcs import GcsBlobStore
from co_core_sync.drivers.blobstore.local import LocalBlobStore
from google.cloud import storage

from processor.settings import Settings


@dataclass(frozen=True)
class Stores:
    """Replicator's raw blobs (``input``), its permanent tier, and the output store."""

    input: BlobStore
    output: BlobStore
    permanent: BlobStore | None = None

    @property
    def readable(self) -> tuple[BlobStore, ...]:
        """The read allowlist (cannobserv#861): a command's ``input_uri``, and each extra
        input's ``uri``, must equal one of these stores' ``uri_for(digest)``."""
        return tuple(s for s in (self.input, self.permanent, self.output) if s is not None)


def build_stores(settings: Settings, *, client: storage.Client | None = None) -> Stores:
    """Build the stores. GCS resolves credentials here, at boot, not on first use."""
    if settings.store_backend == "local":
        permanent = settings.local_permanent_root
        return Stores(
            input=LocalBlobStore(settings.local_input_root),
            output=LocalBlobStore(settings.local_output_root),
            permanent=None if permanent is None else LocalBlobStore(permanent),
        )
    client = client or storage.Client()
    return Stores(
        input=GcsBlobStore(settings.input_bucket, prefix=settings.input_prefix, client=client),
        output=GcsBlobStore(settings.output_bucket, prefix=settings.output_prefix, client=client),
        permanent=GcsBlobStore(
            settings.permanent_bucket, prefix=settings.permanent_prefix, client=client
        ),
    )
