"""``scripts/smoke_align.py``: the media transforms through the consumer loop (#197).

Runs on the scratch Redis (db 14, left empty) over co-core's fixtures: the reference's
analysis copy and the same audio through AAC.
"""

import importlib.util
import json
from pathlib import Path

import pytest
from co_core.pure.adapters.bus.streams import CONTENT_DERIVED, CONTENT_PROCESS
from redis.asyncio import Redis

from processor._contain import strongest_available

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "smoke_align.py"
_spec = importlib.util.spec_from_file_location("smoke_align", SCRIPT)
smoke_align = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smoke_align)

CONTAINMENT = strongest_available()
MEDIA = ROOT / "tests" / "fixtures" / "align"
REFERENCE = (MEDIA / "reference.opus").read_bytes()
TARGET = (MEDIA / "reference_aac.opus").read_bytes()


@pytest.fixture
def scratch_url(scratch_bus) -> str:
    """The scripts' database, on this session's server."""
    return scratch_bus.url(14)


async def test_three_commands_round_trip_and_leave_the_scratch_db_empty(
    scratch_url, tmp_path: Path
) -> None:
    summary = await smoke_align.smoke(
        scratch_url, REFERENCE, TARGET, tmp_path, containment=CONTAINMENT, segment_s=60
    )
    assert summary["result"] == "pass"
    assert summary["segments"] == {"measured": 4}
    assert set(summary["timings_s"]) == {"features_reference", "features_target", "align"}
    json.dumps(summary)  # printable
    admin = Redis.from_url(scratch_url)
    try:
        assert await admin.exists(CONTENT_PROCESS, CONTENT_DERIVED) == 0
    finally:
        await admin.aclose()


def test_segments_cover_the_reference_in_microseconds() -> None:
    spans = smoke_align.segments(125.5, 60)
    assert [(s["start_us"], s["end_us"]) for s in spans] == [
        (0, 60_000_000),
        (60_000_000, 120_000_000),
        (120_000_000, 125_500_000),
    ]


def test_the_smoke_runs_under_the_production_timeouts(
    scratch_url, monkeypatch: pytest.MonkeyPatch
) -> None:
    from processor.settings import Settings

    monkeypatch.setenv("CO_PROCESSOR_BUS_URL", scratch_url)
    assert smoke_align.TIMEOUTS == Settings().transform_timeouts_s()


@pytest.mark.parametrize("url", ["redis://broker:6379/0", "redis://192.0.2.10:6379/0"])
async def test_refuses_anything_but_the_local_scratch_redis(tmp_path: Path, url: str) -> None:
    with pytest.raises(ValueError, match="scratch"):
        await smoke_align.smoke(url, REFERENCE, TARGET, tmp_path, containment=CONTAINMENT)


async def test_refuses_a_scratch_db_already_holding_the_streams(
    scratch_url, tmp_path: Path
) -> None:
    admin = Redis.from_url(scratch_url)
    try:
        await admin.xadd(CONTENT_PROCESS, {"x": "1"})
        with pytest.raises(RuntimeError, match="not empty"):
            await smoke_align.smoke(
                scratch_url, REFERENCE, TARGET, tmp_path, containment=CONTAINMENT
            )
    finally:
        await admin.delete(CONTENT_PROCESS)
        await admin.aclose()
