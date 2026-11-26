from __future__ import annotations

import unittest

from jp_receipt_items import (
    SourceSpan,
    clean_item_name,
    parse_receipt_items,
    segment_regions,
)


def _row(
    y: float,
    left: str,
    right: str | None = None,
    *,
    mid: str | None = None,
    h: float = 18.0,
) -> list[SourceSpan]:
    """Helper to construct synthetic OCR spans for a single receipt row."""
    spans: list[SourceSpan] = []
    if left:
        spans.append(SourceSpan(text=left, bbox=(10.0, y, 160.0, y + h)))
    if mid:
        spans.append(SourceSpan(text=mid, bbox=(165.0, y, 235.0, y + h)))
    if right:
        spans.append(SourceSpan(text=right, bbox=(240.0, y, 310.0, y + h)))
    return spans


class TestReceiptItems(unittest.TestCase):
    def test_standard_items_and_exact_total(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "2026/01/15 12:30"),
            *_row(54, "----------------"),
            *_row(76, "お茶500ml", "¥150"),
            *_row(98, "おにぎり鮭", "¥130"),
            *_row(120, "商品A", "¥220"),
            *_row(142, "----------------"),
            *_row(164, "小計", "¥500"),
            *_row(186, "合計", "¥500"),
            *_row(208, "お預り", "¥1,000"),
            *_row(230, "お釣り", "¥500"),
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 3)
        self.assertEqual([i.name for i in res.items], ["お茶500ml", "おにぎり鮭", "商品A"])
        self.assertEqual([i.amount for i in res.items], [150, 130, 220])
        self.assertEqual(res.totals.printed_subtotal, 500)
        self.assertEqual(res.totals.printed_total, 500)
        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)
        self.assertEqual(res.unclaimed_lines, ())

    def test_item_and_receipt_discounts(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "========"),
            *_row(54, "おにぎり鮭", "¥150"),
            *_row(76, "20%引", "▲30"),
            *_row(98, "お茶500ml", "¥160"),
            *_row(120, "値引", "-20"),
            *_row(142, "商品B", "¥300"),
            *_row(164, "割引", "△50"),
            *_row(186, "クーポン", "-100"),
            *_row(208, "========"),
            *_row(230, "小計", "¥410"),
            *_row(252, "合計", "¥410"),
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 3)
        # Item-level discounts attached to each item
        self.assertEqual(len(res.items[0].discounts), 1)
        self.assertEqual(res.items[0].discounts[0].scope, "item")
        self.assertEqual(res.items[0].discounts[0].amount, -30)
        self.assertEqual(res.items[0].discounts[0].percent, 20)
        self.assertEqual(res.items[0].net_amount, 120)

        self.assertEqual(res.items[1].discounts[0].amount, -20)
        self.assertEqual(res.items[1].net_amount, 140)

        self.assertEqual(res.items[2].discounts[0].amount, -50)
        self.assertEqual(res.items[2].net_amount, 250)

        # Receipt-level coupon
        self.assertEqual(len(res.receipt_discounts), 1)
        self.assertEqual(res.receipt_discounts[0].scope, "receipt")
        self.assertEqual(res.receipt_discounts[0].amount, -100)

        # 120 + 140 + 250 - 100 = 410
        self.assertEqual(res.verification.computed_items_sum, 510)
        self.assertEqual(res.verification.computed_receipt_discounts, -100)
        self.assertEqual(res.verification.computed_total, 410)
        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_external_tax(self) -> None:
        spans = [
            *_row(10, "サンプルストア"),
            *_row(32, "--------"),
            *_row(54, "商品A", "¥500"),
            *_row(76, "お茶500ml※", "¥200"),
            *_row(98, "--------"),
            *_row(120, "小計", "¥700"),
            *_row(142, "外税10%", "¥50"),
            *_row(164, "外税8%", "¥16"),
            *_row(186, "合計", "¥766"),
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(res.totals.tax.mode, "external")
        self.assertEqual(res.totals.tax.external_tax, 66)
        self.assertEqual(res.totals.tax.tax_10_amount, 50)
        self.assertEqual(res.totals.tax.tax_8_amount, 16)
        self.assertEqual(res.verification.computed_external_tax, 66)
        self.assertEqual(res.verification.computed_total, 766)
        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_internal_tax_not_double_counted(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "おにぎり鮭", "¥108※"),
            *_row(76, "商品A", "¥220"),
            *_row(98, "--------"),
            *_row(120, "合計", "¥328"),
            *_row(142, "(内消費税", "¥28)"),
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(res.totals.tax.mode, "internal")
        self.assertEqual(res.totals.tax.internal_tax, 28)
        self.assertEqual(res.totals.tax.external_tax, 0)
        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_unit_price_and_quantity_lines(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            # Pattern A: item with price, followed by @unit × qty sub-line
            *_row(54, "お茶500ml", "¥240"),
            *_row(76, "@120 × 2"),
            # Pattern B: name-only line, followed by unit円×qty + line total
            *_row(98, "おにぎり鮭"),
            *_row(120, "130円×3", "¥390"),
            # Pattern C: item with price, followed by standalone qty line
            *_row(142, "商品A", "¥200"),
            *_row(164, "2個"),
            # Pattern D: inline unit × qty on same row
            *_row(186, "商品B", "¥300", mid="@150×2"),
            *_row(208, "--------"),
            *_row(230, "合計", "¥1,130"),
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 4)

        self.assertEqual(res.items[0].name, "お茶500ml")
        self.assertEqual(res.items[0].unit_price, 120)
        self.assertEqual(res.items[0].quantity, 2)
        self.assertEqual(res.items[0].amount, 240)

        self.assertEqual(res.items[1].name, "おにぎり鮭")
        self.assertEqual(res.items[1].unit_price, 130)
        self.assertEqual(res.items[1].quantity, 3)
        self.assertEqual(res.items[1].amount, 390)

        self.assertEqual(res.items[2].name, "商品A")
        self.assertEqual(res.items[2].quantity, 2)
        self.assertIsNone(res.items[2].unit_price)
        self.assertEqual(res.items[2].amount, 200)

        self.assertEqual(res.items[3].name, "商品B")
        self.assertEqual(res.items[3].unit_price, 150)
        self.assertEqual(res.items[3].quantity, 2)
        self.assertEqual(res.items[3].amount, 300)

        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_two_line_wrapped_item_names(self) -> None:
        spans = [
            *_row(10, "サンプルベーカリー"),
            *_row(32, "--------"),
            # Continuation line has second half of name + price
            *_row(54, "特選バター使用"),
            *_row(76, "クロワッサン", "¥280※"),
            # Continuation line has price only
            *_row(98, "季節限定フルーツサンド"),
            *_row(120, "", "¥420※"),
            *_row(142, "--------"),
            *_row(164, "合計", "¥700"),
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 2)
        self.assertEqual(res.items[0].name, "特選バター使用 クロワッサン")
        self.assertEqual(res.items[0].amount, 280)
        self.assertTrue(res.items[0].is_reduced_tax)
        self.assertEqual(res.items[0].tax_rate, 8)
        self.assertEqual(len(res.items[0].source_spans), 3)

        self.assertEqual(res.items[1].name, "季節限定フルーツサンド")
        self.assertEqual(res.items[1].amount, 420)
        self.assertEqual(res.verification.status, "ok")

    def test_reduced_tax_jan_and_dept_code_cleaning_audit_trail(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "012 4901234567890 お茶500ml ※", "¥150"),
            *_row(76, "[005] 49123456 おにぎり鮭 (軽)", "¥130"),
            *_row(98, "部門03 商品C 10%", "¥300"),
            *_row(120, "--------"),
            *_row(142, "合計", "¥580"),
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 3)

        item0 = res.items[0]
        self.assertEqual(item0.name, "お茶500ml")
        self.assertTrue(item0.is_reduced_tax)
        self.assertEqual(item0.tax_rate, 8)
        reasons0 = {e.reason for e in item0.edits}
        self.assertIn("remove_jan_code", reasons0)
        self.assertIn("remove_dept_code", reasons0)
        self.assertIn("remove_tax_marker", reasons0)

        item1 = res.items[1]
        self.assertEqual(item1.name, "おにぎり鮭")
        self.assertTrue(item1.is_reduced_tax)
        self.assertEqual(item1.tax_rate, 8)
        reasons1 = {e.reason for e in item1.edits}
        self.assertIn("remove_jan_code", reasons1)
        self.assertIn("remove_dept_code", reasons1)
        self.assertIn("remove_tax_marker", reasons1)

        item2 = res.items[2]
        self.assertEqual(item2.name, "商品C")
        self.assertFalse(item2.is_reduced_tax)
        self.assertEqual(item2.tax_rate, 10)
        self.assertIn("remove_dept_code", {e.reason for e in item2.edits})
        self.assertIn("remove_tax_marker", {e.reason for e in item2.edits})

        self.assertEqual(res.verification.status, "ok")

    def test_mismatch_does_not_fudge_total(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "お茶500ml", "¥150"),
            *_row(76, "おにぎり鮭", "¥130"),
            *_row(98, "--------"),
            *_row(120, "合計", "¥400"),  # Printed total is 120 higher than parsed items
        ]

        res = parse_receipt_items(spans)
        self.assertEqual(res.verification.status, "mismatch")
        self.assertEqual(res.verification.computed_total, 280)
        self.assertEqual(res.verification.printed_total, 400)
        self.assertEqual(res.verification.diff, -120)
        self.assertTrue(
            any(d.code == "total_mismatch" for d in res.verification.diagnostics)
        )

    def test_ambiguous_missing_total_and_unclaimed_lines(self) -> None:
        # Case 1: Missing printed total
        spans_no_total = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "お茶500ml", "¥150"),
            *_row(76, "おにぎり鮭", "¥130"),
        ]
        res1 = parse_receipt_items(spans_no_total)
        self.assertEqual(res1.verification.status, "ambiguous")
        self.assertIsNone(res1.verification.diff)
        self.assertTrue(
            any(d.code == "missing_printed_total" for d in res1.verification.diagnostics)
        )

        # Case 2: Unclaimed orphan line in items region even when total matches
        spans_unclaimed = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "お茶500ml", "¥150"),
            *_row(76, "謎のメモ行"),
            *_row(98, "--------"),
            *_row(120, "合計", "¥150"),
        ]
        res2 = parse_receipt_items(spans_unclaimed)
        self.assertEqual(res2.verification.status, "ambiguous")
        self.assertEqual(res2.verification.diff, 0)
        self.assertEqual(len(res2.unclaimed_lines), 1)
        self.assertEqual(res2.unclaimed_lines[0].text, "謎のメモ行")
        self.assertTrue(
            any(d.code == "unclaimed_lines" for d in res2.verification.diagnostics)
        )

    def test_cleaner_anomalies_unclosed_paren_empty_and_garbled(self) -> None:
        res_paren = clean_item_name("特選弁当（大盛")
        self.assertIn("unclosed_paren", res_paren.anomalies)
        self.assertEqual(res_paren.cleaned_name, "特選弁当（大盛")

        res_empty = clean_item_name("4901234567890 ※")
        self.assertIn("empty_after_clean", res_empty.anomalies)
        self.assertEqual(res_empty.cleaned_name, "")

        res_garbled = clean_item_name("商品\ufffdA")
        self.assertIn("garbled_chars", res_garbled.anomalies)

    def test_region_segmentation_sorts_out_of_order_spans(self) -> None:
        # Spans intentionally shuffled in input order
        spans = [
            SourceSpan("¥150", (240.0, 50.0, 300.0, 68.0)),
            SourceSpan("合計", (10.0, 90.0, 80.0, 108.0)),
            SourceSpan("お茶500ml", (10.0, 52.0, 140.0, 70.0)),
            SourceSpan("サンプルマート", (10.0, 10.0, 150.0, 28.0)),
            SourceSpan("¥150", (240.0, 90.0, 300.0, 108.0)),
        ]
        regions = segment_regions(spans)
        self.assertEqual(len(regions.header), 1)
        self.assertEqual(regions.header[0].text, "サンプルマート")
        self.assertEqual(len(regions.items), 1)
        self.assertEqual(regions.items[0].text, "お茶500ml ¥150")
        self.assertEqual(len(regions.footer), 1)
        self.assertEqual(regions.footer[0].text, "合計 ¥150")

    def test_p0_redos_long_whitespace_completes_quickly(self) -> None:
        import time

        evil = "商品A" + (" " * 2000) + "ABC"
        t0 = time.perf_counter()
        res = parse_receipt_items([*_row(10, evil), *_row(32, "合計", "¥0")])
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.5)
        self.assertIsNotNone(res)

    def test_p1_real_world_japanese_receipt_edge_cases(self) -> None:
        spans = [
            *_row(10, "サンプルストア"),
            *_row(32, "レジ 001"),
            *_row(54, "登録番号 " + "T" + "0" * 13),
            *_row(76, "────────────────"),
            *_row(98, "ICE COFFEE (外税)", "¥300"),
            *_row(120, "高級和牛", "1200"),
            *_row(142, "16 茶 ×2", "\\300[軽]"),
            *_row(164, "チューハイ 8%", "¥150"),
            *_row(186, "値引", "¥-50"),
            *_row(208, "割引", "50-"),
            *_row(230, "────────────────"),
            *_row(252, "小計", "¥1,850"),
            *_row(274, "小計値引", "-100"),
            *_row(296, "外税対象", "¥500"),
            *_row(318, "税込合計", "¥1,750"),
            *_row(340, "(内消費税8% ¥28)"),
            *_row(362, "(消費税等 ¥150)"),
            *_row(384, "ポイント利用", "¥100"),
            *_row(406, "おつり", "¥0"),
        ]
        res = parse_receipt_items(spans)
        names = [i.name for i in res.items]
        self.assertEqual(names, ["ICE COFFEE", "高級和牛", "16 茶", "チューハイ 8%"])
        self.assertEqual(res.items[0].amount, 300)
        self.assertEqual(res.items[1].amount, 1200)
        self.assertEqual(res.items[2].quantity, 2)
        self.assertTrue(res.items[2].is_reduced_tax)
        self.assertEqual(res.totals.printed_subtotal, 1850)
        self.assertEqual(res.totals.printed_total, 1750)
        self.assertEqual(res.totals.tax.external_tax, 0)
        self.assertEqual(res.totals.tax.tax_8_amount, 28)
        self.assertEqual(len(res.receipt_discounts), 1)
        self.assertEqual(res.receipt_discounts[0].amount, -100)
        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_p1_inline_tax_target_and_spaced_total(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "お茶", "¥500"),
            *_row(76, "--------"),
            *_row(98, "8%対象 ¥500 消費税 ¥40"),
            *_row(120, "合 計", "¥540"),
        ]
        res = parse_receipt_items(spans)
        self.assertEqual(res.totals.tax.tax_8_target, 500)
        self.assertEqual(res.totals.tax.tax_8_amount, 40)
        self.assertEqual(res.totals.tax.external_tax, 40)
        self.assertEqual(res.totals.printed_total, 540)
        self.assertEqual(res.verification.status, "ok")


if __name__ == "__main__":
    unittest.main()
