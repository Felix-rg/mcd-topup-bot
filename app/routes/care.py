"""Private support inbox. WebSockets carry invalidations only, never messages or credentials."""

import asyncio
import hashlib
import hmac
import re
import secrets
import time
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core import connections
from app.core.database import get_engine
from app.routes import admin_routes as admin
from app.routes import topup_routes as shop
from app.routes import trial
from app.services import care

router = APIRouter()
staff = admin._require_permission("care:manage")
staff_access = Depends(staff)
Scope = Literal["live", "trial"]
signal_secret = secrets.token_bytes(32)
listeners = {}


def channel(scope, principal):
    return hmac.digest(signal_secret, f"{scope}:{principal}".encode(), "sha256").hex()


def notify(scope, principal):
    for key in [channel(scope, principal), channel(scope, "staff")]:
        for event in listeners.get(key, ()):
            event.set()


@router.websocket("/care/events")
async def events(ws: WebSocket):
    if sum(map(len, listeners.values())) >= 250:
        await ws.close()
        return
    await ws.accept()
    event = asyncio.Event()
    key = None
    try:
        key = await asyncio.wait_for(ws.receive_text(), 5)
        if not re.fullmatch("[0-9a-f]{64}", key):
            return
        listeners.setdefault(key, set()).add(event)
        while True:
            try:
                await asyncio.wait_for(event.wait(), 20)
            except TimeoutError:
                pass
            await ws.send_text("change" if event.is_set() else "ping")
            event.clear()
    except (TimeoutError, WebSocketDisconnect, RuntimeError, OSError, KeyError):
        pass
    finally:
        if key in listeners:
            listeners[key].discard(event)
            if not listeners[key]:
                del listeners[key]
        try:
            await ws.close()
        except RuntimeError:
            pass


