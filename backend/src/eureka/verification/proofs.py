"""Turns every kind of proof into one common record, and rechecks it before a status can change."""

import hashlib
import html
import io
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urljoin, urlparse

import httpx
from pypdf import PdfReader

from eureka.copilot.hybrid_retriever import _STOP_WORDS, extract_query_keywords, fold
from eureka.copilot.records import word_root

logger = logging.getLogger("eureka.verification.proofs")

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_PDF_PAGES = 20
PAGE_SECONDS = 20
MAX_TEXT = 20_000
MIN_QUOTE = 10

# What each kind must carry. Every kind also needs the line that proves the content.
KINDS: Dict[str, Dict[str, Any]] = {
    "document": {"types": {"application/pdf"}, "needs": ("file", "issuer", "issued_on")},
    "image": {"types": {"image/jpeg", "image/png", "image/webp"}, "needs": ("file", "issuer")},
    "link": {"types": set(), "needs": ("url",)},
    "reference": {"types": set(), "needs": ("reference", "issuer", "issued_on")},
    "statement": {"types": set(), "needs": ("issuer", "reference", "issued_on")},
}
_OFFICIAL_HOSTS = (".gov.in", ".nic.in", ".mahasamvad.in")


class ProofError(ValueError):
    """The proof cannot be accepted as given."""


def file_type(content: bytes) -> Optional[str]:
    """The type of a file from its own bytes, since names and browser labels can be wrong."""
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def is_official(url: str) -> bool:
    parts = urlparse(url)
    return parts.scheme == "https" and parts.port in (None, 443) and f".{parts.hostname or ''}".endswith(_OFFICIAL_HOSTS)


def plain(text: str) -> str:
    return " ".join(fold(text).split())


