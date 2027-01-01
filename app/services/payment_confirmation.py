"""A signed callback and a verified status lookup must agree before dispatch."""

import json
from dataclasses import dataclass

from sqlalchemy import text

from app.core.settings import settings
from app.database import db_transaction
from app.services.tripay_service import paid_total


def fees_match(payload, gross, customer_fee=None):
    """Check available fee evidence. Never add the fee again to the gross total."""
    fields = {}
    for field in ("fee_customer", "fee_merchant", "total_fee", "amount_received"):
        if field in payload:
            value = paid_total({"amount": payload[field]})
            if value is None or value > gross:
                return False
            fields[field] = value
    customer = fields.get("fee_customer", customer_fee)
    if customer_fee is not None and customer != customer_fee:
        return False
    merchant = fields.get("fee_merchant")
    total = fields.get("total_fee")
    if customer is not None and merchant is not None:
        if total is not None and total != customer + merchant:
            return False
        total = customer + merchant
    if "amount_received" in fields:
        implied = gross - fields["amount_received"]
        if total is not None and implied != total:
            return False
        total = implied
    return total is None or max(customer or 0, merchant or 0) <= total <= gross


@dataclass(frozen=True)
class Result:
    code: str
    message: str

    @property
    def accepted(self):
        return self.code == "OK"


