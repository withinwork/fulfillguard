"""Deterministic loaders and parsers for rate cards, 3PL invoices, orders, SKUs, and storage."""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .mapper import classify_fee_code, infer_column_mapping, normalize_token
from .models import (
    InvoiceLine,
    MappingSpec,
    OrderRecord,
    RateCard,
    SkuSpec,
    StorageSnapshot,
)
from .presets import detect_preset, resolve_preset_mapping


def parse_decimal(value: Any, default: Decimal | None = None) -> Decimal | None:
    """Parse monetary or numeric strings safely into Decimal (supports '$1,234.50' and '(12.34)')."""
    if value is None:
        return default
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))

    text = str(value).strip()
    if not text or text.lower() in {"na", "n/a", "null", "none", "-"}:
        return default

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()

    for token in ("$", "€", "£", "USD", "EUR", "GBP", "CAD", "AUD", ","):
        text = text.replace(token, "")
    text = re.sub(r"-\s+", "-", text.strip())
    if not text:
        return default

    try:
        parsed = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Cannot parse decimal from {value!r}") from exc

    return -parsed if negative else parsed


def _parse_single_date(text: str) -> date | None:
    """Attempt to parse a single date token across ISO, US slash, and FedEx MMM-DD-YYYY formats."""
    cleaned = text.strip()
    if not cleaned:
        return None

    iso_candidate = cleaned.replace("Z", "+00:00")
    try:
        return date.fromisoformat(iso_candidate[:10])
    except ValueError:
        pass

    titled = cleaned[:11].title()
    for fmt, length in (
        ("%b-%d-%Y", 11),
        ("%d-%b-%Y", 11),
        ("%m/%d/%Y", 10),
        ("%Y/%m/%d", 10),
        ("%m-%d-%Y", 10),
    ):
        sample = titled[:length] if "%b" in fmt else cleaned[:length]
        try:
            return datetime.strptime(sample, fmt).date()
        except ValueError:
            continue

    return None


def parse_date(value: Any) -> date | None:
    """Parse ISO dates, ISO datetimes, FedEx MMM-DD-YYYY, US dates, or date ranges safely."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()

    text = str(value).strip()
    if not text or text.lower() in {"na", "n/a", "null", "none", "-"}:
        return None

    # Support date ranges such as ShipBob Charge For Date: "2026-11-01 - 2026-11-30" or "... to ..."
    for sep in (" - ", " to ", " – "):
        if sep in text:
            parts = [p.strip() for p in text.split(sep) if p.strip()]
            for part in reversed(parts):
                parsed = _parse_single_date(part)
                if parsed is not None:
                    return parsed

    direct = _parse_single_date(text)
    if direct is not None:
        return direct

    raise ValueError(f"Cannot parse date from {value!r}")


def normalize_order_id(value: Any) -> str:
    """Normalize order identifiers such as '#1042' and '1042' to match consistently."""
    if value is None:
        return ""
    text = str(value).strip()
    if text.startswith("#"):
        text = text[1:].strip()
    return text


def load_rate_card(path: str | Path) -> RateCard:
    """Load and validate a JSON rate card specification."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    approved = {
        normalize_token(k): parse_decimal(v, Decimal("0")) or Decimal("0")
        for k, v in raw.get("approved_accessorials", {}).items()
    }

    return RateCard(
        vendor_name=str(raw["vendor_name"]),
        base_pick_fee=parse_decimal(raw["base_pick_fee"]) or Decimal("0"),
        extra_unit_pick_fee=parse_decimal(raw.get("extra_unit_pick_fee"), Decimal("0")) or Decimal("0"),
        pack_fee_per_order=parse_decimal(raw.get("pack_fee_per_order"), Decimal("0")) or Decimal("0"),
        currency=str(raw.get("currency", "USD")),
        effective_from=parse_date(raw.get("effective_from")),
        effective_to=parse_date(raw.get("effective_to")),
        storage_pallet_monthly_rate=parse_decimal(raw.get("storage_pallet_monthly_rate")),
        storage_pallet_daily_rate=parse_decimal(raw.get("storage_pallet_daily_rate")),
        storage_bin_monthly_rate=parse_decimal(raw.get("storage_bin_monthly_rate")),
        storage_billing_basis=str(raw.get("storage_billing_basis", "average_daily")),
        minimum_monthly_fee=parse_decimal(raw.get("minimum_monthly_fee"), Decimal("0")) or Decimal("0"),
        min_monthly_orders_for_waiver=(
            int(raw["min_monthly_orders_for_waiver"])
            if raw.get("min_monthly_orders_for_waiver") is not None
            else None
        ),
        min_monthly_spend_for_waiver=parse_decimal(raw.get("min_monthly_spend_for_waiver")),
        dim_divisor=parse_decimal(raw.get("dim_divisor"), Decimal("139")) or Decimal("139"),
        packaging_tare_weight=parse_decimal(raw.get("packaging_tare_weight"), Decimal("0.15"))
        or Decimal("0.15"),
        weight_unit=str(raw.get("weight_unit", "lb")),
        dim_weight_tolerance_pct=parse_decimal(
            raw.get("dim_weight_tolerance_pct"), Decimal("0.05")
        )
        or Decimal("0.05"),
        shipping_tolerance_pct=parse_decimal(raw.get("shipping_tolerance_pct"), Decimal("0.02"))
        or Decimal("0.02"),
        rate_tolerance_abs=parse_decimal(raw.get("rate_tolerance_abs"), Decimal("0.01"))
        or Decimal("0.01"),
        approved_accessorials=approved,
        receiving_hourly_rate=parse_decimal(raw.get("receiving_hourly_rate")),
        return_processing_fee=parse_decimal(raw.get("return_processing_fee")),
        dispute_window_days_3pl=int(raw.get("dispute_window_days_3pl", 30)),
        dispute_window_days_carrier=int(raw.get("dispute_window_days_carrier", 180)),
    )


