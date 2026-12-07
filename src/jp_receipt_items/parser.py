from __future__ import annotations

import re
from collections.abc import Sequence

from ._footer import _parse_footer_region
from ._patterns import (
    _DISCOUNT_SUMMARY_RE,
    _RECEIPT_DISCOUNT_KEYWORD_RE,
    _extract_trailing_price,
    _make_discount,
    _norm,
    _parse_int,
    _resolve_discount_prefix,
)
from .cleaner import clean_item_name
from .models import (
    Discount,
    GroupedLine,
    LineItem,
    ReceiptItemsResult,
    SourceSpan,
    TaxRate,
)
from .segment import is_separator_line, segment_regions
from .verify import verify_receipt

# Unit price × quantity patterns (operating on normalized text, ReDoS-safe)
# Pattern 1: @120 × 2, ¥120 × 2個, 120円×2, 120×2点
_UNIT_X_QTY_RE = re.compile(
    r"(?:^|[\s\u3000])(?:(?P<at>@)\s*|(?P<yen_pre>¥)\s*)?"
    r"(?P<unit>\d{1,3}(?:,\d{3})+|\d{1,6})\s*(?P<yen_post>円)?\s*"
    r"[×xX*]\s*"
    r"(?P<qty>\d{1,3})\s*(?:点|個|本|袋|箱|枚)?(?=\s|$)"
)

# Pattern 2: 2点 × 120円, 2個 × @120, 2個 @120
_QTY_X_UNIT_RE = re.compile(
    r"(?:^|[\s\u3000])(?P<qty>\d{1,3})\s*(?:点|個|本|袋|箱|枚)\s*"
    r"(?:[×xX*]\s*)?(?:@|¥)?\s*"
    r"(?P<unit>\d{1,3}(?:,\d{3})+|\d{1,6})\s*円?(?=\s|$)"
)

# Pattern 3: standalone quantity line like "2点", "2個", "数量 2"
_STANDALONE_QTY_RE = re.compile(
    r"^\s*(?:(?:数量\s*(?P<qty1>\d{1,3}))|(?:(?P<qty2>\d{1,3})\s*(?:点|個|本|袋|箱|枚)))\s*$"
)


def _extract_unit_qty(
    text: str,
) -> tuple[int | None, int | None, str] | None:
    """Extract (unit_price, quantity, remaining_text) from a line if present."""
    normed = _norm(text)

    m1 = _UNIT_X_QTY_RE.search(normed)
    if m1 is not None:
        unit_price = _parse_int(m1.group("unit"))
        qty = int(m1.group("qty"))
        rem = (text[: m1.start()] + " " + text[m1.end() :]).strip()
        return unit_price, qty, rem

    m2 = _QTY_X_UNIT_RE.search(normed)
    if m2 is not None:
        unit_price = _parse_int(m2.group("unit"))
        qty = int(m2.group("qty"))
        rem = (text[: m2.start()] + " " + text[m2.end() :]).strip()
        return unit_price, qty, rem

    m3 = _STANDALONE_QTY_RE.match(normed)
    if m3 is not None:
        qty_str = m3.group("qty1") or m3.group("qty2")
        return None, int(qty_str), ""

    return None


def _build_line_item(
    raw_name: str,
    amount: int,
    spans: Sequence[SourceSpan],
    *,
    quantity: int = 1,
    unit_price: int | None = None,
    price_tax_rate: TaxRate | None = None,
    price_is_reduced: bool = False,
) -> LineItem:
    cleaned = clean_item_name(raw_name)
    resolved_qty = (
        cleaned.quantity if (quantity == 1 and cleaned.quantity is not None) else quantity
    )
    is_reduced = cleaned.is_reduced_tax or price_is_reduced
    tax_rate: TaxRate | None = 8 if is_reduced else (cleaned.tax_rate or price_tax_rate)
    return LineItem(
        name=cleaned.cleaned_name,
        raw_name=raw_name,
        amount=amount,
        quantity=resolved_qty,
        unit_price=unit_price,
        tax_rate=tax_rate,
        is_reduced_tax=is_reduced,
        discounts=(),
        edits=cleaned.edits,
        anomalies=cleaned.anomalies,
        source_spans=tuple(spans),
    )


