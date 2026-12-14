"""Typed domain models for FulfillGuard 3PL and parcel invoice auditing."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

CENT = Decimal("0.01")


def quantize_money(value: Decimal) -> Decimal:
    """Round monetary amounts deterministically to two decimal places."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


CANONICAL_FEE_CATEGORIES = frozenset(
    {
        "base_pick",
        "extra_unit_pick",
        "order_pick_pack",
        "pack_fee",
        "parcel_shipping",
        "carrier_adjustment",
        "storage_pallet",
        "storage_bin",
        "monthly_minimum",
        "accessorial",
        "receiving",
        "return_processing",
        "other",
    }
)

CANCELLED_ORDER_STATUSES = frozenset(
    {
        "cancelled",
        "canceled",
        "voided",
        "void",
        "unfulfilled",
        "refunded_before_ship",
    }
)


@dataclass(frozen=True)
class RateCard:
    """Contracted 3PL and parcel fulfillment rate card."""

    vendor_name: str
    base_pick_fee: Decimal
    extra_unit_pick_fee: Decimal
    pack_fee_per_order: Decimal = Decimal("0.00")
    currency: str = "USD"
    effective_from: date | None = None
    effective_to: date | None = None
    storage_pallet_monthly_rate: Decimal | None = None
    storage_pallet_daily_rate: Decimal | None = None
    storage_bin_monthly_rate: Decimal | None = None
    storage_billing_basis: str = "average_daily"  # "average_daily" or "peak"
    minimum_monthly_fee: Decimal = Decimal("0.00")
    min_monthly_orders_for_waiver: int | None = None
    min_monthly_spend_for_waiver: Decimal | None = None
    dim_divisor: Decimal = Decimal("139")
    packaging_tare_weight: Decimal = Decimal("0.15")
    weight_unit: str = "lb"
    dim_weight_tolerance_pct: Decimal = Decimal("0.05")
    shipping_tolerance_pct: Decimal = Decimal("0.02")
    rate_tolerance_abs: Decimal = Decimal("0.01")
    approved_accessorials: dict[str, Decimal] = field(default_factory=dict)
    receiving_hourly_rate: Decimal | None = None
    return_processing_fee: Decimal | None = None
    dispute_window_days_3pl: int = 30
    dispute_window_days_carrier: int = 180


@dataclass(frozen=True)
class OrderRecord:
    """Storefront or WMS order ground truth."""

    order_id: str
    status: str = "fulfilled"
    units: int = 1
    sku_quantities: dict[str, int] = field(default_factory=dict)
    order_date: date | None = None
    expected_shipping_cost: Decimal | None = None
    expected_weight: Decimal | None = None
    box_dims: tuple[Decimal, Decimal, Decimal] | None = None


@dataclass(frozen=True)
class SkuSpec:
    """SKU physical attributes for weight and dimensional weight validation."""

    sku: str
    unit_weight: Decimal
    length: Decimal = Decimal("0")
    width: Decimal = Decimal("0")
    height: Decimal = Decimal("0")


@dataclass(frozen=True)
class StorageSnapshot:
    """Daily warehouse inventory count snapshot."""

    snapshot_date: date
    pallets: Decimal = Decimal("0")
    bins: Decimal = Decimal("0")


@dataclass(frozen=True)
class InvoiceLine:
    """Normalized 3PL or carrier billing line item."""

    line_id: str
    raw_fee_code: str
    fee_category: str
    billed_amount: Decimal
    quantity: Decimal = Decimal("1")
    unit_rate: Decimal | None = None
    order_id: str = ""
    tracking_number: str = ""
    fee_description: str = ""
    invoice_date: date | None = None
    service_date: date | None = None
    billed_weight: Decimal | None = None
    invoice_number: str = ""
    raw_row: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MappingSpec:
    """Schema mapping between raw CSV columns/fee codes and canonical models."""

    column_map: dict[str, str] = field(default_factory=dict)
    fee_code_map: dict[str, str] = field(default_factory=dict)
    source: str = "heuristic"
    confidence: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Discrepancy:
    """Single auditable billing discrepancy with deterministic dollar proof."""

    discrepancy_id: str
    rule_id: str
    severity: str  # "HIGH", "MEDIUM", "LOW"
    line_ids: tuple[str, ...]
    order_id: str
    tracking_number: str
    raw_fee_code: str
    fee_category: str
    billed_amount: Decimal
    expected_amount: Decimal
    recoverable_amount: Decimal
    evidence: str
    dispute_deadline: date | None = None
    days_remaining: int | None = None
    urgency: str = "OPEN"  # "EXPIRED", "URGENT", "ACTIONABLE", "OPEN"

    def to_dict(self) -> dict[str, Any]:
        """Serialize discrepancy to JSON-safe primitives."""
        return {
            "discrepancy_id": self.discrepancy_id,
            "rule_id": self.rule_id,
            "severity": self.severity,
            "line_ids": list(self.line_ids),
            "order_id": self.order_id,
            "tracking_number": self.tracking_number,
            "raw_fee_code": self.raw_fee_code,
            "fee_category": self.fee_category,
            "billed_amount": str(quantize_money(self.billed_amount)),
            "expected_amount": str(quantize_money(self.expected_amount)),
            "recoverable_amount": str(quantize_money(self.recoverable_amount)),
            "evidence": self.evidence,
            "dispute_deadline": self.dispute_deadline.isoformat()
            if self.dispute_deadline
            else None,
            "days_remaining": self.days_remaining,
            "urgency": self.urgency,
        }


@dataclass(frozen=True)
class AuditReport:
    """Complete deterministic audit report for a billing cycle."""

    vendor_name: str
    currency: str
    audit_date: date
    total_lines: int
    total_orders_matched: int
    total_billed: Decimal
    total_expected_for_flagged: Decimal
    total_recoverable: Decimal
    overcharge_rate_pct: Decimal
    discrepancies: tuple[Discrepancy, ...]
    rule_breakdown: dict[str, Decimal]
    urgent_recoverable: Decimal
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialize complete audit report to JSON-safe dictionary."""
        return {
            "vendor_name": self.vendor_name,
            "currency": self.currency,
            "audit_date": self.audit_date.isoformat(),
            "summary": {
                "total_lines": self.total_lines,
                "total_orders_matched": self.total_orders_matched,
                "total_billed": str(quantize_money(self.total_billed)),
                "total_expected_for_flagged": str(
                    quantize_money(self.total_expected_for_flagged)
                ),
                "total_recoverable": str(quantize_money(self.total_recoverable)),
                "overcharge_rate_pct": str(self.overcharge_rate_pct),
                "discrepancy_count": len(self.discrepancies),
                "urgent_recoverable": str(quantize_money(self.urgent_recoverable)),
            },
            "rule_breakdown": {
                k: str(quantize_money(v)) for k, v in self.rule_breakdown.items()
            },
            "discrepancies": [d.to_dict() for d in self.discrepancies],
            "warnings": list(self.warnings),
        }