def load_mapping_spec(path: str | Path) -> MappingSpec:
    """Load an explicit JSON MappingSpec file."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return MappingSpec(
        column_map={str(k): str(v) for k, v in raw.get("column_map", {}).items()},
        fee_code_map={str(k): str(v) for k, v in raw.get("fee_code_map", {}).items()},
        source=str(raw.get("source", "manual")),
        confidence={str(k): float(v) for k, v in raw.get("confidence", {}).items()},
        warnings=[str(w) for w in raw.get("warnings", [])],
    )


def load_invoice_csv(
    path: str | Path,
    rate_card: RateCard | None = None,
    mapping: MappingSpec | None = None,
    preset: str = "auto",
) -> tuple[list[InvoiceLine], MappingSpec]:
    """Load and normalize a 3PL or carrier invoice CSV into InvoiceLine records."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"Invoice CSV has no headers: {path}")
        if mapping is not None:
            spec = mapping
        elif preset.lower() == "none":
            spec = infer_column_mapping(reader.fieldnames, schema_kind="invoice")
        elif preset.lower() == "auto":
            detected = detect_preset(reader.fieldnames)
            spec = (
                resolve_preset_mapping(detected.name, reader.fieldnames)
                if detected is not None
                else infer_column_mapping(reader.fieldnames, schema_kind="invoice")
            )
        else:
            spec = resolve_preset_mapping(preset, reader.fieldnames)
        col = spec.column_map
        if "billed_amount" not in col:
            raise ValueError(
                f"Could not locate billed amount column in {path}. Headers: {reader.fieldnames}"
            )

        approved_codes = rate_card.approved_accessorials.keys() if rate_card else ()
        lines: list[InvoiceLine] = []

        for idx, row in enumerate(reader, start=1):
            billed = parse_decimal(row.get(col["billed_amount"]))
            if billed is None:
                continue

            raw_code = str(row.get(col.get("raw_fee_code", ""), "") or "").strip()
            fee_desc = str(row.get(col.get("fee_description", ""), "") or "").strip()
            if not raw_code:
                raw_code = fee_desc or f"LINE_{idx}"

            qty = parse_decimal(row.get(col.get("quantity", "")), Decimal("1")) or Decimal("1")
            unit_rate = parse_decimal(row.get(col.get("unit_rate", "")))
            billed_weight = parse_decimal(row.get(col.get("billed_weight", "")))
            line_id = str(row.get(col.get("line_id", ""), "") or f"L{idx:04d}").strip()
            order_id = normalize_order_id(row.get(col.get("order_id", ""), ""))
            tracking = str(row.get(col.get("tracking_number", ""), "") or "").strip()
            inv_no = str(row.get(col.get("invoice_number", ""), "") or "").strip()
            inv_date = parse_date(row.get(col.get("invoice_date", "")))
            svc_date = parse_date(row.get(col.get("service_date", "")))

            category = classify_fee_code(
                raw_fee_code=raw_code,
                fee_description=fee_desc,
                approved_accessorials=approved_codes,
                explicit_map=spec.fee_code_map,
            )

            lines.append(
                InvoiceLine(
                    line_id=line_id,
                    raw_fee_code=raw_code,
                    fee_category=category,
                    billed_amount=billed,
                    quantity=qty,
                    unit_rate=unit_rate,
                    order_id=order_id,
                    tracking_number=tracking,
                    fee_description=fee_desc,
                    invoice_date=inv_date,
                    service_date=svc_date,
                    billed_weight=billed_weight,
                    invoice_number=inv_no,
                    raw_row=dict(row),
                )
            )

    return lines, spec


