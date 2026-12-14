"""Tests for the FulfillGuard stdio JSON-RPC 2.0 MCP server."""

from __future__ import annotations

import io
import json
import unittest
from pathlib import Path

from fulfillguard.mcp_server import handle_jsonrpc_request, run_stdio_server

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"


class McpServerTests(unittest.TestCase):
    def test_initialize_tools_list_and_call(self) -> None:
        init_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertIsNotNone(init_resp)
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "fulfillguard-mcp")

        notif_resp = handle_jsonrpc_request(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        self.assertIsNone(notif_resp)

        list_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert list_resp is not None
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertIn("audit_3pl_invoice", tool_names)
        self.assertIn("infer_csv_mapping", tool_names)

        call_resp = handle_jsonrpc_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "audit_3pl_invoice",
                    "arguments": {
                        "rate_card_path": str(EXAMPLES_DIR / "rate_card_sample.json"),
                        "invoice_csv_path": str(EXAMPLES_DIR / "3pl_invoice_messy_sample.csv"),
                        "orders_csv_path": str(EXAMPLES_DIR / "shopify_orders_sample.csv"),
                        "sku_catalog_csv_path": str(EXAMPLES_DIR / "sku_catalog_sample.csv"),
                        "storage_csv_path": str(EXAMPLES_DIR / "storage_daily_sample.csv"),
                        "audit_date": "2026-12-10",
                    },
                },
            }
        )
        assert call_resp is not None
        self.assertFalse(call_resp["result"]["isError"])
        content_payload = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertEqual(content_payload["report"]["summary"]["total_recoverable"], "764.75")

    def test_stdio_stream_roundtrip(self) -> None:
        requests = [
            json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {
                        "name": "infer_csv_mapping",
                        "arguments": {"csv_path": str(EXAMPLES_DIR / "shopify_orders_sample.csv"), "schema_kind": "orders"},
                    },
                }
            ),
        ]
        stdin = io.StringIO("\n".join(requests) + "\n")
        stdout = io.StringIO()
        run_stdio_server(stdin=stdin, stdout=stdout)
        lines = [json.loads(line) for line in stdout.getvalue().strip().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["id"], 10)
        self.assertEqual(lines[1]["id"], 11)
        inferred = json.loads(lines[1]["result"]["content"][0]["text"])
        self.assertEqual(inferred["column_map"]["order_id"], "Name")


if __name__ == "__main__":
    unittest.main()
