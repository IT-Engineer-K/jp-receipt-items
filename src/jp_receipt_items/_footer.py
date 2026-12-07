from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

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
    _resolve_discount_prefix,
)
from .models import Discount, GroupedLine, TaxInfo, TaxMode, TotalsInfo
from .segment import is_separator_line

_PAREN_TAX_RE = re.compile(r"\(([^)]*(?:内税|外税|消費税)[^)]*)\)")
_INLINE_TAX_IN_TARGET_RE = re.compile(
    r"(?:(?P<rate_pre>8|10)\s*%\s*)?"
    r"(?P<kind>内消費税|うち消費税|内税|外税|消費税)"
    r"(?:\s*(?:\((?P<rate_p>8|10)\s*%\)|(?P<rate_s>8|10)\s*%))?"
    r"\s*[:：]?\s*(?:[¥\\]\s*)?(?P<amt>\d{1,3}(?:,\d{3})+|\d{1,7})\s*円?"
)

_PRE_DISCOUNT_SUBTOTAL_RE = re.compile(r"(?:値引|値引き|割引)前\s*(?:小\s*計|合\s*計)")
_POST_DISCOUNT_SUBTOTAL_RE = re.compile(r"(?:値引|値引き|割引)後\s*(?:小\s*計|合\s*計)")
_SUBTOTAL_RE = re.compile(r"(?:お買上げ?)?小\s*計")
_GRAND_TOTAL_RE = re.compile(
    r"(?:^|[\s\u3000])(?:ご|お買上げ?|税込|総)?合\s*計|請求額|お支払(?:額|金額)|(?:^|[\s\u3000])お会計(?!値引|割引)"
)
_NOT_GRAND_TOTAL_RE = re.compile(
    r"小\s*計|対象計|点数|買上点|値引前|値引き前|割引前|値引|割引|税計|外税計|内税計"
)
_ITEM_COUNT_ONLY_RE = re.compile(
    r"^\s*(?:(?:ご|お買上げ?|お買上)?(?:小\s*計|合\s*計|計)|買上点数|お買上点数|点数|合計点数)\s*\d+\s*(?:点|個)\s*$"
)
_TAX_NOTE_RE = re.compile(r"(?:※|＊|\*|マーク|印)(?:は|の)|(?:です|ます)\s*[。．.]?\s*$")

_INTERNAL_TAX_RE = re.compile(r"内税|内消費税|うち消費税|内\s*(?:8|10)\s*%")
_EXTERNAL_TAX_RE = re.compile(r"外税|消費税")
_TAX_TARGET_RE = re.compile(r"(8|10)\s*%\s*対象|軽減(?:税率)?対象")
_TAX_TARGET_GENERIC_RE = re.compile(r"(?:外税|内税|非課税)対象")
_RATE_8_RE = re.compile(r"8\s*%|軽減")
_RATE_10_RE = re.compile(r"10\s*%")
_PAYMENT_META_RE = re.compile(
    r"お預(?:り|かり)|おあずかり|お釣(?:り)?|おつり|釣銭|現金|クレジット|電子マネー|QR|バーコード決済|"
    r"PayPay|交通系IC|商品券|ギフト券|買上点数|点数|"
    r"ポイント利用|ポイント支払|ポイント充当|利用ポイント|使用ポイント|付与ポイント|獲得ポイント|残高ポイント|累計ポイント"
)


@dataclass
class _TaxAccumulator:
    ext_tax_summary: int | None = None
    ext_tax_parts: list[int] = field(default_factory=list)
    int_tax_summary: int | None = None
    int_tax_parts: list[int] = field(default_factory=list)
    tax_8_target: int | None = None
    tax_8_amount: int | None = None
    tax_10_target: int | None = None
    tax_10_amount: int | None = None

    def record(
        self,
        amt: int,
        *,
        is_internal: bool,
        rate: int | None,
        is_summary: bool = False,
    ) -> None:
        if is_internal:
            if rate == 8:
                self.tax_8_amount = amt
                self.int_tax_parts.append(amt)
            elif rate == 10:
                self.tax_10_amount = amt
                self.int_tax_parts.append(amt)
            elif is_summary:
                self.int_tax_summary = amt
            else:
                self.int_tax_parts.append(amt)
            return

        if rate == 8:
            self.tax_8_amount = amt
            self.ext_tax_parts.append(amt)
        elif rate == 10:
            self.tax_10_amount = amt
            self.ext_tax_parts.append(amt)
        elif is_summary:
            self.ext_tax_summary = amt
        else:
            self.ext_tax_parts.append(amt)


