# jp-receipt-items

OCR エンジン非依存で日本のレシート明細を構造化・クレンジングし、厳格な算術検算を行う Python ライブラリです。

- [English README](./README.en.md)
- [要件定義 (REQUIREMENTS)](./docs/REQUIREMENTS.md)
- [ライセンス (LICENSE)](./LICENSE)

- **実行時依存ゼロ**: Pure Python 3.10+ 標準ライブラリのみで動作（`py.typed` 同梱）
- **OCR エンジン非依存**: 汎用的な `SourceSpan(text, bbox=(x0, y0, x1, y1), confidence, span_id)` を入力として受理
- **透明な監査証跡**: 商品名クレンジングにおけるすべての変換を `Edit(start, end, original, replacement, reason)` として記録
- **厳格な算術検算**: `sum(items) + receipt_discounts + external_tax` を印字合計と照合し、不一致数値を推測・改変して辻褄合わせすることは一切行いません

## インストール

```bash
pip install -e .
```

## クイックスタート

```python
from jp_receipt_items import SourceSpan, parse_receipt_items

spans = [
    SourceSpan("サンプルマート", (10, 10, 180, 30)),
    SourceSpan("--------", (10, 35, 300, 45)),
    SourceSpan("お茶500ml", (10, 50, 150, 70)),
    SourceSpan("¥150※", (240, 50, 300, 70)),
    SourceSpan("おにぎり鮭", (10, 75, 150, 95)),
    SourceSpan("¥130※", (240, 75, 300, 95)),
    SourceSpan("--------", (10, 100, 300, 110)),
    SourceSpan("合計", (10, 115, 80, 135)),
    SourceSpan("¥280", (240, 115, 300, 135)),
]

result = parse_receipt_items(spans)
assert result.verification.status == "ok"
assert result.verification.diff == 0
for item in result.items:
    print(item.name, item.amount, item.tax_rate)
```

## 主な機能

1. **領域分割 (`segment_regions`)**: 垂直方向の重なりで同一行の OCR スパンをグループ化し、左から右へ整列したうえで `header`・`items`・`footer` に分割します。
2. **明細行の構造化 (`parse_receipt_items`)**:
   - 2 行に折り返された商品名と価格行を結合します。
   - 単価 × 数量行（`@120 × 2`, `120円×2`, `2点`, `2個`）を対応する明細へ紐付けます。
   - 明細単位・レシート単位の割引／クーポン（`-50`, `▲50`, `△50`, `値引`, `割引`, `%引`, `クーポン`）を検出します。
   - 外税（`外税`, `消費税`）・内税（`内税`）・軽減税率マーク（`※`, `*`, `軽`, `8%`, `10%`）を抽出します。
3. **商品名クレンジング (`clean_item_name`)**:
   - 8桁 / 13桁 JAN コード、先頭の部門・PLU コード、税率マーク、末尾の数量表記を除去します。
   - すべての編集履歴を `edits: tuple[Edit, ...]` に記録します。
   - 異常フラグ（`unclosed_paren`, `empty_after_clean`, `garbled_chars`）を検出します。
4. **厳格な算術検算 (`verify_receipt`)**:
   - `status`（`"ok"`, `"mismatch"`, `"ambiguous"`）、`diff`、`unclaimed_lines`、構造化 `diagnostics` を返却します。

## テストの実行

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
