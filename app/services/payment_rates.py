"""Only merchant charges with explicit units can become pricing assumptions."""
import re
from decimal import Decimal


def tripay_channels(rows):
    rates = {}
    duplicates = set()
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("active") not in (True, 1, "1"):
            continue
        if str(row.get("maintenance")).lower() in {"1", "true", "yes", "active", "enabled"}:
            continue
        if str(row.get("status")).strip().lower() in {"inactive", "disabled", "unavailable", "maintenance", "down"}:
            continue
        code = row.get("code")
        fee = row.get("fee_merchant")
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9_-]{1,50}", code):
            continue
        if code in rates:
            duplicates.add(code)
        if not isinstance(fee, dict):
            continue
        flat, percent = str(fee.get("flat")), str(fee.get("percent"))
        if not re.fullmatch(r"[0-9]{1,13}(?:[.]0+)?", flat):
            continue
        if not re.fullmatch(r"[0-9]{1,2}(?:[.][0-9]{1,2}0*)?", percent):
            continue
        amount, bps = int(Decimal(flat)), int(Decimal(percent) * 100)
        if amount <= 10**12 and bps <= 9000:
            rates[code] = dict(name="Tripay:" + code, flat=amount, bps=bps)
    return [rate for code, rate in rates.items() if code not in duplicates]
