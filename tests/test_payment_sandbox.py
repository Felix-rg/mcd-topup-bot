import asyncio
import hmac
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app.services import payment_sandbox as sb, provider_profiles

pytestmark = pytest.mark.asyncio
KEYS = dict(
    tripay_merchant_code="TTEST",
    tripay_api_key="DEV-test",
    tripay_private_key="test-secret",
)
BILL = dict(method="QRIS", amount=10000)


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setattr(sb.vault, "FILE", tmp_path / "vault")
    monkeypatch.setattr(
        sb.vault, "state", dict(revision=0, accounts={"tripay": "live"}, paused=False)
    )
    monkeypatch.setattr(sb, "LOCK", asyncio.Lock())
    monkeypatch.setattr(sb, "send", AsyncMock())
    return SimpleNamespace(
        secret_key="z" * 40,
        app_base_url="https://test.invalid",
        tripay_private_key="live",
    )


async def call(server, op, key="tripay", **data):
    return await sb.run(dict(provider=key, revision=0, operation=op, **data), server, 1)


async def test_trip_basic(server):
    for fields in [
        dict(KEYS, tripay_api_key="prod"),
        dict(KEYS, tripay_private_key="live"),
    ]:
        with pytest.raises(HTTPException):
            await call(server, "save", fields=fields)
    sb.send.assert_not_called()
    sb.send.return_value = dict(
        success=True,
        data=[dict(active=True, code="QRIS", icon_url="https://tripay.co.id/qris.png")],
    )
    await call(server, "test", fields=KEYS)
    assert not sb.vault.FILE.exists()
    result = await call(server, "save", fields=KEYS)
    assert (
        "test-secret" not in str(result)
        and b"test-secret" not in sb.vault.FILE.read_bytes()
    )
    assert (
        sb.vault.state["sandbox"]["tripay"]["icons"]["QRIS"]
        == "https://tripay.co.id/qris.png"
    )
    assert sb.vault.load(server.secret_key)["accounts"] == {"tripay": "live"}

    async def invoice(method, url, **kw):
        assert method == "POST" and url == sb.TRIPAY + "/transaction/create"
        assert kw["json"]["callback_url"] == server.app_base_url + sb.CALLBACK
        return dict(
            success=True,
            data=dict(
                merchant_ref=kw["json"]["merchant_ref"],
                amount=10000,
                reference="REF1",
                qr_string="MOCK-TEST-PAYLOAD",
                checkout_url="https://bad.invalid/",
            ),
        )

    sb.send.side_effect = invoice
    result = await call(server, "invoice", **BILL)
    assert result["qr"].startswith("data:image/png;base64,iVBOR")
    row = result["sandbox"]["invoice"]
    assert "link" not in row
    with pytest.raises(HTTPException):
        await call(server, "invoice", **BILL)

    async def notify(key=b"test-secret", **args):
        raw = json.dumps(
            dict(
                {
                    "reference": "REF1",
                    "merchant_ref": row["id"],
                    "total_amount": 10000,
                    "status": "PAID",
                },
                **args
            )
        ).encode()
        headers = {
            "X-Callback-Event": "payment_status",
            "X-Callback-Signature": hmac.digest(key, raw, "sha256").hex(),
        }

        async def stream():
            yield raw

        return await sb.callback(
            SimpleNamespace(headers=headers, stream=stream), server
        )

    for args in [
        dict(key=b"wrong"),
        dict(total_amount=1),
        dict(reference="wrong"),
        dict(merchant_ref="wrong"),
    ]:
        with pytest.raises(HTTPException):
            await notify(**args)
    assert await notify() == await notify() == {"success": True}
    assert sb.public_state(sb.vault.state)["tripay"]["invoice"]["status"] == "PAID"
    assert sb.vault.state["accounts"] == {"tripay": "live"}
    await call(server, "remove", id=row["id"])
    assert not sb.public_state(sb.vault.state)


async def test_dana(server):
    keys = dict.fromkeys(sb.vault.FIELDS["dana"], "sample")
    keys["dana_private_key"] = (
        rsa.generate_private_key(65537, 2048)
        .private_bytes(pem.Encoding.PEM, pem.PrivateFormat.PKCS8, pem.NoEncryption())
        .decode()
    )
    await call(server, "save", "dana", fields=keys)
    sb.send.assert_not_called()
    sb.send.return_value = dict(
        responseCode="2004700", qrContent="0102125303360540510000", referenceNo="R1"
    )
    result = await call(server, "invoice", "dana", **BILL)
    assert result["qr"].startswith("data:image/png") and "qrContent" not in str(
        sb.vault.state
    )
    assert sb.send.call_args.args[1] == sb.DANA + sb.dana_qris.GENERATE
    oid = result["sandbox"]["invoice"]["id"]
    sb.send.return_value = dict(
        responseCode="2005500",
        originalPartnerReferenceNo=oid,
        originalReferenceNo="R1",
        serviceCode="47",
        latestTransactionStatus="00",
        transAmount=dict(currency="IDR", value="10000.00"),
    )
    result = await call(server, "status", "dana", id=oid)
    assert result["sandbox"]["invoice"]["status"] == "PAID"
    assert sb.send.call_args.args[1] == sb.DANA + sb.dana_qris.QUERY


async def test_custom(server, monkeypatch):
    base = "https://sandbox.example.org"
    plan = dict(
        path="/new",
        method="POST",
        auth="api-key",
        key="token",
        params=dict(order="reference", total="amount"),
        mapping=dict(reference="ref", url="link"),
    )
    status = dict(plan, path="/check", method="GET", mapping=dict(status="status"))
    data = dict(
        action="create_profile",
        kind="payment",
        name="Demo",
        adapter="custom",
        url=base,
        fields=dict(token="fake-secret"),
        plans=dict(invoice=plan, status=status),
        sandbox=True,
    )
    key, _ = provider_profiles.modify(sb.vault.state, data)
    with pytest.raises(HTTPException):
        provider_profiles.modify(
            sb.vault.state, dict(data, action="edit_profile", id=key, sandbox=False)
        )
    monkeypatch.delenv("LIXAFA_SANDBOX_URLS", raising=False)
    with pytest.raises(HTTPException):
        await call(server, "invoice", key, **BILL)
    sb.send.assert_not_called()
    monkeypatch.setenv("LIXAFA_SANDBOX_URLS", base + "/new " + base + "/check")
    sb.send.return_value = dict(ref="TEST1", link="https://bad.invalid")
    row = (await call(server, "invoice", key, **BILL))["sandbox"]["invoice"]
    assert sb.send.call_args.kwargs["headers"]["X-API-Key"] == "fake-secret"
    assert "link" not in row
    sb.send.return_value = dict(status="SUCCESS")
    assert (await call(server, "status", key, id=row["id"]))["sandbox"]["invoice"][
        "status"
    ] == "SUCCESS"


async def test_unreadable(server):
    sb.send.side_effect = ValueError("<html>secret</html>")
    with pytest.raises(HTTPException) as exc:
        await call(server, "save", fields=KEYS)
    assert exc.value.status_code == 502 and "secret" not in exc.value.detail


async def test_provider_qr_url_only():
    url = "https://payment.tripay.co.id/qr/img.png"
    assert sb.tripay_service.qr_image({"qr_url": url}) == url
    assert not sb.tripay_service.qr_image(
        {"qr_url": "https://tripay.co.id.bad.invalid/code"}
    )
    assert not sb.tripay_service.qr_image({"qr_url": "javascript:bad"})