def load_orders_csv(
    path: str | Path,
    mapping: MappingSpec | None = None,
) -> dict[str, OrderRecord]:
    """Load storefront orders CSV (supports both simplified exports and multi-row Shopify CSVs)."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"Orders CSV has no headers: {path}")
        spec = mapping or infer_column_mapping(reader.fieldnames, schema_kind="orders")
        col = spec.column_map
        if "order_id" not in col:
            raise ValueError(
                f"Could not locate order_id column in {path}. Headers: {reader.fieldnames}"
            )

        grouped_units: dict[str, int] = defaultdict(int)
        grouped_skus: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        grouped_status: dict[str, str] = {}
        grouped_date: dict[str, date | None] = {}
        grouped_ship_cost: dict[str, Decimal | None] = {}
        grouped_weight: dict[str, Decimal | None] = {}
        grouped_box: dict[str, tuple[Decimal, Decimal, Decimal] | None] = {}

        for row in reader:
            oid = normalize_order_id(row.get(col["order_id"], ""))
            if not oid:
                continue

            raw_units = parse_decimal(row.get(col.get("units", "")), Decimal("1")) or Decimal("1")
            units_int = max(0, int(raw_units))
            grouped_units[oid] += units_int

            sku_val = str(row.get(col.get("sku", ""), "") or "").strip()
            if sku_val and units_int > 0:
                grouped_skus[oid][sku_val] += units_int

            cancelled_at = str(row.get(col.get("cancelled_at", ""), "") or "").strip()
            raw_status = str(row.get(col.get("status", ""), "") or "").strip().lower()
            if cancelled_at and raw_status != "fulfilled":
                grouped_status[oid] = "cancelled"
            elif raw_status and oid not in grouped_status:
                grouped_status[oid] = raw_status

            if oid not in grouped_date:
                grouped_date[oid] = parse_date(row.get(col.get("order_date", "")))
            if oid not in grouped_ship_cost or grouped_ship_cost[oid] is None:
                grouped_ship_cost[oid] = parse_decimal(
                    row.get(col.get("expected_shipping_cost", ""))
                )
            if oid not in grouped_weight or grouped_weight[oid] is None:
                grouped_weight[oid] = parse_decimal(row.get(col.get("expected_weight", "")))

            dims_raw = str(row.get(col.get("box_dims", ""), "") or "").strip()
            if dims_raw and oid not in grouped_box:
                parts = [parse_decimal(p) for p in dims_raw.lower().replace("×", "x").split("x")]
                if len(parts) == 3 and all(p is not None and p > 0 for p in parts):
                    grouped_box[oid] = (parts[0], parts[1], parts[2])  # type: ignore[arg-type]

        orders: dict[str, OrderRecord] = {}
        for oid in grouped_units:
            orders[oid] = OrderRecord(
                order_id=oid,
                status=grouped_status.get(oid, "fulfilled"),
                units=max(1, grouped_units[oid]) if grouped_units[oid] > 0 else 0,
                sku_quantities=dict(grouped_skus[oid]),
                order_date=grouped_date.get(oid),
                expected_shipping_cost=grouped_ship_cost.get(oid),
                expected_weight=grouped_weight.get(oid),
                box_dims=grouped_box.get(oid),
            )
        return orders


def load_sku_catalog_csv(path: str | Path) -> dict[str, SkuSpec]:
    """Load SKU weights and dimensions from CSV."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"SKU catalog CSV has no headers: {path}")
        norm_map = {normalize_token(h): h for h in reader.fieldnames}
        sku_col = norm_map.get("sku") or norm_map.get("item_sku")
        weight_col = (
            norm_map.get("unit_weight")
            or norm_map.get("weight")
            or norm_map.get("weight_lb")
            or norm_map.get("weight_lbs")
        )
        if not sku_col or not weight_col:
            raise ValueError(f"SKU catalog requires 'sku' and 'unit_weight' columns: {path}")

        catalog: dict[str, SkuSpec] = {}
        for row in reader:
            sku = str(row.get(sku_col, "") or "").strip()
            if not sku:
                continue
            wt = parse_decimal(row.get(weight_col), Decimal("0")) or Decimal("0")
            length = parse_decimal(row.get(norm_map.get("length", "") or ""), Decimal("0")) or Decimal("0")
            width = parse_decimal(row.get(norm_map.get("width", "") or ""), Decimal("0")) or Decimal("0")
            height = parse_decimal(row.get(norm_map.get("height", "") or ""), Decimal("0")) or Decimal("0")
            catalog[sku] = SkuSpec(
                sku=sku,
                unit_weight=wt,
                length=length,
                width=width,
                height=height,
            )
        return catalog


def load_storage_snapshots_csv(path: str | Path) -> list[StorageSnapshot]:
    """Load daily pallet/bin inventory snapshots for peak vs average storage auditing."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"Storage CSV has no headers: {path}")
        norm_map = {normalize_token(h): h for h in reader.fieldnames}
        date_col = norm_map.get("snapshot_date") or norm_map.get("date")
        pallets_col = norm_map.get("pallets") or norm_map.get("pallet_count")
        bins_col = norm_map.get("bins") or norm_map.get("bin_count")
        if not date_col:
            raise ValueError(f"Storage CSV requires a date column: {path}")

        snapshots: list[StorageSnapshot] = []
        for row in reader:
            dt = parse_date(row.get(date_col))
            if dt is None:
                continue
            pallets = parse_decimal(row.get(pallets_col or ""), Decimal("0")) or Decimal("0")
            bins = parse_decimal(row.get(bins_col or ""), Decimal("0")) or Decimal("0")
            snapshots.append(StorageSnapshot(snapshot_date=dt, pallets=pallets, bins=bins))
        return snapshots
