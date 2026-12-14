"""Schema mapping and fee classification (deterministic heuristics + optional LLM adapter)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Iterable, Sequence

from .models import CANONICAL_FEE_CATEGORIES, MappingSpec

INVOICE_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "line_id": ("line_id", "id", "row_id", "charge_id", "transaction_id"),
    "invoice_number": ("invoice_number", "invoice_no", "invoice_id", "inv_no", "bill_id"),
    "invoice_date": ("invoice_date", "bill_date", "statement_date", "inv_date"),
    "service_date": ("service_date", "ship_date", "fulfillment_date", "activity_date", "date"),
    "order_id": (
        "order_id",
        "order_number",
        "order_no",
        "order_ref",
        "order #",
        "order",
        "client_ref",
        "reference",
        "po_number",
    ),
    "tracking_number": (
        "tracking_number",
        "tracking_no",
        "tracking",
        "tracking_id",
        "awb",
        "waybill",
    ),
    "raw_fee_code": (
        "fee_code",
        "charge_code",
        "raw_fee_code",
        "charge_type",
        "fee_type",
        "service_code",
        "item_code",
        "sku_or_code",
    ),
    "fee_description": (
        "fee_description",
        "description",
        "charge_description",
        "line_description",
        "memo",
        "notes",
        "service_name",
    ),
    "quantity": ("quantity", "qty", "units", "count", "billed_qty", "item_qty"),
    "unit_rate": ("unit_rate", "rate", "unit_price", "price", "unit_cost", "fee_rate"),
    "billed_amount": (
        "billed_amount",
        "amount",
        "line_total",
        "total",
        "charge_amount",
        "total_usd",
        "extended_amount",
        "net_amount",
    ),
    "billed_weight": (
        "billed_weight",
        "weight",
        "billable_weight",
        "weight_lb",
        "weight_lbs",
        "dim_weight",
    ),
}

ORDER_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "order_id": ("order_id", "name", "order_number", "order_no", "order #", "id"),
    "status": (
        "status",
        "fulfillment status",
        "fulfillment_status",
        "order_status",
        "financial status",
    ),
    "cancelled_at": ("cancelled at", "canceled at", "cancelled_at", "canceled_at"),
    "units": ("units", "lineitem quantity", "quantity", "qty", "total_units", "item_qty"),
    "sku": ("sku", "lineitem sku", "item_sku", "product_sku"),
    "order_date": ("order_date", "created at", "created_at", "date"),
    "expected_shipping_cost": (
        "expected_shipping_cost",
        "quoted_shipping",
        "shipping_cost",
        "shipping",
        "estimated_postage",
    ),
    "expected_weight": ("expected_weight", "order_weight", "actual_weight", "weight_lb"),
    "box_dims": ("box_dims", "carton_dims", "package_dims"),
}

FEE_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("monthly_minimum", ("monthly_min", "minimum_fee", "min_monthly", "shortfall", "retainer_min")),
    ("order_pick_pack", ("pick_pack", "pick_&_pack", "order_fulfillment", "fulfillment_fee")),
    ("base_pick", ("base_pick", "first_pick", "initial_pick", "order_pick", "pick_first", "pick_base")),
    ("extra_unit_pick", ("extra_pick", "extra_unit", "additional_pick", "addl_unit", "add_unit", "unit_pick")),
    ("pack_fee", ("pack_fee", "packing", "box_pack", "dunnage", "polybag_pack")),
    (
        "carrier_adjustment",
        (
            "dim_corr",
            "dim_adj",
            "weight_corr",
            "address_corr",
            "shipping_charge_corr",
            "carrier_adj",
            "rebill",
            "post_delivery_adj",
        ),
    ),
    (
        "parcel_shipping",
        (
            "parcel_ship",
            "outbound_ship",
            "shipping_label",
            "freight",
            "postage",
            "fedex",
            "ups",
            "usps",
            "dhl",
            "parcel",
        ),
    ),
    ("storage_pallet", ("pallet_stor", "storage_pallet", "pallet_month", "pallet_day")),
    ("storage_bin", ("bin_stor", "storage_bin", "shelf_stor", "location_stor")),
    ("receiving", ("receiving", "inbound", "unload", "container_devan")),
    ("return_processing", ("return_proc", "rma", "restock", "returns_handl")),
)


def normalize_token(value: str) -> str:
    """Normalize header/code text to lowercase snake_case for matching."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", value.strip().lower())
    return cleaned.strip("_")


