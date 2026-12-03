from __future__ import annotations

import re
from collections.abc import Sequence

from ._patterns import (
    _DISCOUNT_KEYWORD_RE,
    _DISCOUNT_SUMMARY_RE,
    _PURE_DISCOUNT_LABEL_RE,
    _RECEIPT_DISCOUNT_KEYWORD_RE,
    _extract_first_yen_amount,
    _extract_trailing_price,
    _make_discount,
    _norm,
    _parse_int,
)
from .models import Discount, GroupedLine, TaxInfo, TaxMode, TotalsInfo
from .segment import is_separator_line

_PAREN_TAX_RE = re.compile(r"\(([^)]*(?:内税|外税|消費税)[^)]*)\)")
_INLINE_TAX_IN_TARGET_RE = re.compile(
    r"(?P<kind>内消費税|うち消費税|内税|外税|消費税)\s*(?:[¥\\]\s*)?(?P<amt>\d{1,3}(?:,\d{3})+|\d{1,7})\s*円?"
)

_SUBTOTAL_RE = re.compile(r"(?:お買上げ?)?小\s*計")
_GRAND_TOTAL_RE = re.compile(
    r"(?:^|[\s\u3000])(?:ご|お買上げ?|税込|総)?合\s*計|請求額|お支払(?:額|金額)|(?:^|[\s\u3000])お会計(?!値引|割引)"
)
_NOT_GRAND_TOTAL_RE = re.compile(r"小\s*計|対象計|点数|買上点|値引|割引|税計|外税計|内税計")
_ITEM_COUNT_ONLY_RE = re.compile(
    r"^\s*(?:(?:ご|お買上げ?|お買上)?(?:小\s*計|合\s*計|計)|買上点数|お買上点数|点数|合計点数)\s*\d+\s*(?:点|個)\s*$"
)
_TAX_NOTE_RE = re.compile(r"(?:※|＊|\*|マーク|印)(?:は|の)|(?:です|ます)\s*[。．.]?\s*$")

_INTERNAL_TAX_RE = re.compile(r"内税|内消費税|うち消費税|内\s*(?:8|10)%")
_EXTERNAL_TAX_RE = re.compile(r"外税|消費税")
_TAX_TARGET_RE = re.compile(r"(8|10)%\s*対象|軽減(?:税率)?対象")
_TAX_TARGET_GENERIC_RE = re.compile(r"(?:外税|内税|非課税)対象")
_PAYMENT_META_RE = re.compile(
    r"お預(?:り|かり)|おあずかり|お釣(?:り)?|おつり|釣銭|現金|クレジット|電子マネー|QR|バーコード決済|"
    r"PayPay|交通系IC|商品券|ギフト券|買上点数|点数|"
    r"ポイント利用|ポイント支払|ポイント充当|利用ポイント|使用ポイント|付与ポイント|獲得ポイント|残高ポイント|累計ポイント"
)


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

        # Skip explanatory note lines (e.g. "※印は軽減税率対象(8%)です")
        if _TAX_NOTE_RE.search(normed):
            continue

        # Skip discount summary/aggregate lines (e.g. "値引計 -30") to prevent double subtraction
        if _DISCOUNT_SUMMARY_RE.search(normed):
            continue

        # Skip pure item-count lines (e.g. "合計 3点") so they never overwrite totals
        if _ITEM_COUNT_ONLY_RE.match(normed):
            continue

        # Receipt-level discount in footer (including 小計値引 / 合計値引; must run BEFORE subtotal/total)
        price_info = _extract_trailing_price(text)
        if price_info is not None:
            disc_amt, prefix, _, _ = price_info
            is_post_total_payment = printed_total is not None and _PAYMENT_META_RE.search(normed) is not None
            is_discount_line = (
                disc_amt < 0 and not _GRAND_TOTAL_RE.search(normed) and not _SUBTOTAL_RE.search(normed)
            ) or (
                _DISCOUNT_KEYWORD_RE.search(normed) is not None
                and (
                    disc_amt < 0
                    or _PURE_DISCOUNT_LABEL_RE.match(_norm(prefix)) is not None
                    or _RECEIPT_DISCOUNT_KEYWORD_RE.search(normed) is not None
                )
            )
            if not is_post_total_payment and is_discount_line:
                footer_discounts.append(
                    _make_discount(
                        label=prefix or text,
                        amount=disc_amt,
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

        # Generic tax target line like "外税対象 ¥500" (not a tax amount itself)
        if _TAX_TARGET_GENERIC_RE.search(normed) and not _TAX_TARGET_RE.search(normed):
            continue

        # Tax target lines (e.g. "8%対象 500", "8%対象 500 (内税 37)", "8%対象 ¥500 消費税 ¥40")
        target_match = _TAX_TARGET_RE.search(normed)
        if target_match is not None:
            is_8 = target_match.group(1) == "8" or "軽減" in normed
            paren_tax = _PAREN_TAX_RE.search(normed)
            cleaned_for_target = normed
            if paren_tax is not None:
                inner = paren_tax.group(1)
                inner_amt = _extract_first_yen_amount(inner)
                if inner_amt is not None:
                    if _INTERNAL_TAX_RE.search(inner) or (printed_total is not None and "外税" not in inner):
                        int_tax_parts.append(inner_amt)
                    else:
                        ext_tax_parts.append(inner_amt)
                    if is_8:
                        tax_8_amount = inner_amt
                    else:
                        tax_10_amount = inner_amt
                cleaned_for_target = normed[: paren_tax.start()] + normed[paren_tax.end() :]
            else:
                inline_tax = _INLINE_TAX_IN_TARGET_RE.search(normed)
                if inline_tax is not None:
                    inline_amt = _parse_int(inline_tax.group("amt"))
                    kind_tok = inline_tax.group("kind")
                    if _INTERNAL_TAX_RE.search(kind_tok) or (printed_total is not None and "外税" not in kind_tok):
                        int_tax_parts.append(inline_amt)
                    else:
                        ext_tax_parts.append(inline_amt)
                    if is_8:
                        tax_8_amount = inline_amt
                    else:
                        tax_10_amount = inline_amt
                    cleaned_for_target = normed[: inline_tax.start()]

            after_target = cleaned_for_target.split("対象", 1)[-1]
            target_amt = _extract_first_yen_amount(after_target)
            if target_amt is not None:
                if is_8:
                    tax_8_target = target_amt
                else:
                    tax_10_target = target_amt
            continue

        # Internal tax line (post-total "消費税..." without explicit "外税" is an internal tax breakdown)
        is_post_total_tax = (
            printed_total is not None
            and "消費税" in normed
            and "外税" not in normed
        )
        if _INTERNAL_TAX_RE.search(normed) or is_post_total_tax:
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

    external_tax = ext_tax_summary if ext_tax_summary is not None else sum(ext_tax_parts)
    internal_tax = int_tax_summary if int_tax_summary is not None else sum(int_tax_parts)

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
