from __future__ import annotations

from .cleaner import clean_item_name, strip_leading_management_code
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
    SubtotalMatchKind,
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
    "SubtotalMatchKind",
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
    "strip_leading_management_code",
    "verify_receipt",
]
