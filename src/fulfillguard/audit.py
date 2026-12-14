"""Deterministic 3PL and parcel invoice audit engine."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Sequence

from .mapper import normalize_token
from .models import (
    AuditReport,
    CANCELLED_ORDER_STATUSES,
    Discrepancy,
    InvoiceLine,
    OrderRecord,
    RateCard,
    SkuSpec,
    StorageSnapshot,
    quantize_money,
)

CARRIER_CATEGORIES = frozenset({"parcel_shipping", "carrier_adjustment"})
FULFILLMENT_CATEGORIES = frozenset(
    {"base_pick", "extra_unit_pick", "order_pick_pack", "pack_fee", "parcel_shipping"}
)


def _compute_deadline(
    line: InvoiceLine,
    rate_card: RateCard,
    audit_date: date,
) -> tuple[date | None, int | None, str]:
    ref_date = line.invoice_date or line.service_date
    if ref_date is None:
        return None, None, "OPEN"

    window = (
        rate_card.dispute_window_days_carrier
        if line.fee_category in CARRIER_CATEGORIES
        else rate_card.dispute_window_days_3pl
    )
    deadline = ref_date + timedelta(days=window)
    days_remaining = (deadline - audit_date).days
    if days_remaining < 0:
        urgency = "EXPIRED"
    elif days_remaining <= 7:
        urgency = "URGENT"
    elif days_remaining <= 30:
        urgency = "ACTIONABLE"
    else:
        urgency = "OPEN"
    return deadline, days_remaining, urgency


def _expected_order_weight(
    order: OrderRecord,
    sku_catalog: dict[str, SkuSpec],
    rate_card: RateCard,
) -> Decimal | None:
    if order.expected_weight is not None:
        return order.expected_weight

    if not order.sku_quantities:
        return None

    actual_weight = Decimal("0")
    for sku, qty in order.sku_quantities.items():
        spec = sku_catalog.get(sku)
        if spec is None:
            return None
        actual_weight += spec.unit_weight * Decimal(qty)
    actual_weight += rate_card.packaging_tare_weight

    if order.box_dims is not None:
        length, width, height = order.box_dims
        dim_wt = (length * width * height) / rate_card.dim_divisor
        return max(actual_weight, dim_wt)

    if order.units == 1 and len(order.sku_quantities) == 1:
        sku_name = next(iter(order.sku_quantities))
        spec = sku_catalog[sku_name]
        if spec.length > 0 and spec.width > 0 and spec.height > 0:
            dim_wt = (spec.length * spec.width * spec.height) / rate_card.dim_divisor
            return max(actual_weight, dim_wt)

    return None


def audit_invoice(
    lines: Sequence[InvoiceLine],
    rate_card: RateCard,
    orders: dict[str, OrderRecord] | None = None,
    sku_catalog: dict[str, SkuSpec] | None = None,
    storage_snapshots: Sequence[StorageSnapshot] | None = None,
    prior_lines: Sequence[InvoiceLine] | None = None,
    audit_date: date | None = None,
) -> AuditReport:
    """Run all deterministic audit checks and produce a reconciled AuditReport."""
    orders = orders or {}
    sku_catalog = sku_catalog or {}
    storage_snapshots = storage_snapshots or ()
    prior_lines = prior_lines or ()
    effective_audit_date = audit_date or date.today()

    discrepancies: list[Discrepancy] = []
    claimed_line_ids: set[str] = set()
    warnings: list[str] = []
    disc_counter = 0

    def add_discrepancy(
        *,
        rule_id: str,
        severity: str,
        target_lines: Sequence[InvoiceLine],
        billed: Decimal,
        expected: Decimal,
        evidence: str,
        recoverable_override: Decimal | None = None,
    ) -> None:
        nonlocal disc_counter
        disc_counter += 1
        primary = target_lines[0]
        recoverable = (
            recoverable_override
            if recoverable_override is not None
            else max(Decimal("0.00"), billed - expected)
        )
        deadline, days_rem, urgency = _compute_deadline(primary, rate_card, effective_audit_date)
        discrepancies.append(
            Discrepancy(
                discrepancy_id=f"DISC-{disc_counter:04d}",
                rule_id=rule_id,
                severity=severity,
                line_ids=tuple(l.line_id for l in target_lines),
                order_id=primary.order_id,
                tracking_number=primary.tracking_number,
                raw_fee_code=primary.raw_fee_code,
                fee_category=primary.fee_category,
                billed_amount=quantize_money(billed),
                expected_amount=quantize_money(expected),
                recoverable_amount=quantize_money(recoverable),
                evidence=evidence,
                dispute_deadline=deadline,
                days_remaining=days_rem,
                urgency=urgency,
            )
        )
        for item in target_lines:
            claimed_line_ids.add(item.line_id)

    # Check effective rate card window warnings if invoice dates fall outside range.
    if rate_card.effective_from or rate_card.effective_to:
        for line in lines:
            svc = line.service_date or line.invoice_date
            if svc is None:
                continue
            if rate_card.effective_from and svc < rate_card.effective_from:
                warnings.append(
                    f"Line {line.line_id} date {svc.isoformat()} precedes rate card effective_from {rate_card.effective_from.isoformat()}."
                )
                break
            if rate_card.effective_to and svc > rate_card.effective_to:
                warnings.append(
                    f"Line {line.line_id} date {svc.isoformat()} is after rate card effective_to {rate_card.effective_to.isoformat()}."
                )
                break

    # 1. Duplicate charge guard (prior period + identical tracking/line duplicates).
    prior_sigs: set[tuple[str, str, str, str, Decimal]] = set()
    for pl in prior_lines:
        if pl.billed_amount > 0 and (pl.order_id or pl.tracking_number):
            prior_sigs.add(
                (
                    pl.order_id,
                    pl.fee_category,
                    normalize_token(pl.raw_fee_code),
                    pl.tracking_number,
                    quantize_money(pl.billed_amount),
                )
            )

    seen_tracking_sigs: dict[tuple[str, str, str, Decimal], str] = {}
    seen_order_single_sigs: dict[tuple[str, str, str, Decimal], str] = {}

    for line in lines:
        if line.billed_amount <= 0:
            continue
        amt_q = quantize_money(line.billed_amount)
        norm_code = normalize_token(line.raw_fee_code)
        prior_sig = (line.order_id, line.fee_category, norm_code, line.tracking_number, amt_q)
        if prior_sig in prior_sigs:
            add_discrepancy(
                rule_id="DUPLICATE_CHARGE",
                severity="HIGH",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=Decimal("0.00"),
                evidence=(
                    f"Exact charge ({line.raw_fee_code}, {amt_q}) for order '{line.order_id}' "
                    f"and tracking '{line.tracking_number or 'N/A'}' was already billed in prior invoice history."
                ),
            )
            continue

        if line.tracking_number:
            t_sig = (line.tracking_number, line.fee_category, norm_code, amt_q)
            if t_sig in seen_tracking_sigs:
                first_id = seen_tracking_sigs[t_sig]
                add_discrepancy(
                    rule_id="DUPLICATE_CHARGE",
                    severity="HIGH",
                    target_lines=(line,),
                    billed=line.billed_amount,
                    expected=Decimal("0.00"),
                    evidence=(
                        f"Duplicate charge on tracking '{line.tracking_number}' for '{line.raw_fee_code}' "
                        f"({amt_q}); first billed on line {first_id}."
                    ),
                )
                continue
            seen_tracking_sigs[t_sig] = line.line_id

        if line.order_id and line.fee_category in {"base_pick", "order_pick_pack", "pack_fee"}:
            order = orders.get(line.order_id)
            if order is None or order.units <= 1:
                o_sig = (line.order_id, line.fee_category, line.tracking_number, amt_q)
                if o_sig in seen_order_single_sigs:
                    first_id = seen_order_single_sigs[o_sig]
                    add_discrepancy(
                        rule_id="DUPLICATE_CHARGE",
                        severity="HIGH",
                        target_lines=(line,),
                        billed=line.billed_amount,
                        expected=Decimal("0.00"),
                        evidence=(
                            f"Duplicate '{line.fee_category}' billing ({amt_q}) on single-unit order "
                            f"'{line.order_id}'; already billed on line {first_id}."
                        ),
                    )
                    continue
                seen_order_single_sigs[o_sig] = line.line_id

    # 2. Cancelled / unshipped order billing guard.
    for line in lines:
        if line.line_id in claimed_line_ids or line.billed_amount <= 0:
            continue
        if not line.order_id or line.order_id not in orders:
            continue
        order = orders[line.order_id]
        if order.status.lower() in CANCELLED_ORDER_STATUSES and line.fee_category in FULFILLMENT_CATEGORIES:
            add_discrepancy(
                rule_id="CANCELLED_OR_UNSHIPPED_BILLING",
                severity="HIGH",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=Decimal("0.00"),
                evidence=(
                    f"Order '{order.order_id}' has storefront status '{order.status}' "
                    f"but was billed {quantize_money(line.billed_amount)} for '{line.raw_fee_code}'."
                ),
            )

    # 3. Uncontracted / unauthorized fee code guard.
    for line in lines:
        if line.line_id in claimed_line_ids or line.billed_amount <= 0:
            continue
        norm_code = normalize_token(line.raw_fee_code)
        if line.fee_category == "other" or (
            line.fee_category == "accessorial" and norm_code not in rate_card.approved_accessorials
        ):
            add_discrepancy(
                rule_id="UNCONTRACTED_FEE_CODE",
                severity="HIGH",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=Decimal("0.00"),
                evidence=(
                    f"Fee code '{line.raw_fee_code}' ({line.fee_description or 'no description'}) "
                    f"is not in the signed rate card approved schedule."
                ),
            )

    # 4. Monthly minimum fee waiver violation guard.
    fulfilled_order_ids: set[str] = {
        oid for oid, o in orders.items() if o.status.lower() not in CANCELLED_ORDER_STATUSES
    }
    if not fulfilled_order_ids:
        fulfilled_order_ids = {
            l.order_id
            for l in lines
            if l.order_id and l.fee_category in FULFILLMENT_CATEGORIES and l.line_id not in claimed_line_ids
        }
    fulfilled_order_count = len(fulfilled_order_ids)
    qualifying_spend = sum(
        (l.billed_amount for l in lines if l.fee_category != "monthly_minimum" and l.billed_amount > 0),
        Decimal("0.00"),
    )

    for line in lines:
        if line.line_id in claimed_line_ids or line.billed_amount <= 0:
            continue
        if line.fee_category != "monthly_minimum":
            continue

        if (
            rate_card.min_monthly_orders_for_waiver is not None
            and fulfilled_order_count >= rate_card.min_monthly_orders_for_waiver
        ):
            add_discrepancy(
                rule_id="MIN_FEE_WAIVER_VIOLATION",
                severity="HIGH",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=Decimal("0.00"),
                evidence=(
                    f"Monthly minimum fee {quantize_money(line.billed_amount)} charged despite "
                    f"{fulfilled_order_count} fulfilled orders meeting waiver threshold "
                    f"({rate_card.min_monthly_orders_for_waiver})."
                ),
            )
        elif (
            rate_card.min_monthly_spend_for_waiver is not None
            and qualifying_spend >= rate_card.min_monthly_spend_for_waiver
        ):
            add_discrepancy(
                rule_id="MIN_FEE_WAIVER_VIOLATION",
                severity="HIGH",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=Decimal("0.00"),
                evidence=(
                    f"Monthly minimum fee {quantize_money(line.billed_amount)} charged despite "
                    f"qualifying spend {quantize_money(qualifying_spend)} meeting waiver threshold "
                    f"({quantize_money(rate_card.min_monthly_spend_for_waiver)})."
                ),
            )
        elif line.billed_amount > rate_card.minimum_monthly_fee + rate_card.rate_tolerance_abs:
            add_discrepancy(
                rule_id="RATE_CARD_DRIFT",
                severity="MEDIUM",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=rate_card.minimum_monthly_fee,
                evidence=(
                    f"Monthly minimum billed {quantize_money(line.billed_amount)} exceeds contracted "
                    f"minimum {quantize_money(rate_card.minimum_monthly_fee)}."
                ),
            )

    # 5. Bundle / multi-unit order pick & pack audit.
    order_base_picks: dict[str, list[InvoiceLine]] = defaultdict(list)
    order_extra_picks: dict[str, list[InvoiceLine]] = defaultdict(list)
    order_combined_picks: dict[str, list[InvoiceLine]] = defaultdict(list)

    for line in lines:
        if line.line_id in claimed_line_ids or line.billed_amount <= 0 or not line.order_id:
            continue
        if line.fee_category == "base_pick":
            order_base_picks[line.order_id].append(line)
        elif line.fee_category == "extra_unit_pick":
            order_extra_picks[line.order_id].append(line)
        elif line.fee_category == "order_pick_pack":
            order_combined_picks[line.order_id].append(line)

    for oid, group in order_base_picks.items():
        total_qty = sum((l.quantity for l in group), Decimal("0"))
        if len(group) > 1 or total_qty > Decimal("1"):
            total_billed = sum((l.billed_amount for l in group), Decimal("0"))
            expected = rate_card.base_pick_fee
            if total_billed > expected + rate_card.rate_tolerance_abs:
                order = orders.get(oid)
                units_note = f" ({order.units}-unit order)" if order else ""
                add_discrepancy(
                    rule_id="BUNDLE_DOUBLE_BASE_PICK",
                    severity="HIGH",
                    target_lines=group,
                    billed=total_billed,
                    expected=expected,
                    evidence=(
                        f"Order '{oid}'{units_note} incurred {len(group)} base_pick lines "
                        f"(qty={total_qty}, billed={quantize_money(total_billed)}) instead of 1 base pick "
                        f"({quantize_money(expected)})."
                    ),
                )

    for oid, group in order_combined_picks.items():
        order = orders.get(oid)
        if order is None:
            continue
        total_billed = sum((l.billed_amount for l in group), Decimal("0"))
        extra_units = max(0, order.units - 1)
        expected = (
            rate_card.base_pick_fee
            + Decimal(extra_units) * rate_card.extra_unit_pick_fee
            + rate_card.pack_fee_per_order
        )
        if total_billed > expected + rate_card.rate_tolerance_abs:
            is_bundle_double = (
                order.units > 1
                and total_billed
                >= Decimal(order.units) * rate_card.base_pick_fee - rate_card.rate_tolerance_abs
            )
            rule = "BUNDLE_DOUBLE_BASE_PICK" if is_bundle_double else "RATE_CARD_DRIFT"
            add_discrepancy(
                rule_id=rule,
                severity="HIGH",
                target_lines=group,
                billed=total_billed,
                expected=expected,
                evidence=(
                    f"Combined pick/pack for {order.units}-unit order '{oid}' billed "
                    f"{quantize_money(total_billed)} vs expected {quantize_money(expected)} "
                    f"(1x {quantize_money(rate_card.base_pick_fee)} + {extra_units}x "
                    f"{quantize_money(rate_card.extra_unit_pick_fee)} + pack {quantize_money(rate_card.pack_fee_per_order)})."
                ),
            )

    for oid, group in order_extra_picks.items():
        order = orders.get(oid)
        if order is None:
            continue
        expected_units = Decimal(max(0, order.units - 1))
        total_qty = sum((l.quantity for l in group), Decimal("0"))
        total_billed = sum((l.billed_amount for l in group), Decimal("0"))
        expected = expected_units * rate_card.extra_unit_pick_fee
        if total_billed > expected + rate_card.rate_tolerance_abs:
            rule = "BUNDLE_DOUBLE_BASE_PICK" if total_qty > expected_units else "RATE_CARD_DRIFT"
            add_discrepancy(
                rule_id=rule,
                severity="MEDIUM",
                target_lines=group,
                billed=total_billed,
                expected=expected,
                evidence=(
                    f"Extra unit picks on {order.units}-unit order '{oid}' billed "
                    f"{quantize_money(total_billed)} (qty={total_qty}) vs expected "
                    f"{expected_units} x {quantize_money(rate_card.extra_unit_pick_fee)} = {quantize_money(expected)}."
                ),
            )

    # 6. Individual rate-card drift check for remaining rate-governed lines.
    for line in lines:
        if line.line_id in claimed_line_ids or line.billed_amount <= 0:
            continue

        expected: Decimal | None = None
        if line.fee_category == "base_pick":
            expected = line.quantity * rate_card.base_pick_fee
        elif line.fee_category == "extra_unit_pick":
            expected = line.quantity * rate_card.extra_unit_pick_fee
        elif line.fee_category == "pack_fee":
            expected = line.quantity * rate_card.pack_fee_per_order
        elif line.fee_category == "accessorial":
            norm_code = normalize_token(line.raw_fee_code)
            if norm_code in rate_card.approved_accessorials:
                expected = line.quantity * rate_card.approved_accessorials[norm_code]
        elif line.fee_category == "receiving" and rate_card.receiving_hourly_rate is not None:
            expected = line.quantity * rate_card.receiving_hourly_rate
        elif line.fee_category == "return_processing" and rate_card.return_processing_fee is not None:
            expected = line.quantity * rate_card.return_processing_fee

        if expected is not None and line.billed_amount > expected + rate_card.rate_tolerance_abs:
            add_discrepancy(
                rule_id="RATE_CARD_DRIFT",
                severity="HIGH",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=expected,
                evidence=(
                    f"Rate card mismatch on '{line.raw_fee_code}': billed {quantize_money(line.billed_amount)} "
                    f"(qty={line.quantity}) vs contracted {quantize_money(expected)}."
                ),
            )
            continue

        if (
            line.unit_rate is not None
            and line.quantity > 0
            and line.billed_amount > line.quantity * line.unit_rate + rate_card.rate_tolerance_abs
        ):
            line_math_expected = line.quantity * line.unit_rate
            add_discrepancy(
                rule_id="RATE_CARD_DRIFT",
                severity="MEDIUM",
                target_lines=(line,),
                billed=line.billed_amount,
                expected=line_math_expected,
                evidence=(
                    f"Line arithmetic mismatch on '{line.raw_fee_code}': billed {quantize_money(line.billed_amount)} "
                    f"exceeds qty {line.quantity} x unit_rate {quantize_money(line.unit_rate)} = "
                    f"{quantize_money(line_math_expected)}."
                ),
            )

    # 7. Storage peak vs average daily inventory audit.
    if storage_snapshots:
        days_count = Decimal(len(storage_snapshots))
        avg_pallets = sum((s.pallets for s in storage_snapshots), Decimal("0")) / days_count
        peak_pallets = max(s.pallets for s in storage_snapshots)
        avg_bins = sum((s.bins for s in storage_snapshots), Decimal("0")) / days_count
        peak_bins = max(s.bins for s in storage_snapshots)

        for line in lines:
            if line.line_id in claimed_line_ids or line.billed_amount <= 0:
                continue

            if line.fee_category == "storage_pallet" and rate_card.storage_billing_basis == "average_daily":
                if rate_card.storage_pallet_monthly_rate is not None:
                    expected = quantize_money(avg_pallets * rate_card.storage_pallet_monthly_rate)
                    peak_amt = quantize_money(peak_pallets * rate_card.storage_pallet_monthly_rate)
                elif rate_card.storage_pallet_daily_rate is not None:
                    expected = quantize_money(avg_pallets * days_count * rate_card.storage_pallet_daily_rate)
                    peak_amt = quantize_money(peak_pallets * days_count * rate_card.storage_pallet_daily_rate)
                else:
                    continue

                if line.billed_amount > expected + rate_card.rate_tolerance_abs:
                    is_peak = abs(line.billed_amount - peak_amt) <= Decimal("1.00") or (
                        line.quantity >= peak_pallets - Decimal("0.5") and peak_pallets > avg_pallets
                    )
                    rule = "STORAGE_PEAK_VS_AVG_MISMATCH" if is_peak else "RATE_CARD_DRIFT"
                    add_discrepancy(
                        rule_id=rule,
                        severity="HIGH",
                        target_lines=(line,),
                        billed=line.billed_amount,
                        expected=expected,
                        evidence=(
                            f"Pallet storage billed {quantize_money(line.billed_amount)} (qty={line.quantity}) "
                            f"against average daily pallets {avg_pallets:.2f} (peak={peak_pallets}) "
                            f"under '{rate_card.storage_billing_basis}' contract basis; expected {expected}."
                        ),
                    )

            elif (
                line.fee_category == "storage_bin"
                and rate_card.storage_billing_basis == "average_daily"
                and rate_card.storage_bin_monthly_rate is not None
            ):
                expected = quantize_money(avg_bins * rate_card.storage_bin_monthly_rate)
                peak_amt = quantize_money(peak_bins * rate_card.storage_bin_monthly_rate)
                if line.billed_amount > expected + rate_card.rate_tolerance_abs:
                    is_peak = abs(line.billed_amount - peak_amt) <= Decimal("1.00") or (
                        line.quantity >= peak_bins - Decimal("0.5") and peak_bins > avg_bins
                    )
                    rule = "STORAGE_PEAK_VS_AVG_MISMATCH" if is_peak else "RATE_CARD_DRIFT"
                    add_discrepancy(
                        rule_id=rule,
                        severity="HIGH",
                        target_lines=(line,),
                        billed=line.billed_amount,
                        expected=expected,
                        evidence=(
                            f"Bin storage billed {quantize_money(line.billed_amount)} (qty={line.quantity}) "
                            f"against average daily bins {avg_bins:.2f} (peak={peak_bins}); expected {expected}."
                        ),
                    )

    # 8. Carrier rate & DIM weight audit.
    for line in lines:
        if line.line_id in claimed_line_ids or line.billed_amount <= 0:
            continue
        if line.fee_category not in CARRIER_CATEGORIES:
            continue

        order = orders.get(line.order_id) if line.order_id else None
        if order and order.expected_shipping_cost is not None and line.fee_category == "parcel_shipping":
            allowed = (
                order.expected_shipping_cost * (Decimal("1") + rate_card.shipping_tolerance_pct)
                + rate_card.rate_tolerance_abs
            )
            if line.billed_amount > allowed:
                add_discrepancy(
                    rule_id="DIM_WEIGHT_OR_CARRIER_OVERBILL",
                    severity="HIGH",
                    target_lines=(line,),
                    billed=line.billed_amount,
                    expected=order.expected_shipping_cost,
                    evidence=(
                        f"Parcel charge for order '{order.order_id}' (tracking '{line.tracking_number or 'N/A'}') "
                        f"billed {quantize_money(line.billed_amount)} vs expected/quoted "
                        f"{quantize_money(order.expected_shipping_cost)}."
                    ),
                )
                continue

        if order and line.billed_weight is not None:
            expected_wt = _expected_order_weight(order, sku_catalog, rate_card)
            if expected_wt is not None and line.billed_weight > expected_wt * (
                Decimal("1") + rate_card.dim_weight_tolerance_pct
            ):
                if line.fee_category == "carrier_adjustment":
                    add_discrepancy(
                        rule_id="DIM_WEIGHT_OR_CARRIER_OVERBILL",
                        severity="HIGH",
                        target_lines=(line,),
                        billed=line.billed_amount,
                        expected=Decimal("0.00"),
                        evidence=(
                            f"Carrier adjustment '{line.raw_fee_code}' billed {quantize_money(line.billed_amount)} "
                            f"based on billed_weight={line.billed_weight} {rate_card.weight_unit}, exceeding "
                            f"SKU/box expected weight {expected_wt:.2f} {rate_card.weight_unit}."
                        ),
                    )
                else:
                    # Report verifiable weight violation without fabricating arbitrary tariff dollars.
                    add_discrepancy(
                        rule_id="DIM_WEIGHT_OR_CARRIER_OVERBILL",
                        severity="MEDIUM",
                        target_lines=(line,),
                        billed=line.billed_amount,
                        expected=line.billed_amount,
                        recoverable_override=Decimal("0.00"),
                        evidence=(
                            f"Weight/DIM anomaly on order '{order.order_id}': billed_weight={line.billed_weight} "
                            f"{rate_card.weight_unit} exceeds expected {expected_wt:.2f} {rate_card.weight_unit}. "
                            "Attach carrier zone tariff table or expected_shipping_cost to quantify exact recovery."
                        ),
                    )

    total_billed = quantize_money(sum((l.billed_amount for l in lines), Decimal("0.00")))
    total_expected_flagged = quantize_money(
        sum((d.expected_amount for d in discrepancies), Decimal("0.00"))
    )
    total_recoverable = quantize_money(
        sum((d.recoverable_amount for d in discrepancies), Decimal("0.00"))
    )
    urgent_recoverable = quantize_money(
        sum(
            (d.recoverable_amount for d in discrepancies if d.urgency in {"URGENT", "ACTIONABLE"}),
            Decimal("0.00"),
        )
    )
    overcharge_pct = (
        quantize_money((total_recoverable / total_billed) * Decimal("100"))
        if total_billed > 0
        else Decimal("0.00")
    )

    rule_breakdown: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for d in discrepancies:
        rule_breakdown[d.rule_id] = quantize_money(rule_breakdown[d.rule_id] + d.recoverable_amount)

    matched_orders = {l.order_id for l in lines if l.order_id and l.order_id in orders}

    return AuditReport(
        vendor_name=rate_card.vendor_name,
        currency=rate_card.currency,
        audit_date=effective_audit_date,
        total_lines=len(lines),
        total_orders_matched=len(matched_orders),
        total_billed=total_billed,
        total_expected_for_flagged=total_expected_flagged,
        total_recoverable=total_recoverable,
        overcharge_rate_pct=overcharge_pct,
        discrepancies=tuple(discrepancies),
        rule_breakdown=dict(rule_breakdown),
        urgent_recoverable=urgent_recoverable,
        warnings=tuple(warnings),
    )
