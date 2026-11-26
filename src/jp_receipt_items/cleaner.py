from __future__ import annotations

import re

from .models import CleanNameResult, Edit, TaxRate

# 13-digit or 8-digit JAN / EAN barcode (optionally prefixed with "JAN" label)
_JAN_CODE_RE = re.compile(
    r"(?:(?:JAN|ＪＡＮ)\s*[:：]?\s*)?(?<![0-9０-９])(?:[0-9０-９]{13}|[0-9０-９]{8})(?![0-9０-９])"
)

# Leading department / PLU code, e.g. "[012] ", "001 ", "0123: ", "部門01 "
# Avoid stripping product-name numbers like "16 茶" (require 0-padded 2-digit or 3-5 digits for bare numeric prefix).
_DEPT_CODE_RE = re.compile(
    r"^(?:\s*(?:部門\s*[0-9０-９]{1,4}|[（(\[【][0-9０-９]{2,5}[）)\]】]|D[0-9０-９]{2,4}|0[0-9０-９]|[0-9０-９]{3,5})(?:[\s:：/\-]+))+"
)

_ALCOHOL_HINT_RE = re.compile(
    r"チューハイ|サワー|ビール|ハイボール|ストロング|カクテル|ワイン|日本酒|焼酎|ウイスキー|発泡酒|酒"
)

# Reduced tax markers (8%)
_REDUCED_TAX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[（(\[【]\s*(?:軽|軽減|8%|８％|内8%|外8%)\s*[）)\]】]"),
    re.compile(r"(?:^|\s)[※＊*軽](?=\s|$)"),
    re.compile(r"(?:(?<=^)|(?<=\s))(?:内|外)(?:8%|８％)(?=\s|$)"),
    re.compile(r"[※＊*]+(?=\s|$)"),
    re.compile(r"^[※＊*]+"),
)
_BARE_8_PCT_RE = re.compile(r"(?:(?<=^)|(?<=\s))(?:8%|８％)(?=\s|$)")

# Standard tax markers (10%) or generic external/internal tax markers
_STANDARD_TAX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[（(\[【]\s*(?:10%|１０％|内10%|外10%)\s*[）)\]】]"),
    re.compile(r"(?:(?<=^)|(?<=\s))(?:内|外)?(?:10%|１０％)(?=\s|$)"),
)

_GENERIC_TAX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[（(\[【]\s*(?:外|内|外税|内税|非課税)\s*[）)\]】]"),
    re.compile(r"(?:^|\s)(?:外税|内税)(?=\s|$)"),
)

# Inline quantity markers at the end or separated by whitespace (e.g. " ×2", " x2", " 2点", " 2個")
# Does NOT match product specs like "500ml", "6P", or "12個入".
_QTY_MARKER_RE = re.compile(
    r"(?:\s*[×xX✕]\s*[0-9０-９]+(?:\s*(?:点|個|本|袋|箱|枚))?|\s+[0-9０-９]+\s*(?:点|個)(?!入))(?=\s*$)"
)

_MULTI_SPACE_RE = re.compile(r"[\s\u3000]{2,}")

# Garbled / mojibake indicators: replacement char, control chars, or dense symbol runs
_GARBLED_RE = re.compile(r"[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f]|[\u25a0-\u25ff¤§¶†‡]{3,}")

_BRACKET_PAIRS: dict[str, str] = {
    "(": ")",
    "（": "）",
    "[": "]",
    "【": "】",
    "「": "」",
    "『": "』",
}
_CLOSING_BRACKETS: frozenset[str] = frozenset(_BRACKET_PAIRS.values())