def classify_fee_code(
    raw_fee_code: str,
    fee_description: str = "",
    approved_accessorials: Iterable[str] = (),
    explicit_map: dict[str, str] | None = None,
) -> str:
    """Map raw 3PL fee code/description deterministically to a canonical category."""
    norm_code = normalize_token(raw_fee_code)
    norm_desc = normalize_token(fee_description)
    combined = f"{norm_code}_{norm_desc}".strip("_")

    if explicit_map:
        for key, cat in explicit_map.items():
            if normalize_token(key) == norm_code and cat in CANONICAL_FEE_CATEGORIES:
                return cat

    approved_set = {normalize_token(c) for c in approved_accessorials}
    if norm_code in approved_set or any(c and c in combined for c in approved_set):
        return "accessorial"

    if explicit_map:
        # Substring fallback for prefixed/suffixed vendor strings (longest matching key wins).
        matches: list[tuple[int, str]] = []
        for key, cat in explicit_map.items():
            norm_key = normalize_token(key)
            if len(norm_key) >= 5 and norm_key in norm_code and cat in CANONICAL_FEE_CATEGORIES:
                matches.append((len(norm_key), cat))
        if matches:
            matches.sort(reverse=True)
            return matches[0][1]

    for category, keywords in FEE_CATEGORY_KEYWORDS:
        if any(kw in combined for kw in keywords):
            return category

    if norm_code in CANONICAL_FEE_CATEGORIES:
        return norm_code

    return "other"


def infer_column_mapping(
    headers: Sequence[str],
    schema_kind: str = "invoice",
) -> MappingSpec:
    """Infer column mapping deterministically from raw CSV headers."""
    aliases = INVOICE_COLUMN_ALIASES if schema_kind == "invoice" else ORDER_COLUMN_ALIASES
    normalized_headers = {h: normalize_token(h) for h in headers}

    column_map: dict[str, str] = {}
    confidence: dict[str, float] = {}
    used_headers: set[str] = set()
    warnings: list[str] = []

    for canonical_field, candidates in aliases.items():
        best_header: str | None = None
        best_score = 0.0
        norm_candidates = [normalize_token(c) for c in candidates]

        for raw_header, norm_h in normalized_headers.items():
            if raw_header in used_headers or not norm_h:
                continue
            if norm_h in norm_candidates:
                score = 1.0 if norm_h == norm_candidates[0] else 0.95
            elif any(c in norm_h or norm_h in c for c in norm_candidates if len(c) >= 4):
                score = 0.78
            else:
                continue
            if score > best_score:
                best_score = score
                best_header = raw_header

        if best_header is not None:
            column_map[canonical_field] = best_header
            confidence[canonical_field] = best_score
            used_headers.add(best_header)

    if schema_kind == "invoice" and "billed_amount" not in column_map:
        warnings.append("Missing required 'billed_amount' column mapping.")
    if schema_kind == "invoice" and "raw_fee_code" not in column_map and "fee_description" not in column_map:
        warnings.append("Missing fee code or fee description column mapping.")

    return MappingSpec(
        column_map=column_map,
        fee_code_map={},
        source="heuristic",
        confidence=confidence,
        warnings=warnings,
    )


