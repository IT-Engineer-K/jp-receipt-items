from __future__ import annotations

import re
from collections.abc import Sequence

from .models import BBox, GroupedLine, RegionKind, SegmentedRegions, SourceSpan

_SEG_FW_TRANS = str.maketrans(
    "０１２３４５６７８９，－−＋￥％（）［］＊：",
    "0123456789,--+¥%()[]*:",
)

_SEPARATOR_RE = re.compile(r"^[\s\-=_~*＊ー－＝・\.─━―—–═┄┅┈┉╌╍＿￣·]{3,}$")

_STRONG_FOOTER_START_RE = re.compile(
    r"^\s*(?:[\[【(]\s*)?(?:"
    r"(?:(?:値引|値引き|割引)[前後]\s*)?(?:お買上げ?)?小\s*計|"
    r"(?:値引|値引き|割引)[前後]\s*合\s*計|"
    r"(?:ご|お買上げ?|税込|総)?合\s*計|"
    r"(?:値引|値引き|割引)(?:計|合計|小計|総額)|"
    r"請求額|お支払(?:額|金額)|お会計(?!値引|割引)|"
    r"お預(?:り|かり)|おあずかり|お釣(?:り)?|おつり|釣銭|"
    r"(?:8|10)%\s*対象|対象計|軽減(?:税率)?対象(?!商品|は|を|が))"
)

_TAX_TARGET_GENERIC_START_RE = re.compile(r"^\s*(?:外税|内税|非課税)対象(?:\s|$|[¥\\0-9(])")

_TAX_FOOTER_START_RE = re.compile(
    r"^\s*(?P<open>[\[(【])?\s*(?:(?:8|10)%\s*)?(?:外税|内税|うち消費税|消費税)(?P<rest>.*)$"
)
_TAX_FOOTER_REST_OK_RE = re.compile(
    r"^(?:等)?(?:\s*(?:8|10)%)?(?:\s*\((?:8|10)%\))?(?:\s*[:：])?"
    r"(?:\s*[-▲△]?\s*(?:[¥\\]\s*)?[-▲△]?\s*(?:\d{1,3}(?:,\d{3})+|\d{1,7}))?"
    r"(?:\s*円)?\s*[\])】]?\s*$"
)

_HEADER_HINT_RE = re.compile(
    r"(?:20\d{2}[/年\-\.]\d{1,2}[/月\-\.]\d{1,2})|"
    r"(?:登録番号|T\d{13})|"
    r"(?:領収書|レシート|お買い上げ票|TEL|電話|レジ(?![袋])|担当|No\.|№|"
    r"マート|ストア|スーパー|コンビニ|商店|百貨店|薬局|ドラッグ|ベーカリー|カフェ|様|いらっしゃいませ|毎度ありがとう)"
)
_STRICT_HEADER_META_RE = re.compile(
    r"^(?:登録番号|T\d{13}|TEL|電話|レジ(?![袋])|担当|No\.|№|領収書|レシート|お買い上げ票)"
)
_EXPLICIT_CURRENCY_PRICE_RE = re.compile(r"(?:[¥\\]\s*[-▲△]?\s*\d|\d\s*円)")

_TIME_END_RE = re.compile(r"\d{1,2}:\d{2}\s*$")

_SEG_TAX_MARKER_SEQ = (
    r"(?:\s*(?:[※＊*軽外内込抜非]"
    r"|\((?:軽|軽減|※|＊|\*|外|内|外税|内税|込|抜|非|非課税|8%|10%|内8%|外8%|内10%|外10%)\)"
    r"|\[(?:軽|軽減|※|＊|\*|外|内|外税|内税|込|抜|非|非課税|8%|10%|内8%|外8%|内10%|外10%)\]"
    r"|【(?:軽|軽減|※|＊|\*|外|内|外税|内税|込|抜|非|非課税|8%|10%|内8%|外8%|内10%|外10%)】"
    r"|8%|10%))*"
)

