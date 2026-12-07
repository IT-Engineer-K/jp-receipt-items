from __future__ import annotations

import re
from collections.abc import Sequence

from .cleaner import strip_leading_management_code
from .models import Discount, Edit, SourceSpan, TaxRate

_FW_TRANS = str.maketrans(
    "０１２３４５６７８９，－−＋￥％＠×✕（）［］＊：",
    "0123456789,--+¥%@××()[]*:",
)

_TAX_MARKER_SEQ = (
    r"(?:\s*(?:[※＊*軽外内込抜非]"
    r"|\((?:軽|軽減|※|＊|\*|外|内|外税|内税|込|抜|非|非課税|8%|10%|内8%|外8%|内10%|外10%)\)"
    r"|\[(?:軽|軽減|※|＊|\*|外|内|外税|内税|込|抜|非|非課税|8%|10%|内8%|外8%|内10%|外10%)\]"
    r"|【(?:軽|軽減|※|＊|\*|外|内|外税|内税|込|抜|非|非課税|8%|10%|内8%|外8%|内10%|外10%)】"
    r"|8%|10%))*"
)

# Trailing price pattern on a normalized string (ReDoS-safe: no adjacent optional \s* quantifiers).
_TRAILING_PRICE_RE = re.compile(
    r"(?P<sep>^|[\s\u3000])"
    r"(?P<tax_pre>[※＊*])?"
    r"(?:(?P<sign_pre>[-▲△])\s*(?:(?P<curr_after>[¥\\])\s*)?"
    r"|(?P<curr_pre>[¥\\])\s*(?:(?P<sign_after>[-▲△])\s*)?)?"
    r"(?P<digits>\d{1,3}(?:,\d{3})+|\d{1,7})"
    r"(?P<sign_post>-)?"
    r"(?P<yen>円)?"
    r"(?P<tax>" + _TAX_MARKER_SEQ + r")"
    r"\s*$"
)

# Tightly attached currency price at end without preceding space (e.g. "お茶¥150", "お茶\150", "お茶※¥150")
_ATTACHED_CURRENCY_PRICE_RE = re.compile(
    r"(?P<tax_pre1>[※＊*])?"
    r"(?:(?P<sign_pre>[-▲△])\s*(?P<curr_after>[¥\\])\s*"
    r"|(?P<curr_pre>[¥\\])\s*(?:(?P<sign_after>[-▲△])\s*)?)"
    r"(?P<digits1>\d{1,3}(?:,\d{3})+|\d{1,7})(?P<sign_post1>-)?(?P<yen1>円)?"
    r"(?P<tax1>" + _TAX_MARKER_SEQ + r")\s*$"
    r"|(?:(?P<sign_yen>[-▲△])\s*)?"
    r"(?P<digits2>\d{1,3}(?:,\d{3})+|\d{1,7})(?P<yen2>円)"
    r"(?P<tax2>" + _TAX_MARKER_SEQ + r")\s*$"
)

_FIRST_YEN_EXPLICIT_RE = re.compile(
    r"(?:(?P<sign_pre>[-▲△])\s*(?P<curr_after>[¥\\])\s*"
    r"|(?P<curr_pre>[¥\\])\s*(?:(?P<sign_after>[-▲△])\s*)?)"
    r"(?P<digits1>\d{1,3}(?:,\d{3})+|\d{1,7})(?P<sign_post1>-)?"
    r"|(?:(?P<sign_yen>[-▲△])\s*)?(?P<digits2>\d{1,3}(?:,\d{3})+|\d{1,7})\s*円"
)
_FIRST_BARE_AMOUNT_RE = re.compile(
    r"(?:(?P<sign>[-▲△])\s*)?(?P<digits>\d{1,3}(?:,\d{3})+|\d{1,7})(?P<sign_post>-)?"
)
_PERCENT_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?\s*%")
_COUNT_TOKEN_RE = re.compile(r"\d+\s*(?:点|個|本|袋|箱|枚)(?=\s|$)")

# Discount / coupon keywords (word-bounded OFF so "COFFEE" never matches)
_DISCOUNT_KEYWORD_RE = re.compile(
    r"値引|割引|[%％]引|(?<![A-Za-z])OFF(?![A-Za-z])|クーポン|COUPON|ポイント値引|セット割|まとめ割|会員割|見切り|タイムセール",
    re.IGNORECASE,
)

_PURE_DISCOUNT_LABEL_RE = re.compile(
    r"^\s*(?:"
    r"(?:\d{1,2}\s*%\s*(?:引|割引|値引|(?<![A-Za-z])OFF(?![A-Za-z])))|"
    r"(?:(?:小計|合計|会計|全体|レシート|会員|セット|まとめ|ポイント|お買上げ?|レジ)?\s*(?:値引|値引き|割引))|"
    r"(?:クーポン|COUPON|[\d,]+円(?:引|割引|値引))"
    r")\s*[:：\-]?\s*$",
    re.IGNORECASE,
)