async def apply(order_id, status, payload, *, dana=False):
    """Serialize with cancellation, polling and refunds. Never make network calls here."""
    if status not in {"PAID", "REFUND", "EXPIRED", "FAILED"}:
        return Result("UNKNOWN_STATUS", "Status tidak didukung")
    reference = str(payload.get("reference") or "").strip()
    if not reference or str(payload.get("merchant_ref") or order_id) != order_id:
        return Result("REFERENCE_MISMATCH", "Referensi pembayaran tidak cocok")
    params = dict(id=order_id, ref=reference, raw=json.dumps(payload, default=str))
    async with db_transaction() as db:
        if db.dialect.name == "sqlite":
            await db.exec_driver_sql("BEGIN IMMEDIATE")
        lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
        row = (
            (
                await db.execute(
                    text("""
            SELECT payment_status, topup_status, payment_reference, payment_method,
                   amount, payment_fee, price, phone, refund_status, tripay_payload
            FROM topup WHERE id=:id
        """ + lock),
                    params,
                )
            )
            .mappings()
            .first()
        )
        if not row:
            return Result("ORDER_NOT_FOUND", "Pesanan tidak ditemukan")
        gateway = await db.scalar(text("SELECT gateway FROM finance_quotes WHERE order_id=:id"), params)
        if row["payment_method"] in ("FREE_PROMO", "WALLET") or (gateway == "DANA") != dana:
            return Result("GATEWAY_MISMATCH", "Penyedia pembayaran berbeda")
        if row["payment_reference"] and row["payment_reference"] != reference:
            return Result("REFERENCE_MISMATCH", "Referensi pembayaran tidak cocok")
        current = row["payment_status"]
        late = current in ("CANCELED", "CANCELLED", "FAILED", "EXPIRED")
        if status == "PAID":
            gross = int(row["amount"] or 0)
            fee = int(row["payment_fee"] or 0)
            reason = None
            if (gross > 0 and paid_total(payload) != gross) or (settings.is_production and gross <= 0):
                reason = Result("AMOUNT_MISMATCH", "Total pembayaran tidak cocok")
            elif not dana and (
                (row["price"] and gross != row["price"] + fee)
                or not fees_match(payload, gross, fee)
                or str(payload.get("is_closed_payment", "1")) != "1"
                or (
                    payload.get("payment_method_code")
                    and row["payment_method"]
                    and payload["payment_method_code"] != row["payment_method"]
                )
            ):
                reason = Result("FEE_MISMATCH", "Periksa metode, biaya dan penerimaan TriPay")
            if reason:
                if current == "UNPAID" or late:
                    await db.execute(
                        text("""
                        INSERT INTO ops_payment_reviews(order_id,reason) VALUES(:id,:reason)
                        ON CONFLICT(order_id) DO UPDATE SET reason=:reason
                    """),
                        {**params, "reason": reason.code},
                    )
                return reason
            await db.execute(text("DELETE FROM ops_payment_reviews WHERE order_id=:id"), params)
            if late and row["topup_status"] == "FAILED":
                await db.execute(
                    text("""
                    UPDATE topup SET payment_reference=:ref, payment_creation_outcome='SUCCESS',
                        tripay_payload=:raw, refund_status='PAYMENT_RECEIVED_AFTER_CANCEL',
                        refund_note=COALESCE(NULLIF(refund_note,''),'Pembayaran masuk setelah tagihan ditutup. Periksa refund.'),
                        status_updated_at=CURRENT_TIMESTAMP
                    WHERE id=:id AND COALESCE(refund_status,'') NOT IN ('REFUNDED','PAYMENT_RECEIVED_AFTER_CANCEL')
                """),
                    params,
                )
                return Result("OK", "Pembayaran terlambat masuk antrean pemeriksaan refund")
            if current not in ("UNPAID", "PAID"):
                return Result("OK", "Status akhir dipertahankan")
            if current == "UNPAID":
                await db.execute(
                    text("""
                    UPDATE topup SET payment_status='PAID',
                        topup_status=CASE WHEN COALESCE(topup_status,'') IN ('','PENDING_PAYMENT')
                            THEN 'PROCESSING' ELSE topup_status END,
                        payment_reference=:ref, payment_creation_outcome='SUCCESS',
                        tripay_payload=CASE WHEN :has_fee=1 THEN :raw ELSE COALESCE(tripay_payload,:raw) END,
                        payment_last_check_at=CURRENT_TIMESTAMP, status_updated_at=CURRENT_TIMESTAMP
                    WHERE id=:id AND payment_status='UNPAID'
                """),
                    {**params, "has_fee": int("fee_merchant" in payload)},
                )
                if row["phone"] and row["topup_status"] in (
                    "PENDING_PAYMENT",
                    "",
                    None,
                ):
                    await db.execute(
                        text("""
                        INSERT INTO notification_outbox(channel,recipient,subject,body,status,reference_type,reference_id,event_key)
                        VALUES('WHATSAPP',:phone,'Pembayaran diterima',:body,'QUEUED','topup',:id,:key)
                        ON CONFLICT(event_key) DO NOTHING
                    """),
                        dict(
                            id=order_id,
                            phone=row["phone"],
                            key=f"WHATSAPP:topup:{order_id}:Pembayaran diterima",
                            body=f"Pembayaran order {order_id} diterima. Topup sedang diproses.",
                        ),
                    )
            await db.execute(
                text("""
                UPDATE promotion_redemptions SET status='REDEEMED',redeemed_at=COALESCE(redeemed_at,CURRENT_TIMESTAMP),
                expires_at=NULL, updated_at=CURRENT_TIMESTAMP WHERE order_id=:id AND status='RESERVED'
            """),
                params,
            )
        else:
            refund = status == "REFUND"
            if current != "UNPAID" and not (
                refund and (current == "PAID" or row["refund_status"] == "PAYMENT_RECEIVED_AFTER_CANCEL")
            ):
                return Result("OK", "Status akhir dipertahankan")
            if (
                refund
                and ("amount" in payload or "total_amount" in payload)
                and paid_total(payload) != row["amount"]
            ):
                return Result("AMOUNT_MISMATCH", "Nominal refund tidak cocok")
            await db.execute(
                text("""
                UPDATE topup SET payment_status=:status, payment_reference=:ref,
                    payment_creation_outcome='SUCCESS', status_updated_at=CURRENT_TIMESTAMP,
                    topup_status=CASE WHEN :refund=0 OR topup_status='PENDING_PAYMENT' THEN 'FAILED' ELSE topup_status END,
                    refund_status=CASE WHEN :refund=1 THEN 'REFUNDED' ELSE refund_status END,
                    refunded_at=CASE WHEN :refund=1 THEN CURRENT_TIMESTAMP ELSE refunded_at END
                WHERE id=:id
            """),
                dict(**params, status=status, refund=int(refund)),
            )
            if refund:
                await db.execute(text("DELETE FROM ops_payment_reviews WHERE order_id=:id"), params)
            await db.execute(
                text("""
                UPDATE promotion_redemptions SET status='RELEASED', released_at=COALESCE(released_at,CURRENT_TIMESTAMP),
                updated_at=CURRENT_TIMESTAMP WHERE order_id=:id AND (status='RESERVED' OR (:refund=1 AND status='REDEEMED'))
            """),
                dict(**params, refund=int(refund)),
            )
    return Result("OK", "Status pembayaran diproses")
