import subprocess
import sys
from pathlib import Path

import pytest
from app.services.finance import Policy, Rate, recommend


def test_merchant_rates_and_rounding():
    policy = Policy(rates=[Rate(name="Tripay", flat=750, bps=70), Rate(name="Tripay:QRIS", bps=70)],
                    pricing_rate="Tripay:QRIS")
    rec = recommend(policy, 150, "sku", "Pulsa", 9850)
    assert (rec["price"], rec["fee"], rec["profit"]) == (10900, 77, 773)
    assert policy.channel_rate("Tripay", "QRIS").fee(10000) == 70
    assert policy.channel_rate("Tripay", "VA").fee(10000) == 820
    assert policy.channel_rate("DANA", "QRIS") is None
    with pytest.raises(ValueError):
        Policy(pricing_rate="unknown")


def test_finance_end_to_end():
    subprocess.run([sys.executable, str(Path(__file__).with_name("finance_scenario.py"))],
                   check=True, timeout=90)
