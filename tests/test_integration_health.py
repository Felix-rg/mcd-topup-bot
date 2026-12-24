import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.services.digiflazz_catalog_client import rejection
from app.services.connections import ensure_idle
from app.routes import topup_routes as shop


@pytest.mark.parametrize("rc",["41","42","45"])
def test_safe_diagnostics(rc):
    msg = rejection(SimpleNamespace(status_code=400, json=lambda: {"data":{"rc":rc,"message":"<html>PRIVATE"}}))
    assert rc in msg and "PRIVATE" not in msg and "<" not in msg


def test_cancelled_invoice_blocks_rotation():
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE topup(payment_status,topup_status,payment_reference,refund_status,provider_outcome,payment_creation_outcome)")
    db.execute("CREATE TABLE customer_open_payments(active)")
    db.execute("INSERT INTO topup VALUES ('CANCELED','FAILED','INV',NULL,'NOT_SENT','SUCCESS')")
    async def scalar(query):
        return db.execute(str(query)).fetchone()
    conn=SimpleNamespace(scalar=scalar)
    with pytest.raises(HTTPException):
        asyncio.run(ensure_idle(conn,"tripay"))
    db.execute("UPDATE topup SET refund_status='CANCEL_CONFIRMED'")
    asyncio.run(ensure_idle(conn,"tripay"))
    db.close()


def test_qris_preserves_both_ranges(monkeypatch):
    monkeypatch.setattr(shop.settings,"dana_minimum",5000)
    monkeypatch.setattr(shop.settings,"dana_maximum",10000)
    result={"success":True,"data":[dict(code="QRIS",active=True,minimum_amount=1000,maximum_amount=3000)]}
    with patch.object(shop.dana_qris,"enabled",return_value=True), patch.object(shop,"get_payment_channels",AsyncMock(return_value=result)):
        channels=asyncio.run(shop.payment_channels())["channels"]
    assert channels[0]["amount_ranges"]==[[5000,10000],[1000,3000]]


@pytest.mark.parametrize("code,status",[("00","PAID"),("01","UNPAID"),("02","PAID"),("05","FAILED"),("07","FAILED")])
def test_dana_status(code,status):
    from app.services import dana_qris
    body=dict(responseCode="2005500",originalPartnerReferenceNo="order",originalReferenceNo="payment",
              serviceCode="47",latestTransactionStatus=code,transAmount={"currency":"IDR","value":"10000.00"})
    with patch.object(dana_qris,"request",AsyncMock(return_value=body)):
        assert asyncio.run(dana_qris.query("order","payment",10000))["status"]==status
        if status=="PAID":
            assert not asyncio.run(dana_qris.query("order","payment",10100))
            assert not asyncio.run(dana_qris.query("another","payment",10000))


def test_backup_detects_corrupt_credentials(tmp_path):
    from scripts import vps
    from app.core import connections as vault
    raw=vault.cipher(vps.settings.secret_key).encrypt(b'{"accounts":{}}')
    path=tmp_path / "accounts.bin"
    path.write_bytes(raw)
    manifest={"accounts_sha256":vps.digest(path)}
    vps.verify_accounts(tmp_path,manifest)
    path.write_bytes(b"bad")
    with pytest.raises(SystemExit):
        vps.verify_accounts(tmp_path,manifest)
