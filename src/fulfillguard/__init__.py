"""FulfillGuard: Open-source 3PL & parcel invoice audit engine."""

from .audit import audit_invoice
from .models import (
    AuditReport,
    Discrepancy,
    InvoiceLine,
    MappingSpec,
    OrderRecord,
    RateCard,
    SkuSpec,
    StorageSnapshot,
)
from .presets import (
    VendorPreset,
    detect_preset,
    get_preset,
    list_presets,
    resolve_preset_mapping,
)

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "AuditReport",
    "Discrepancy",
    "InvoiceLine",
    "MappingSpec",
    "OrderRecord",
    "RateCard",
    "SkuSpec",
    "StorageSnapshot",
    "VendorPreset",
    "audit_invoice",
    "detect_preset",
    "get_preset",
    "list_presets",
    "resolve_preset_mapping",
]
