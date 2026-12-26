"""Figures copied from official public pages, each kept with its source, period and collection date.

They are shown as they were published and never feed the district scores.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Collection, Dict, Optional

_DATA = Path(__file__).parent / "data"


@lru_cache(maxsize=None)
def _load(name: str) -> Dict[str, Any]:
    return json.loads((_DATA / f"{name}.json").read_text(encoding="utf-8"))


def read_dataset(name: str, districts: Optional[Collection[str]] = None) -> Dict[str, Any]:
    """One dataset, limited to these districts. None means the whole state."""
    data = _load(name)
    return {**data, "rows": [row for row in data["rows"] if districts is None or row.get("district_code") in districts]}
