from __future__ import annotations

import time
import unittest

from jp_receipt_items import (
    Discount,
    LineItem,
    SourceSpan,
    TaxInfo,
    TotalsInfo,
    clean_item_name,
    parse_receipt_items,
    verify_receipt,
)


def _row(y: float, left: str, right: str | None = None, *, h: float = 18.0) -> list[SourceSpan]:
    spans: list[SourceSpan] = []
    if left:
        spans.append(SourceSpan(text=left, bbox=(10.0, y, 180.0, y + h)))
    if right:
        spans.append(SourceSpan(text=right, bbox=(220.0, y, 310.0, y + h)))
    return spans


class TestP1P2Hardening(unittest.TestCase):
    def test_ac1_redos_50ms_budget(self) -> None:
        evil_lines = [
            "商品A" + (" " * 2000) + "ABC",
            (" " * 2000) + "¥100",
            "¥" + (" " * 2000) + "ABC",
            "100" + (" " * 2000) + "ABC",
            "@120 " + (" " * 2000) + "ABC",
        ]
        for evil in evil_lines:
            t0 = time.perf_counter()
            res = parse_receipt_items([*_row(10, evil), *_row(32, "合計", "¥0")])
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.05, f"Exceeded 50ms budget for line prefix {evil[:20]!r}")
            self.assertIsNotNone(res)

    def test_ac2_misclassification_and_header_fixes(self) -> None:
        # First-line item containing (外税) must stay in items, not trigger footer
        spans_first_tax_item = [
            *_row(10, "商品A (外税)", "¥500"),
            *_row(32, "(外税) 商品B", "¥200"),
            *_row(54, "合計", "¥700"),
        ]
        res1 = parse_receipt_items(spans_first_tax_item)
        self.assertEqual([i.name for i in res1.items], ["商品A", "商品B"])
        self.assertEqual([i.amount for i in res1.items], [500, 200])
        self.assertEqual(res1.verification.status, "ok")

        # Comprehensive AC2 + label variants + positive clearance item + header hint item names
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "レジ 001"),
            *_row(54, "登録番号 " + "T" + "1234567890123"),
            *_row(76, "商品A (外税)", "¥500"),
            *_row(98, "ICE COFFEE", "¥300"),
            *_row(120, "OFFICE ノート", "¥200"),
            *_row(142, "見切り品 おにぎり", "¥100"),
            *_row(164, "タイムセール パン", "¥150"),
            *_row(186, "レジ袋", "¥5"),
            *_row(208, "カフェラテ", "¥300"),
            *_row(230, "高級和牛", "1200"),
            *_row(252, "小 計", "¥2,755"),
            *_row(274, "小計値引", "-50"),
            *_row(296, "合計値引", "-55"),
            *_row(318, "合 計", "¥2,650"),
            *_row(340, "合計 3点"),
            *_row(362, "おあずかり", "¥3,000"),
            *_row(384, "おつり", "¥350"),
        ]
        res2 = parse_receipt_items(spans)
        self.assertEqual(len(res2.items), 8)
        self.assertEqual(res2.items[0].name, "商品A")
        self.assertEqual(res2.items[1].name, "ICE COFFEE")
        self.assertEqual(res2.items[3].name, "見切り品 おにぎり")
        self.assertEqual(res2.items[3].amount, 100)
        self.assertEqual(res2.items[4].name, "タイムセール パン")
        self.assertEqual(res2.items[5].name, "レジ袋")
        self.assertEqual(res2.items[6].name, "カフェラテ")
        self.assertEqual(res2.items[7].amount, 1200)
        self.assertEqual(res2.totals.printed_subtotal, 2755)
        self.assertEqual(res2.totals.printed_total, 2650)
        self.assertEqual(sum(d.amount for d in res2.receipt_discounts), -105)
        self.assertEqual(res2.verification.status, "ok")
        self.assertEqual(res2.verification.diff, 0)

        # Additional grand total labels
        for label in ("税込合計", "総合計", "お買上げ合計", "お会計"):
            res_lbl = parse_receipt_items([*_row(10, "商品A", "¥500"), *_row(32, label, "¥500")])
            self.assertEqual(res_lbl.totals.printed_total, 500, f"Failed for label {label}")
            self.assertEqual(res_lbl.verification.status, "ok")

    def test_ac3_tax_invoice_and_payment_lines(self) -> None:
        # External tax with inline 8% target+tax and footnote that must not overwrite tax_8_target
        spans_ext = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "商品A※", "¥500"),
            *_row(76, "--------"),
            *_row(98, "8%対象 ¥500 消費税 ¥40"),
            *_row(120, "※印は軽減税率対象(8%)です"),
            *_row(142, "外税対象", "¥500"),
            *_row(164, "合計", "¥540"),
        ]
        res_ext = parse_receipt_items(spans_ext)
        self.assertEqual(res_ext.totals.tax.tax_8_target, 500)
        self.assertEqual(res_ext.totals.tax.tax_8_amount, 40)
        self.assertEqual(res_ext.totals.tax.external_tax, 40)
        self.assertEqual(res_ext.verification.status, "ok")

        # Internal tax + post-total tax / payment / discount-summary lines must not double-count
        spans_int = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "おにぎり鮭※", "¥150"),
            *_row(76, "値引", "-30"),
            *_row(98, "商品A", "¥200"),
            *_row(120, "--------"),
            *_row(142, "値引計", "-30"),
            *_row(164, "合計", "¥320"),
            *_row(186, "(内消費税8% ¥28)"),
            *_row(208, "(消費税等 ¥28)"),
            *_row(230, "消費税等", "¥28"),
            *_row(252, "ポイント利用", "¥100"),
            *_row(274, "電子マネー", "-220"),
        ]
        res_int = parse_receipt_items(spans_int)
        self.assertEqual(res_int.totals.tax.external_tax, 0)
        self.assertEqual(res_int.totals.tax.tax_8_amount, 28)
        self.assertEqual(res_int.receipt_discounts, ())
        self.assertEqual(res_int.verification.status, "ok")
        self.assertEqual(res_int.verification.diff, 0)

    def test_ac4_inline_quantity_and_package_spec(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "お茶500ml ×2", "¥300"),
            *_row(76, "おにぎり鮭 2個", "¥260"),
            *_row(98, "おにぎり梅 2個 ※", "¥240"),
            *_row(120, "ヨーグルト 75g×3個", "¥150"),
            *_row(142, "--------"),
            *_row(164, "合計", "¥950"),
        ]
        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 4)
        self.assertEqual(res.items[0].name, "お茶500ml")
        self.assertEqual(res.items[0].quantity, 2)
        self.assertEqual(res.items[1].name, "おにぎり鮭")
        self.assertEqual(res.items[1].quantity, 2)
        self.assertEqual(res.items[2].name, "おにぎり梅")
        self.assertEqual(res.items[2].quantity, 2)
        self.assertTrue(res.items[2].is_reduced_tax)
        self.assertEqual(res.items[3].name, "ヨーグルト 75g×3個")
        self.assertEqual(res.items[3].quantity, 1)
        self.assertFalse(res.items[3].is_reduced_tax)
        self.assertEqual(res.verification.status, "ok")

    def test_ac5_alcohol_and_fullwidth_normalization(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "チューハイ 8%", "¥180"),
            *_row(76, "チューハイ　８％", "¥180"),
            *_row(98, "16 茶", "¥150"),
            *_row(120, "ＩＣＥ　ＣＯＦＦＥＥ　［軽］　８％", "¥300"),
            *_row(142, "--------"),
            *_row(164, "合計", "¥810"),
        ]
        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 4)

        self.assertEqual(res.items[0].name, "チューハイ 8%")
        self.assertFalse(res.items[0].is_reduced_tax)
        self.assertIsNone(res.items[0].tax_rate)

        self.assertEqual(res.items[1].name, "チューハイ 8%")
        self.assertFalse(res.items[1].is_reduced_tax)

        self.assertEqual(res.items[2].name, "16 茶")

        self.assertEqual(res.items[3].name, "ICE COFFEE")
        self.assertTrue(res.items[3].is_reduced_tax)
        self.assertEqual(res.items[3].tax_rate, 8)
        self.assertIn("normalize_fullwidth", {e.reason for e in res.items[3].edits})
        self.assertEqual(res.verification.status, "ok")

        cleaned = clean_item_name("商品Ａ　＊")
        self.assertEqual(cleaned.cleaned_name, "商品A")
        self.assertTrue(cleaned.is_reduced_tax)

    def test_p1_price_and_tax_suffix_formats(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "商品A", "※150"),
            *_row(76, "商品B", "\\150"),
            *_row(98, "商品C", "¥150[軽]"),
            *_row(120, "商品D", "¥150(軽減)"),
            *_row(142, "商品E", "¥150(※)"),
            *_row(164, "商品F", "¥150込"),
            *_row(186, "商品G", "¥150抜"),
            *_row(208, "商品H", "¥150非"),
            *_row(230, "値引", "¥-50"),
            *_row(252, "割引", "¥▲30"),
            *_row(274, "割引", "50-"),
            *_row(296, "値引", "¥50-"),
            *_row(318, "--------"),
            *_row(340, "合計", "¥1,020"),
        ]
        res = parse_receipt_items(spans)
        self.assertEqual(len(res.items), 8)
        self.assertTrue(res.items[0].is_reduced_tax)  # ※150
        self.assertTrue(res.items[2].is_reduced_tax)  # [軽]
        self.assertTrue(res.items[3].is_reduced_tax)  # (軽減)
        self.assertTrue(res.items[4].is_reduced_tax)  # (※)
        self.assertEqual([d.amount for d in res.items[7].discounts], [-50, -30, -50, -50])
        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_p2_verify_subtotal_diff_unit_price_tax_and_separators(self) -> None:
        # 1. printed_total is None and printed_subtotal == computed_items_sum (pre-discount subtotal)
        items = (LineItem(name="商品A", raw_name="商品A", amount=500),)
        discounts = (
            Discount(label="クーポン", amount=-100, scope="receipt", raw_text="クーポン -100"),
        )
        vr = verify_receipt(
            items=items,
            receipt_discounts=discounts,
            totals=TotalsInfo(printed_subtotal=500, printed_total=None),
        )
        self.assertEqual(vr.diff, 0)
        self.assertEqual(vr.status, "ambiguous")
        self.assertFalse(any(d.code == "subtotal_mismatch" for d in vr.diagnostics))

        # 2. unit_price * quantity != amount diagnostic
        bad_unit_spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "────────"),
            *_row(54, "お茶 @120 × 2", "¥300"),
            *_row(76, "━━━━━━━━"),
            *_row(98, "――――――――"),
            *_row(120, "合計", "¥300"),
        ]
        res_u = parse_receipt_items(bad_unit_spans)
        self.assertEqual(res_u.unclaimed_lines, ())
        self.assertTrue(
            any(d.code == "unit_price_mismatch" for d in res_u.verification.diagnostics)
        )
        self.assertEqual(res_u.verification.status, "ok")

        res_u_strict = parse_receipt_items(bad_unit_spans, strict_checks=True)
        self.assertEqual(res_u_strict.verification.status, "ambiguous")

        # 3. TaxInfo consistency diagnostics
        vr_tax = verify_receipt(
            items=items,
            receipt_discounts=(),
            totals=TotalsInfo(
                printed_total=550,
                tax=TaxInfo(
                    external_tax=50,
                    tax_8_target=500,
                    tax_8_amount=20,
                    tax_10_amount=20,
                    mode="external",
                ),
            ),
            strict_checks=True,
        )
        codes = {d.code for d in vr_tax.diagnostics}
        self.assertIn("tax_sum_mismatch", codes)
        self.assertIn("tax_calculation_mismatch", codes)
        self.assertEqual(vr_tax.status, "ambiguous")


if __name__ == "__main__":
    unittest.main()
