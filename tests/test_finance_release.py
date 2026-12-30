import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.services import finance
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


def test_zero_merchant_fee_requires_explicit_planning_choice():
    with pytest.raises(ValueError, match="konfirmasi"):
        Policy(guard=True, publish=True)
    rate = Rate(name="Tripay:BRIVA", confirmed_zero=True)
    p = Policy(guard=True, publish=True, pricing_rate=rate.name,
               rates=[Rate(name="Tripay", flat=750, bps=70), rate])
    saved = Policy.model_validate_json(p.model_dump_json())
    assert saved.planning_rate().configured()
    assert recommend(saved, 150, "sku", "Games", 9850)["fee"] == 0
    assert saved.channel_rate("Tripay", "BRIVA").fee(10000) == 0
    assert saved.channel_rate("Tripay", "VA").fee(10000) == 820
    assert Policy(guard=True, publish=True, rates=[Rate(name="Tripay", confirmed_zero=True)])


@pytest.mark.asyncio
async def test_zero_pricing_assumption_does_not_override_checkout_quote(monkeypatch):
    policy = Policy(guard=True, publish=True, rates=[Rate(name="Tripay", confirmed_zero=True)])
    monkeypatch.setattr(finance, "current", AsyncMock(return_value=(1, policy, 0, 1)))
    conn = AsyncMock()
    args = (conn, "order", "sku", "Games", 10000, 16000, 0, "BRIVA")
    with pytest.raises(HTTPException) as blocked:
        await finance.capture(*args, None, False)
    assert blocked.value.status_code == 409
    conn.execute.assert_not_awaited()
    for fee in (0, 4250):
        await finance.capture(*args, fee, False)
        assert conn.execute.await_args.args[1]["fee"] == fee


def test_finance_end_to_end():
    subprocess.run([sys.executable, str(Path(__file__).with_name("finance_scenario.py"))],
                   check=True, timeout=90)