# Quick check for whether a normalized line appears to carry a price token at its right end
_LINE_HAS_PRICE_RE = re.compile(
    r"(?:^|[\s\u3000])"
    r"(?:[※＊*]\s*)?"
    r"(?:[-▲△]\s*(?:[¥\\]\s*)?|[¥\\]\s*(?:[-▲△]\s*)?)?"
    r"(?:\d{1,3}(?:,\d{3})+|\d{1,7})"
    r"-?(?:\s*円)?" + _SEG_TAX_MARKER_SEQ + r"\s*$"
    r"|(?:[-▲△]\s*)?[¥\\]\s*(?:[-▲△]\s*)?(?:\d{1,3}(?:,\d{3})+|\d{1,7})-?(?:\s*円)?"
    + _SEG_TAX_MARKER_SEQ
    + r"\s*$"
    r"|(?:[-▲△]\s*)?(?:\d{1,3}(?:,\d{3})+|\d{1,7})\s*円" + _SEG_TAX_MARKER_SEQ + r"\s*$"
)


def is_separator_line(text: str) -> bool:
    """Return True if the line consists purely of visual separator characters."""
    stripped = text.strip()
    return bool(stripped) and _SEPARATOR_RE.match(stripped) is not None


def _is_footer_start(text: str, *, has_prior_price: bool) -> bool:
    normed = text.translate(_SEG_FW_TRANS)
    if _STRONG_FOOTER_START_RE.search(normed):
        return True
    if not has_prior_price:
        return False
    if _TAX_TARGET_GENERIC_START_RE.search(normed):
        return True
    m_tax = _TAX_FOOTER_START_RE.match(normed)
    if m_tax is None:
        return False
    return _TAX_FOOTER_REST_OK_RE.match(m_tax.group("rest")) is not None


def _line_has_price(text: str) -> bool:
    stripped = text.strip()
    if not stripped or is_separator_line(stripped):
        return False
    normed = stripped.translate(_SEG_FW_TRANS)
    # Exclude pure dates/times and header metadata (e.g. "レジ 001", "登録番号 ...")
    if _TIME_END_RE.search(normed):
        return False
    if _HEADER_HINT_RE.search(normed) and (
        _STRICT_HEADER_META_RE.search(normed) or not _EXPLICIT_CURRENCY_PRICE_RE.search(normed)
    ):
        return False
    return _LINE_HAS_PRICE_RE.search(normed) is not None


def _vertical_overlap_ratio(a_y0: float, a_y1: float, b_y0: float, b_y1: float) -> float:
    a_h = max(0.0, a_y1 - a_y0)
    b_h = max(0.0, b_y1 - b_y0)
    min_h = min(a_h, b_h)
    if min_h <= 0.0:
        a_c = (a_y0 + a_y1) / 2.0
        b_c = (b_y0 + b_y1) / 2.0
        return 1.0 if abs(a_c - b_c) <= 2.0 else 0.0
    overlap = max(0.0, min(a_y1, b_y1) - max(a_y0, b_y0))
    return overlap / min_h


def _union_bbox(spans: Sequence[SourceSpan]) -> BBox:
    return (
        min(s.x0 for s in spans),
        min(s.y0 for s in spans),
        max(s.x1 for s in spans),
        max(s.y1 for s in spans),
    )


