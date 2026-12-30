"""Separate merchant pricing assumptions from customer-facing Tripay fees."""
import re
from decimal import Decimal


def _parts(fee):
    if not isinstance(fee, dict):
        return None
    flat, percent = str(fee.get("flat")), str(fee.get("percent"))
    if not re.fullmatch(r"[0-9]{1,13}(?:[.]0+)?", flat):
        return None
    if not re.fullmatch(r"[0-9]{1,2}(?:[.][0-9]{1,2}0*)?", percent):
        return None
    amount, bps = int(Decimal(flat)), int(Decimal(percent) * 100)
    if amount <= 10**12 and bps <= 9000:
        return dict(flat=amount, bps=bps)
    return None


def tripay_channels(rows):
    rates = {}
    seen, duplicates = set(), set()
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("active") not in (True, 1, "1"):
            continue
        if str(row.get("maintenance")).lower() in {"1", "true", "yes", "active", "enabled"}:
            continue
        if str(row.get("status")).strip().lower() in {"inactive", "disabled", "unavailable", "maintenance", "down"}:
            continue
        code = row.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9_-]{1,50}", code):
            continue
        if code in seen:
            duplicates.add(code)
        seen.add(code)
        merchant = _parts(row.get("fee_merchant"))
        if merchant is not None:
            # The customer portion is for display only, never a pricing input.
            rates[code] = dict(name="Tripay:" + code, **merchant, customer=_parts(row.get("fee_customer")))
    return [rate for code, rate in rates.items() if code not in duplicates]