class OpenAICompatibleMapper:
    """Optional LLM schema-mapping adapter (works with OpenAI, OpenRouter, or local Ollama).

    Strictly limited to mapping CSV headers & raw fee labels to canonical schema fields.
    It never computes amounts or alters numerical invoice values.
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: int = 30,
    ) -> None:
        self.api_key = api_key or os.getenv("FULFILLGUARD_LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
        self.base_url = (
            base_url
            or os.getenv("FULFILLGUARD_LLM_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.model = model or os.getenv("FULFILLGUARD_LLM_MODEL") or "gpt-4o-mini"
        self.timeout_seconds = timeout_seconds

    def infer_mapping_with_llm(
        self,
        headers: Sequence[str],
        sample_rows: Sequence[dict[str, Any]],
        schema_kind: str = "invoice",
    ) -> MappingSpec:
        """Ask an OpenAI-compatible chat endpoint for header & fee-code mappings, then validate."""
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise ValueError(
                "No LLM API key configured. Set FULFILLGUARD_LLM_API_KEY or OPENAI_API_KEY, "
                "or use heuristic mapping without --llm."
            )

        canonical_fields = list(
            INVOICE_COLUMN_ALIASES.keys() if schema_kind == "invoice" else ORDER_COLUMN_ALIASES.keys()
        )
        prompt_payload = {
            "task": f"Map raw {schema_kind} CSV headers to canonical fields and map raw fee labels to canonical fee categories.",
            "canonical_fields": canonical_fields,
            "canonical_fee_categories": sorted(CANONICAL_FEE_CATEGORIES),
            "headers": list(headers),
            "sample_rows": list(sample_rows[:3]),
            "output_format": {
                "column_map": {"canonical_field": "exact_raw_header_from_headers"},
                "fee_code_map": {"raw_fee_code": "canonical_fee_category"},
            },
        }
        body = json.dumps(
            {
                "model": self.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are a strict schema mapping assistant for 3PL logistics CSVs. "
                            "Return ONLY valid JSON with keys 'column_map' and 'fee_code_map'. "
                            "Every mapped header value MUST match an entry in 'headers' verbatim."
                        ),
                    },
                    {"role": "user", "content": json.dumps(prompt_payload)},
                ],
            }
        ).encode("utf-8")

        req_headers = {"Content-Type": "application/json"}
        if self.api_key:
            req_headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers=req_headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw_resp = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(f"LLM mapping request failed: {exc}") from exc

        content = raw_resp["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return validate_llm_mapping(parsed, headers=headers, schema_kind=schema_kind)


def validate_llm_mapping(
    candidate: dict[str, Any],
    headers: Sequence[str],
    schema_kind: str = "invoice",
) -> MappingSpec:
    """Validate and merge LLM-proposed mapping against exact CSV headers and allowed categories."""
    allowed_fields = set(
        INVOICE_COLUMN_ALIASES.keys() if schema_kind == "invoice" else ORDER_COLUMN_ALIASES.keys()
    )
    header_set = set(headers)
    baseline = infer_column_mapping(headers, schema_kind=schema_kind)

    validated_columns: dict[str, str] = {}
    warnings: list[str] = []

    raw_col_map = candidate.get("column_map", {})
    if isinstance(raw_col_map, dict):
        for field_name, raw_header in raw_col_map.items():
            if field_name not in allowed_fields:
                warnings.append(f"Ignored unknown canonical field from LLM: {field_name}")
                continue
            if not isinstance(raw_header, str) or raw_header not in header_set:
                warnings.append(
                    f"Ignored hallucinated header '{raw_header}' for '{field_name}'."
                )
                continue
            validated_columns[field_name] = raw_header

    # Preserve deterministic matches for any field not filled safely by LLM.
    for field_name, header_name in baseline.column_map.items():
        validated_columns.setdefault(field_name, header_name)

    validated_fees: dict[str, str] = {}
    raw_fee_map = candidate.get("fee_code_map", {})
    if isinstance(raw_fee_map, dict):
        for raw_code, category in raw_fee_map.items():
            if isinstance(raw_code, str) and category in CANONICAL_FEE_CATEGORIES:
                validated_fees[raw_code] = category
            else:
                warnings.append(f"Ignored invalid fee category '{category}' for '{raw_code}'.")

    return MappingSpec(
        column_map=validated_columns,
        fee_code_map=validated_fees,
        source="llm+validated",
        confidence={k: 0.9 for k in validated_columns},
        warnings=warnings,
    )
