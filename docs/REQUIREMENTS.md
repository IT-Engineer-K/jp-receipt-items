# Requirements Specification — `jp-receipt-items`

> **日本語概要**: `jp-receipt-items` は、任意の OCR 出力（`SourceSpan`）に対して領域分割（`segment.py`）、2行折り返し・単価×数量・割引・税率の明細構造化（`parser.py`）、編集履歴 `Edit` 付き商品名クレンジング（`cleaner.py`）、および辻褄合わせを行わない厳格な算術検算（`verify.py`）を外部依存ゼロ（Python 3.10+・`py.typed`）で実行するライブラリです。テスト・ドキュメント上のサンプルはすべて合成データのみを使用し、実在の店舗名・電話番号・登録番号・URL を含みません。詳細は以下の英語仕様（原文）および [日本語 README](../README.md) を参照してください。

## 1. Scope & Design Principles

- **OCR-engine agnostic**: The library operates exclusively on `SourceSpan(text, bbox=(x0, y0, x1, y1), confidence=1.0, span_id="")` and does not depend on any specific OCR provider or vision framework.
- **Zero runtime dependencies**: Pure Python 3.10+ standard library with full static type annotations (`py.typed`).
- **Auditability**: Every modification made to a raw item name is recorded as an `Edit(start, end, original, replacement, reason)`.
- **No silent fudging**: Arithmetic verification never invents items, drops discrepancies, or alters printed totals to force a match.

## 2. Functional Requirements

### 2.1 Region Segmentation (`segment.py`)
- Group `SourceSpan` instances into visual rows using vertical bounding-box overlap, sorting spans left-to-right within each row and rows top-to-bottom.
- Partition lines into `header`, `items`, and `footer` using separator lines (`---`, `===`, etc.), footer markers (`小計`, `合計`, `外税`, `内税`, `消費税`, `お預り`, `お釣り`, tax target lines), and vertical ordering.

### 2.2 Line Structuring (`parser.py`)
- **2-line wrapped item names**: Merge a non-price item name line with the following price line (or continuation + price line) into a single `LineItem`, preserving all `source_spans`.
- **Unit price × quantity lines**: Parse `@120 × 2`, `120円×2`, `2点`, `2個`, etc., and bind `unit_price` and `quantity` to the associated item (both inline and on a dedicated sub-line).
- **Discounts & coupons**: Detect negative amounts (`-50`, `▲50`, `△50`) and discount keywords (`値引`, `割引`, `%引`, `クーポン`). Normalize discount amounts to negative integers and classify scope as `"item"` (attached to the preceding item) or `"receipt"` (applied at receipt level).
- **Tax extraction**: Distinguish external tax (`外税`, `消費税`) from internal tax (`内税`), and detect reduced tax rate markers (`※`, `*`, `軽`, `8%`, `10%`).

### 2.3 Item Name Cleaning (`cleaner.py`)
- Remove 8-digit and 13-digit JAN codes (`remove_jan_code`).
- Remove leading department/PLU codes (`remove_dept_code`).
- Detect and remove tax markers (`remove_tax_marker`), surfacing `tax_rate` and `is_reduced_tax`.
- Remove trailing inline quantity suffixes (`remove_qty_marker`).
- Normalize whitespace (`normalize_whitespace`).
- Emit anomaly flags: `unclosed_paren`, `empty_after_clean`, `garbled_chars`.

### 2.4 Strict Arithmetic Verification (`verify.py`)
- Verify `sum(item.net_amount for item in items) + sum(d.amount for d in receipt_discounts) + external_tax` against `printed_total` (and check `printed_subtotal` when present).
- Return `VerificationResult` with:
  - `status`: `"ok"`, `"mismatch"`, or `"ambiguous"`
  - `diff`: exact integer difference (`computed - printed`), or `None` if no printed total/subtotal exists
  - `unclaimed_lines`: any lines in the items region that could not be structured
  - `diagnostics`: structured `VerificationDiagnostic` entries explaining every discrepancy

## 3. Data Privacy & Synthetic Fixtures

- All test fixtures and documentation examples must use strictly synthetic placeholder data.
- No real store names, vendor names, URLs, phone numbers, or invoice registration numbers may appear in the repository.
