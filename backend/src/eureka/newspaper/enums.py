"""Domain status and asset enumerations for the Newspaper subsystem."""

from enum import Enum


class NewspaperEditionStatus(str, Enum):
    """Lifecycle status of an ingested newspaper edition."""

    REGISTERED = "REGISTERED"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    PARTIAL_FAILURE = "PARTIAL_FAILURE"
    FAILED = "FAILED"


class NewspaperPageStatus(str, Enum):
    """Per-page processing and lease status."""

    PENDING = "PENDING"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    REMOTE_PENDING = "REMOTE_PENDING"
    COMPLETED = "COMPLETED"
    RETRY_ELIGIBLE = "RETRY_ELIGIBLE"
    FAILED = "FAILED"


class NewspaperExtractionMethod(str, Enum):
    """Engine-agnostic source method used to populate page text."""

    PDF_TEXT = "PDF_TEXT"
    OCR = "OCR"
    MOCK = "MOCK"


class NewspaperOutboxStatus(str, Enum):
    """Operational dispatch state for dedicated newspaper_job_outbox."""

    PENDING = "PENDING"
    DISPATCHED = "DISPATCHED"
    PROCESSED = "PROCESSED"
    FAILED = "FAILED"


class NewspaperAssetKind(str, Enum):
    """Allowed top-level private storage categories."""

    ORIGINAL_PACKAGE = "originals"
    RENDERED_PAGE = "pages"
