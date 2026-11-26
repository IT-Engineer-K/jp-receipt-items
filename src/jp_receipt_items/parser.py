from __future__ import annotations

import re
from collections.abc import Sequence

from .cleaner import clean_item_name
from .models import (
    Discount,
    GroupedLine,
    LineItem,
    ReceiptItemsResult,
    SourceSpan,
    TaxInfo,
    TaxMode,
    TaxRate,
    TotalsInfo,
)
from .segment import is_separator_line, segment_regions
from .verify import verify_receipt

_FW_TRANS = str.maketrans(
    "０１２３４５６７８９，－−＋￥％＠×✕（）［］",
    "0123456789,--+¥%@××()[]",
)

# Trailing price pattern on a normalized string.
# Captures: sign, currency, digits, yen_unit, trailing_tax_markers
_TRAILING_PRICE_RE = re.compile(
    r"(?:(?P<sep>^|[\s\u3000]))"
    r"(?P<sign>[-▲△])?\s*"
    r"(?P<currency>¥)?\s*"
    r"(?P<digits>\d{1,3}(?:,\d{3})+|\d{1,7})"
    r"(?P<yen>円)?"
    r"(?P<tax>(?:\s*(?:[※＊*軽外内]|\((?:軽|外|内|8%|10%)\)|【(?:軽|外|内|8%|10%)】|8%|10%))*)"
    r"\s*$"
)

# Tightly attached currency price at end without preceding space (e.g. "お茶¥150")
_ATTACHED_CURRENCY_PRICE_RE = re.compile(
    r"(?P<sign>[-▲△])?\s*"
    r"(?:(?P<currency>¥)\s*(?P<digits1>\d{1,3}(?:,\d{3})+|\d{1,7})(?P<yen1>円)?|"
    r"(?P<digits2>\d{1,3}(?:,\d{3})+|\d{1,7})(?P<yen2>円))"
    r"(?P<tax>(?:\s*(?:[※＊*軽外内]|\((?:軽|外|内|8%|10%)\)|【(?:軽|外|内|8%|10%)】|8%|10%))*)"
    r"\s*$"
)

