"""Deterministic dispute exporters (JSON report, Dispute Evidence CSV, and Credit Memo Markdown)."""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal
from pathlib import Path

from .models import AuditReport, quantize_money


def render_json_report(report: AuditReport) -> str:
    """Serialize AuditReport to pretty-printed JSON."""
    return json.dumps(report.to_dict(), indent=2)


def render_dispute_csv(report: AuditReport) -> str:
    """Render an itemized dispute evidence CSV ready for 3PL/carrier portals."""
    buf = io.StringIO()
    fieldnames = [
        "discrepancy_id",
        "rule_id",
        "severity",
        "urgency",
        "dispute_deadline",
        "days_remaining",
        "line_ids",
        "order_id",
        "tracking_number",
        "raw_fee_code",
        "fee_category",
        "billed_amount",
        "expected_amount",
        "recoverable_amount",
        "evidence",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for d in report.discrepancies:
        writer.writerow(
            {
                "discrepancy_id": d.discrepancy_id,
                "rule_id": d.rule_id,
                "severity": d.severity,
                "urgency": d.urgency,
                "dispute_deadline": d.dispute_deadline.isoformat() if d.dispute_deadline else "",
                "days_remaining": d.days_remaining if d.days_remaining is not None else "",
                "line_ids": ";".join(d.line_ids),
                "order_id": d.order_id,
                "tracking_number": d.tracking_number,
                "raw_fee_code": d.raw_fee_code,
                "fee_category": d.fee_category,
                "billed_amount": str(quantize_money(d.billed_amount)),
                "expected_amount": str(quantize_money(d.expected_amount)),
                "recoverable_amount": str(quantize_money(d.recoverable_amount)),
                "evidence": d.evidence,
            }
        )
    return buf.getvalue()


def render_credit_memo_markdown(report: AuditReport) -> str:
    """Render a deterministic, itemized credit-memo email/summary in Markdown."""
    lines: list[str] = [
        f"# Billing Audit & Credit Memo Request — {report.vendor_name}",
        "",
        f"- **Audit Date:** {report.audit_date.isoformat()}",
        f"- **Invoice Lines Audited:** {report.total_lines} ({report.total_orders_matched} storefront orders matched)",
        f"- **Total Billed:** {report.currency} {quantize_money(report.total_billed)}",
        f"- **Total Recoverable Overcharge:** **{report.currency} {quantize_money(report.total_recoverable)}** ({report.overcharge_rate_pct}% of billed)",
        f"- **Flagged Discrepancies:** {len(report.discrepancies)}",
    ]

    urgent_items = [d for d in report.discrepancies if d.urgency == "URGENT"]
    if urgent_items:
        urgent_amt = quantize_money(sum((d.recoverable_amount for d in urgent_items), Decimal("0.00")))
        lines.append(
            f"- **URGENT (<=7 days to dispute deadline):** {len(urgent_items)} items totaling {report.currency} {urgent_amt}"
        )

    if report.warnings:
        lines.extend(["", "## Warnings"])
        for w in report.warnings:
            lines.append(f"- {w}")

    if report.rule_breakdown:
        lines.extend(["", "## Overcharge Breakdown by Rule", "", "| Rule | Recoverable |", "| :--- | ---: |"])
        for rule_id, amount in sorted(report.rule_breakdown.items(), key=lambda kv: kv[1], reverse=True):
            lines.append(f"| `{rule_id}` | {report.currency} {quantize_money(amount)} |")

    if report.discrepancies:
        lines.extend(
            [
                "",
                "## Line-Item Dispute Schedule",
                "",
                "| ID | Rule | Order / Tracking | Billed | Expected | Credit Requested | Urgency | Evidence |",
                "| :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
            ]
        )
        for d in report.discrepancies:
            ref = d.order_id or d.tracking_number or ",".join(d.line_ids)
            if d.order_id and d.tracking_number:
                ref = f"{d.order_id} / {d.tracking_number}"
            lines.append(
                f"| {d.discrepancy_id} | `{d.rule_id}` | {ref} | "
                f"{report.currency} {quantize_money(d.billed_amount)} | "
                f"{report.currency} {quantize_money(d.expected_amount)} | "
                f"**{report.currency} {quantize_money(d.recoverable_amount)}** | "
                f"{d.urgency} | {d.evidence} |"
            )

        lines.extend(
            [
                "",
                "## Draft Credit Memo Email",
                "",
                f"Subject: Invoice Audit & Credit Memo Request — {report.currency} {quantize_money(report.total_recoverable)} Discrepancy",
                "",
                f"Hi {report.vendor_name} Billing Team,",
                "",
                "During our cycle reconciliation against our signed rate card and storefront fulfillment logs, "
                f"we identified {len(report.discrepancies)} billing discrepancies totaling "
                f"{report.currency} {quantize_money(report.total_recoverable)}:",
                "",
            ]
        )
        for rule_id, amount in sorted(report.rule_breakdown.items(), key=lambda kv: kv[1], reverse=True):
            if amount > 0:
                lines.append(f"- **{rule_id}**: {report.currency} {quantize_money(amount)}")
        lines.extend(
            [
                "",
                "Please review the attached line-level dispute CSV (`dispute_evidence.csv`) and issue a corresponding credit memo prior to the contractual dispute cutoff.",
                "",
                "Best regards,",
                "Operations & Finance",
            ]
        )
    else:
        lines.extend(["", "No billing discrepancies found against the contracted rate card."])

    return "\n".join(lines) + "\n"


def write_audit_outputs(report: AuditReport, out_dir: str | Path) -> dict[str, Path]:
    """Write JSON report, dispute CSV, and credit memo Markdown to output directory."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)

    json_path = target / "audit_report.json"
    csv_path = target / "dispute_evidence.csv"
    md_path = target / "credit_memo.md"

    json_path.write_text(render_json_report(report), encoding="utf-8")
    csv_path.write_text(render_dispute_csv(report), encoding="utf-8")
    md_path.write_text(render_credit_memo_markdown(report), encoding="utf-8")

    return {"json": json_path, "csv": csv_path, "markdown": md_path}
