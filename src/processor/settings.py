"""Configuration: ``CO_PROCESSOR_*`` environment variables via pydantic-settings.

Production values live in ``/etc/processor/.env``, loaded by the systemd unit.
Never ``os.getenv``.
"""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from processor._contain import Containment

GiB = 1024**3

# What a command may spend after its transform before it counts as idle: the
# output store write and the publish, each bounded by its client's timeout.
_POST_EXTRACTION_ALLOWANCE_MS = 60_000


#: A Status monitor id: a ULID, or empty for none. Not a secret; a URL path segment.
_MONITOR_ID = r"^([0-9A-HJKMNP-TV-Z]{26})?$"


class StatusSettings(BaseSettings):
    """Status's API and the key's directory: what both check-ins share (#35, #39)."""

    model_config = SettingsConfigDict(env_prefix="CO_PROCESSOR_", extra="ignore")

    # Status's API, by MagicDNS name on the tailnet, production port only (status D2).
    status_url: str = "http://status:9000"
    # systemd's, for LoadCredential=; unprefixed. None outside a unit.
    credentials_directory: Path | None = Field(
        default=None, validation_alias="CREDENTIALS_DIRECTORY"
    )


class Settings(StatusSettings):
    """Every knob, with the spec's defaults."""

    # The bus: redis://processor:<pw>@broker:6379/0 — the MagicDNS name, never the
    # address, which a broker rebuild changes (#8).
    bus_url: SecretStr
    consumer_name: str = "co-processor"
    # > 0: XREADGROUP reads BLOCK 0 as "block forever", past the socket timeout.
    read_block_ms: int = Field(default=5_000, gt=0)

    # Stores (spec §2): Replicator's raw blobs in, derived outputs out. The read
    # allowlist is all three: input, permanent (Replicator's permanent tier, where an
    # analysis copy lives; #197) and output (where an align input's envelope lives).
    store_backend: Literal["gcs", "local"] = "gcs"
    input_bucket: str = "co-gcs-blobs"
    input_prefix: str = "blobs"
    permanent_bucket: str = "co-gcs-replicator"
    permanent_prefix: str = "blobs"
    output_bucket: str = "co-gcs-processor"
    output_prefix: str = "blobs"
    local_input_root: Path | None = None
    local_output_root: Path | None = None
    local_permanent_root: Path | None = None  # optional: none, no permanent store

    # The child (spec §3) and the retry cap (spec §4). One timeout per transform
    # (#197): measured on co-processor, a 6-hour analysis copy's features take 27 s,
    # and an align whose reference the target lacks takes 0.15 s per window against a
    # 6-hour target. Bound: Archiver's N outstanding commands × max_attempts × the
    # longest, plus one extraction, under Watcher's 1,800 s (CannObserv/watcher#504).
    extraction_timeout_s: float = Field(default=120, gt=0)
    audio_features_timeout_s: float = Field(default=120, gt=0)
    align_timeout_s: float = Field(default=240, gt=0)
    rlimit_as_bytes: int = Field(default=3 * GiB, ge=0)  # 0: no limit
    # required: `processor run` refuses to start where the child cannot contain
    # itself (Landlock ABI >= 6, a known seccomp arch). off: dev and CI only (#2).
    child_containment: Containment = "required"
    max_attempts: int = Field(default=3, ge=1)
    reclaim_min_idle_ms: int = 600_000
    reclaim_interval_s: float = Field(default=60, gt=0)

    # The liveness check-in (#39): co-processor-live's id, set in
    # deploy/processor.service; empty is off (dev, CI). One check-in per interval,
    # cut off at the timeout, which must end before the next tick.
    live_monitor_id: str = Field(default="", pattern=_MONITOR_ID)
    live_interval_s: float = Field(default=300, gt=0)
    live_checkin_timeout_s: float = Field(default=10, gt=0)

    def transform_timeouts_s(self) -> dict[str, float]:
        """Each transform's child timeout, by ``command.processor``."""
        return {
            "extract": self.extraction_timeout_s,
            "audio_features": self.audio_features_timeout_s,
            "align": self.align_timeout_s,
        }

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        longest = max(self.transform_timeouts_s().values())
        floor = int(longest * 1000) + _POST_EXTRACTION_ALLOWANCE_MS
        if self.reclaim_min_idle_ms <= floor:
            raise ValueError(
                f"reclaim_min_idle_ms ({self.reclaim_min_idle_ms}) must exceed the longest "
                f"transform timeout plus {_POST_EXTRACTION_ALLOWANCE_MS} ms ({floor}), or a "
                "slow command is reclaimed from under itself"
            )
        if self.store_backend == "local" and not (self.local_input_root and self.local_output_root):
            raise ValueError("store_backend=local needs local_input_root and local_output_root")
        if self.live_checkin_timeout_s >= self.live_interval_s:
            raise ValueError(
                f"live_checkin_timeout_s ({self.live_checkin_timeout_s}) must be below "
                f"live_interval_s ({self.live_interval_s}), or a check-in outlasts its tick"
            )
        return self


class DriftSettings(StatusSettings):
    """``processor drift``'s knobs (#35): Status, the monitor, the credentials directory,
    the deploy root.

    Apart from :class:`Settings`, so the drift unit never needs the broker credential.
    """

    # co-processor-drift's id (CannObserv/status#24), set in
    # deploy/processor-drift.service.
    drift_monitor_id: str = Field(default="", pattern=_MONITOR_ID)
    # Where scripts/deploy.sh keeps live and live.unproved (#284). Not derived from the
    # interpreter's path, which names a release. Tests point it elsewhere.
    deploy_root: Path = Path("/srv/processor")
