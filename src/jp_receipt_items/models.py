from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BBox = tuple[float, float, float, float]
RegionKind = Literal["header", "items", "footer"]
TaxRate = Literal[8, 10]
TaxMode = Literal["external", "internal", "mixed", "unknown"]
DiscountScope = Literal["item", "receipt"]
SubtotalMatchKind = Literal["pre_discount", "post_discount", "exact_both", "mismatch", "none"]
VerificationStatus = Literal["ok", "mismatch", "ambiguous"]


@dataclass(frozen=True)
class SourceSpan:
    """OCR-engine-agnostic text span with bounding box coordinates."""

    text: str
    bbox: BBox
    confidence: float = 1.0
    span_id: str = ""

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def x_center(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def y_center(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass(frozen=True)
class GroupedLine:
    """A visual row of spans grouped by vertical overlap and sorted left-to-right."""

    spans: tuple[SourceSpan, ...]
    text: str
    bbox: BBox
    line_index: int
    region: RegionKind = "items"


@dataclass(frozen=True)
class Edit:
    """Audit trail entry for a single cleaning transformation on an item name."""

    start: int
    end: int
    original: str
    replacement: str
    reason: str


@dataclass(frozen=True)
class CleanNameResult:
    """Result of cleaning a raw item name string."""

    raw_name: str
    cleaned_name: str
    edits: tuple[Edit, ...] = ()
    anomalies: tuple[str, ...] = ()
    tax_rate: TaxRate | None = None
    is_reduced_tax: bool = False
    quantity: int | None = None


@dataclass(frozen=True)
class Discount:
    """A discount or coupon line, normalized with a negative amount in JPY."""

    label: str
    amount: int
    scope: DiscountScope
    raw_text: str
    source_spans: tuple[SourceSpan, ...] = ()
    percent: int | None = None
    edits: tuple[Edit, ...] = ()


@dataclass(frozen=True)
class LineItem:
    """A structured receipt line item with cleaning audit trail and attached discounts."""

    name: str
    raw_name: str
    amount: int
    quantity: int = 1
    unit_price: int | None = None
    tax_rate: TaxRate | None = None
    is_reduced_tax: bool = False
    discounts: tuple[Discount, ...] = ()
    edits: tuple[Edit, ...] = ()
    anomalies: tuple[str, ...] = ()
    source_spans: tuple[SourceSpan, ...] = ()

    @property
    def net_amount(self) -> int:
        """Item amount after applying all item-level discounts."""
        return self.amount + sum(d.amount for d in self.discounts)


@dataclass(frozen=True)
class TaxInfo:
    """Extracted tax breakdown from the receipt footer."""

    external_tax: int = 0
    internal_tax: int = 0
    tax_8_target: int | None = None
    tax_8_amount: int | None = None
    tax_10_target: int | None = None
    tax_10_amount: int | None = None
    mode: TaxMode = "unknown"


@dataclass(frozen=True)
class TotalsInfo:
    """Extracted subtotal, total, and tax metadata."""

    printed_subtotal: int | None = None
    printed_total: int | None = None
    tax: TaxInfo = field(default_factory=TaxInfo)
    pre_discount_subtotal: int | None = None


@dataclass(frozen=True)
class VerificationDiagnostic:
    """Structured diagnostic emitted by the arithmetic verification engine."""

    code: str
    message: str
    expected: int | None = None
    actual: int | None = None


@dataclass(frozen=True)
class VerificationResult:
    """Result of strict arithmetic verification against printed totals."""

    status: VerificationStatus
    computed_items_sum: int
    computed_receipt_discounts: int
    computed_external_tax: int
    computed_total: int
    printed_subtotal: int | None
    printed_total: int | None
    diff: int | None
    unclaimed_lines: tuple[GroupedLine, ...] = ()
    diagnostics: tuple[VerificationDiagnostic, ...] = ()
    subtotal_match_kind: SubtotalMatchKind = "none"


@dataclass(frozen=True)
class SegmentedRegions:
    """Receipt lines segmented into header, items, and footer regions."""

    header: tuple[GroupedLine, ...] = ()
    items: tuple[GroupedLine, ...] = ()
    footer: tuple[GroupedLine, ...] = ()


@dataclass(frozen=True)
class ReceiptItemsResult:
    """Top-level result returned by parse_receipt_items."""

    items: tuple[LineItem, ...]
    receipt_discounts: tuple[Discount, ...]
    totals: TotalsInfo
    verification: VerificationResult
    regions: SegmentedRegions
    unclaimed_lines: tuple[GroupedLine, ...] = ()
