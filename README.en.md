# jp-receipt-items

OCR-engine-agnostic Japanese receipt line-item structuring, cleaning, and strict arithmetic verification library.

- [日本語 README](./README.md)
- [Requirements Specification](./docs/REQUIREMENTS.md)
- [License](./LICENSE)

- **Zero runtime dependencies** (pure Python 3.10+ standard library, `py.typed`)
- **OCR-engine agnostic**: accepts generic `SourceSpan(text, bbox=(x0, y0, x1, y1), confidence, span_id)`
- **Transparent audit trail**: every item-name cleaning transformation is recorded as an `Edit(start, end, original, replacement, reason)`
- **Strict verification**: checks `sum(items) + receipt_discounts + external_tax` against printed totals and never fudges or guesses mismatched numbers

## Installation

```bash
pip install -e .
```

## Quick Start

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

## Features

1. **Region Segmentation (`segment_regions`)**: groups same-row OCR spans by vertical overlap, sorts left-to-right, and splits lines into `header`, `items`, and `footer`.
2. **Line Structuring (`parse_receipt_items`)**:
   - Merges 2-line wrapped item names with their price lines.
   - Binds unit-price × quantity lines (`@120 × 2`, `120円×2`, `2点`, `2個`) to their associated item.
   - Detects item-level and receipt-level discounts/coupons (`-50`, `▲50`, `△50`, `値引`, `割引`, `%引`, `クーポン`).
   - Extracts external tax (`外税`, `消費税`), internal tax (`内税`), and reduced tax rate markers (`※`, `*`, `軽`, `8%`, `10%`).
3. **Item Name Cleaning (`clean_item_name`)**:
   - Strips 8/13-digit JAN codes, leading department/PLU codes, tax markers, and trailing quantity suffixes.
   - Records every edit in `edits: tuple[Edit, ...]`.
   - Flags anomalies: `unclosed_paren`, `empty_after_clean`, `garbled_chars`.
4. **Strict Arithmetic Verification (`verify_receipt`)**:
   - Returns `status` in `("ok", "mismatch", "ambiguous")` with `diff`, `unclaimed_lines`, and structured `diagnostics`.

## Running Tests

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
