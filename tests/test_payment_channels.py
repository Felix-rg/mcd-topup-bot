import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from app.routes import topup_routes


def _provider_response(*channels):
    return {"success": True, "data": list(channels)}


def _channel(
    code="DANA",
    *,
    active=True,
    maintenance=False,
    minimum_amount=1000,
    maximum_amount=10_000_000,
    fee_customer=None,
    minimum_fee=0,
):
    return {
        "code": code,
        "name": code,
        "group": "E-Wallet",
        "active": active,
        "maintenance": maintenance,
        "minimum_amount": minimum_amount,
        "maximum_amount": maximum_amount,
        "fee_customer": fee_customer or {"flat": 0, "percent": 3},
        "minimum_fee": minimum_fee,
    }


def test_active_inactive_and_maintenance_channels_are_explicit() -> None:
    response = _provider_response(
        _channel("DANA", active=True),
        _channel("OVO", active=False),
        _channel("QRIS", active=True, maintenance=True),
    )
    with patch.object(topup_routes, "get_payment_channels", new=AsyncMock(return_value=response)):
        result = asyncio.run(topup_routes.payment_channels())

    assert result["success"] is True
    by_code = {channel["code"]: channel for channel in result["channels"]}
    assert by_code["DANA"]["active"] is True
    assert by_code["OVO"]["active"] is False
    assert by_code["QRIS"]["maintenance"] is True
    assert by_code["QRIS"]["active"] is False
    assert by_code["WALLET"]["active"] is True
    assert result["source"] == "tripay"


def test_provider_failure_returns_error_without_static_channels() -> None:
    response = {"success": False, "message": "provider unavailable", "data": []}
    with patch.object(topup_routes, "get_payment_channels", new=AsyncMock(return_value=response)):
        result = asyncio.run(topup_routes.payment_channels())

    assert isinstance(result, JSONResponse)
    assert result.status_code == 503
    payload = json.loads(result.body)
    assert payload["success"] is False
    assert payload["channels"] == []
    assert payload["reason_code"] == "PAYMENT_CHANNELS_UNAVAILABLE"
    assert "provider unavailable" not in str(payload)