def _parse_items_region(
    item_lines: Sequence[GroupedLine],
) -> tuple[list[LineItem], list[Discount], list[GroupedLine]]:
    """Parse structured LineItems, receipt-level discounts, and unclaimed lines."""
    items: list[LineItem] = []
    receipt_discounts: list[Discount] = []
    unclaimed: list[GroupedLine] = []
    pending_name_lines: list[GroupedLine] = []

    def flush_pending_as_unclaimed() -> None:
        nonlocal pending_name_lines
        if pending_name_lines:
            unclaimed.extend(pending_name_lines)
            pending_name_lines = []

    for line in item_lines:
        text = line.text.strip()
        if not text or is_separator_line(text) or _DISCOUNT_SUMMARY_RE.search(_norm(text)):
            continue

        # 1. Check if the entire line is a standalone unit_price × qty line
        #    (must run before _extract_trailing_price so "@120 × 2" isn't read as price=2)
        uq_only = _extract_unit_qty(text)
        if uq_only is not None and not uq_only[2]:
            unit_price_val, qty_val, _ = uq_only
            if items and not pending_name_lines:
                prev = items[-1]
                items[-1] = LineItem(
                    name=prev.name,
                    raw_name=prev.raw_name,
                    amount=prev.amount,
                    quantity=qty_val if qty_val is not None else prev.quantity,
                    unit_price=unit_price_val if unit_price_val is not None else prev.unit_price,
                    tax_rate=prev.tax_rate,
                    is_reduced_tax=prev.is_reduced_tax,
                    discounts=prev.discounts,
                    edits=prev.edits,
                    anomalies=prev.anomalies,
                    source_spans=prev.source_spans + line.spans,
                )
            else:
                unclaimed.append(line)
            continue

        # 2. Check if line is a discount / coupon line or item line with trailing price
        price_info = _extract_trailing_price(text)

        if price_info is not None:
            amount, prefix, price_tax_rate, price_is_reduced = price_info
            is_discount, clean_prefix, prefix_edits = _resolve_discount_prefix(prefix, amount)
            if is_discount:
                flush_pending_as_unclaimed()
                is_receipt_scope = (
                    _RECEIPT_DISCOUNT_KEYWORD_RE.search(_norm(text)) is not None or not items
                )
                disc = _make_discount(
                    label=clean_prefix or prefix or text,
                    amount=amount,
                    scope="receipt" if is_receipt_scope else "item",
                    raw_text=text,
                    spans=line.spans,
                    edits=prefix_edits,
                )
                if disc.scope == "receipt":
                    receipt_discounts.append(disc)
                else:
                    prev = items[-1]
                    items[-1] = LineItem(
                        name=prev.name,
                        raw_name=prev.raw_name,
                        amount=prev.amount,
                        quantity=prev.quantity,
                        unit_price=prev.unit_price,
                        tax_rate=prev.tax_rate,
                        is_reduced_tax=prev.is_reduced_tax,
                        discounts=(*prev.discounts, disc),
                        edits=prev.edits,
                        anomalies=prev.anomalies,
                        source_spans=prev.source_spans,
                    )
                continue

            # 3. Check if prefix contains unit_price × quantity (e.g. "@120 × 2  ¥240" or "お茶 @120×2 ¥240")
            uq_info = _extract_unit_qty(prefix)
            unit_price: int | None = None
            quantity = 1
            if uq_info is not None:
                unit_price, extracted_qty, rem_prefix = uq_info
                if extracted_qty is not None:
                    quantity = extracted_qty
                prefix = rem_prefix

            # Merge any pending 2-line wrapped name fragments
            combined_parts: list[str] = [p.text.strip() for p in pending_name_lines]
            combined_spans: list[SourceSpan] = [sp for p in pending_name_lines for sp in p.spans]
            if prefix:
                combined_parts.append(prefix)
            combined_spans.extend(line.spans)
            pending_name_lines = []

            raw_name = " ".join(part for part in combined_parts if part)
            if not raw_name:
                # Price-only line with no pending name -> unclaimed
                unclaimed.append(line)
                continue

            items.append(
                _build_line_item(
                    raw_name=raw_name,
                    amount=amount,
                    spans=combined_spans,
                    quantity=quantity,
                    unit_price=unit_price,
                    price_tax_rate=price_tax_rate,
                    price_is_reduced=price_is_reduced,
                )
            )
            continue

        # 4. Otherwise, treat as a potential wrapped item name line (up to 1 pending wrap line)
        if len(pending_name_lines) >= 1:
            flush_pending_as_unclaimed()
        pending_name_lines.append(line)

    flush_pending_as_unclaimed()
    return items, receipt_discounts, unclaimed


def parse_receipt_items(
    spans: Sequence[SourceSpan],
    *,
    overlap_threshold: float = 0.4,
    strict_checks: bool = False,
) -> ReceiptItemsResult:
    """Parse OCR spans from a Japanese receipt into structured items and verification results."""
    regions = segment_regions(spans, overlap_threshold=overlap_threshold)
    items, item_region_receipt_discounts, unclaimed = _parse_items_region(regions.items)
    totals, footer_discounts = _parse_footer_region(regions.footer)

    all_receipt_discounts = tuple(item_region_receipt_discounts + footer_discounts)
    items_tuple = tuple(items)
    unclaimed_tuple = tuple(unclaimed)

    verification = verify_receipt(
        items=items_tuple,
        receipt_discounts=all_receipt_discounts,
        totals=totals,
        unclaimed_lines=unclaimed_tuple,
        strict_checks=strict_checks,
    )

    return ReceiptItemsResult(
        items=items_tuple,
        receipt_discounts=all_receipt_discounts,
        totals=totals,
        verification=verification,
        regions=regions,
        unclaimed_lines=unclaimed_tuple,
    )
