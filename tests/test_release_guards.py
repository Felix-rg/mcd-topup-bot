"""Offline checks of provider replies and storefront media."""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.routes import topup_routes
from app.services import digiflazz_service, media, nickname_service


def test_no_simulated_nickname_or_outbound_request_when_unconfigured(monkeypatch):
    monkeypatch.setattr(nickname_service.settings, "nickname_lookup_url", "")
    with patch.object(httpx.AsyncClient, "post") as post:
        assert asyncio.run(nickname_service.check_game_nickname("ML", "123456", "999")) is None
        post.assert_not_called()


@pytest.mark.parametrize("response_code,reply", [
    (200, {"ref_id": "another"}), (200, {"buyer_sku_code": "wrong"}),
    (200, {"customer_no": "000000"}), (503, {"ref_id": "same"}),
])
def test_provider_inconsistent_response_never_confirms(response_code, reply):
    body = dict(username="test", sign="fixture", ref_id="same", buyer_sku_code="test", customer_no="123456")
    response = httpx.Response(response_code, json={"data": {**reply, "status": "Sukses", "rc": "00"}})
    with patch.object(httpx.AsyncClient, "post", AsyncMock(return_value=response)):
        result = asyncio.run(digiflazz_service._call_digiflazz(body, "transaction", "https://example.invalid"))
    assert digiflazz_service.classify_digiflazz_transaction_response(result) == "SENT_UNKNOWN"


def test_only_matching_gross_total_can_return_invoice():
    check = topup_routes._checked_invoice_outcome
    invoice = {"checkout_url": "https://example.invalid", "reference": "test", "merchant_ref": "LX",
               "total_amount": 10500, "amount_received": 9800}
    assert check(invoice, "LX", 10500) == "SUCCESS"
    assert check(invoice, "other", 10500) == "SENT_UNKNOWN"
    assert check(invoice, "LX", 9800) == "SENT_UNKNOWN"
    assert check({**invoice, "total_amount": 10500.01}, "LX", 10500) == "SENT_UNKNOWN"


def test_upload_rejects_invalid_files_before_publishing(tmp_path, monkeypatch):
    png = min((media.UPLOAD_ROOT / "logos").glob("*.png"), key=lambda path: path.stat().st_size).read_bytes()
    monkeypatch.setattr(media, "UPLOAD_ROOT", tmp_path)
    for extension, payload in [(".jpg", png), (".png", b"<html>"), (".png", b"x" * (media.MAX_BYTES + 1))]:
        with pytest.raises(HTTPException):
            media.save_image("logos", extension, payload)
    assert not list(tmp_path.rglob("*"))
    url = media.save_image("logos", ".png", png)
    assert (tmp_path / "logos" / Path(url).name).read_bytes() == png
    assert not list(tmp_path.rglob("*.part"))
