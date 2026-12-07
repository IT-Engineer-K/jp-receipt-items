from __future__ import annotations

from collections.abc import Sequence

from .models import (
    Discount,
    GroupedLine,
    LineItem,
    SubtotalMatchKind,
    TaxInfo,
    TotalsInfo,
    VerificationDiagnostic,
    VerificationResult,
    VerificationStatus,
)


def _check_unit_prices(items: Sequence[LineItem]) -> list[VerificationDiagnostic]:
    diagnostics: list[VerificationDiagnostic] = []
    for item in items:
        if item.unit_price is None:
            continue
        expected_amt = item.unit_price * item.quantity
        if expected_amt != item.amount:
            diagnostics.append(
                VerificationDiagnostic(
                    code="unit_price_mismatch",
                    message=(
                        f"Item {item.name!r} unit_price ({item.unit_price}) * quantity ({item.quantity}) "
                        f"= {expected_amt} does not match amount ({item.amount})."
                    ),
                    expected=expected_amt,
                    actual=item.amount,
                )
            )
    return diagnostics


def _check_tax_consistency(tax: TaxInfo) -> list[VerificationDiagnostic]:
    diagnostics: list[VerificationDiagnostic] = []

    if tax.mode == "external" and tax.tax_8_amount is not None and tax.tax_10_amount is not None:
        parts_sum = tax.tax_8_amount + tax.tax_10_amount
        if parts_sum != tax.external_tax:
            diagnostics.append(
                VerificationDiagnostic(
                    code="tax_sum_mismatch",
                    message=(
                        f"Sum of 8% ({tax.tax_8_amount}) and 10% ({tax.tax_10_amount}) external tax "
                        f"({parts_sum}) does not match external_tax ({tax.external_tax})."
                    ),
                    expected=tax.external_tax,
                    actual=parts_sum,
                )
            )

    if tax.mode == "internal" and tax.tax_8_amount is not None and tax.tax_10_amount is not None:
        parts_sum = tax.tax_8_amount + tax.tax_10_amount
        if parts_sum != tax.internal_tax:
            diagnostics.append(
                VerificationDiagnostic(
                    code="tax_sum_mismatch",
                    message=(
                        f"Sum of 8% ({tax.tax_8_amount}) and 10% ({tax.tax_10_amount}) internal tax "
                        f"({parts_sum}) does not match internal_tax ({tax.internal_tax})."
                    ),
                    expected=tax.internal_tax,
                    actual=parts_sum,
                )
            )

    for rate, target, tax_amt in (
        (8, tax.tax_8_target, tax.tax_8_amount),
        (10, tax.tax_10_target, tax.tax_10_amount),
    ):
        if target is None or tax_amt is None or target < 0 or tax_amt < 0:
            continue
        expected_ext = round(target * rate / 100)
        expected_int = round(target * rate / (100 + rate))
        if tax.mode == "external":
            mismatch = abs(tax_amt - expected_ext) > 1
            expected = expected_ext
        elif tax.mode == "internal":
            mismatch = abs(tax_amt - expected_int) > 1
            expected = expected_int
        else:
            mismatch = min(abs(tax_amt - expected_ext), abs(tax_amt - expected_int)) > 1
            expected = (
                expected_ext
                if abs(tax_amt - expected_ext) <= abs(tax_amt - expected_int)
                else expected_int
            )

        if mismatch:
            diagnostics.append(
                VerificationDiagnostic(
                    code="tax_calculation_mismatch",
                    message=(
                        f"{rate}% tax amount ({tax_amt}) is inconsistent with target ({target}) "
                        f"under mode={tax.mode!r} (expected ~{expected})."
                    ),
                    expected=expected,
                    actual=tax_amt,
                )
            )

    return diagnostics


