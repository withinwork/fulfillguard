"""Unit tests for CSV loaders, currency/date parsing, and heuristic/LLM mappers."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fulfillguard.loaders import (
    load_invoice_csv,
    load_orders_csv,
    normalize_order_id,
    parse_date,
    parse_decimal,
)
from fulfillguard.mapper import (
    OpenAICompatibleMapper,
    classify_fee_code,
    infer_column_mapping,
    validate_llm_mapping,
)
from fulfillguard.models import RateCard


class LoadersAndMapperTests(unittest.TestCase):
    def test_parse_decimal_and_date_variants(self) -> None:
        self.assertEqual(parse_decimal("$1,234.50"), Decimal("1234.50"))
        self.assertEqual(parse_decimal("(45.20)"), Decimal("-45.20"))
        self.assertEqual(parse_decimal("USD 99.05"), Decimal("99.05"))
        self.assertIsNone(parse_decimal("N/A"))
        self.assertEqual(parse_date("2026-11-12T10:00:00Z"), date(2026, 11, 12))
        self.assertEqual(parse_date("11/30/2026"), date(2026, 11, 30))
        self.assertEqual(normalize_order_id(" #1042 "), "1042")

    def test_shopify_multi_row_orders_grouping(self) -> None:
        csv_content = (
            "Name,Fulfillment Status,Cancelled at,Lineitem quantity,Lineitem sku,Shipping\n"
            "#1001,fulfilled,,2,SKU-A,8.50\n"
            "#1001,fulfilled,,1,SKU-B,\n"
            "#1002,unfulfilled,2026-11-12 09:00:00 -0500,1,SKU-A,\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "orders.csv"
            p.write_text(csv_content, encoding="utf-8")
            orders = load_orders_csv(p)

        self.assertEqual(orders["1001"].units, 3)
        self.assertEqual(orders["1001"].sku_quantities, {"SKU-A": 2, "SKU-B": 1})
        self.assertEqual(orders["1001"].expected_shipping_cost, Decimal("8.50"))
        self.assertEqual(orders["1002"].status, "cancelled")

    def test_heuristic_invoice_mapping_and_approved_accessorial(self) -> None:
        headers = ["Row ID", "Bill Date", "Order #", "Charge Code", "Notes", "Qty", "Total ($)"]
        spec = infer_column_mapping(headers, schema_kind="invoice")
        self.assertEqual(spec.column_map["order_id"], "Order #")
        self.assertEqual(spec.column_map["billed_amount"], "Total ($)")
        self.assertEqual(spec.column_map["raw_fee_code"], "Charge Code")

        cat = classify_fee_code("KITTING_INSERT", approved_accessorials=["kitting_insert"])
        self.assertEqual(cat, "accessorial")

    def test_validate_llm_mapping_rejects_hallucinations(self) -> None:
        headers = ["Order Ref", "Charge Name", "Amount USD"]
        candidate = {
            "column_map": {
                "order_id": "Order Ref",
                "billed_amount": "Amount USD",
                "tracking_number": "NON_EXISTENT_COLUMN",
                "fake_field": "Charge Name",
            },
            "fee_code_map": {
                "PICK_BASE": "base_pick",
                "BOGUS": "invented_category",
            },
        }
        spec = validate_llm_mapping(candidate, headers=headers, schema_kind="invoice")
        self.assertEqual(spec.column_map["order_id"], "Order Ref")
        self.assertNotIn("tracking_number", spec.column_map)
        self.assertNotIn("fake_field", spec.column_map)
        self.assertEqual(spec.fee_code_map, {"PICK_BASE": "base_pick"})
        self.assertGreaterEqual(len(spec.warnings), 3)

    def test_openai_compatible_mapper_mocked(self) -> None:
        class FakeResp:
            def __enter__(self) -> "FakeResp":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                payload = {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "column_map": {
                                            "order_id": "RefNum",
                                            "billed_amount": "Amt",
                                            "raw_fee_code": "FeeLabel",
                                        },
                                        "fee_code_map": {"FP_ITEM": "base_pick"},
                                    }
                                )
                            }
                        }
                    ]
                }
                return json.dumps(payload).encode("utf-8")

        mapper = OpenAICompatibleMapper(api_key="test-key", base_url="https://api.example.com/v1")
        with patch("urllib.request.urlopen", return_value=FakeResp()):
            spec = mapper.infer_mapping_with_llm(
                headers=["RefNum", "FeeLabel", "Amt"],
                sample_rows=[{"RefNum": "1001", "FeeLabel": "FP_ITEM", "Amt": "2.50"}],
            )
        self.assertEqual(spec.source, "llm+validated")
        self.assertEqual(spec.column_map["order_id"], "RefNum")
        self.assertEqual(spec.fee_code_map["FP_ITEM"], "base_pick")

    def test_load_invoice_csv_respects_custom_mapping(self) -> None:
        rc = RateCard("Test", Decimal("2.50"), Decimal("0.45"))
        with tempfile.TemporaryDirectory() as tmp:
            inv_path = Path(tmp) / "inv.csv"
            inv_path.write_text("RefNum,FeeLabel,Amt\n1001,FP_ITEM,$2.50\n", encoding="utf-8")
            spec = validate_llm_mapping(
                {
                    "column_map": {"order_id": "RefNum", "raw_fee_code": "FeeLabel", "billed_amount": "Amt"},
                    "fee_code_map": {"FP_ITEM": "base_pick"},
                },
                headers=["RefNum", "FeeLabel", "Amt"],
            )
            lines, _ = load_invoice_csv(inv_path, rate_card=rc, mapping=spec)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].fee_category, "base_pick")
        self.assertEqual(lines[0].billed_amount, Decimal("2.50"))


if __name__ == "__main__":
    unittest.main()
