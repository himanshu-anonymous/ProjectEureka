"""Verify server-rendered images and extracted text through the real authenticated API."""
from __future__ import annotations

import argparse
from hashlib import sha256
import os
import re
import time
from uuid import UUID

import httpx


def get_json(client: httpx.Client, url: str):
    response = client.get(url)
    response.raise_for_status()
    return response.json()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify_edition(client: httpx.Client, edition_id: UUID, source: str, timeout: float) -> dict:
    url = f"/api/v1/newspaper/editions/{edition_id}"
    deadline = time.monotonic() + timeout
    while True:
        status = get_json(client, url + "/status")
        if status["edition_status"] in {"COMPLETED", "FAILED", "PARTIAL_FAILURE"}:
            break
        require(time.monotonic() < deadline, f"Edition {edition_id} still processing")
        time.sleep(5)
    detail = get_json(client, url)
    edition = detail["edition"]
    pages = detail["pages"]
    count = edition["expected_page_count"]
    require(edition["source_type"] == source, f"Wrong acquisition source: {edition_id}")
    require(edition["status"] == "COMPLETED" and status["completed_pages"] == count
            and status["images_ready_pages"] == count and status["mock_pages"] == 0,
            f"Edition {edition_id} did not complete with verified images and real text")
    require(sorted(p["physical_page_number"] for p in pages) == list(range(1, count + 1)),
            "Unexpected physical page inventory")
    ocr_pages = native_pages = devanagari_ocr = 0
    for page in pages:
        page_number = page["physical_page_number"]
        prefix = f"{url}/pages/{page['page_id']}"
        require(page["status"] == "COMPLETED" and page["image_available"] and page["ocr_text_available"],
                f"Missing image or text on physical page {page_number}")
        variants = ("original", "preview") if page["preview_available"] else ("original",)
        for variant in variants:
            response = client.get(prefix + "/image", params={"variant": variant})
            response.raise_for_status()
            require(response.headers.get("content-type", "").startswith("image/")
                    and response.headers.get("x-image-representation") == variant
                    and response.headers.get("x-physical-page-number") == str(page_number),
                    f"Wrong {variant} for physical page {page_number}")
            checksum = sha256(response.content).hexdigest()
            require(response.headers.get("etag", "").strip('"') == checksum, "Image checksum mismatch")
            if variant == "original":
                require(checksum == page["image_sha256"], "Original image differs from page record")
        text = get_json(client, prefix + "/text")
        extracted = text.get("ocr_text") or ""
        require(extracted.strip() and not text["is_mock"], f"Missing real text on page {page_number}")
        if text["extraction_method"] == "OCR":
            require(text["ocr_engine"] == "paddleocr_gpu", "Unexpected OCR engine")
            ocr_pages += 1
            devanagari_ocr += bool(re.search("[\u0900-\u097f]", extracted))
        elif text["extraction_method"] == "PDF_TEXT":
            native_pages += 1
        else:
            raise RuntimeError(f"Unexpected extraction method on page {page_number}")
    require(ocr_pages > 0 and devanagari_ocr > 0,
            "Choose a Marathi acceptance edition whose embedded text requires OCR")
    return {"source": source, "edition": str(edition_id), "pages": count,
            "ocr_pages": ocr_pages, "native_pages": native_pages, "marathi_ocr_pages": devanagari_ocr}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--direct-edition", type=UUID, required=True)
    parser.add_argument("--sftp-edition", type=UUID, required=True)
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()
    token = os.environ["EUREKA_ACCEPTANCE_BEARER"]
    base_url = os.environ["EUREKA_ACCEPTANCE_API_URL"]
    with httpx.Client(base_url=base_url, headers={"Authorization": "Bearer " + token}, timeout=60) as client:
        print(verify_edition(client, args.direct_edition, "direct_upload", args.timeout))
        print(verify_edition(client, args.sftp_edition, "sftp_pull", args.timeout))


if __name__ == "__main__":
    main()
