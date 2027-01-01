from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from newspaper_kaggle_gpu import batch_jobs


def test_new_edition_preserves_skip_mapping():
    manifest = {
        "schema": "eureka-kaggle-edition-v2",
        "page_count": 3,
        "issues": [{"publication": "lokmat", "physical_pages": [1, 4, 6]}],
    }
    assert [(index, physical) for _, index, physical in batch_jobs(manifest)] == [
        (1, 1), (2, 4), (3, 6),
    ]


@pytest.mark.parametrize("pages", [[1, 1], [0, 2], [True, 3], [2]])
def test_invalid_new_edition_manifest(pages):
    with pytest.raises(ValueError):
        batch_jobs({
            "schema": "eureka-kaggle-edition-v2", "page_count": 2,
            "issues": [{"publication": "lokmat", "physical_pages": pages}],
        })


def test_previous_batch_schema_remains_supported():
    manifest = {
        "schema": "eureka-kaggle-45-v1",
        "issues": [{"publication": "loksatta", "physical_pages": list(range(1, 46))}],
    }
    assert len(batch_jobs(manifest)) == 45