def _detect_rate(text: str) -> int | None:
    if _RATE_8_RE.search(text):
        return 8
    if _RATE_10_RE.search(text):
        return 10
    return None


def _consume_inline_tax(
    normed: str,
    acc: _TaxAccumulator,
    *,
    printed_total_seen: bool,
    default_rate: int | None = None,
    force_external: bool = False,
    force_internal: bool = False,
) -> tuple[str, bool]:
    """Extract parenthesized or inline tax token from a footer line, returning (cleaned, matched)."""
    paren_tax = _PAREN_TAX_RE.search(normed)
    if paren_tax is not None:
        inner = paren_tax.group(1)
        inner_amt = _extract_first_yen_amount(inner)
        if inner_amt is not None:
            if force_internal:
                is_internal = True
            elif force_external and not _INTERNAL_TAX_RE.search(inner):
                is_internal = False
            else:
                is_internal = _INTERNAL_TAX_RE.search(inner) is not None or (
                    printed_total_seen and "外税" not in inner
                )
            rate = _detect_rate(inner) or default_rate
            acc.record(inner_amt, is_internal=is_internal, rate=rate)
        cleaned = (normed[: paren_tax.start()] + " " + normed[paren_tax.end() :]).strip()
        return cleaned, True

    inline_tax = _INLINE_TAX_IN_TARGET_RE.search(normed)
    if inline_tax is not None:
        inline_amt = _parse_int(inline_tax.group("amt"))
        kind_tok = inline_tax.group("kind")
        if force_internal:
            is_internal = True
        elif force_external and not _INTERNAL_TAX_RE.search(kind_tok):
            is_internal = False
        else:
            is_internal = _INTERNAL_TAX_RE.search(kind_tok) is not None or (
                printed_total_seen and "外税" not in kind_tok
            )
        rate_tok = (
            inline_tax.group("rate_pre") or inline_tax.group("rate_p") or inline_tax.group("rate_s")
        )
        rate = int(rate_tok) if rate_tok is not None else default_rate
        acc.record(inline_amt, is_internal=is_internal, rate=rate)
        cleaned = (normed[: inline_tax.start()] + " " + normed[inline_tax.end() :]).strip()
        return cleaned, True

    return normed, False


