"""End-to-end tests for example fixtures, exporters, and CLI."""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path

from fulfillguard.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"


class ReporterAndCliTests(unittest.TestCase):
    def test_examples_end_to_end_audit_and_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(
                    [
                        "audit",
                        "--rate-card",
                        str(EXAMPLES_DIR / "rate_card_sample.json"),
                        "--invoice",
                        str(EXAMPLES_DIR / "3pl_invoice_messy_sample.csv"),
                        "--orders",
                        str(EXAMPLES_DIR / "shopify_orders_sample.csv"),
                        "--sku-catalog",
                        str(EXAMPLES_DIR / "sku_catalog_sample.csv"),
                        "--storage",
                        str(EXAMPLES_DIR / "storage_daily_sample.csv"),
                        "--audit-date",
                        "2026-12-10",
                        "--out-dir",
                        str(out_dir),
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            summary = payload["summary"]

            # 4.10 + 2.50 + 6.20 + 0.45 + 14.50 + 75.00 + 162.00 + 500.00 = 764.75
            self.assertEqual(summary["discrepancy_count"], 8)
            self.assertEqual(summary["total_recoverable"], "764.75")

            # Verify output files written cleanly and dispute CSV matches discrepancy count.
            self.assertTrue((out_dir / "audit_report.json").exists())
            self.assertTrue((out_dir / "credit_memo.md").exists())
            csv_path = out_dir / "dispute_evidence.csv"
            self.assertTrue(csv_path.exists())
            with csv_path.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 8)
            total_csv_recoverable = sum(Decimal(r["recoverable_amount"]) for r in rows)
            self.assertEqual(total_csv_recoverable, Decimal("764.75"))

            md_text = (out_dir / "credit_memo.md").read_text(encoding="utf-8")
            self.assertIn("NorthStar Fulfillment 3PL", md_text)
            self.assertIn("USD 764.75", md_text)

    def test_fail_on_discrepancy_returns_exit_code_2(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(
                [
                    "audit",
                    "--rate-card",
                    str(EXAMPLES_DIR / "rate_card_sample.json"),
                    "--invoice",
                    str(EXAMPLES_DIR / "3pl_invoice_messy_sample.csv"),
                    "--fail-on-discrepancy",
                ]
            )
        self.assertEqual(rc, 2)

    def test_demo_and_infer_map_commands(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_demo = main(["demo", "--json"])
        self.assertEqual(rc_demo, 0)
        demo_payload = json.loads(buf.getvalue())
        self.assertEqual(demo_payload["summary"]["total_recoverable"], "764.75")

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc_map = main(["infer-map", "--csv", str(EXAMPLES_DIR / "3pl_invoice_messy_sample.csv")])
        self.assertEqual(rc_map, 0)
        map_payload = json.loads(buf2.getvalue())
        self.assertEqual(map_payload["column_map"]["billed_amount"], "Total ($)")


if __name__ == "__main__":
    unittest.main()
