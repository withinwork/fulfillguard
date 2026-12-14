"""Built-in CSV schema presets for major overseas 3PLs and parcel carriers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .mapper import infer_column_mapping, normalize_token
from .models import MappingSpec


@dataclass(frozen=True)
class VendorPreset:
    """Column and fee-code preset for a known 3PL or parcel carrier CSV export."""

    name: str
    display_name: str
    kind: str  # "3pl" or "carrier"
    description: str
    signature_headers: tuple[str, ...]
    column_aliases: dict[str, tuple[str, ...]]
    fee_code_map: dict[str, str]
    default_dispute_window_days: int
    export_notes: str

    def to_dict(self) -> dict[str, object]:
        """Serialize preset metadata to JSON-safe dictionary."""
        return {
            "name": self.name,
            "display_name": self.display_name,
            "kind": self.kind,
            "description": self.description,
            "signature_headers": list(self.signature_headers),
            "column_aliases": {k: list(v) for k, v in self.column_aliases.items()},
            "fee_code_map": dict(self.fee_code_map),
            "default_dispute_window_days": self.default_dispute_window_days,
            "export_notes": self.export_notes,
        }


PRESETS: dict[str, VendorPreset] = {
    "shipbob": VendorPreset(
        name="shipbob",
        display_name="ShipBob (Transactions History CSV)",
        kind="3pl",
        description="ShipBob Finances > Transactions itemized CSV export.",
        signature_headers=("Store Order ID", "Charge For Date", "Fee Type", "Transaction ID"),
        column_aliases={
            "line_id": ("Transaction ID",),
            "invoice_number": ("Invoice ID", "Billing Order Number"),
            "invoice_date": ("Invoice Date",),
            "service_date": ("Charge For Date", "Transaction Date"),
            "order_id": ("Store Order ID", "Order ID", "Reference ID", "Shipment ID"),
            "tracking_number": ("Tracking Number", "Tracking ID"),
            "raw_fee_code": ("Fee Type", "Invoice Type"),
            "fee_description": ("Additional Details", "Transaction Type", "Description"),
            "quantity": ("Quantity", "Units"),
            "unit_rate": ("Unit Rate", "Rate"),
            "billed_amount": ("Amount", "Total"),
            "billed_weight": ("Billable Weight", "Weight"),
        },
        fee_code_map={
            "Fulfillment": "order_pick_pack",
            "Order Fulfillment": "order_pick_pack",
            "Base Pick": "base_pick",
            "Per Pick Fee": "extra_unit_pick",
            "Additional Pick Fee": "extra_unit_pick",
            "Shipping": "parcel_shipping",
            "Label": "parcel_shipping",
            "Warehousing Fee": "storage_pallet",
            "Pallet Storage": "storage_pallet",
            "Bin Storage": "storage_bin",
            "Shelf Storage": "storage_bin",
            "WRO Receiving Fee": "receiving",
            "Receiving": "receiving",
            "Return to Sender": "return_processing",
            "Return Processing": "return_processing",
            "Account Minimum": "monthly_minimum",
            "Minimum Fee": "monthly_minimum",
            "DIM Adjustment": "carrier_adjustment",
            "Address Correction": "carrier_adjustment",
        },
        default_dispute_window_days=30,
        export_notes=(
            "Export from ShipBob Dashboard > Finances > Transactions (filter Invoice Status = Invoiced "
            "and enable Transaction ID, Invoice ID, Store Order ID, Charge For Date, Fee Type, Amount)."
        ),
    ),
    "shiphero": VendorPreset(
        name="shiphero",
        display_name="ShipHero (3PL Billing Invoice CSV)",
        kind="3pl",
        description="ShipHero itemized 3PL billing CSV export.",
        signature_headers=("Order Number", "Fee Type", "Total", "Warehouse"),
        column_aliases={
            "line_id": ("Line ID", "Transaction ID", "ID"),
            "invoice_number": ("Invoice ID", "Invoice Number", "Bill ID"),
            "invoice_date": ("Invoice Date", "Bill Date"),
            "service_date": ("Date", "Created At", "Ship Date"),
            "order_id": ("Order Number", "Order ID"),
            "tracking_number": ("Tracking Number", "Tracking"),
            "raw_fee_code": ("Fee Type", "Fee", "Charge Type"),
            "fee_description": ("Description", "Fee Description", "Notes"),
            "quantity": ("Quantity", "Qty"),
            "unit_rate": ("Rate", "Unit Price", "Price"),
            "billed_amount": ("Total", "Amount", "Bill Amount", "Cost"),
            "billed_weight": ("Weight", "Billed Weight"),
        },
        fee_code_map={
            "Order Base Fee": "base_pick",
            "First Pick": "base_pick",
            "Picking Fee": "base_pick",
            "Additional Pick": "extra_unit_pick",
            "Additional Item Pick": "extra_unit_pick",
            "Order Fulfillment": "order_pick_pack",
            "Box Fee": "pack_fee",
            "Packaging": "pack_fee",
            "Label Cost": "parcel_shipping",
            "Shipping": "parcel_shipping",
            "Pallet Storage": "storage_pallet",
            "Storage Fee": "storage_pallet",
            "Bin Storage": "storage_bin",
            "Shelf Storage": "storage_bin",
            "Receiving Fee": "receiving",
            "Return Fee": "return_processing",
            "Monthly Minimum": "monthly_minimum",
        },
        default_dispute_window_days=30,
        export_notes="Export itemized invoice CSV from ShipHero 3PL Billing > Invoices.",
    ),
    "extensiv": VendorPreset(
        name="extensiv",
        display_name="Extensiv / 3PL Central (Billing Manager CSV)",
        kind="3pl",
        description="Extensiv 3PL Warehouse Manager Billing Wizard / Charges Grid CSV export.",
        signature_headers=("Charge Label", "Total Charge", "Confirmed Date", "Reference Number"),
        column_aliases={
            "line_id": ("Transaction ID", "Charge ID"),
            "invoice_number": ("Invoice Number", "Invoice ID"),
            "invoice_date": ("Invoice Date", "Billing Period"),
            "service_date": ("Confirmed Date", "Transaction Date"),
            "order_id": ("Reference Number", "Ref ID", "Order Number"),
            "tracking_number": ("Tracking Number", "Tracking No"),
            "raw_fee_code": ("Charge Label", "Charge Type"),
            "fee_description": ("Notes", "Comments", "Description"),
            "quantity": ("Quantity", "Volume"),
            "unit_rate": ("Rate", "Unit Cost"),
            "billed_amount": ("Total Charge", "Amount"),
            "billed_weight": ("Weight", "Billed Weight"),
        },
        fee_code_map={
            "Outbound Order Fee": "base_pick",
            "Order Handling": "base_pick",
            "Each Pick": "extra_unit_pick",
            "Additional Pick": "extra_unit_pick",
            "Pick and Pack": "order_pick_pack",
            "Pack Fee": "pack_fee",
            "Pallet Storage": "storage_pallet",
            "Recurring Storage": "storage_pallet",
            "Bin Storage": "storage_bin",
            "Pallet Handling": "receiving",
            "Inbound Receiving": "receiving",
            "Small Parcel": "parcel_shipping",
            "Freight": "parcel_shipping",
            "Minimum Billing": "monthly_minimum",
        },
        default_dispute_window_days=30,
        export_notes=(
            "Export from Extensiv 3PL Warehouse Manager > Billing Manager Charges Grid via Options > Export to CSV."
        ),
    ),
    "fedex": VendorPreset(
        name="fedex",
        display_name="FedEx Billing Online (FBO CSV)",
        kind="carrier",
        description="FedEx Billing Online shipment-level invoice CSV export.",
        signature_headers=("Express or Ground Tracking ID", "Net Charge Amount", "Rated Weight Amount"),
        column_aliases={
            "line_id": ("Item Number", "Line ID"),
            "invoice_number": ("Invoice Number",),
            "invoice_date": ("Invoice Date",),
            "service_date": ("Shipment Date", "Ship Date"),
            "order_id": ("Original Customer Reference", "Original Ref#2", "Original Ref#3/PO Number"),
            "tracking_number": ("Express or Ground Tracking ID", "Tracking ID"),
            "raw_fee_code": ("Tracking ID Charge Description", "Service Type", "Service Desc"),
            "fee_description": ("Service Type", "Tracking ID Charge Description 1", "Description"),
            "quantity": ("Number of Pieces", "Quantity"),
            "unit_rate": ("Transportation Charge Amount",),
            "billed_amount": ("Net Charge Amount", "Tracking ID Charge Amount"),
            "billed_weight": ("Rated Weight Amount", "Rated Weight", "Actual Weight Amount"),
        },
        fee_code_map={
            "FedEx Ground": "parcel_shipping",
            "FedEx Home Delivery": "parcel_shipping",
            "FedEx 2Day": "parcel_shipping",
            "FedEx Priority Overnight": "parcel_shipping",
            "FedEx Standard Overnight": "parcel_shipping",
            "FedEx Express Saver": "parcel_shipping",
            "Transportation Charge": "parcel_shipping",
            "Address Correction": "carrier_adjustment",
            "Dim Weight": "carrier_adjustment",
            "Dimensional Weight": "carrier_adjustment",
            "Weight Correction": "carrier_adjustment",
            "Shipping Charge Correction": "carrier_adjustment",
            "Residential Delivery": "accessorial",
            "Residential Surcharge": "accessorial",
            "Fuel Surcharge": "accessorial",
            "Delivery Area Surcharge": "accessorial",
        },
        default_dispute_window_days=180,
        export_notes=(
            "Download standard CSV from FedEx Billing Online (supports MMM-DD-YYYY dates and quoted fields)."
        ),
    ),
    "ups": VendorPreset(
        name="ups",
        display_name="UPS Billing Center (Headered CSV)",
        kind="carrier",
        description="UPS Billing Data CSV export (with UPS header schema row prepended or custom template).",
        signature_headers=("Tracking Number", "Charge Description", "Net Amount", "Billed Weight"),
        column_aliases={
            "line_id": ("Line Number", "Record ID"),
            "invoice_number": ("Invoice Number",),
            "invoice_date": ("Invoice Date",),
            "service_date": ("Transaction Date", "Pickup Date"),
            "order_id": ("Shipment Reference Number 1", "Package Reference Number 1", "Order ID"),
            "tracking_number": ("Tracking Number", "Lead Shipment Number"),
            "raw_fee_code": ("Charge Description", "Charge Description Code", "Charge Category Code"),
            "fee_description": ("Charge Description", "Charge Category Detail Code"),
            "quantity": ("Package Quantity", "Quantity"),
            "unit_rate": ("Published Charge",),
            "billed_amount": ("Net Amount", "Net Charges"),
            "billed_weight": ("Billed Weight", "Billable Weight"),
        },
        fee_code_map={
            "Transportation Charge": "parcel_shipping",
            "UPS Ground": "parcel_shipping",
            "UPS Ground Commercial": "parcel_shipping",
            "UPS Ground Residential": "parcel_shipping",
            "UPS 2nd Day Air": "parcel_shipping",
            "UPS Next Day Air": "parcel_shipping",
            "Shipping Charge Correction": "carrier_adjustment",
            "Shipping Charge Correction Ground": "carrier_adjustment",
            "Address Correction": "carrier_adjustment",
            "Audit Fee": "carrier_adjustment",
            "Fuel Surcharge": "accessorial",
            "Residential Surcharge": "accessorial",
            "Delivery Area Surcharge": "accessorial",
            "Additional Handling": "accessorial",
        },
        default_dispute_window_days=180,
        export_notes=(
            "Raw UPS Global Flat Files omit headers by default; export via custom headered template "
            "or prepend the UPS Billing Data header row before running."
        ),
    ),
}


def list_presets() -> list[VendorPreset]:
    """Return all built-in vendor presets sorted by name."""
    return [PRESETS[k] for k in sorted(PRESETS)]


def get_preset(name: str) -> VendorPreset:
    """Look up a built-in vendor preset by case-insensitive key."""
    key = normalize_token(name)
    if key not in PRESETS:
        available = ", ".join(sorted(PRESETS))
        raise ValueError(f"Unknown preset '{name}'. Available presets: {available}")
    return PRESETS[key]


def detect_preset(headers: Sequence[str]) -> VendorPreset | None:
    """Auto-detect a built-in 3PL or carrier preset when signature headers match strongly."""
    norm_headers = {normalize_token(h) for h in headers if h}
    best_preset: VendorPreset | None = None
    best_key: tuple[int, float] = (0, 0.0)

    for preset in PRESETS.values():
        sig_tokens = [normalize_token(h) for h in preset.signature_headers]
        hits = sum(1 for tok in sig_tokens if tok in norm_headers)
        if hits < 2:
            continue
        ratio = hits / len(sig_tokens)
        # Require at least 2 signature headers AND >= 50% of signature set matched.
        candidate_key = (hits, ratio)
        if ratio >= 0.5 and candidate_key > best_key:
            best_key = candidate_key
            best_preset = preset

    return best_preset


def resolve_preset_mapping(preset_name: str, headers: Sequence[str]) -> MappingSpec:
    """Build a MappingSpec for the given CSV headers using a named vendor preset."""
    preset = get_preset(preset_name)
    norm_to_raw = {normalize_token(h): h for h in headers if h}

    column_map: dict[str, str] = {}
    confidence: dict[str, float] = {}
    used_headers: set[str] = set()

    for canonical_field, candidates in preset.column_aliases.items():
        for candidate in candidates:
            norm_cand = normalize_token(candidate)
            raw_header = norm_to_raw.get(norm_cand)
            if raw_header and raw_header not in used_headers:
                column_map[canonical_field] = raw_header
                confidence[canonical_field] = 1.0
                used_headers.add(raw_header)
                break

    # Fill any missing optional columns via heuristic fallback without overriding preset matches.
    fallback = infer_column_mapping(headers, schema_kind="invoice")
    for canonical_field, raw_header in fallback.column_map.items():
        if canonical_field not in column_map and raw_header not in used_headers:
            column_map[canonical_field] = raw_header
            confidence[canonical_field] = fallback.confidence.get(canonical_field, 0.75)
            used_headers.add(raw_header)

    warnings: list[str] = []
    if "billed_amount" not in column_map:
        warnings.append(
            f"Preset '{preset.name}' could not match a billed_amount column in headers: {list(headers)}"
        )

    return MappingSpec(
        column_map=column_map,
        fee_code_map=dict(preset.fee_code_map),
        source=f"preset:{preset.name}",
        confidence=confidence,
        warnings=warnings,
    )