def verify_receipt(
    items: Sequence[LineItem],
    receipt_discounts: Sequence[Discount],
    totals: TotalsInfo,
    unclaimed_lines: Sequence[GroupedLine] = (),
    *,
    strict_checks: bool = False,
) -> VerificationResult:
    """Strictly verify sum(items) + receipt_discounts + external_tax against printed totals.

    Never guesses, adjusts, or fudges mismatched totals. Returns status in
    ("ok", "mismatch", "ambiguous") with diff, unclaimed_lines, and structured diagnostics.
    """
    computed_items_sum = sum(item.net_amount for item in items)
    computed_receipt_discounts = sum(d.amount for d in receipt_discounts)
    computed_external_tax = totals.tax.external_tax
    computed_subtotal = computed_items_sum + computed_receipt_discounts
    computed_total = computed_subtotal + computed_external_tax

    printed_subtotal = totals.printed_subtotal
    pre_discount_subtotal = totals.pre_discount_subtotal
    printed_total = totals.printed_total
    unclaimed_tuple = tuple(unclaimed_lines)

    diagnostics: list[VerificationDiagnostic] = []

    if unclaimed_tuple:
        diagnostics.append(
            VerificationDiagnostic(
                code="unclaimed_lines",
                message=f"{len(unclaimed_tuple)} line(s) in the items region could not be claimed.",
            )
        )

    consistency_diagnostics = [
        *_check_unit_prices(items),
        *_check_tax_consistency(totals.tax),
    ]
    diagnostics.extend(consistency_diagnostics)

    # Check printed subtotal / pre-discount subtotal against computed sums
    subtotal_mismatch = False
    subtotal_match_kind: SubtotalMatchKind = "none"
    if (
        pre_discount_subtotal is not None
        and printed_subtotal is not None
        and pre_discount_subtotal != printed_subtotal
    ):
        pre_ok = pre_discount_subtotal == computed_items_sum
        post_ok = printed_subtotal == computed_subtotal
        if pre_ok and post_ok:
            subtotal_match_kind = "exact_both"
        else:
            subtotal_mismatch = True
            subtotal_match_kind = "mismatch"
            diagnostics.append(
                VerificationDiagnostic(
                    code="subtotal_mismatch",
                    message=(
                        f"Computed subtotal ({computed_subtotal}, items={computed_items_sum}) "
                        f"does not match printed subtotals "
                        f"(pre_discount={pre_discount_subtotal}, printed={printed_subtotal})."
                    ),
                    expected=printed_subtotal if not post_ok else pre_discount_subtotal,
                    actual=computed_subtotal if not post_ok else computed_items_sum,
                )
            )
    elif printed_subtotal is not None:
        if pre_discount_subtotal is not None and pre_discount_subtotal != computed_items_sum:
            subtotal_mismatch = True
            subtotal_match_kind = "mismatch"
            diagnostics.append(
                VerificationDiagnostic(
                    code="subtotal_mismatch",
                    message=(
                        f"Computed pre-discount subtotal ({computed_items_sum}) "
                        f"does not match printed pre-discount subtotal ({pre_discount_subtotal})."
                    ),
                    expected=pre_discount_subtotal,
                    actual=computed_items_sum,
                )
            )
        elif printed_subtotal not in (computed_items_sum, computed_subtotal):
            subtotal_mismatch = True
            subtotal_match_kind = "mismatch"
            diagnostics.append(
                VerificationDiagnostic(
                    code="subtotal_mismatch",
                    message=(
                        f"Computed subtotal ({computed_subtotal}, items={computed_items_sum}) "
                        f"does not match printed subtotal ({printed_subtotal})."
                    ),
                    expected=printed_subtotal,
                    actual=computed_subtotal,
                )
            )
        else:
            matches_pre = printed_subtotal == computed_items_sum
            matches_post = printed_subtotal == computed_subtotal
            if matches_pre and matches_post:
                subtotal_match_kind = "exact_both"
            elif matches_pre:
                subtotal_match_kind = "pre_discount"
            else:
                subtotal_match_kind = "post_discount"
    elif pre_discount_subtotal is not None:
        if pre_discount_subtotal == computed_items_sum:
            subtotal_match_kind = "pre_discount"
        else:
            subtotal_mismatch = True
            subtotal_match_kind = "mismatch"
            diagnostics.append(
                VerificationDiagnostic(
                    code="subtotal_mismatch",
                    message=(
                        f"Computed pre-discount subtotal ({computed_items_sum}) "
                        f"does not match printed pre-discount subtotal ({pre_discount_subtotal})."
                    ),
                    expected=pre_discount_subtotal,
                    actual=computed_items_sum,
                )
            )

    has_strict_issue = strict_checks and bool(consistency_diagnostics)

    # Case 1: Printed total is present
    if printed_total is not None:
        diff = computed_total - printed_total
        if diff != 0:
            diagnostics.append(
                VerificationDiagnostic(
                    code="total_mismatch",
                    message=(
                        f"Computed total ({computed_total}) does not match "
                        f"printed total ({printed_total}); diff={diff:+d}."
                    ),
                    expected=printed_total,
                    actual=computed_total,
                )
            )
            status: VerificationStatus = "mismatch"
        elif unclaimed_tuple or subtotal_mismatch or has_strict_issue:
            status = "ambiguous"
        else:
            status = "ok"

        return VerificationResult(
            status=status,
            computed_items_sum=computed_items_sum,
            computed_receipt_discounts=computed_receipt_discounts,
            computed_external_tax=computed_external_tax,
            computed_total=computed_total,
            printed_subtotal=printed_subtotal,
            printed_total=printed_total,
            diff=diff,
            unclaimed_lines=unclaimed_tuple,
            diagnostics=tuple(diagnostics),
            subtotal_match_kind=subtotal_match_kind,
        )

    # Case 2: No printed total, only printed subtotal (or pre-discount subtotal)
    effective_subtotal = printed_subtotal if printed_subtotal is not None else pre_discount_subtotal
    if effective_subtotal is not None:
        if not subtotal_mismatch:
            matched_actual = effective_subtotal
            diff = 0
        else:
            matched_actual = computed_subtotal
            diff = computed_subtotal - effective_subtotal
        diagnostics.append(
            VerificationDiagnostic(
                code="missing_printed_total",
                message="Printed grand total was not found; compared against printed subtotal only.",
                expected=effective_subtotal,
                actual=matched_actual,
            )
        )
        status = "mismatch" if subtotal_mismatch else "ambiguous"
        return VerificationResult(
            status=status,
            computed_items_sum=computed_items_sum,
            computed_receipt_discounts=computed_receipt_discounts,
            computed_external_tax=computed_external_tax,
            computed_total=computed_total,
            printed_subtotal=printed_subtotal,
            printed_total=None,
            diff=diff,
            unclaimed_lines=unclaimed_tuple,
            diagnostics=tuple(diagnostics),
            subtotal_match_kind=subtotal_match_kind,
        )

    # Case 3: Neither printed total nor printed subtotal is present
    diagnostics.append(
        VerificationDiagnostic(
            code="missing_printed_total",
            message="Neither printed total nor printed subtotal was found on the receipt.",
        )
    )
    return VerificationResult(
        status="ambiguous",
        computed_items_sum=computed_items_sum,
        computed_receipt_discounts=computed_receipt_discounts,
        computed_external_tax=computed_external_tax,
        computed_total=computed_total,
        printed_subtotal=None,
        printed_total=None,
        diff=None,
        unclaimed_lines=unclaimed_tuple,
        diagnostics=tuple(diagnostics),
        subtotal_match_kind=subtotal_match_kind,
    )