# Unit price × quantity patterns (operating on normalized text)
# Pattern 1: @120 × 2, ¥120 × 2個, 120円×2, 120×2点
_UNIT_X_QTY_RE = re.compile(
    r"(?:^|[\s\u3000])(?:(?P<at>@)|(?P<yen_pre>¥))?\s*"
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

# Discount / coupon keywords
_DISCOUNT_KEYWORD_RE = re.compile(
    r"値引|割引|[%％]引|OFF|クーポン|COUPON|ポイント利用|ポイント値引|セット割|まとめ割|会員割|見切り|タイムセール",
    re.IGNORECASE,
)

_RECEIPT_DISCOUNT_KEYWORD_RE = re.compile(
    r"クーポン|COUPON|小計値引|小計割引|合計値引|合計割引|会計値引|会計割引|"
    r"全体割引|全体値引|レシート割引|会員割引|ポイント利用|ポイント値引|お買上値引|まとめ割",
    re.IGNORECASE,
)

_PERCENT_RE = re.compile(r"(\d{1,2})\s*%\s*(?:引|OFF)", re.IGNORECASE)

# Footer classification regexes
_SUBTOTAL_RE = re.compile(r"(?:お買上)?小計")
_GRAND_TOTAL_RE = re.compile(r"(?:^|[\s\u3000])(?:ご|お買上)?合計|請求額|お支払(?:額|金額)")
_NOT_GRAND_TOTAL_RE = re.compile(r"小計|対象計|点数|買上点|値引|割引|税計|外税計|内税計")
_INTERNAL_TAX_RE = re.compile(r"内税|内消費税|うち消費税|内\s*(?:8|10)%")
_EXTERNAL_TAX_RE = re.compile(r"外税|消費税")
_TAX_TARGET_RE = re.compile(r"(8|10)%\s*対象|軽減税率対象")
_PAYMENT_META_RE = re.compile(
    r"お預(?:り|かり)|お釣(?:り)?|釣銭|現金|クレジット|電子マネー|QR|バーコード決済|買上点数|点数|ポイント"
)


def _norm(text: str) -> str:
    return text.translate(_FW_TRANS)


def _parse_int(digits: str) -> int:
    return int(digits.replace(",", ""))


def _extract_tax_hint(marker_text: str) -> tuple[TaxRate | None, bool]:
    if not marker_text:
        return None, False
    if any(tok in marker_text for tok in ("※", "＊", "*", "軽", "8%")):
        return 8, True
    if "10%" in marker_text:
        return 10, False
    return None, False


def _extract_trailing_price(
    raw_text: str,
) -> tuple[int, str, TaxRate | None, bool] | None:
    """Extract a trailing price from raw_text.

    Returns (amount, remaining_prefix_raw, tax_rate, is_reduced_tax) or None.
    """
    normed = _norm(raw_text)

    match = _TRAILING_PRICE_RE.search(normed)
    if match is not None:
        sign = match.group("sign") or ""
        digits = match.group("digits")
        tax_str = match.group("tax") or ""
        val = _parse_int(digits)
        if sign in ("-", "▲", "△"):
            val = -val
        tax_rate, is_reduced = _extract_tax_hint(tax_str)
        # Preserve original slice before the price token
        cut = match.start()
        prefix = raw_text[:cut].strip()
        return val, prefix, tax_rate, is_reduced

    match2 = _ATTACHED_CURRENCY_PRICE_RE.search(normed)
    if match2 is not None:
        sign = match2.group("sign") or ""
        digits = match2.group("digits1") or match2.group("digits2")
        tax_str = match2.group("tax") or ""
        val = _parse_int(digits)
        if sign in ("-", "▲", "△"):
            val = -val
        tax_rate, is_reduced = _extract_tax_hint(tax_str)
        cut = match2.start()
        prefix = raw_text[:cut].strip()
        return val, prefix, tax_rate, is_reduced

    return None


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


def _extract_first_yen_amount(text: str) -> int | None:
    """Extract the primary monetary amount from a footer line."""
    trailing = _extract_trailing_price(text)
    if trailing is not None:
        return trailing[0]
    normed = _norm(text)
    m = re.search(r"([-▲△])?\s*¥?\s*(\d{1,3}(?:,\d{3})+|\d{1,7})\s*円?", normed)
    if m is None:
        return None
    val = _parse_int(m.group(2))
    if m.group(1) in ("-", "▲", "△"):
        val = -val
    return val


def _make_discount(
    label: str,
    amount: int,
    scope: str,
    raw_text: str,
    spans: Sequence[SourceSpan],
) -> Discount:
    normed = _norm(raw_text)
    pct_match = _PERCENT_RE.search(normed)
    percent = int(pct_match.group(1)) if pct_match else None
    clean_label = label.strip(" \t\u3000:：") or "値引"
    normalized_amount = -abs(amount)
    return Discount(
        label=clean_label,
        amount=normalized_amount,
        scope="receipt" if scope == "receipt" else "item",
        raw_text=raw_text,
        source_spans=tuple(spans),
        percent=percent,
    )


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
    is_reduced = cleaned.is_reduced_tax or price_is_reduced
    tax_rate: TaxRate | None = (
        8 if is_reduced else (cleaned.tax_rate or price_tax_rate)
    )
    return LineItem(
        name=cleaned.cleaned_name,
        raw_name=raw_name,
        amount=amount,
        quantity=quantity,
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
        if not text or is_separator_line(text):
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
        has_discount_kw = _DISCOUNT_KEYWORD_RE.search(_norm(text)) is not None

        if price_info is not None:
            amount, prefix, price_tax_rate, price_is_reduced = price_info
            if amount < 0 or has_discount_kw:
                flush_pending_as_unclaimed()
                is_receipt_scope = (
                    _RECEIPT_DISCOUNT_KEYWORD_RE.search(_norm(text)) is not None
                    or not items
                )
                disc = _make_discount(
                    label=prefix or text,
                    amount=amount,
                    scope="receipt" if is_receipt_scope else "item",
                    raw_text=text,
                    spans=line.spans,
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
                        discounts=prev.discounts + (disc,),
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
            combined_spans: list[SourceSpan] = [
                sp for p in pending_name_lines for sp in p.spans
            ]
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


def _parse_footer_region(
    footer_lines: Sequence[GroupedLine],
) -> tuple[TotalsInfo, list[Discount]]:
    """Parse subtotal, grand total, tax breakdown, and footer receipt-level discounts."""
    printed_subtotal: int | None = None
    printed_total: int | None = None
    footer_discounts: list[Discount] = []

    ext_tax_summary: int | None = None
    ext_tax_parts: list[int] = []
    int_tax_summary: int | None = None
    int_tax_parts: list[int] = []

    tax_8_target: int | None = None
    tax_8_amount: int | None = None
    tax_10_target: int | None = None
    tax_10_amount: int | None = None

    for line in footer_lines:
        text = line.text.strip()
        if not text or is_separator_line(text):
            continue
        normed = _norm(text)

        # Receipt-level discount in footer (e.g. between 小計 and 合計)
        price_info = _extract_trailing_price(text)
        if price_info is not None:
            amt, prefix, _, _ = price_info
            if (amt < 0 or _DISCOUNT_KEYWORD_RE.search(normed)) and not _GRAND_TOTAL_RE.search(normed) and not _SUBTOTAL_RE.search(normed):
                footer_discounts.append(
                    _make_discount(
                        label=prefix or text,
                        amount=amt,
                        scope="receipt",
                        raw_text=text,
                        spans=line.spans,
                    )
                )
                continue

        # Subtotal
        if _SUBTOTAL_RE.search(normed):
            amt = _extract_first_yen_amount(text)
            if amt is not None:
                printed_subtotal = amt
            continue

        # Grand total
        if _GRAND_TOTAL_RE.search(normed) and not _NOT_GRAND_TOTAL_RE.search(normed):
            amt = _extract_first_yen_amount(text)
            if amt is not None:
                printed_total = amt
            continue

        # Tax target lines (e.g. "8%対象 500" or "8%対象 500 (内税 37)")
        target_match = _TAX_TARGET_RE.search(normed)
        if target_match is not None:
            is_8 = target_match.group(1) == "8" or "軽減" in normed
            # Check for embedded tax in parens like "(内税 37)" or "(外税 40)"
            paren_tax = re.search(
                r"\(([^)]*(?:内税|外税|消費税)[^)]*)\)", normed
            )
            cleaned_for_target = normed
            if paren_tax is not None:
                inner = paren_tax.group(1)
                inner_amt = _extract_first_yen_amount(inner)
                if inner_amt is not None:
                    if _INTERNAL_TAX_RE.search(inner):
                        int_tax_parts.append(inner_amt)
                    else:
                        ext_tax_parts.append(inner_amt)
                    if is_8:
                        tax_8_amount = inner_amt
                    else:
                        tax_10_amount = inner_amt
                cleaned_for_target = (
                    normed[: paren_tax.start()] + normed[paren_tax.end() :]
                )
            # Extract target amount after "対象"
            after_target = cleaned_for_target.split("対象", 1)[-1]
            target_amt = _extract_first_yen_amount(after_target)
            if target_amt is not None:
                if is_8:
                    tax_8_target = target_amt
                else:
                    tax_10_target = target_amt
            continue

        # Internal tax line
        if _INTERNAL_TAX_RE.search(normed):
            amt = _extract_first_yen_amount(text)
            if amt is not None:
                if "8%" in normed:
                    tax_8_amount = amt
                    int_tax_parts.append(amt)
                elif "10%" in normed:
                    tax_10_amount = amt
                    int_tax_parts.append(amt)
                else:
                    int_tax_summary = amt
            continue

        # External tax line
        if _EXTERNAL_TAX_RE.search(normed):
            amt = _extract_first_yen_amount(text)
            if amt is not None:
                if "8%" in normed:
                    tax_8_amount = amt
                    ext_tax_parts.append(amt)
                elif "10%" in normed:
                    tax_10_amount = amt
                    ext_tax_parts.append(amt)
                else:
                    ext_tax_summary = amt
            continue

        # Payment / change metadata lines are intentionally ignored
        if _PAYMENT_META_RE.search(normed):
            continue

    external_tax = (
        ext_tax_summary if ext_tax_summary is not None else sum(ext_tax_parts)
    )
    internal_tax = (
        int_tax_summary if int_tax_summary is not None else sum(int_tax_parts)
    )

    mode: TaxMode
    if external_tax > 0 and internal_tax > 0:
        mode = "mixed"
    elif external_tax > 0:
        mode = "external"
    elif internal_tax > 0:
        mode = "internal"
    else:
        mode = "unknown"

    tax_info = TaxInfo(
        external_tax=external_tax,
        internal_tax=internal_tax,
        tax_8_target=tax_8_target,
        tax_8_amount=tax_8_amount,
        tax_10_target=tax_10_target,
        tax_10_amount=tax_10_amount,
        mode=mode,
    )
    return (
        TotalsInfo(
            printed_subtotal=printed_subtotal,
            printed_total=printed_total,
            tax=tax_info,
        ),
        footer_discounts,
    )


def parse_receipt_items(
    spans: Sequence[SourceSpan],
    *,
    overlap_threshold: float = 0.4,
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
    )

    return ReceiptItemsResult(
        items=items_tuple,
        receipt_discounts=all_receipt_discounts,
        totals=totals,
        verification=verification,
        regions=regions,
        unclaimed_lines=unclaimed_tuple,
    )