def group_spans_into_lines(
    spans: Sequence[SourceSpan],
    *,
    overlap_threshold: float = 0.4,
) -> list[GroupedLine]:
    """Group OCR spans on the same visual row by vertical overlap and sort left-to-right."""
    non_empty = [s for s in spans if s.text and s.text.strip()]
    if not non_empty:
        return []

    sorted_spans = sorted(non_empty, key=lambda s: (s.y_center, s.x0))

    # Each cluster stores (spans_list, avg_y0, avg_y1)
    clusters: list[tuple[list[SourceSpan], float, float]] = []

    for span in sorted_spans:
        best_idx: int | None = None
        best_ratio = 0.0
        for idx, (_, avg_y0, avg_y1) in enumerate(clusters):
            ratio = _vertical_overlap_ratio(avg_y0, avg_y1, span.y0, span.y1)
            if ratio >= overlap_threshold and ratio > best_ratio:
                best_ratio = ratio
                best_idx = idx

        if best_idx is not None:
            row_spans, _, _ = clusters[best_idx]
            row_spans.append(span)
            new_avg_y0 = sum(s.y0 for s in row_spans) / len(row_spans)
            new_avg_y1 = sum(s.y1 for s in row_spans) / len(row_spans)
            clusters[best_idx] = (row_spans, new_avg_y0, new_avg_y1)
        else:
            clusters.append(([span], span.y0, span.y1))

    # Sort clusters top-to-bottom by vertical center
    clusters.sort(key=lambda c: (c[1] + c[2]) / 2.0)

    lines: list[GroupedLine] = []
    for idx, (row_spans, _, _) in enumerate(clusters):
        ordered = tuple(sorted(row_spans, key=lambda s: s.x0))
        text = " ".join(s.text.strip() for s in ordered if s.text.strip())
        lines.append(
            GroupedLine(
                spans=ordered,
                text=text,
                bbox=_union_bbox(ordered),
                line_index=idx,
                region="items",
            )
        )
    return lines


def _tag_region(lines: Sequence[GroupedLine], region: RegionKind) -> tuple[GroupedLine, ...]:
    return tuple(
        GroupedLine(
            spans=line.spans,
            text=line.text,
            bbox=line.bbox,
            line_index=line.line_index,
            region=region,
        )
        for line in lines
    )


def segment_regions(
    spans: Sequence[SourceSpan],
    *,
    overlap_threshold: float = 0.4,
) -> SegmentedRegions:
    """Segment OCR spans into header, items, and footer regions."""
    lines = group_spans_into_lines(spans, overlap_threshold=overlap_threshold)
    if not lines:
        return SegmentedRegions()

    # 1. Locate footer start: first line matching footer keywords
    footer_start = len(lines)
    has_prior_price = False
    for idx, line in enumerate(lines):
        if _is_footer_start(line.text, has_prior_price=has_prior_price):
            footer_start = idx
            break
        if _line_has_price(line.text):
            has_prior_price = True

    # Include an immediately preceding separator line in the footer
    if (
        footer_start > 0
        and footer_start < len(lines)
        and is_separator_line(lines[footer_start - 1].text)
    ):
        footer_start -= 1

    # 2. Locate header end within lines[:footer_start]
    pre_footer = lines[:footer_start]

    # Find first line with a price in pre_footer
    first_price_idx = len(pre_footer)
    for idx, line in enumerate(pre_footer):
        if _line_has_price(line.text):
            first_price_idx = idx
            break

    # If there is a separator line before the first price line, header ends right after it
    last_pre_item_sep = -1
    for idx in range(first_price_idx):
        if is_separator_line(pre_footer[idx].text):
            last_pre_item_sep = idx

    if last_pre_item_sep >= 0:
        header_end = last_pre_item_sep + 1
    else:
        header_end = 0
        for idx in range(first_price_idx):
            normed = pre_footer[idx].text.translate(_SEG_FW_TRANS)
            if _HEADER_HINT_RE.search(normed):
                header_end = idx + 1
                continue
            # If the very next line has a price, this non-header line may be a 2-line wrapped item name
            if idx + 1 == first_price_idx and first_price_idx < len(pre_footer):
                break
            header_end = idx + 1

    header_lines = _tag_region(lines[:header_end], "header")
    item_lines = _tag_region(lines[header_end:footer_start], "items")
    footer_lines = _tag_region(lines[footer_start:], "footer")

    return SegmentedRegions(
        header=header_lines,
        items=item_lines,
        footer=footer_lines,
    )
