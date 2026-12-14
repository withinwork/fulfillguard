"""Command-line interface for FulfillGuard."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from .audit import audit_invoice
from .loaders import (
    load_invoice_csv,
    load_mapping_spec,
    load_orders_csv,
    load_rate_card,
    load_sku_catalog_csv,
    load_storage_snapshots_csv,
    parse_date,
)
from .mapper import OpenAICompatibleMapper, infer_column_mapping
from .mcp_server import run_stdio_server
from .models import InvoiceLine, OrderRecord, RateCard, SkuSpec, StorageSnapshot
from .presets import PRESETS, detect_preset, list_presets, resolve_preset_mapping
from .reporter import (
    render_credit_memo_markdown,
    render_json_report,
    write_audit_outputs,
)


def _cmd_audit(args: argparse.Namespace) -> int:
    rate_card = load_rate_card(args.rate_card)
    mapping = load_mapping_spec(args.mapping) if args.mapping else None
    lines, _ = load_invoice_csv(
        args.invoice, rate_card=rate_card, mapping=mapping, preset=args.preset
    )
    orders = load_orders_csv(args.orders) if args.orders else None
    skus = load_sku_catalog_csv(args.sku_catalog) if args.sku_catalog else None
    storage = load_storage_snapshots_csv(args.storage) if args.storage else None
    prior_lines = (
        load_invoice_csv(
            args.prior_invoice, rate_card=rate_card, mapping=mapping, preset=args.preset
        )[0]
        if args.prior_invoice
        else None
    )
    audit_dt = parse_date(args.audit_date) if args.audit_date else None

    report = audit_invoice(
        lines=lines,
        rate_card=rate_card,
        orders=orders,
        sku_catalog=skus,
        storage_snapshots=storage,
        prior_lines=prior_lines,
        audit_date=audit_dt,
    )

    if args.out_dir:
        write_audit_outputs(report, args.out_dir)

    if args.json:
        print(render_json_report(report))
    else:
        print(render_credit_memo_markdown(report))

    if args.fail_on_discrepancy and report.discrepancies:
        return 2
    return 0


def _cmd_infer_map(args: argparse.Namespace) -> int:
    csv_path = Path(args.csv)
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        sample_rows = [row for _, row in zip(range(3), reader)]

    if args.llm:
        mapper = OpenAICompatibleMapper(base_url=args.base_url, model=args.model)
        spec = mapper.infer_mapping_with_llm(headers, sample_rows, schema_kind=args.kind)
    elif args.kind == "invoice" and args.preset != "none":
        if args.preset == "auto":
            detected = detect_preset(headers)
            spec = (
                resolve_preset_mapping(detected.name, headers)
                if detected is not None
                else infer_column_mapping(headers, schema_kind="invoice")
            )
        else:
            spec = resolve_preset_mapping(args.preset, headers)
    else:
        spec = infer_column_mapping(headers, schema_kind=args.kind)

    payload = {
        "source": spec.source,
        "column_map": spec.column_map,
        "fee_code_map": spec.fee_code_map,
        "confidence": spec.confidence,
        "warnings": spec.warnings,
    }
    text = json.dumps(payload, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def _cmd_presets(args: argparse.Namespace) -> int:
    presets = list_presets()
    if args.json:
        print(json.dumps([p.to_dict() for p in presets], indent=2))
        return 0

    lines = [
        "# Built-in FulfillGuard Vendor Presets",
        "",
        "| Preset | Vendor | Kind | Default Dispute Window | Signature Headers |",
        "| :--- | :--- | :--- | ---: | :--- |",
    ]
    for p in presets:
        sigs = ", ".join(p.signature_headers)
        lines.append(
            f"| `{p.name}` | {p.display_name} | {p.kind} | {p.default_dispute_window_days}d | {sigs} |"
        )
    print("\n".join(lines))
    return 0


def _run_embedded_demo() -> dict[str, object]:
    rate_card = RateCard(
        vendor_name="Acme Fulfillment 3PL",
        base_pick_fee=Decimal("2.50"),
        extra_unit_pick_fee=Decimal("0.45"),
        pack_fee_per_order=Decimal("0.35"),
        storage_pallet_monthly_rate=Decimal("18.00"),
        storage_billing_basis="average_daily",
        minimum_monthly_fee=Decimal("500.00"),
        min_monthly_orders_for_waiver=3,
        approved_accessorials={"kitting_insert": Decimal("0.25")},
    )
    orders = {
        "1001": OrderRecord(order_id="1001", status="fulfilled", units=3, expected_shipping_cost=Decimal("7.40")),
        "1002": OrderRecord(order_id="1002", status="cancelled", units=1),
        "1003": OrderRecord(order_id="1003", status="fulfilled", units=1, sku_quantities={"WIDGET-S": 1}),
    }
    skus = {"WIDGET-S": SkuSpec(sku="WIDGET-S", unit_weight=Decimal("1.0"), length=Decimal("6"), width=Decimal("4"), height=Decimal("2"))}
    storage = [
        StorageSnapshot(snapshot_date=date(2026, 11, 1), pallets=Decimal("10")),
        StorageSnapshot(snapshot_date=date(2026, 11, 15), pallets=Decimal("20")),
    ]
    lines = [
        InvoiceLine("L1", "ORDER_FULFILLMENT", "order_pick_pack", Decimal("7.85"), Decimal("1"), order_id="1001", invoice_date=date(2026, 11, 30)),
        InvoiceLine("L2", "BASE_PICK", "base_pick", Decimal("2.50"), Decimal("1"), order_id="1002", invoice_date=date(2026, 11, 30)),
        InvoiceLine("L3", "ACCT_MGMT_SURCHARGE", "other", Decimal("75.00"), Decimal("1"), invoice_date=date(2026, 11, 30)),
        InvoiceLine("L4", "PALLET_STORAGE", "storage_pallet", Decimal("360.00"), Decimal("20"), invoice_date=date(2026, 11, 30)),
        InvoiceLine("L5", "MONTHLY_MINIMUM", "monthly_minimum", Decimal("500.00"), Decimal("1"), invoice_date=date(2026, 11, 30)),
    ]
    return {
        "rate_card": rate_card,
        "orders": orders,
        "skus": skus,
        "storage": storage,
        "lines": lines,
    }


def _cmd_demo(args: argparse.Namespace) -> int:
    repo_examples = Path(__file__).resolve().parents[2] / "examples"
    if (repo_examples / "rate_card_sample.json").exists() and (repo_examples / "3pl_invoice_messy_sample.csv").exists():
        rate_card = load_rate_card(repo_examples / "rate_card_sample.json")
        lines, _ = load_invoice_csv(repo_examples / "3pl_invoice_messy_sample.csv", rate_card=rate_card)
        orders = load_orders_csv(repo_examples / "shopify_orders_sample.csv")
        skus = load_sku_catalog_csv(repo_examples / "sku_catalog_sample.csv")
        storage = load_storage_snapshots_csv(repo_examples / "storage_daily_sample.csv")
        audit_dt = date(2026, 12, 10)
    else:
        embedded = _run_embedded_demo()
        rate_card = embedded["rate_card"]  # type: ignore[assignment]
        lines = embedded["lines"]  # type: ignore[assignment]
        orders = embedded["orders"]  # type: ignore[assignment]
        skus = embedded["skus"]  # type: ignore[assignment]
        storage = embedded["storage"]  # type: ignore[assignment]
        audit_dt = date(2026, 12, 10)

    report = audit_invoice(
        lines=lines,
        rate_card=rate_card,
        orders=orders,
        sku_catalog=skus,
        storage_snapshots=storage,
        audit_date=audit_dt,
    )
    if args.out_dir:
        write_audit_outputs(report, args.out_dir)

    print(render_json_report(report) if args.json else render_credit_memo_markdown(report))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fulfillguard",
        description="Deterministic 3PL & parcel invoice audit engine with optional AI schema mapping.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    preset_choices = ["auto", "none", *sorted(PRESETS.keys())]

    p_audit = sub.add_parser("audit", help="Audit a 3PL/carrier invoice CSV against a JSON rate card.")
    p_audit.add_argument("--rate-card", required=True, help="Path to JSON rate card file.")
    p_audit.add_argument("--invoice", required=True, help="Path to 3PL/carrier invoice CSV.")
    p_audit.add_argument("--orders", help="Optional Shopify/storefront orders CSV.")
    p_audit.add_argument("--sku-catalog", help="Optional SKU catalog CSV (unit_weight, L, W, H).")
    p_audit.add_argument("--storage", help="Optional daily storage snapshot CSV.")
    p_audit.add_argument("--prior-invoice", help="Optional prior period invoice CSV for cross-cycle duplicate detection.")
    p_audit.add_argument("--mapping", help="Optional explicit MappingSpec JSON file.")
    p_audit.add_argument(
        "--preset",
        choices=preset_choices,
        default="auto",
        help="Built-in 3PL/carrier CSV preset (default: auto-detect).",
    )
    p_audit.add_argument("--audit-date", help="Reference date YYYY-MM-DD for dispute deadline calculations.")
    p_audit.add_argument("--out-dir", help="Directory to write audit_report.json, dispute_evidence.csv, credit_memo.md.")
    p_audit.add_argument("--json", action="store_true", help="Print JSON output to stdout instead of Markdown.")
    p_audit.add_argument(
        "--fail-on-discrepancy",
        action="store_true",
        help="Return exit code 2 when billing discrepancies are found.",
    )
    p_audit.set_defaults(func=_cmd_audit)

    p_map = sub.add_parser("infer-map", help="Infer canonical column mapping from a raw CSV.")
    p_map.add_argument("--csv", required=True, help="Path to CSV file.")
    p_map.add_argument("--kind", choices=["invoice", "orders"], default="invoice")
    p_map.add_argument(
        "--preset",
        choices=preset_choices,
        default="auto",
        help="Built-in vendor preset for invoice CSVs (default: auto-detect).",
    )
    p_map.add_argument("--llm", action="store_true", help="Use OpenAI-compatible/Ollama LLM mapper.")
    p_map.add_argument("--base-url", help="Custom OpenAI-compatible API base URL.")
    p_map.add_argument("--model", help="Custom LLM model name.")
    p_map.add_argument("--out", help="Write generated MappingSpec JSON to file.")
    p_map.set_defaults(func=_cmd_infer_map)

    p_presets = sub.add_parser("presets", help="List built-in 3PL and parcel carrier CSV presets.")
    p_presets.add_argument("--json", action="store_true", help="Print preset schemas as JSON.")
    p_presets.set_defaults(func=_cmd_presets)

    p_demo = sub.add_parser("demo", help="Run built-in 3PL audit demo on sample dataset.")
    p_demo.add_argument("--out-dir", help="Optional directory to save demo outputs.")
    p_demo.add_argument("--json", action="store_true", help="Print JSON instead of Markdown.")
    p_demo.set_defaults(func=_cmd_demo)

    p_mcp = sub.add_parser("mcp", help="Run stdio JSON-RPC 2.0 MCP server.")
    p_mcp.set_defaults(func=lambda _args: (run_stdio_server(), 0)[1])

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
