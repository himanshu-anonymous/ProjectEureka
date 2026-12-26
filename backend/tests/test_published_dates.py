"""Feed dates must survive normalization in both RSS and Atom formats."""

from datetime import datetime, timezone

import pytest

from eureka.irf_binding.engine import TextNormalizer


@pytest.mark.parametrize("value", [
    "Tue, 01 Dec 2026 10:00:00 GMT",
    "Tue, 01 Dec 2026 15:30:00 +0530",
    "Tue, 01 Dec 2026 10:00:00 -0000",
    "2026-12-01T10:00:00Z",
])
def test_published_date_is_kept(value):
    parsed = TextNormalizer.normalize("Flood in Kolhapur", {"title": "x", "published_at": value})
    assert parsed.normalized_timestamp == datetime(2026, 12, 1, 10, tzinfo=timezone.utc)


def test_unreadable_date_falls_back_to_now():
    before = datetime.now(timezone.utc)
    parsed = TextNormalizer.normalize("Flood in Kolhapur", {"title": "x", "published_at": "yesterday"})
    assert parsed.normalized_timestamp >= before
