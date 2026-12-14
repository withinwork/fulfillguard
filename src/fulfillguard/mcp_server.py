"""Minimal zero-dependency stdio MCP (Model Context Protocol) JSON-RPC 2.0 server."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any, TextIO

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
from .mapper import infer_column_mapping
from .presets import PRESETS, detect_preset, list_presets, resolve_preset_mapping
from .reporter import render_credit_memo_markdown, write_audit_outputs

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "audit_3pl_invoice",
        "description": (
            "Run deterministic 3PL and parcel invoice audit against a contracted JSON rate card, "
            "optional storefront orders CSV, SKU catalog CSV, and daily storage snapshot CSV."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "rate_card_path": {"type": "string", "description": "Path to JSON rate card."},
                "invoice_csv_path": {"type": "string", "description": "Path to 3PL/carrier invoice CSV."},
                "orders_csv_path": {"type": "string", "description": "Optional storefront/Shopify orders CSV."},
                "sku_catalog_csv_path": {"type": "string", "description": "Optional SKU weights/dimensions CSV."},
                "storage_csv_path": {"type": "string", "description": "Optional daily storage snapshot CSV."},
                "mapping_path": {"type": "string", "description": "Optional MappingSpec JSON path."},
                "preset": {
                    "type": "string",
                    "enum": ["auto", "none", *sorted(PRESETS.keys())],
                    "default": "auto",
                    "description": "Optional built-in vendor CSV preset.",
                },
                "audit_date": {"type": "string", "description": "Optional YYYY-MM-DD audit reference date."},
                "out_dir": {"type": "string", "description": "Optional directory to write JSON/CSV/Markdown artifacts."},
            },
            "required": ["rate_card_path", "invoice_csv_path"],
        },
    },
    {
        "name": "infer_csv_mapping",
        "description": "Infer canonical column mapping from a raw 3PL/carrier invoice or storefront orders CSV.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "csv_path": {"type": "string", "description": "Path to CSV file."},
                "schema_kind": {
                    "type": "string",
                    "enum": ["invoice", "orders"],
                    "default": "invoice",
                },
                "preset": {
                    "type": "string",
                    "enum": ["auto", "none", *sorted(PRESETS.keys())],
                    "default": "auto",
                },
            },
            "required": ["csv_path"],
        },
    },
    {
        "name": "list_vendor_presets",
        "description": "List all built-in 3PL and parcel carrier CSV presets (ShipBob, ShipHero, Extensiv, FedEx, UPS).",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _execute_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "audit_3pl_invoice":
        rate_card = load_rate_card(arguments["rate_card_path"])
        mapping = (
            load_mapping_spec(arguments["mapping_path"])
            if arguments.get("mapping_path")
            else None
        )
        preset = str(arguments.get("preset", "auto"))
        lines, used_spec = load_invoice_csv(
            arguments["invoice_csv_path"],
            rate_card=rate_card,
            mapping=mapping,
            preset=preset,
        )
        orders = (
            load_orders_csv(arguments["orders_csv_path"])
            if arguments.get("orders_csv_path")
            else None
        )
        skus = (
            load_sku_catalog_csv(arguments["sku_catalog_csv_path"])
            if arguments.get("sku_catalog_csv_path")
            else None
        )
        storage = (
            load_storage_snapshots_csv(arguments["storage_csv_path"])
            if arguments.get("storage_csv_path")
            else None
        )
        audit_dt = parse_date(arguments.get("audit_date"))
        report = audit_invoice(
            lines=lines,
            rate_card=rate_card,
            orders=orders,
            sku_catalog=skus,
            storage_snapshots=storage,
            audit_date=audit_dt,
        )
        output_files = (
            {k: str(v) for k, v in write_audit_outputs(report, arguments["out_dir"]).items()}
            if arguments.get("out_dir")
            else {}
        )
        payload = {
            "report": report.to_dict(),
            "mapping_used": {
                "source": used_spec.source,
                "column_map": used_spec.column_map,
            },
            "credit_memo_markdown": render_credit_memo_markdown(report),
            "output_files": output_files,
        }
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}], "isError": False}

    if name == "infer_csv_mapping":
        csv_path = Path(arguments["csv_path"])
        schema_kind = arguments.get("schema_kind", "invoice")
        preset = str(arguments.get("preset", "auto"))
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
        if schema_kind == "invoice" and preset != "none":
            if preset == "auto":
                detected = detect_preset(headers)
                spec = (
                    resolve_preset_mapping(detected.name, headers)
                    if detected is not None
                    else infer_column_mapping(headers, schema_kind="invoice")
                )
            else:
                spec = resolve_preset_mapping(preset, headers)
        else:
            spec = infer_column_mapping(headers, schema_kind=schema_kind)
        payload = {
            "source": spec.source,
            "column_map": spec.column_map,
            "fee_code_map": spec.fee_code_map,
            "confidence": spec.confidence,
            "warnings": spec.warnings,
        }
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}], "isError": False}

    if name == "list_vendor_presets":
        payload = {"presets": [p.to_dict() for p in list_presets()]}
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}], "isError": False}

    return {
        "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
        "isError": True,
    }


def handle_jsonrpc_request(request: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    req_id = request.get("id")
    method = request.get("method", "")
    params = request.get("params") or {}

    if method == "notifications/initialized" or (req_id is None and method.startswith("notifications/")):
        return None

    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "fulfillguard-mcp", "version": "0.2.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            result = _execute_tool(tool_name, arguments)
        except Exception as exc:  # noqa: BLE001
            result = {
                "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                "isError": True,
            }
    else:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def run_stdio_server(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    """Serve newline-delimited JSON-RPC 2.0 messages over stdio."""
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            stdout.write(json.dumps(err_resp) + "\n")
            stdout.flush()
            continue

        response = handle_jsonrpc_request(request)
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()