def _apply_pattern_removal(
    text: str,
    pattern: re.Pattern[str],
    reason: str,
    edits: list[Edit],
) -> tuple[str, bool]:
    """Remove all matches of pattern from text, recording each Edit."""
    matched_any = False
    while True:
        match = pattern.search(text)
        if match is None:
            break
        matched_any = True
        start, end = match.span()
        original = match.group(0)
        # Keep a single space if removing a mid-string token between two non-space chars
        replacement = ""
        if start > 0 and end < len(text) and not text[start - 1].isspace() and not text[end].isspace():
            replacement = " "
        edits.append(
            Edit(
                start=start,
                end=end,
                original=original,
                replacement=replacement,
                reason=reason,
            )
        )
        text = text[:start] + replacement + text[end:]
    return text, matched_any


def _has_unclosed_paren(text: str) -> bool:
    """Return True if any parenthesis or Japanese bracket is unmatched."""
    stack: list[str] = []
    for ch in text:
        if ch in _BRACKET_PAIRS:
            stack.append(_BRACKET_PAIRS[ch])
        elif ch in _CLOSING_BRACKETS:
            if not stack or stack[-1] != ch:
                return True
            stack.pop()
    return bool(stack)


def clean_item_name(raw_name: str) -> CleanNameResult:
    """Clean a raw receipt item name while recording an Edit audit trail and anomaly flags.

    Removes JAN codes (8/13 digits), leading department/PLU codes, tax rate markers,
    and trailing quantity suffixes. Never silently discards edits.
    """
    edits: list[Edit] = []
    text = raw_name
    tax_rate: TaxRate | None = None
    is_reduced_tax = False

    # 1. Remove JAN / EAN barcodes
    text, _ = _apply_pattern_removal(text, _JAN_CODE_RE, "remove_jan_code", edits)

    # 2. Remove leading department / PLU codes
    text, _ = _apply_pattern_removal(text, _DEPT_CODE_RE, "remove_dept_code", edits)

    # 3. Detect & remove reduced tax markers (8%)
    for pattern in _REDUCED_TAX_PATTERNS:
        text, matched = _apply_pattern_removal(text, pattern, "remove_tax_marker", edits)
        if matched:
            is_reduced_tax = True
            tax_rate = 8
    if not _ALCOHOL_HINT_RE.search(text):
        text, matched = _apply_pattern_removal(text, _BARE_8_PCT_RE, "remove_tax_marker", edits)
        if matched:
            is_reduced_tax = True
            tax_rate = 8

    # 4. Detect & remove standard tax markers (10%)
    for pattern in _STANDARD_TAX_PATTERNS:
        text, matched = _apply_pattern_removal(text, pattern, "remove_tax_marker", edits)
        if matched and not is_reduced_tax:
            tax_rate = 10

    # 5. Remove generic tax markers (外/内/外税/内税)
    for pattern in _GENERIC_TAX_PATTERNS:
        text, _ = _apply_pattern_removal(text, pattern, "remove_tax_marker", edits)

    # 6. Remove trailing inline quantity markers
    text, _ = _apply_pattern_removal(text, _QTY_MARKER_RE, "remove_qty_marker", edits)

    # 7. Normalize internal repeated whitespace and strip edges
    collapsed = _MULTI_SPACE_RE.sub(" ", text)
    if collapsed != text:
        edits.append(
            Edit(
                start=0,
                end=len(text),
                original=text,
                replacement=collapsed,
                reason="normalize_whitespace",
            )
        )
        text = collapsed

    stripped = text.strip(" \t\u3000:：")
    if stripped != text:
        edits.append(
            Edit(
                start=0,
                end=len(text),
                original=text,
                replacement=stripped,
                reason="normalize_whitespace",
            )
        )
        text = stripped

    # 8. Flag anomalies
    anomalies: list[str] = []
    if _has_unclosed_paren(text):
        anomalies.append("unclosed_paren")
    if not text:
        anomalies.append("empty_after_clean")
    if _GARBLED_RE.search(raw_name):
        anomalies.append("garbled_chars")

    return CleanNameResult(
        raw_name=raw_name,
        cleaned_name=text,
        edits=tuple(edits),
        anomalies=tuple(anomalies),
        tax_rate=tax_rate,
        is_reduced_tax=is_reduced_tax,
    )
