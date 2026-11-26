from __future__ import annotations

from collections.abc import Sequence

from .models import (
    Discount,
    GroupedLine,
    LineItem,
    TotalsInfo,
    VerificationDiagnostic,
    VerificationResult,
    VerificationStatus,
)


def verify_receipt(
    items: Sequence[LineItem],
    receipt_discounts: Sequence[Discount],
    totals: TotalsInfo,
    unclaimed_lines: Sequence[GroupedLine] = (),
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

    # Check printed subtotal if present (may represent items before or after receipt discounts)
    subtotal_mismatch = False
    if printed_subtotal is not None:
        if printed_subtotal not in (computed_items_sum, computed_subtotal):
            subtotal_mismatch = True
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
        elif unclaimed_tuple or subtotal_mismatch:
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
        )

    # Case 2: No printed total, only printed subtotal
    if printed_subtotal is not None:
        diff = computed_subtotal - printed_subtotal
        diagnostics.append(
            VerificationDiagnostic(
                code="missing_printed_total",
                message="Printed grand total was not found; compared against printed subtotal only.",
                expected=printed_subtotal,
                actual=computed_subtotal,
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
    )
