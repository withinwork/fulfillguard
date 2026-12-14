# Contributing to FulfillGuard

Thank you for helping make 3PL and parcel billing transparent for e-commerce operations teams!

## Principles
1. **No LLM arithmetic**: AI adapters may assist with schema normalization or text classification, but all financial calculations MUST remain deterministic (`decimal.Decimal`) and unit-tested.
2. **Zero false-positive inflation**: Never double-count the same billed dollar across multiple rules or invent unverified monetary damages.
3. **Keep core dependency-free**: The core `fulfillguard` package uses Python 3.10+ standard library only.

## Adding a 3PL Preset or Rule
1. Add sanitized, synthetic fixture rows (never commit real customer PII, tracking numbers, or proprietary contracts).
2. Add unit tests under `tests/` covering both positive detection and clean non-triggering controls.
3. Run the full test suite before opening a PR:
   ```bash
   PYTHONPATH=src python3 -m unittest discover -s tests -v
   ```
