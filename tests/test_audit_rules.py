"""Unit tests for FulfillGuard deterministic 3PL & parcel audit rules."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from fulfillguard.audit import audit_invoice
from fulfillguard.models import (
    InvoiceLine,
    OrderRecord,
    RateCard,
    SkuSpec,
    StorageSnapshot,
)


def make_rate_card(**overrides: object) -> RateCard:
    defaults: dict[str, object] = {
        "vendor_name": "Test 3PL",
        "base_pick_fee": Decimal("2.50"),
        "extra_unit_pick_fee": Decimal("0.45"),
        "pack_fee_per_order": Decimal("0.35"),
        "storage_pallet_monthly_rate": Decimal("18.00"),
        "storage_bin_monthly_rate": Decimal("2.00"),
        "storage_billing_basis": "average_daily",
        "minimum_monthly_fee": Decimal("500.00"),
        "min_monthly_orders_for_waiver": 5,
        "approved_accessorials": {"kitting_insert": Decimal("0.25")},
        "receiving_hourly_rate": Decimal("45.00"),
        "return_processing_fee": Decimal("3.00"),
        "dispute_window_days_3pl": 30,
        "dispute_window_days_carrier": 180,
    }
    defaults.update(overrides)
    return RateCard(**defaults)  # type: ignore[arg-type]


class AuditRulesTests(unittest.TestCase):
    def test_clean_invoice_has_zero_discrepancies(self) -> None:
        rc = make_rate_card(min_monthly_orders_for_waiver=None)
        orders = {
            "1001": OrderRecord(
                order_id="1001",
                status="fulfilled",
                units=3,
                expected_shipping_cost=Decimal("8.50"),
            )
        }
        lines = [
            InvoiceLine("L1", "ORDER_FULFILLMENT", "order_pick_pack", Decimal("3.75"), Decimal("1"), order_id="1001"),
            InvoiceLine("L2", "PARCEL_SHIPPING", "parcel_shipping", Decimal("8.50"), Decimal("1"), order_id="1001", tracking_number="1Z1001"),
            InvoiceLine("L3", "KITTING_INSERT", "accessorial", Decimal("0.25"), Decimal("1"), order_id="1001"),
        ]
        report = audit_invoice(lines, rc, orders=orders, audit_date=date(2026, 12, 1))
        self.assertEqual(len(report.discrepancies), 0)
        self.assertEqual(report.total_recoverable, Decimal("0.00"))

    def test_rate_card_drift_and_penny_tolerance(self) -> None:
        rc = make_rate_card()
        lines = [
            InvoiceLine("L1", "BASE_PICK", "base_pick", Decimal("2.51"), Decimal("1"), order_id="1001"),  # within $0.01 tol
            InvoiceLine("L2", "BASE_PICK", "base_pick", Decimal("2.95"), Decimal("1"), order_id="1002"),  # over by $0.45
            InvoiceLine("L3", "KITTING_INSERT", "accessorial", Decimal("1.00"), Decimal("2"), order_id="1003"),  # 2 * 0.25 = 0.50
            InvoiceLine("L4", "RECEIVING", "receiving", Decimal("120.00"), Decimal("2"), unit_rate=Decimal("45.00")),
        ]
        report = audit_invoice(lines, rc)
        self.assertEqual(len(report.discrepancies), 3)
        self.assertEqual(report.discrepancies[0].rule_id, "RATE_CARD_DRIFT")
        self.assertEqual(report.discrepancies[0].recoverable_amount, Decimal("0.45"))
        self.assertEqual(report.discrepancies[1].recoverable_amount, Decimal("0.50"))
        self.assertEqual(report.discrepancies[2].recoverable_amount, Decimal("30.00"))
        self.assertEqual(report.total_recoverable, Decimal("30.95"))

    def test_bundle_double_base_pick_multi_row_and_combined(self) -> None:
        rc = make_rate_card()
        orders = {
            "2001": OrderRecord(order_id="2001", status="fulfilled", units=3),
            "2002": OrderRecord(order_id="2002", status="fulfilled", units=3),
        }
        lines = [
            # Order 2001: split into 3 base_pick rows instead of 1 base + 2 extra
            InvoiceLine("L1", "BASE_PICK", "base_pick", Decimal("2.50"), Decimal("1"), order_id="2001"),
            InvoiceLine("L2", "BASE_PICK", "base_pick", Decimal("2.50"), Decimal("1"), order_id="2001"),
            InvoiceLine("L3", "BASE_PICK", "base_pick", Decimal("2.50"), Decimal("1"), order_id="2001"),
            # Order 2002: single combined row billed 3x base ($7.50 + $0.35 pack = $7.85 vs expected $3.75)
            InvoiceLine("L4", "ORDER_FULFILLMENT", "order_pick_pack", Decimal("7.85"), Decimal("1"), order_id="2002"),
        ]
        report = audit_invoice(lines, rc, orders=orders)
        self.assertEqual(len(report.discrepancies), 2)
        self.assertTrue(all(d.rule_id == "BUNDLE_DOUBLE_BASE_PICK" for d in report.discrepancies))
        self.assertEqual(report.discrepancies[0].recoverable_amount, Decimal("5.00"))
        self.assertEqual(report.discrepancies[1].recoverable_amount, Decimal("4.10"))
        self.assertEqual(report.total_recoverable, Decimal("9.10"))

    def test_cancelled_order_billing_does_not_double_count_drift(self) -> None:
        rc = make_rate_card()
        orders = {"3001": OrderRecord(order_id="3001", status="cancelled", units=1)}
        lines = [
            # Even though 3.50 > 2.50 base_pick, full 3.50 is cancelled charge and must NOT double-count drift.
            InvoiceLine("L1", "BASE_PICK", "base_pick", Decimal("3.50"), Decimal("1"), order_id="3001"),
            # Return processing on a cancelled/returned order is NOT in fulfillment outbound category.
            InvoiceLine("L2", "RMA_RETURN", "return_processing", Decimal("3.00"), Decimal("1"), order_id="3001"),
        ]
        report = audit_invoice(lines, rc, orders=orders)
        self.assertEqual(len(report.discrepancies), 1)
        self.assertEqual(report.discrepancies[0].rule_id, "CANCELLED_OR_UNSHIPPED_BILLING")
        self.assertEqual(report.discrepancies[0].recoverable_amount, Decimal("3.50"))
        self.assertEqual(report.total_recoverable, Decimal("3.50"))

    def test_duplicate_charges_same_and_prior_period_without_false_positive(self) -> None:
        rc = make_rate_card()
        prior = [
            InvoiceLine("P1", "PARCEL_SHIPPING", "parcel_shipping", Decimal("7.25"), Decimal("1"), order_id="4000", tracking_number="1Z4000"),
        ]
        lines = [
            # Legit shipment + carrier adjustment sharing same tracking number should NOT trigger duplicate!
            InvoiceLine("L1", "PARCEL_SHIPPING", "parcel_shipping", Decimal("6.20"), Decimal("1"), order_id="4001", tracking_number="1Z4001"),
            InvoiceLine("L2", "RESI_ADJ", "carrier_adjustment", Decimal("4.00"), Decimal("1"), order_id="4001", tracking_number="1Z4001"),
            # True duplicate tracking shipping line
            InvoiceLine("L3", "PARCEL_SHIPPING", "parcel_shipping", Decimal("6.20"), Decimal("1"), order_id="4001", tracking_number="1Z4001"),
            # Cross-period duplicate from prior invoice
            InvoiceLine("L4", "PARCEL_SHIPPING", "parcel_shipping", Decimal("7.25"), Decimal("1"), order_id="4000", tracking_number="1Z4000"),
        ]
        report = audit_invoice(lines, rc, prior_lines=prior)
        self.assertEqual(len(report.discrepancies), 2)
        self.assertTrue(all(d.rule_id == "DUPLICATE_CHARGE" for d in report.discrepancies))
        self.assertEqual(report.total_recoverable, Decimal("13.45"))

    def test_uncontracted_fee_and_min_waiver_violation(self) -> None:
        rc = make_rate_card(min_monthly_orders_for_waiver=2)
        orders = {
            "5001": OrderRecord(order_id="5001", status="fulfilled", units=1),
            "5002": OrderRecord(order_id="5002", status="fulfilled", units=1),
        }
        lines = [
            InvoiceLine("L1", "TECH_PORTAL_FEE", "other", Decimal("49.00"), Decimal("1")),
            InvoiceLine("L2", "MONTHLY_MINIMUM", "monthly_minimum", Decimal("500.00"), Decimal("1")),
        ]
        report = audit_invoice(lines, rc, orders=orders)
        rules = {d.rule_id: d.recoverable_amount for d in report.discrepancies}
        self.assertEqual(rules["UNCONTRACTED_FEE_CODE"], Decimal("49.00"))
        self.assertEqual(rules["MIN_FEE_WAIVER_VIOLATION"], Decimal("500.00"))
        self.assertEqual(report.total_recoverable, Decimal("549.00"))

    def test_storage_peak_vs_average_daily(self) -> None:
        rc = make_rate_card(storage_pallet_monthly_rate=Decimal("20.00"), storage_billing_basis="average_daily")
        snapshots = [
            StorageSnapshot(date(2026, 11, 1), pallets=Decimal("10"), bins=Decimal("50")),
            StorageSnapshot(date(2026, 11, 15), pallets=Decimal("10"), bins=Decimal("50")),
            StorageSnapshot(date(2026, 11, 30), pallets=Decimal("40"), bins=Decimal("80")),
        ]
        # Average pallets = 20, Peak = 40 -> Expected = $400.00, Peak billed = $800.00
        lines = [
            InvoiceLine("L1", "PALLET_STORAGE", "storage_pallet", Decimal("800.00"), Decimal("40")),
        ]
        report = audit_invoice(lines, rc, storage_snapshots=snapshots)
        self.assertEqual(len(report.discrepancies), 1)
        self.assertEqual(report.discrepancies[0].rule_id, "STORAGE_PEAK_VS_AVG_MISMATCH")
        self.assertEqual(report.discrepancies[0].expected_amount, Decimal("400.00"))
        self.assertEqual(report.discrepancies[0].recoverable_amount, Decimal("400.00"))

    def test_dim_weight_and_carrier_overbill(self) -> None:
        rc = make_rate_card(dim_divisor=Decimal("139"), packaging_tare_weight=Decimal("0.15"))
        skus = {
            "HAT-01": SkuSpec("HAT-01", unit_weight=Decimal("0.50"), length=Decimal("8"), width=Decimal("6"), height=Decimal("4")),
        }
        # DIM weight for 8*6*4 = 192 / 139 = 1.381 lb (> 0.65 lb actual+tare)
        orders = {
            "6001": OrderRecord(order_id="6001", status="fulfilled", units=1, sku_quantities={"HAT-01": 1}, expected_shipping_cost=Decimal("6.00")),
            "6002": OrderRecord(order_id="6002", status="fulfilled", units=1, sku_quantities={"HAT-01": 1}),
            "6003": OrderRecord(order_id="6003", status="fulfilled", units=1, sku_quantities={"HAT-01": 1}),
        }
        lines = [
            # 6001: Quoted $6.00 vs billed $9.50 -> exact $3.50 overcharge
            InvoiceLine("L1", "PARCEL_SHIPPING", "parcel_shipping", Decimal("9.50"), Decimal("1"), order_id="6001", tracking_number="T1"),
            # 6002: Clean DIM weight (1.40 lb <= 1.381 * 1.05 = 1.45) -> NO false positive
            InvoiceLine("L2", "DIM_CORR", "carrier_adjustment", Decimal("12.00"), Decimal("1"), order_id="6002", tracking_number="T2", billed_weight=Decimal("1.40")),
            # 6003: Grossly inflated DIM weight 5.0 lb -> recoverable full adjustment fee $12.00
            InvoiceLine("L3", "DIM_CORR", "carrier_adjustment", Decimal("12.00"), Decimal("1"), order_id="6003", tracking_number="T3", billed_weight=Decimal("5.00")),
        ]
        report = audit_invoice(lines, rc, orders=orders, sku_catalog=skus)
        self.assertEqual(len(report.discrepancies), 2)
        self.assertEqual(report.total_recoverable, Decimal("15.50"))

    def test_dispute_window_urgency_tiers(self) -> None:
        rc = make_rate_card(dispute_window_days_3pl=30, dispute_window_days_carrier=180)
        lines = [
            InvoiceLine("L1", "TECH_FEE", "other", Decimal("10.00"), invoice_date=date(2026, 11, 15)),
            InvoiceLine("L2", "OLD_FEE", "other", Decimal("10.00"), invoice_date=date(2026, 10, 1)),
            InvoiceLine("L3", "DIM_CORR", "carrier_adjustment", Decimal("10.00"), order_id="7001", invoice_date=date(2026, 11, 15), billed_weight=Decimal("5.0")),
        ]
        orders = {"7001": OrderRecord("7001", expected_weight=Decimal("1.0"))}
        # On 2026-12-10: 3PL Nov 15 deadline is Dec 15 (5 days -> URGENT); Oct 1 deadline expired; carrier deadline is May 14 (OPEN)
        report = audit_invoice(lines, rc, orders=orders, audit_date=date(2026, 12, 10))
        urgencies = {d.line_ids[0]: d.urgency for d in report.discrepancies}
        self.assertEqual(urgencies["L1"], "URGENT")
        self.assertEqual(urgencies["L2"], "EXPIRED")
        self.assertEqual(urgencies["L3"], "OPEN")


if __name__ == "__main__":
    unittest.main()
