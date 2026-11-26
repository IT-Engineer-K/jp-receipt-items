from __future__ import annotations

from .cleaner import clean_item_name
from .models import (
    BBox,
    CleanNameResult,
    Discount,
    DiscountScope,
    Edit,
    GroupedLine,
    LineItem,
    ReceiptItemsResult,
    RegionKind,
    SegmentedRegions,
    SourceSpan,
    TaxInfo,
    TaxMode,
    TaxRate,
    TotalsInfo,
    VerificationDiagnostic,
    VerificationResult,
    VerificationStatus,
)
from .parser import parse_receipt_items
from .segment import group_spans_into_lines, segment_regions
from .verify import verify_receipt

__all__ = [
    "BBox",
    "CleanNameResult",
    "Discount",
    "DiscountScope",
    "Edit",
    "GroupedLine",
    "LineItem",
    "ReceiptItemsResult",
    "RegionKind",
    "SegmentedRegions",
    "SourceSpan",
    "TaxInfo",
    "TaxMode",
    "TaxRate",
    "TotalsInfo",
    "VerificationDiagnostic",
    "VerificationResult",
    "VerificationStatus",
    "clean_item_name",
    "group_spans_into_lines",
    "parse_receipt_items",
    "segment_regions",
    "verify_receipt",
]
