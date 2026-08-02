"""Classify PDF pages from observable text and image-quality signals."""

from __future__ import annotations

from dataclasses import dataclass

from chemextract.schemas.document import PageContentType, PageParseReport


@dataclass(frozen=True, slots=True)
class ClassificationThresholds:
    """Conservative defaults that avoid OCR on normal journal figures."""

    reliable_alphanumeric: int = 120
    minimal_alphanumeric: int = 20
    printable_ratio: float = 0.85
    scanned_image_coverage: float = 0.55
    mixed_image_coverage: float = 0.20


def classify_page(
    *,
    page_number: int,
    native_text: str,
    image_count: int,
    image_coverage_ratio: float,
    thresholds: ClassificationThresholds,
) -> PageParseReport:
    """Choose a page parsing route without invoking OCR."""

    stripped = native_text.strip()
    alphanumeric_count = sum(character.isalnum() for character in stripped)
    printable_count = sum(character.isprintable() for character in stripped)
    printable_ratio = printable_count / len(stripped) if stripped else 0.0
    native_reliable = (
        alphanumeric_count >= thresholds.reliable_alphanumeric
        and printable_ratio >= thresholds.printable_ratio
    )

    reasons: list[str] = []
    if native_reliable:
        reasons.append("native_text_layer_is_reliable")
        return PageParseReport(
            page=page_number,
            content_type=PageContentType.DIGITAL,
            native_character_count=len(stripped),
            alphanumeric_count=alphanumeric_count,
            printable_ratio=printable_ratio,
            image_count=image_count,
            image_coverage_ratio=image_coverage_ratio,
            native_text_reliable=True,
            ocr_required=False,
            reasons=reasons,
        )

    has_minimal_text = alphanumeric_count >= thresholds.minimal_alphanumeric
    has_large_raster = image_coverage_ratio >= thresholds.scanned_image_coverage
    has_any_raster_content = image_coverage_ratio >= thresholds.mixed_image_coverage

    if not has_minimal_text and has_large_raster:
        content_type = PageContentType.SCANNED
        reasons.extend(["native_text_layer_is_missing_or_sparse", "page_is_raster_dominant"])
        ocr_required = True
    elif has_minimal_text and has_any_raster_content:
        content_type = PageContentType.MIXED
        reasons.extend(["native_text_layer_is_incomplete", "page_contains_raster_content"])
        ocr_required = True
    elif has_minimal_text:
        content_type = PageContentType.MIXED
        reasons.append("native_text_layer_is_below_reliability_threshold")
        ocr_required = True
    else:
        content_type = PageContentType.UNREADABLE
        reasons.append("no_reliable_text_or_page_image_detected")
        ocr_required = False

    return PageParseReport(
        page=page_number,
        content_type=content_type,
        native_character_count=len(stripped),
        alphanumeric_count=alphanumeric_count,
        printable_ratio=printable_ratio,
        image_count=image_count,
        image_coverage_ratio=image_coverage_ratio,
        native_text_reliable=False,
        ocr_required=ocr_required,
        reasons=reasons,
    )