@pytest.mark.parametrize(
    ("channel", "reason_code"),
    [
        (_channel(active=False), "PAYMENT_CHANNEL_INACTIVE"),
        (_channel(active=True, maintenance=True), "PAYMENT_CHANNEL_MAINTENANCE"),
    ],
)
def test_inactive_or_maintenance_channel_cannot_be_quoted(channel, reason_code) -> None:
    with patch.object(
        topup_routes,
        "get_payment_channels",
        new=AsyncMock(return_value=_provider_response(channel)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(topup_routes._quote_payment_fee(7416, "DANA"))

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["reason_code"] == reason_code


@pytest.mark.parametrize(
    ("amount", "reason_code"),
    [
        (999, "PAYMENT_AMOUNT_BELOW_MINIMUM"),
        (5001, "PAYMENT_AMOUNT_ABOVE_MAXIMUM"),
    ],
)
def test_minimum_and_maximum_amount_are_validated_by_backend(amount, reason_code) -> None:
    channel = _channel(minimum_amount=1000, maximum_amount=5000)
    calculate = AsyncMock()
    with (
        patch.object(
            topup_routes,
            "get_payment_channels",
            new=AsyncMock(return_value=_provider_response(channel)),
        ),
        patch.object(topup_routes, "calculate_fee", new=calculate),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(topup_routes._quote_payment_fee(amount, "DANA"))

    assert exc_info.value.detail["reason_code"] == reason_code
    calculate.assert_not_awaited()


def test_non_promo_quote_uses_nested_backend_customer_fee() -> None:
    channel = _channel(minimum_fee=1000)
    fee_response = {
        "success": True,
        "data": [
            {
                "code": "DANA",
                "fee": {"flat": 0, "percent": "3.00"},
                "total_fee": {"merchant": 0, "customer": 1000},
            }
        ],
    }
    with (
        patch.object(
            topup_routes,
            "get_payment_channels",
            new=AsyncMock(return_value=_provider_response(channel)),
        ),
        patch.object(topup_routes, "calculate_fee", new=AsyncMock(return_value=fee_response)),
    ):
        fee, source = asyncio.run(topup_routes._quote_payment_fee(7416, "DANA"))

    assert fee == 1000
    assert source == "tripay"


def test_channel_fee_rule_is_backend_fallback_when_calculator_is_missing() -> None:
    channel = _channel(minimum_fee=1000)
    with (
        patch.object(
            topup_routes,
            "get_payment_channels",
            new=AsyncMock(return_value=_provider_response(channel)),
        ),
        patch.object(
            topup_routes,
            "calculate_fee",
            new=AsyncMock(return_value={"success": True, "data": [{}]}),
        ),
    ):
        fee, source = asyncio.run(topup_routes._quote_payment_fee(7416, "DANA"))

    assert fee == 1000
    assert source == "tripay_channel"


def test_free_promo_fee_is_zero_without_tripay_calls() -> None:
    get_channels = AsyncMock()
    calculate = AsyncMock()
    with (
        patch.object(topup_routes, "get_payment_channels", new=get_channels),
        patch.object(topup_routes, "calculate_fee", new=calculate),
    ):
        fee, source = asyncio.run(topup_routes._quote_payment_fee(0, "DANA"))

    assert fee == 0
    assert source == "free_checkout"
    get_channels.assert_not_awaited()
    calculate.assert_not_awaited()


def test_live_briva_without_redirect_and_dana_invoice_guards():
    order = "order-1"
    for gateway, details in [
        ("TRIPAY", {"pay_code": "00123"}),
        ("DANA", {"qr_url": "data:image/png;base64,TEST"}),
    ]:
        invoice = dict(
            _invoice_outcome="SUCCESS",
            _gateway=gateway,
            merchant_ref=order,
            reference="ref",
            raw=dict(merchant_ref=order, reference="ref", amount=14250),
            **details,
        )
        assert topup_routes._checked_invoice_outcome(invoice, order, 14250) == "SUCCESS"
        assert topup_routes._checked_invoice_outcome(invoice, order, 10000) != "SUCCESS"
        assert (
            topup_routes._checked_invoice_outcome(invoice, "other", 14250) != "SUCCESS"
        )


def test_checkout_selects_dana_only_for_eligible_qris(monkeypatch):
    monkeypatch.setattr(topup_routes.dana_qris, "enabled", lambda: True)
    monkeypatch.setattr(topup_routes.dana_qris, "fee", lambda n: 100)
    monkeypatch.setattr(topup_routes.settings, "dana_minimum", 1000)
    monkeypatch.setattr(topup_routes.settings, "dana_maximum", 20000)
    tripay = AsyncMock(return_value=(4250, "tripay", 0))
    monkeypatch.setattr(topup_routes, "_tripay_fees", tripay)
    run = topup_routes._fee_components
    assert asyncio.run(run(10000, "BRIVA")) == (4250, "tripay", 0)
    tripay.return_value = (820, "tripay", 0)
    assert asyncio.run(run(10000, "QRIS")) == (820, "tripay", 0)
    tripay.return_value = (0, "tripay", 250)
    assert asyncio.run(run(10000, "QRIS")) == (0, "dana", 100)
    assert asyncio.run(run(25000, "QRIS")) == (0, "tripay", 250)


def test_live_fee_selects_matching_channel_not_first():
    response = _provider_response(
        dict(code="QRIS", total_fee=dict(customer=0, merchant=820)),
        dict(code="BRIVA", total_fee=dict(customer=4250, merchant=0)),
    )
    with patch.object(
        topup_routes,
        "get_payment_channels",
        AsyncMock(return_value=_provider_response(_channel("BRIVA"))),
    ), patch.object(topup_routes, "calculate_fee", AsyncMock(return_value=response)):
        assert asyncio.run(topup_routes._tripay_fees("BRIVA", 10000)) == (
            4250,
            "tripay",
            0,
        )


def test_live_batch_omits_code_and_compares_dana(monkeypatch):
    from app.services import tripay_service
    request = AsyncMock(return_value=_provider_response(
        dict(code="BRIVA", total_fee=dict(customer=4250, merchant=0)),
        dict(code="QRIS", total_fee=dict(customer=300, merchant=250)),
    ))
    monkeypatch.setattr(tripay_service, "_tripay_request", request)
    monkeypatch.setattr(topup_routes.dana_qris, "enabled", lambda: True)
    monkeypatch.setattr(topup_routes.dana_qris, "fee", lambda n: 100)
    monkeypatch.setattr(topup_routes.settings, "dana_minimum", 1000)
    monkeypatch.setattr(topup_routes.settings, "dana_maximum", 20000)
    fees = asyncio.run(topup_routes.payment_fees(10000))["fees"]
    assert request.call_args.kwargs["params"] == {"amount": 10000}
    request.assert_awaited_once()
    assert fees == {"BRIVA": 4250, "QRIS": 0, "WALLET": 0}
    assert asyncio.run(topup_routes.payment_fees(30000))["fees"]["QRIS"] == 300