class Rule(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    keys: str = Field(max_length=180)
    reply: str = Field(min_length=1, max_length=800)
    action: Literal["reply", "queue", "order", "promo"]


class Config(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    welcome: str = Field(min_length=1, max_length=300)
    away: str = Field(min_length=1, max_length=300)
    start: int = Field(ge=0, le=23)
    end: int = Field(ge=0, le=23)
    quick: list[str] = Field(max_length=20)
    rules: list[Rule] = Field(max_length=20)


class Action(BaseModel):
    id: str = Field(default="", max_length=80)
    action: Literal[
        "send",
        "claim",
        "close",
        "reopen",
        "resume_bot",
        "rate",
        "transfer",
        "note",
        "priority",
        "archive",
    ] = "send"
    body: str = Field(default="", max_length=1500)
    oid: str = Field(default="", max_length=128)
    image: str = Field(default="", max_length=1400000)
    rev: int = Field(default=0, ge=0)
    rating: int = Field(default=0, ge=0, le=5)


async def identity(req, scope):
    if bool(connections.state.get("trial")) != (scope == "trial"):
        raise HTTPException(409, "Mode toko berubah. Muat ulang halaman.")
    if scope == "live":
        who = await shop._optional_customer_from_request(req)
        if who:
            return "member:" + str(who["id"]), who["name"]
        if req.headers.get("customer-token"):
            raise HTTPException(401, "Masuk kembali ke akunmu.")
    guest = req.headers.get("x-care-guest", "")
    if not re.fullmatch("[0-9a-f]{64}", guest):
        raise HTTPException(401, "Sesi chat tidak tersedia.")
    digest = hashlib.sha256(guest.encode()).hexdigest()
    return "guest:" + digest, "Tamu " + digest[:5].upper()


async def order_info(db, scope, oid, request=None, principal=None):
    if not oid:
        return None
    if scope == "trial":
        item = trial.orders.get(oid)
        if (
            not item
            or item["_epoch"] != connections.state.get("trial")
            or time.monotonic() > item["expires"] + 1800
            or (
                request
                and (
                    item.get("_care") != principal
                    or (item["_key"] and not trial.owner(request))
                )
            )
        ):
            if request:
                raise HTTPException(403, "Gunakan pesanan uji dari browser ini.")
            return None
        trial.view(item)
        return {
            "id": oid,
            "product": "Simulasi",
            "amount": item["total"],
            "payment_status": item["payment_status"],
            "topup_status": item["topup_status"],
        }
    record = (
        (
            await db.execute(
                text("""SELECT t.id, t.customer_id, COALESCE(p.name,t.nominal) AS product,t.amount,t.payment_status,t.topup_status,t.refund_status
        FROM topup t LEFT JOIN products p ON t.nominal=p.sku WHERE t.id=:oid"""),
                {"oid": oid},
            )
        )
        .mappings()
        .first()
    )
    if request:
        if not record:
            raise HTTPException(403, "Akses order tidak valid")
        await shop._require_order_access(request, oid, record["customer_id"])
    if not record:
        return None
    return {k: v for k, v in record.items() if k != "customer_id"}


async def agents(db):
    rows = (
        await db.execute(
            text(
                "SELECT username,role,permissions FROM admin WHERE active=1 ORDER BY username"
            )
        )
    ).all()
    return [u for u, r, p in rows if "care:manage" in admin._parse_permissions(p, r)]


@router.put("/admin/api/care/{scope}/config")
async def save_settings(scope: Scope, p: Config, user=staff_access):
    if user["role"] != "owner":
        raise HTTPException(403, "Hanya pemilik toko.")
    if any(not x.strip() or len(x) > 500 for x in p.quick):
        raise HTTPException(400, "Balasan cepat harus berisi 1–500 karakter.")
    async with get_engine().begin() as db:
        await db.execute(
            text("""INSERT INTO care_config(scope,config) VALUES(:s,:c)
           ON CONFLICT(scope) DO UPDATE SET config=excluded.config"""),
            {"s": scope, "c": p.model_dump_json()},
        )
        await admin._write_audit_log(
            user,
            action="care.settings",
            entity_type="care",
            entity_id=scope,
            connection=db,
        )
    return {"success": True}


async def snapshot(scope, principal, tid, seen, agent=None):
    is_admin = agent is not None
    args = {"s": scope, "p": principal, "id": tid, "seen": seen}
    clause = "scope=:s" + ("" if is_admin else " AND principal=:p")
    async with get_engine().begin() as db:
        cfg = await care.config(db, scope)
        result = {
            "channel": channel(scope, principal),
            "config": cfg
            if is_admin
            else {
                "name": cfg["name"],
                "welcome": cfg["welcome"],
                "rules": [r["title"] for r in cfg["rules"]],
            },
            "outside": care.outside(cfg),
        }
        if is_admin:
            result.update(
                me=agent["username"],
                owner=agent["role"] == "owner",
                agents=await agents(db),
            )
            result["stats"] = dict(
                (
                    await db.execute(
                        text("""SELECT count(*) AS total,
              sum(CASE WHEN stage IN ('done','archive') THEN 1 ELSE 0 END) AS solved,
              avg(first_reply-created) AS seconds, avg(rating) AS stars,count(rating) AS votes,
              sum(CASE WHEN stage IN ('done','archive') AND first_reply IS NULL THEN 1 ELSE 0 END) AS automated
              FROM care_threads WHERE scope=:s"""),
                        args,
                    )
                )
                .mappings()
                .one()
            )
            result["performance"] = [
                dict(r)
                for r in (
                    await db.execute(
                        text(
                            """SELECT agent,count(*) AS total,avg(rating) AS stars FROM care_threads WHERE scope=:s AND agent<>'' GROUP BY agent"""
                        ),
                        args,
                    )
                ).mappings()
            ]
        if tid:
            row = (
                (
                    await db.execute(
                        text(f"SELECT * FROM care_threads WHERE id=:id AND {clause}"),
                        args,
                    )
                )
                .mappings()
                .first()
            )
            if not row:
                raise HTTPException(404, "Percakapan tidak ditemukan.")
            if seen > 0 and seen <= row["rev"]:
                col = "staff_seen" if is_admin else "user_seen"
                await db.execute(
                    text(
                        f"UPDATE care_threads SET {col}=:seen WHERE id=:id AND {col}<:seen"
                    ),
                    args,
                )
            result["current"] = {
                k: v for k, v in row.items() if k not in ("principal", "first_reply")
            }
            if is_admin:
                result["current"]["contact"] = channel(
                    scope, "contact:" + row["principal"]
                )[:20]
            else:
                result["current"].pop("priority")
            result["order"] = await order_info(db, scope, row["oid"])
            visible = "" if is_admin else " AND kind<>'note'"
            result["messages"] = [
                dict(r)
                for r in (
                    await db.execute(
                        text(f"""SELECT seq,kind,author,body,sent,image IS NOT NULL AS attached
              FROM care_messages WHERE thread=:id {visible} ORDER BY seq"""),
                        args,
                    )
                ).mappings()
            ]
        unread = "last_user>staff_seen" if is_admin else "last_staff>user_seen"
        result["threads"] = [
            dict(r)
            for r in (
                await db.execute(
                    text(f"""SELECT id,principal,label,topic,stage,agent,priority,oid,updated,rev,({unread}) AS unread
            FROM care_threads WHERE {clause} ORDER BY CASE WHEN stage IN ('queue','active','waiting') THEN 0 ELSE 1 END,updated DESC,id DESC LIMIT 500"""),
                    args,
                )
            ).mappings()
        ]
        for item in result["threads"]:
            contact = item.pop("principal")
            if is_admin:
                item["contact"] = channel(scope, "contact:" + contact)[:20]
            else:
                item.pop("priority")
        return result


async def change(scope, principal, label, p, req, agent=None):
    msg = p.body.strip()
    who = agent["username"] if agent else label
    action = p.action
    if not agent and action not in ("send", "close", "reopen", "rate", "resume_bot"):
        raise HTTPException(403, "Akses ditolak.")
    if action in ("send", "note") and not msg and not (action == "send" and p.image):
        raise HTTPException(400, "Pesan masih kosong.")
    image = (
        await asyncio.to_thread(care.clean_image, p.image)
        if p.image and action == "send"
        else None
    )
    now = int(time.time())
    async with get_engine().begin() as db:
        cfg = await care.config(db, scope)
        tid = p.id
        if not tid:
            if agent or action != "send":
                raise HTTPException(400, "Pilih percakapan.")
            if p.oid:
                await order_info(db, scope, p.oid, req, principal)
            topic = "Pesanan" if p.oid else "Bantuan umum"
            args = {"s": scope, "p": principal, "oid": p.oid, "topic": topic}
            tid = await db.scalar(
                text("""SELECT id FROM care_threads WHERE scope=:s AND principal=:p AND oid=:oid AND topic=:topic
                AND stage NOT IN ('done','archive')"""),
                args,
            )
            if not tid:
                tid = secrets.token_hex(16)
                await db.execute(
                    text("""INSERT INTO care_threads(id,scope,principal,label,topic,oid,stage,created,updated)
                   VALUES(:id,:s,:p,:label,:topic,:oid,'bot',:now,:now)"""),
                    dict(args, id=tid, label=label, now=now),
                )
        row = (
            (
                await db.execute(
                    text("SELECT * FROM care_threads WHERE id=:id AND scope=:s"),
                    {"id": tid, "s": scope},
                )
            )
            .mappings()
            .first()
        )
        if not row or (not agent and row["principal"] != principal):
            raise HTTPException(404, "Percakapan tidak ditemukan.")
        data = dict(row)
        stage = data["stage"]
        assigned = data["agent"]
        closed = stage in ("done", "archive")
        if p.id and p.oid:
            if agent or action != "send" or stage != "bot" or data["oid"]:
                raise HTTPException(409, "Pilih pesanan dari percakapan baru.")
            await order_info(db, scope, p.oid, req, principal)
            data.update(oid=p.oid, topic="Pesanan")
        if agent and p.rev != data["rev"]:
            raise HTTPException(409, "Ada pesan baru. Periksa lalu ulangi.")
        if (
            agent
            and assigned
            and assigned != who
            and agent["role"] != "owner"
            and action != "note"
        ):
            raise HTTPException(409, "Percakapan sedang ditangani admin lain.")
        if closed and action not in ("rate", "reopen", "archive"):
            raise HTTPException(409, "Buka kembali percakapan dahulu.")
        if not closed and action in ("rate", "reopen", "archive"):
            raise HTTPException(409, "Percakapan masih aktif.")
        if image:
            daily = await db.scalar(
                text("""SELECT count(*) FROM care_messages m JOIN care_threads t ON m.thread=t.id
                WHERE t.scope=:s AND m.sent>:since AND m.image IS NOT NULL"""),
                {"s": scope, "since": now - 86400},
            )
            if daily >= 150:
                raise HTTPException(
                    429, "Kuota gambar hari ini habis. Kirim pesan teks dahulu."
                )
            total = await db.scalar(
                text(
                    "SELECT count(*) FROM care_messages WHERE thread=:t AND image IS NOT NULL"
                ),
                {"t": tid},
            )
            if total >= 8:
                raise HTTPException(409, "Maksimal 8 gambar per percakapan.")
        messages = []

        def append(kind, author, body, pic=None):
            data["rev"] += 1
            if kind == "user":
                data["last_user"] = data["rev"]
            elif kind != "note":
                data["last_staff"] = data["rev"]
            messages.append(
                {
                    "t": tid,
                    "n": data["rev"],
                    "k": kind,
                    "a": author,
                    "b": body,
                    "pic": pic,
                    "now": now,
                }
            )

        if action == "send" and not agent:
            if data["rev"] >= 500:
                raise HTTPException(
                    409, "Percakapan penuh. Selesaikan lalu mulai chat baru."
                )
            append("user", label, msg, image)
            if stage == "bot":
                order = await order_info(db, scope, data["oid"])
                recent = (
                    (
                        await db.execute(
                            text("""
                    SELECT body, kind FROM care_messages
                    WHERE thread=:tid AND kind<>'note' ORDER BY seq DESC LIMIT 4
                """),
                            {"tid": tid},
                        )
                    )
                    .mappings()
                    .all()
                )
                answer, route = (
                    care.bot(msg, cfg, order, recent)
                    if msg
                    else care.offer_admin(
                        "Gambarnya sudah tersimpan. Aku belum bisa membaca foto. Bisa tulis kendalanya di sini?"
                    )
                )
                if route == "queue":
                    data["stage"] = "queue"
                    if (
                        order
                        and order.get("refund_status")
                        == "PAYMENT_RECEIVED_AFTER_CANCEL"
                    ):
                        data["priority"] = 1
                    if care.outside(cfg):
                        answer += " " + cfg["away"]
                append("bot" if route == "queue" else route, cfg["name"], answer)
            elif stage == "waiting":
                data["stage"] = "active"
        elif action == "send":
            if assigned != who:
                raise HTTPException(409, "Ambil percakapan dahulu.")
            append("staff", who, msg, image)
            data.update(stage="waiting", first_reply=row["first_reply"] or now)
        elif action == "claim":
            data.update(agent=who, stage="active")
            append("event", "Care", f"{who} bergabung. Bot dijeda.")
        elif action == "transfer":
            if msg not in await agents(db):
                raise HTTPException(400, "Admin tidak tersedia.")
            data.update(agent=msg, stage="active")
            append("event", "Care", f"Dialihkan ke {msg}.")
        elif action == "note":
            append("note", who, msg)
        elif action == "priority":
            data["priority"] = 1 - row["priority"]
            append(
                "note",
                who,
                "Prioritas tinggi" if data["priority"] else "Prioritas biasa",
            )
        elif action == "close":
            data.update(stage="done")
            append("event", "Care", "Percakapan selesai.")
        elif action == "archive" and agent:
            data.update(stage="archive")
            append("note", who, "Diarsipkan")
        elif action == "resume_bot" and not agent:
            if stage != "queue" or assigned:
                raise HTTPException(
                    409, "Chat sudah berubah. Periksa status percakapan."
                )
            data.update(stage="bot")
            append(
                "event",
                "Care",
                "Keluar dari antrean admin. Chat dilanjutkan dengan bot.",
            )
        elif action == "reopen":
            data.update(stage="queue" if agent else "bot", agent="", rating=None)
            append(
                "event",
                "Care",
                "Percakapan dibuka kembali. "
                + ("Menunggu admin." if agent else "Lanjut dengan bot."),
            )
        elif action == "rate" and not agent and p.rating and not data["rating"]:
            data["rating"] = p.rating
            append("event", "Care", "Terima kasih atas penilaianmu.")
        else:
            raise HTTPException(409, "Tindakan tidak tersedia.")
        changed = await db.execute(
            text("""UPDATE care_threads SET oid=:oid,topic=:topic,agent=:agent,stage=:stage,priority=:priority,
          rating=:rating,updated=:now,first_reply=:first_reply,rev=:rev,last_staff=:last_staff,last_user=:last_user
          WHERE id=:id AND rev=:old"""),
            dict(data, now=now, old=row["rev"]),
        )
        if not changed.rowcount:
            raise HTTPException(409, "Percakapan berubah. Periksa lalu ulangi.")
        await db.execute(
            text("""INSERT INTO care_messages(thread,seq,kind,author,body,image,sent)
            VALUES(:t,:n,:k,:a,:b,:pic,:now)"""),
            messages,
        )
        if agent:
            await admin._write_audit_log(
                agent,
                action="care." + action,
                entity_type="care",
                entity_id=tid,
                connection=db,
                after={
                    "rev": data["rev"],
                    "agent": data["agent"],
                    "stage": data["stage"],
                },
            )
        if tid.startswith("old-") and action in ("close", "reopen", "archive"):
            await db.execute(
                text(
                    "UPDATE support_tickets SET status=:s,updated_at=CURRENT_TIMESTAMP WHERE id=:i"
                ),
                {"s": "OPEN" if action == "reopen" else "CLOSED", "i": int(tid[4:])},
            )
    notify(scope, row["principal"])
    return {"id": tid}


async def photo(scope, tid, n, principal=None):
    async with get_engine().connect() as db:
        sql = """SELECT m.image FROM care_messages m JOIN care_threads t ON m.thread=t.id
        WHERE t.scope=:s AND t.id=:t AND m.seq=:n AND m.kind IN ('staff','user')"""
        if principal:
            sql += " AND t.principal=:p"
        blob = await db.scalar(
            text(sql), {"s": scope, "t": tid, "n": n, "p": principal}
        )
        if not blob:
            raise HTTPException(404, "Gambar tidak ditemukan.")
        return Response(
            blob,
            media_type="image/jpeg",
            headers={"Cache-Control": "private, no-store"},
        )


@router.get("/api/care")
async def read(request: Request, scope: Scope, id: str = "", seen: int = 0):
    principal, _ = await identity(request, scope)
    return await snapshot(scope, principal, id, seen)


@router.post("/api/care")
async def write(request: Request, scope: Scope, p: Action):
    principal, label = await identity(request, scope)
    try:
        return await change(scope, principal, label, p, request)
    except IntegrityError:
        raise HTTPException(409, "Sudah ada chat aktif. Buka dari riwayat.")


@router.get("/api/care/image/{tid}/{n}")
async def picture(request: Request, scope: Scope, tid: str, n: int):
    principal, _ = await identity(request, scope)
    return await photo(scope, tid, n, principal)


@router.get("/admin/api/care")
async def inbox(scope: Scope, id: str = "", seen: int = 0, user=staff_access):
    return await snapshot(scope, "staff", id, seen, user)


@router.post("/admin/api/care")
async def reply(request: Request, scope: Scope, p: Action, user=staff_access):
    try:
        return await change(scope, "staff", user["username"], p, request, user)
    except IntegrityError:
        raise HTTPException(409, "Sudah ada percakapan aktif.")


@router.get("/admin/api/care/image/{tid}/{n}")
async def admin_picture(scope: Scope, tid: str, n: int, user=staff_access):
    return await photo(scope, tid, n)
