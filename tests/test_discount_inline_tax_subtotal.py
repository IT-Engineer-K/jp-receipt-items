from __future__ import annotations

import unittest

from jp_receipt_items import (
    Discount,
    LineItem,
    SourceSpan,
    TotalsInfo,
    parse_receipt_items,
    strip_leading_management_code,
    verify_receipt,
)


def _row(y: float, left: str, right: str | None = None, *, h: float = 18.0) -> list[SourceSpan]:
    spans: list[SourceSpan] = []
    if left:
        spans.append(SourceSpan(text=left, bbox=(10.0, y, 180.0, y + h)))
    if right:
        spans.append(SourceSpan(text=right, bbox=(220.0, y, 310.0, y + h)))
    return spans


class TestDiscountInlineTaxAndSubtotal(unittest.TestCase):
    def test_discount_leading_management_codes_stripped_and_unsigned_caught(self) -> None:
        cleaned, edits = strip_leading_management_code("001 値引")
        self.assertEqual(cleaned, "値引")
        self.assertTrue(any(e.reason == "remove_dept_code" for e in edits))

        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "商品A", "¥300"),
            *_row(76, "001 値引", "-50"),
            *_row(98, "商品B", "¥200"),
            *_row(120, "001 値引", "50"),
            *_row(142, "[12] クーポン", "-100"),
            *_row(164, "16 茶", "¥150"),
            *_row(186, "--------"),
            *_row(208, "合計", "¥450"),
        ]
        res = parse_receipt_items(spans)
        self.assertEqual([i.name for i in res.items], ["商品A", "商品B", "16 茶"])
        self.assertEqual(res.items[0].discounts[0].label, "値引")
        self.assertEqual(res.items[0].discounts[0].amount, -50)
        self.assertEqual(res.items[0].discounts[0].raw_text, "001 値引 -50")
        self.assertTrue(
            any(e.reason == "remove_dept_code" for e in res.items[0].discounts[0].edits)
        )

        # Unsigned "001 値引 50" must be classified as Discount, not LineItem
        self.assertEqual(len(res.items[1].discounts), 1)
        self.assertEqual(res.items[1].discounts[0].label, "値引")
        self.assertEqual(res.items[1].discounts[0].amount, -50)

        # "[12] クーポン -100" strips "[12] " from label
        self.assertEqual(len(res.receipt_discounts), 1)
        self.assertEqual(res.receipt_discounts[0].label, "クーポン")
        self.assertEqual(res.receipt_discounts[0].amount, -100)
        self.assertEqual(res.receipt_discounts[0].raw_text, "[12] クーポン -100")

        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_fullwidth_bracket_management_code_discount_regression(self) -> None:
        cleaned, edits = strip_leading_management_code("［１２］\u3000値引")
        self.assertEqual(cleaned, "値引")
        self.assertTrue(any(e.reason == "remove_dept_code" for e in edits))

        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "商品A", "¥300"),
            *_row(76, "［１２］\u3000値引", "50"),
            *_row(98, "［１２］\u3000クーポン", "-100"),
            *_row(120, "--------"),
            *_row(142, "合計", "¥150"),
        ]
        res = parse_receipt_items(spans)
        self.assertEqual([i.name for i in res.items], ["商品A"])
        self.assertEqual(len(res.items[0].discounts), 1)
        self.assertEqual(res.items[0].discounts[0].label, "値引")
        self.assertEqual(res.items[0].discounts[0].amount, -50)
        self.assertEqual(res.items[0].discounts[0].raw_text, "［１２］\u3000値引 50")
        self.assertTrue(
            any(e.reason == "remove_dept_code" for e in res.items[0].discounts[0].edits)
        )

        self.assertEqual(len(res.receipt_discounts), 1)
        self.assertEqual(res.receipt_discounts[0].label, "クーポン")
        self.assertEqual(res.receipt_discounts[0].amount, -100)
        self.assertEqual(res.receipt_discounts[0].raw_text, "［１２］\u3000クーポン -100")

        self.assertEqual(res.verification.status, "ok")
        self.assertEqual(res.verification.diff, 0)

    def test_discount_additional_code_prefixes_and_two_digit_guard(self) -> None:
        spans = [
            *_row(10, "サンプルマート"),
            *_row(32, "--------"),
            *_row(54, "商品A", "¥500"),
            *_row(76, "部門02 割引", "30"),
            *_row(98, "D01 20%引", "-40"),
            *_row(120, "*12 値引", "-20"),
            *_row(142, "12 値引", "10"),
            *_row(164, "16 茶", "¥150"),
            *_row(186, "--------"),
            *_row(208, "001 小計値引", "-50"),
            *_row(230, "合計", "¥500"),
        ]
        res = parse_receipt_items(spans)
        self.assertEqual([i.name for i in res.items], ["商品A", "16 茶"])
        self.assertEqual(
            [d.label for d in res.items[0].discounts], ["割引", "20%引", "値引", "値引"]
        )
        self.assertEqual([d.amount for d in res.items[0].discounts], [-30, -40, -20, -10])
        self.assertEqual(res.items[0].discounts[1].percent, 20)
        self.assertEqual(res.items[1].amount, 150)
        self.assertEqual(len(res.receipt_discounts), 1)
        self.assertEqual(res.receipt_discounts[0].label, "小計値引")
        self.assertEqual(res.receipt_discounts[0].amount, -50)
        self.assertEqual(res.verification.status, "ok")

    def test_inline_external_tax_variants(self) -> None:
        # 1. "外税対象 ¥500 消費税 ¥50"
        res1 = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥500"),
                *_row(54, "外税対象 ¥500 消費税 ¥50"),
                *_row(76, "合計", "¥550"),
            ]
        )
        self.assertEqual(res1.totals.tax.external_tax, 50)
        self.assertEqual(res1.totals.tax.mode, "external")
        self.assertEqual(res1.verification.status, "ok")

        # 2. "外税対象 500 外税 50" (no currency symbol)
        res2 = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥500"),
                *_row(54, "外税対象 500 外税 50"),
                *_row(76, "合計", "¥550"),
            ]
        )
        self.assertEqual(res2.totals.tax.external_tax, 50)
        self.assertEqual(res2.verification.status, "ok")

        # 3. "外税対象 ¥500 消費税 ¥50" placed after 合計 must still count as external tax
        res3 = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥500"),
                *_row(54, "合計", "¥550"),
                *_row(76, "外税対象 ¥500 消費税 ¥50"),
            ]
        )
        self.assertEqual(res3.totals.tax.external_tax, 50)
        self.assertEqual(res3.totals.tax.internal_tax, 0)
        self.assertEqual(res3.verification.status, "ok")

        # 4. "外税(8%) ¥40" and "8%外税 ¥40" (including as first footer line)
        for tax_line in ("外税(8%) ¥40", "8%外税 ¥40", "外税 8% ¥40", "外税(8%) 40"):
            res_rate = parse_receipt_items(
                [
                    *_row(10, "サンプルマート"),
                    *_row(32, "商品A※", "¥500"),
                    *_row(54, tax_line),
                    *_row(76, "合計", "¥540"),
                ]
            )
            self.assertEqual(res_rate.totals.tax.external_tax, 40, f"Failed for {tax_line}")
            self.assertEqual(res_rate.totals.tax.tax_8_amount, 40, f"Failed for {tax_line}")
            self.assertEqual(res_rate.verification.status, "ok", f"Failed for {tax_line}")

        # 5. "小計 ¥500 外税 ¥50" and "小計 ¥500 外税(8%) ¥40"
        res_sub1 = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥500"),
                *_row(54, "小計 ¥500 外税 ¥50"),
                *_row(76, "合計", "¥550"),
            ]
        )
        self.assertEqual(res_sub1.totals.printed_subtotal, 500)
        self.assertEqual(res_sub1.totals.tax.external_tax, 50)
        self.assertEqual(res_sub1.verification.status, "ok")

        res_sub2 = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A※", "¥500"),
                *_row(54, "小計 ¥500 外税(8%) ¥40"),
                *_row(76, "合計", "¥540"),
            ]
        )
        self.assertEqual(res_sub2.totals.printed_subtotal, 500)
        self.assertEqual(res_sub2.totals.tax.external_tax, 40)
        self.assertEqual(res_sub2.totals.tax.tax_8_amount, 40)
        self.assertEqual(res_sub2.verification.status, "ok")

        # 6. Grand total with parenthesized internal tax
        res_tot = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥550"),
                *_row(54, "合計 ¥550 (内消費税 ¥50)"),
            ]
        )
        self.assertEqual(res_tot.totals.printed_total, 550)
        self.assertEqual(res_tot.totals.tax.internal_tax, 50)
        self.assertEqual(res_tot.totals.tax.external_tax, 0)
        self.assertEqual(res_tot.verification.status, "ok")

    def test_pre_discount_subtotal_and_match_kinds(self) -> None:
        # 1. "値引前小計 ¥1,000" / "小計値引 -100" / "合計 ¥900" (strict_checks=True has 0 diagnostics)
        res_pre = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥600"),
                *_row(54, "商品B", "¥400"),
                *_row(76, "値引前小計", "¥1,000"),
                *_row(98, "小計値引", "-100"),
                *_row(120, "合計", "¥900"),
            ],
            strict_checks=True,
        )
        self.assertEqual(res_pre.totals.pre_discount_subtotal, 1000)
        self.assertEqual(res_pre.totals.printed_subtotal, 1000)
        self.assertEqual(res_pre.totals.printed_total, 900)
        self.assertEqual(res_pre.verification.subtotal_match_kind, "pre_discount")
        self.assertEqual(res_pre.verification.status, "ok")
        self.assertEqual(res_pre.verification.diagnostics, ())

        # 2. "値引前合計 ¥1,000" must not overwrite printed_total
        res_pre_tot = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥1,000"),
                *_row(54, "値引前合計", "¥1,000"),
                *_row(76, "小計値引", "-100"),
                *_row(98, "合計", "¥900"),
            ]
        )
        self.assertEqual(res_pre_tot.totals.pre_discount_subtotal, 1000)
        self.assertEqual(res_pre_tot.totals.printed_total, 900)
        self.assertEqual(res_pre_tot.verification.subtotal_match_kind, "pre_discount")
        self.assertEqual(res_pre_tot.verification.status, "ok")

        # 3. Both pre-discount and post-discount subtotals printed
        res_both = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥1,000"),
                *_row(54, "割引前小計", "¥1,000"),
                *_row(76, "小計値引", "-100"),
                *_row(98, "値引後小計", "¥900"),
                *_row(120, "合計", "¥900"),
            ]
        )
        self.assertEqual(res_both.totals.pre_discount_subtotal, 1000)
        self.assertEqual(res_both.totals.printed_subtotal, 900)
        self.assertEqual(res_both.verification.subtotal_match_kind, "exact_both")
        self.assertEqual(res_both.verification.status, "ok")

        # 4. Post-discount subtotal only
        res_post = parse_receipt_items(
            [
                *_row(10, "サンプルマート"),
                *_row(32, "商品A", "¥1,000"),
                *_row(54, "小計値引", "-100"),
                *_row(76, "値引後小計", "¥900"),
                *_row(98, "合計", "¥900"),
            ]
        )
        self.assertIsNone(res_post.totals.pre_discount_subtotal)
        self.assertEqual(res_post.totals.printed_subtotal, 900)
        self.assertEqual(res_post.verification.subtotal_match_kind, "post_discount")
        self.assertEqual(res_post.verification.status, "ok")

        # 5. Direct verify_receipt: none and mismatch cases
        items = (LineItem(name="商品A", raw_name="商品A", amount=1000),)
        discounts = (
            Discount(label="小計値引", amount=-100, scope="receipt", raw_text="小計値引 -100"),
        )
        vr_none = verify_receipt(items, (), TotalsInfo(printed_total=1000))
        self.assertEqual(vr_none.subtotal_match_kind, "none")

        vr_mismatch = verify_receipt(
            items,
            discounts,
            TotalsInfo(printed_subtotal=900, pre_discount_subtotal=950, printed_total=900),
        )
        self.assertEqual(vr_mismatch.subtotal_match_kind, "mismatch")
        self.assertEqual(vr_mismatch.status, "ambiguous")
        self.assertTrue(any(d.code == "subtotal_mismatch" for d in vr_mismatch.diagnostics))


if __name__ == "__main__":
    unittest.main()
