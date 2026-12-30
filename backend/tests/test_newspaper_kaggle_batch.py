"""Isolated archive-contract tests. No OCR provider or database is loaded."""
import json
from pathlib import Path
import uuid
from zipfile import ZipFile

import pytest


@pytest.fixture
def pilot(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    import newspaper_kaggle as pilot
    pilot.output_directory().mkdir(parents=True)
    return pilot


def package(pilot, fault, *, edition=False):
    items = []
    codes = ("loksatta",) if edition else ("loksatta", "maharashtratimes")
    expected = {("loksatta", 1), ("loksatta", 4)} if edition else pilot.REMAINING
    for code in codes:
        items.append(dict(publication=code, source_sha256=pilot.digest(code.encode()),
                          physical_pages=sorted(n for pub, n in expected if pub == code)))
    manifest = dict(schema="eureka-kaggle-edition-v2" if edition else "eureka-kaggle-45-v1",
                    publish_date="2026-12-13", edition_code="mumbai-city", issues=items)
    if edition:
        manifest["page_count"] = len(expected)
    raw = json.dumps(manifest).encode()
    with ZipFile(pilot.output_directory() / "eureka45_input.zip", "w") as src:
        src.writestr("eureka45.json", raw)
    path = pilot.output_directory() / "result.zip"
    with ZipFile(path, "w") as out:
        out.writestr("eureka45.json", raw)
        rows = []
        for item in items:
            eid = uuid.uuid5(uuid.NAMESPACE_URL, item["source_sha256"])
            for index, n in enumerate(item["physical_pages"], 1):
                label = f"{item['publication']}_p{n:03d}"
                text = "परीक्षण"
                common = dict(page_number=n, engine_name="paddleocr_gpu", engine_version="test")
                proof = json.dumps(dict(**common, edition_id=str(eid), page_id=str(uuid.uuid5(eid, str(n))),
                                        lang="mr", effective_max_candidates=10000,
                                        runtime=dict(compiled_with_cuda=True, active_device="gpu:0"),
                                        column_aware_text=text)).encode()
                out.writestr(label + ".txt", text)
                out.writestr(label + ".evidence.json", proof)
                rows.append(dict(**common, label=label, publication=item["publication"], subset_page=index,
                                 manifest_sha256=pilot.digest(raw), source_sha256=item["source_sha256"],
                                 text_sha256=pilot.digest(text.encode()), evidence_sha256=pilot.digest(proof),
                                 char_count=len(text), confidence=None))
        if fault == "missing":
            rows.pop()
        elif fault == "duplicate":
            rows[-1] = rows[0]
        elif fault == "index":
            rows[-1]["subset_page"] = 25
        elif fault == "text":
            rows[0]["text_sha256"] = "bad"
        out.writestr("results.json", json.dumps(rows))
    return path, pilot.digest(path.read_bytes())


def test_complete_batch(pilot):
    assert pilot.read_batch(*package(pilot, None)).keys() == pilot.REMAINING
    assert pilot.NATIVE not in pilot.REMAINING
    assert not pilot.EXPECTED.intersection(pilot.REMAINING)


def test_new_edition_result_mapping(pilot):
    archive, sha = package(pilot, None, edition=True)
    keys = {("loksatta", 1), ("loksatta", 4)}
    results = pilot.read_batch(archive, sha, input_archive=pilot.output_directory() / "eureka45_input.zip",
                               expected_pages=keys)
    assert results.keys() == keys
    assert results[("loksatta", 4)][0]["subset_page"] == 2


@pytest.mark.parametrize("fault", ["missing", "duplicate", "index", "text", "checksum"])
def test_corrupt_batch(pilot, fault):
    path, sha = package(pilot, fault)
    with pytest.raises(ValueError):
        pilot.read_batch(path, "wrong" if fault == "checksum" else sha)
