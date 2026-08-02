"""Stable enum values shared by API, Agent, persistence, and exports."""

from enum import StrEnum


class SourceType(StrEnum):
    TEXT = "text"
    TABLE = "table"
    TABLE_LIKE_TEXT = "table_like_text"
    OCR_TEXT = "ocr_text"


class FieldStatus(StrEnum):
    EXTRACTED = "extracted"
    NOT_FOUND = "not_found"
    NEEDS_REVIEW = "needs_review"
    UNSUPPORTED = "unsupported"
    EXTRACTION_FAILED = "extraction_failed"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    PARSING = "parsing"
    INDEXING = "indexing"
    EXTRACTING = "extracting"
    VALIDATING = "validating"
    COMPLETED = "completed"
    COMPLETED_WITH_REVIEW = "completed_with_review"
    NEEDS_CLARIFICATION = "needs_clarification"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"


class FilterOperator(StrEnum):
    EQUALS = "equals"
    CONTAINS = "contains"
    RANGE = "range"
    EXISTS = "exists"


class ValueKind(StrEnum):
    TEXT = "text"
    QUANTITY = "quantity"
    COMPOSITION = "composition"
    FLOW = "flow"


class FieldCategory(StrEnum):
    IDENTITY = "identity"
    CATALYST = "catalyst"
    CONDITION = "condition"
    PERFORMANCE = "performance"


class FlowPhase(StrEnum):
    GAS = "gas"
    LIQUID = "liquid"
    MIXED = "mixed"
    UNKNOWN = "unknown"