def _parse_footer_region(
    footer_lines: Sequence[GroupedLine],
) -> tuple[TotalsInfo, list[Discount]]:
    """Parse subtotal, pre-discount subtotal, grand total, tax breakdown, and footer discounts."""
    pre_discount_subtotal: int | None = None
    printed_subtotal: int | None = None
    has_explicit_post_subtotal = False
    printed_total: int | None = None
    footer_discounts: list[Discount] = []
    acc = _TaxAccumulator()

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

        is_explicit_pre_post_subtotal = (
            _PRE_DISCOUNT_SUBTOTAL_RE.search(normed) is not None
            or _POST_DISCOUNT_SUBTOTAL_RE.search(normed) is not None
        )

        # Receipt-level discount in footer (including 小計値引 / 合計値引; must run BEFORE subtotal/total)
        price_info = _extract_trailing_price(text)
        if price_info is not None and not is_explicit_pre_post_subtotal:
            disc_amt, prefix, _, _ = price_info
            is_post_total_payment = (
                printed_total is not None and _PAYMENT_META_RE.search(normed) is not None
            )
            _, clean_prefix, prefix_edits = _resolve_discount_prefix(prefix, disc_amt)
            is_discount_line = (disc_amt < 0 and not _GRAND_TOTAL_RE.search(normed)) or (
                _DISCOUNT_KEYWORD_RE.search(normed) is not None
                and (
                    disc_amt < 0
                    or _PURE_DISCOUNT_LABEL_RE.match(_norm(clean_prefix)) is not None
                    or _RECEIPT_DISCOUNT_KEYWORD_RE.search(normed) is not None
                )
            )
            if not is_post_total_payment and is_discount_line:
                footer_discounts.append(
                    _make_discount(
                        label=clean_prefix or prefix or text,
                        amount=disc_amt,
                        scope="receipt",
                        raw_text=text,
                        spans=line.spans,
                        edits=prefix_edits,
                    )
                )
                continue

        # Pre-discount subtotal / pre-discount total (e.g. "値引前小計", "割引前小計", "値引前合計")
        if _PRE_DISCOUNT_SUBTOTAL_RE.search(normed):
            cleaned, _ = _consume_inline_tax(
                normed,
                acc,
                printed_total_seen=printed_total is not None,
            )
            amt = _extract_first_yen_amount(cleaned)
            if amt is not None:
                pre_discount_subtotal = amt
                if printed_subtotal is None:
                    printed_subtotal = amt
            continue

        # Explicit post-discount subtotal (e.g. "値引後小計", "割引後小計")
        if _POST_DISCOUNT_SUBTOTAL_RE.search(normed):
            cleaned, _ = _consume_inline_tax(
                normed,
                acc,
                printed_total_seen=printed_total is not None,
            )
            amt = _extract_first_yen_amount(cleaned)
            if amt is not None:
                printed_subtotal = amt
                has_explicit_post_subtotal = True
            continue

        # Subtotal (including inline tax like "小計 ¥500 外税 ¥50")
        if _SUBTOTAL_RE.search(normed):
            cleaned, _ = _consume_inline_tax(
                normed,
                acc,
                printed_total_seen=printed_total is not None,
            )
            amt = _extract_first_yen_amount(cleaned)
            if amt is not None:
                if (
                    printed_subtotal is not None
                    and pre_discount_subtotal is None
                    and not has_explicit_post_subtotal
                ):
                    pre_discount_subtotal = printed_subtotal
                printed_subtotal = amt
                has_explicit_post_subtotal = True
            continue

        # Grand total (including inline tax like "合計 ¥550 (内消費税 ¥50)")
        if _GRAND_TOTAL_RE.search(normed) and not _NOT_GRAND_TOTAL_RE.search(normed):
            cleaned, _ = _consume_inline_tax(
                normed,
                acc,
                printed_total_seen=True,
            )
            amt = _extract_first_yen_amount(cleaned)
            if amt is not None:
                printed_total = amt
            continue

        # Generic tax target line like "外税対象 ¥500" or inline "外税対象 ¥500 消費税 ¥50"
        if _TAX_TARGET_GENERIC_RE.search(normed) and not _TAX_TARGET_RE.search(normed):
            _consume_inline_tax(
                normed,
                acc,
                printed_total_seen=printed_total is not None,
                default_rate=_detect_rate(normed),
                force_external="外税対象" in normed,
                force_internal="内税対象" in normed,
            )
            continue

        # Tax target lines (e.g. "8%対象 500", "8%対象 500 (内税 37)", "8%対象 ¥500 消費税 ¥40")
        target_match = _TAX_TARGET_RE.search(normed)
        if target_match is not None:
            is_8 = target_match.group(1) == "8" or "軽減" in normed
            default_rate = 8 if is_8 else 10
            cleaned_for_target, _ = _consume_inline_tax(
                normed,
                acc,
                printed_total_seen=printed_total is not None,
                default_rate=default_rate,
            )
            after_target = cleaned_for_target.split("対象", 1)[-1]
            target_amt = _extract_first_yen_amount(after_target)
            if target_amt is not None:
                if is_8:
                    acc.tax_8_target = target_amt
                else:
                    acc.tax_10_target = target_amt
            continue

        # Internal tax line (post-total "消費税..." without explicit "外税" is an internal tax breakdown)
        is_post_total_tax = (
            printed_total is not None and "消費税" in normed and "外税" not in normed
        )
        if _INTERNAL_TAX_RE.search(normed) or is_post_total_tax:
            amt = _extract_first_yen_amount(text)
            if amt is not None:
                rate = _detect_rate(normed)
                acc.record(amt, is_internal=True, rate=rate, is_summary=(rate is None))
            continue

        # External tax line (including "外税(8%) ¥40", "8%外税 ¥40", "外税 8% ¥40")
        if _EXTERNAL_TAX_RE.search(normed):
            amt = _extract_first_yen_amount(text)
            if amt is not None:
                rate = _detect_rate(normed)
                acc.record(amt, is_internal=False, rate=rate, is_summary=(rate is None))
            continue

        # Payment / change metadata lines are intentionally ignored
        if _PAYMENT_META_RE.search(normed):
            continue

    external_tax = (
        acc.ext_tax_summary if acc.ext_tax_summary is not None else sum(acc.ext_tax_parts)
    )
    internal_tax = (
        acc.int_tax_summary if acc.int_tax_summary is not None else sum(acc.int_tax_parts)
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
        tax_8_target=acc.tax_8_target,
        tax_8_amount=acc.tax_8_amount,
        tax_10_target=acc.tax_10_target,
        tax_10_amount=acc.tax_10_amount,
        mode=mode,
    )
    return (
        TotalsInfo(
            printed_subtotal=printed_subtotal,
            printed_total=printed_total,
            tax=tax_info,
            pre_discount_subtotal=pre_discount_subtotal,
        ),
        footer_discounts,
    )