_RECEIPT_DISCOUNT_KEYWORD_RE = re.compile(
    r"クーポン|COUPON|小計値引|小計割引|合計値引|合計割引|会計値引|会計割引|"
    r"全体割引|全体値引|レシート割引|会員割引|ポイント値引|お買上値引|まとめ割",
    re.IGNORECASE,
)

_DISCOUNT_SUMMARY_RE = re.compile(r"(?:値引|値引き|割引)(?:計|合計|小計|総額)")

_PERCENT_RE = re.compile(
    r"(\d{1,2})\s*%\s*(?:引|(?<![A-Za-z])OFF(?![A-Za-z]))",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    return text.translate(_FW_TRANS)


def _parse_int(digits: str) -> int:
    return int(digits.replace(",", ""))


def _extract_tax_hint(marker_text: str) -> tuple[TaxRate | None, bool]:
    if not marker_text:
        return None, False
    if any(tok in marker_text for tok in ("※", "＊", "*", "軽減", "軽", "8%")):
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
        sign = (
            match.group("sign_pre") or match.group("sign_after") or match.group("sign_post") or ""
        )
        digits = match.group("digits")
        tax_str = (match.group("tax_pre") or "") + (match.group("tax") or "")
        val = _parse_int(digits)
        if sign in ("-", "▲", "△"):
            val = -val
        tax_rate, is_reduced = _extract_tax_hint(tax_str)
        cut = match.start()
        prefix = raw_text[:cut].strip()
        return val, prefix, tax_rate, is_reduced

    match2 = _ATTACHED_CURRENCY_PRICE_RE.search(normed)
    if match2 is not None:
        sign = (
            match2.group("sign_pre")
            or match2.group("sign_after")
            or match2.group("sign_post1")
            or match2.group("sign_yen")
            or ""
        )
        digits = match2.group("digits1") or match2.group("digits2")
        tax_str = (match2.group("tax_pre1") or "") + (
            match2.group("tax1") or match2.group("tax2") or ""
        )
        val = _parse_int(digits)
        if sign in ("-", "▲", "△"):
            val = -val
        tax_rate, is_reduced = _extract_tax_hint(tax_str)
        cut = match2.start()
        prefix = raw_text[:cut].strip()
        return val, prefix, tax_rate, is_reduced

    return None


def _extract_first_yen_amount(text: str) -> int | None:
    """Extract the primary monetary amount from a footer line without capturing tax rates or item counts."""
    normed = _norm(text)
    m_exp = _FIRST_YEN_EXPLICIT_RE.search(normed)
    if m_exp is not None:
        digits = m_exp.group("digits1") or m_exp.group("digits2")
        sign = (
            m_exp.group("sign_pre")
            or m_exp.group("sign_after")
            or m_exp.group("sign_post1")
            or m_exp.group("sign_yen")
            or ""
        )
        val = _parse_int(digits)
        if sign in ("-", "▲", "△"):
            val = -val
        return val

    stripped = _PERCENT_TOKEN_RE.sub(" ", normed)
    stripped = _COUNT_TOKEN_RE.sub(" ", stripped)
    trailing = _extract_trailing_price(stripped)
    if trailing is not None:
        return trailing[0]

    m = _FIRST_BARE_AMOUNT_RE.search(stripped)
    if m is None:
        return None
    val = _parse_int(m.group("digits"))
    if (m.group("sign") or m.group("sign_post")) in ("-", "▲", "△"):
        val = -val
    return val


def _resolve_discount_prefix(
    prefix: str,
    amount: int,
) -> tuple[bool, str, tuple[Edit, ...]]:
    """Strip leading management codes from a price prefix and classify discount lines."""
    clean_prefix, prefix_edits = strip_leading_management_code(prefix)
    loose_prefix, loose_edits = strip_leading_management_code(prefix, allow_two_digit=True)
    if loose_edits and _PURE_DISCOUNT_LABEL_RE.match(_norm(loose_prefix)) is not None:
        clean_prefix = loose_prefix
        prefix_edits = loose_edits
    is_discount = amount < 0 or _PURE_DISCOUNT_LABEL_RE.match(_norm(clean_prefix)) is not None
    return is_discount, clean_prefix, prefix_edits


def _make_discount(
    label: str,
    amount: int,
    scope: str,
    raw_text: str,
    spans: Sequence[SourceSpan],
    edits: Sequence[Edit] = (),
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
        edits=tuple(edits),
    )