def pdf_text(content: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise ProofError("The PDF is password-protected. Upload an unlocked copy.")
        pages = [reader.pages[number].extract_text() or "" for number in range(min(len(reader.pages), MAX_PDF_PAGES))]
    except ProofError:
        raise
    except Exception as exc:
        raise ProofError("The PDF is damaged and cannot be opened.") from exc
    return "\n".join(pages).replace("\x00", "")[:MAX_TEXT]


def page_text(url: str) -> Optional[str]:
    """Text of an official page, or None. Other sites are never contacted."""
    deadline = time.monotonic() + PAGE_SECONDS
    try:
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            for _ in range(4):
                if not is_official(url):
                    return None
                with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    response.raise_for_status()
                    body = b""
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > MAX_PAGE_BYTES or time.monotonic() > deadline:
                            break
                    if file_type(body) == "application/pdf":
                        return pdf_text(body)
                    markup = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", body.decode(response.encoding or "utf-8", "replace"))
                    return html.unescape(re.sub(r"<[^>]+>", " ", markup)).replace("\x00", "")
    except (httpx.HTTPError, ProofError, UnicodeError, LookupError) as exc:
        logger.info("Proof link could not be read: %s", type(exc).__name__)
    return None


def normalise(kind: str, fields: Dict[str, Any], content: Optional[bytes]) -> Dict[str, Any]:
    """One record with the same fields for every kind of proof. Raises ProofError when something is missing."""
    rules = KINDS.get(kind)
    if rules is None:
        raise ProofError(f"Unknown proof type. Use one of: {', '.join(KINDS)}.")
    record = {
        name: re.sub(r"\s+", " ", str(fields.get(name) or "")).strip()[:limit] or None
        for name, limit in (("title", 300), ("issuer", 200), ("reference", 200), ("url", 2000), ("quote", 1000))
    }
    record.update(kind=kind, issued_on=fields.get("issued_on"), content=None, sha256=None, mime_type=None, size_bytes=None, text=None)
    if missing := [name for name in rules["needs"] if not (content if name == "file" else record[name])]:
        raise ProofError(f"Missing for this proof type: {', '.join(missing).replace('issued_on', 'date')}.")
    if len(record["quote"] or "") < MIN_QUOTE:
        raise ProofError(f"Enter the line that proves it, at least {MIN_QUOTE} characters.")
    if record["issued_on"] and record["issued_on"] > date.today() + timedelta(days=1):
        raise ProofError("The date of the proof is in the future.")
    if record["url"]:
        try:
            parts = urlparse(record["url"])
            valid = parts.scheme == "https" and parts.hostname and (parts.port or 443)
        except ValueError:
            valid = False
        if not valid:
            raise ProofError("Enter a full link that starts with https://.")

    if content and "file" in rules["needs"]:
        if len(content) > MAX_FILE_BYTES:
            raise ProofError("The file is larger than 10 MB.")
        mime_type = file_type(content)
        if mime_type not in rules["types"]:
            raise ProofError("The file is not a PDF." if kind == "document" else "The file is not a JPEG, PNG or WebP image.")
        record.update(
            content=content, sha256=hashlib.sha256(content).hexdigest(), mime_type=mime_type, size_bytes=len(content),
            text=pdf_text(content) if mime_type == "application/pdf" else None,
        )
    elif content:
        raise ProofError("This proof type does not take a file.")
    return record


def is_primary(proof: Any) -> bool:
    """Strong enough alone: an official page, or an official paper that names its number."""
    if proof.kind == "link":
        return is_official(proof.url)
    return proof.kind in ("document", "reference") and bool(proof.reference and proof.issuer and proof.issued_on)


def content_hash(event: Any) -> str:
    return hashlib.sha256(f"{event.title}\n{event.summary}\n{event.district_code}".encode()).hexdigest()


def fingerprint(event: Any, proofs: Sequence[Any]) -> str:
    """Changes when the content, a proof or a stored file changes, so an old recheck cannot be reused."""
    digest = hashlib.sha256(content_hash(event).encode())
    for proof in sorted(proofs, key=lambda item: str(item.id)):
        stored = hashlib.sha256(proof.content).hexdigest() if proof.content else ""
        digest.update(f"{proof.id}|{proof.quote}|{proof.url}|{proof.reference}|{proof.sha256}|{stored}".encode())
    return digest.hexdigest()


def _topic(text: str) -> set:
    return {word_root(fold(word)) for word in extract_query_keywords(text) if word.lower() not in _STOP_WORDS and len(word) > 2}


def recheck(event: Any, proofs: Sequence[Any], own_url: Optional[str], reused: Sequence[str], opened_hash: str) -> List[Dict[str, Any]]:
    """Every check with its result: pass, warn (an officer must look) or fail (blocks publishing)."""
    checks: List[Dict[str, Any]] = []

    def add(code: str, result: str, message: str, proof: Any = None) -> None:
        checks.append({"code": code, "result": result, "message": message, "proof_id": str(proof.id) if proof else None})

    if content_hash(event) != opened_hash:
        add("content_changed", "fail", "The content changed after this case was opened. Open a new case.")
    primary = [proof for proof in proofs if is_primary(proof)]
    independent = {fold(proof.issuer or urlparse(proof.url or "").hostname or "").lower() for proof in proofs}
    if primary or len(independent) >= 2:
        add("enough_proof", "pass", "There is enough proof.")
    else:
        add("enough_proof", "fail", "Add one official proof (official link, or paper with its number and date), or two independent ones.")

    links = [proof.url for proof in proofs if proof.kind == "link"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = dict(zip(links, pool.map(page_text, links)))

    subject = _topic(f"{event.title} {event.summary}")
    for proof in proofs:
        if proof.content and hashlib.sha256(proof.content).hexdigest() != proof.sha256:
            add("file_changed", "fail", "The stored file no longer matches its fingerprint.", proof)
        if proof.url and own_url and proof.url.rstrip("/") == own_url.rstrip("/"):
            add("own_source", "fail", "This is the content's own source, so it cannot prove itself.", proof)
        if proof.sha256 and proof.sha256 in reused:
            add("reused_file", "warn", "The same file was used to verify other content.", proof)

        text = pages[proof.url] if proof.kind == "link" else proof.text
        if text and plain(proof.quote) in plain(text):
            add("quote_found", "pass", "The quoted line was found in the proof.", proof)
        elif text and text.strip():
            add("quote_found", "warn", "The quoted line was not found in the text of the proof. Check it by eye.", proof)
        elif proof.kind == "link" and not is_official(proof.url):
            add("unofficial_link", "warn", "This is not a government site, so it was not opened. Check it by eye.", proof)
        else:
            add("read_by_eye", "warn", "This proof cannot be read automatically. Check it by eye.", proof)

        if subject & _topic(f"{proof.quote} {proof.title or ''}"):
            add("same_subject", "pass", "The proof is about the same subject.", proof)
        else:
            add("same_subject", "warn", "The proof shares no words with the content. Check that it is about the same thing.", proof)
    return checks
