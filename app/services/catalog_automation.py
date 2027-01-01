"""Opt-in synchronization and atomic publication of managed prepaid products."""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
import logging
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from app.database import db_transaction
from app.services.catalog_normalizer import canonical_json
from app.services.catalog_rules import BRANDS, CATEGORY, SOURCES, TARGET_ACTIONS, Policy, clean, game_name, game_voucher, manual_keys, plan
from app.services.digiflazz_catalog_client import DigiflazzCatalogClient, DigiflazzCatalogClientError
from app.services.digiflazz_capabilities import DIGIFLAZZ_CAPABILITY_CATALOG_PRICE_LIST, is_digiflazz_capability_enabled

log = logging.getLogger(__name__)


def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def stamp(value):
    if not value or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def available():
    return is_digiflazz_capability_enabled(DIGIFLAZZ_CAPABILITY_CATALOG_PRICE_LIST)


async def _state(conn, write=False):
    if write:
        # A write acquires the same serialization point on PostgreSQL and SQLite.
        await conn.execute(text("UPDATE catalog_auto_state SET id=id WHERE id=1"))
    return dict((await conn.execute(text("""
        SELECT s.*, c.sync_enabled, c.publish_new FROM catalog_auto_state s
        JOIN catalog_auto_controls c ON c.id=s.id WHERE s.id=1
    """))).mappings().one())


def _controls(state):
    return {key: bool(state[key]) for key in ("enabled", "sync_enabled", "publish_new")}


def _policy(state):
    return Policy.model_validate_json(state["policy"]) if state["policy"] else Policy()


def _expires(source, policy):
    return source + timedelta(minutes=2 * policy.interval_minutes + 5)


def _iso(value):
    return stamp(value).isoformat(timespec="seconds") + "Z" if value else None


def _game_sources(rows):
    providers = {}
    for raw in rows:
        brand = game_name(raw.get("brand"))
        if not brand or CATEGORY.get(clean(raw.get("category"))) != "Games":
            continue
        entry = providers.setdefault(clean(brand), dict(brand=brand, direct=0, voucher=0))
        entry["voucher" if game_voucher(raw) else "direct"] += 1
    return list(providers.values())


async def _target_groups(conn):
    """Group the current review queue, never persist wildcard decisions for future SKUs."""
    rows = await conn.execute(text("""
        SELECT detail FROM catalog_auto_offers WHERE status='review' ORDER BY position
    """))
    groups = {}
    for (detail,) in rows:
        item = json.loads(detail)
        if not item.get("target_basis") or not item.get("target_options") or not item.get("separate"):
            continue
        raw = item["raw"]
        desc = clean(raw.get("desc"))
        hint = "" if desc in {"-", "", clean(item["name"])} else raw["desc"]
        signature = (clean(item["brand"]), item["seller"], raw.get("type"), clean(hint),
                     item["target_basis"], tuple(sorted(item["target_options"].items())))
        group = groups.setdefault(signature, dict(
            brand=item["brand"], seller=item["seller"], variant=raw.get("type"), hint=hint,
            basis=item["target_basis"], options=item["target_options"], offers=[]))
        group["offers"].append({k: item[k] for k in ("key", "name", "sku", "cost")})
    return list(groups.values())


async def _confirm_targets(conn, state, actor, action, keys):
    source = stamp(state["source_at"])
    now = now_utc()
    if not source or _expires(source, _policy(state)) <= now or (
            state["fetch_id"] and stamp(state["lease_until"]) > now):
        raise HTTPException(409, "Tunggu sinkronisasi selesai dan gunakan daftar harga terbaru.")
    wanted = set(keys)
    if not wanted or len(wanted) != len(keys):
        raise HTTPException(422, "Pilih penawaran yang berbeda.")
    for group in await _target_groups(conn):
        if action not in group["options"]:
            continue
        offers = [offer for offer in group["offers"] if offer["key"] in wanted]
        if len(offers) != len(wanted):
            continue
        await _save_decisions(conn, [dict(key=o["key"], action=action, price=0, actor=actor) for o in offers])
        state["decision"] = {"format": group["options"][action], "brand": group["brand"],
                             "offers": [{"key": o["key"], "sku": o["sku"]} for o in offers]}
        return
    raise HTTPException(409, "Format, pemasok atau petunjuk berbeda. Muat ulang dan tinjau tiap kelompok.")


async def _save_decisions(conn, rows):
    await _many(conn, """
        INSERT INTO catalog_auto_decisions(decision_key,action,approved_price,actor)
        VALUES(:key,:action,:price,:actor) ON CONFLICT(decision_key) DO UPDATE SET
            action=excluded.action, approved_price=excluded.approved_price, actor=excluded.actor,
            updated_at=CURRENT_TIMESTAMP
    """, rows)


async def overview(status="", q="", page=1):
    async with db_transaction() as conn:
        state = await _state(conn)
        params = {"q": "%" + clean(q).replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%",
                  "status": status}
        where = " FROM catalog_auto_offers WHERE search_text LIKE :q ESCAPE '!' AND (:status='' OR status=:status)"
        total = await conn.scalar(text("SELECT count(*)" + where), params)
        rows = await conn.execute(text("SELECT detail" + where + " ORDER BY position LIMIT 40 OFFSET :offset"),
                                  {**params, "offset": (page - 1) * 40})
        published = await conn.scalar(text("""
            SELECT count(*) FROM catalog_auto_listings WHERE active=1 AND valid_until>CURRENT_TIMESTAMP
        """))
        policy = _policy(state)
        summary = json.loads(state["summary"] or "{}")
        if "game_sources" not in summary and state["source_at"]:
            # Old installations can edit their previous snapshot before the next sync.
            cached = (await conn.execute(text("SELECT detail FROM catalog_auto_offers"))).scalars().all()
            summary["game_sources"] = await asyncio.to_thread(
                lambda: _game_sources(json.loads(value)["raw"] for value in cached))
        source = stamp(state["source_at"])
        from app.services import finance
        _, applied = await finance.catalog_pricing(conn, refresh=False)
        smart = ([r.category for r in [*policy.rules, *policy.channels]
                  if not applied[0].auto_categories or r.category in applied[0].auto_categories]
                 if applied else [])
        return dict(
            target_groups=await _target_groups(conn),
            channel_sources={k: sorted(v) for k, v in SOURCES.items()},
            smart_categories=smart,
            valid_until=_iso(_expires(source, policy)) if source else None,
            stale=bool(source and _expires(source, policy) <= now_utc()),
            policy=policy.model_dump(), **_controls(state), available=available(),
            revision=state["revision"], summary=summary,
            source_at=_iso(state["source_at"]), next_fetch=_iso(state["next_fetch"]),
            busy=bool(state["fetch_id"] and stamp(state["lease_until"]) > now_utc()),
            error=state["last_error"], published=published if available() else 0, total=total, page=page,
            brands={k: sorted({b for cat, b, _ in BRANDS.values() if cat == ("Pulsa" if k == "Data" else k)}) for k in ("Games", "Pulsa", "Data")},
            items=[json.loads(row[0]) for row in rows],
        )


async def _measure(conn, now):
    # Use only the store's own routed transactions. Do not manufacture seller ratings.
    records = await conn.execute(text("""
        SELECT r.seller, t.topup_status, r.locked_at, t.status_updated_at
        FROM catalog_order_routes r JOIN topup t ON t.id=r.order_id
        WHERE r.locked_at>=:start AND t.topup_status IN ('SUCCESS','FAILED')
          AND t.payment_status='PAID'
    """), {"start": now - timedelta(days=30)})
    counts = defaultdict(lambda: [0, 0, 0, 0, 0])
    for seller, result, start, finish in records:
        c = counts[clean(seller)]
        c[0] += 1
        c[1] += result == "SUCCESS"
        if result == "SUCCESS" and finish:
            c[2] += max(0, (stamp(finish) - stamp(start)).total_seconds())
        if stamp(start) >= now - timedelta(minutes=30):
            c[3] += result == "FAILED"
            c[4] += result == "SUCCESS"
    return {k: dict(samples=n, success=round(100*ok/n, 2), seconds=round(delay/ok, 2) if ok else None,
                    interrupted=bad >= 3 and not good)
            for k, (n, ok, delay, bad, good) in counts.items()}


async def _many(conn, sql, rows):
    statement = text(sql)
    for offset in range(0, len(rows), 500):
        await conn.execute(statement, rows[offset:offset+500])


async def _publish(conn, choices, old, valid_until, bridge):
    # The prefix alone never conveys permission to replace an existing store product.
    updates, inserts, routes, targets = [], [], [], {}
    for sku, item in sorted(choices.items()):
        raw = item["raw"]
        product = dict(sku=sku, name=item["title"], brand=item["brand"], category=item["category"],
                       cost=item["cost"], price=item["price"], stock=raw.get("stock"),
                       unlimited=int(raw.get("unlimited_stock") or 0), multi=int(raw.get("multi") or 0),
                       start=raw.get("start_cut_off"), end=raw.get("end_cut_off"), source_type=raw.get("type"))
        if sku in old:
            updates.append(product)
        else:
            inserts.append({**product, "catalog_id": str(uuid4()), "logical": "legacy-sku:" + sku})
        routes.append(dict(sku=sku, source=item["sku"], seller=item["seller"], cost=item["cost"],
                           price=item["price"], expires=valid_until))
        for scope, key, label in (("sku", sku, item["title"]), ("provider", item["brand"], item["brand"]),
                                  ("category", item["category"], item["category"])):
            targets[scope, key] = dict(scope=scope, key=key, label=label, active=1)
    removed = [{"sku": sku} for sku, info in old.items() if sku not in choices and info["active"]]
    for row in removed:
        sku = row["sku"]
        targets["sku", sku] = dict(scope="sku", key=sku, label=old[sku]["name"], active=0)
    extra_cols = ", catalog_product_id, logical_key, logical_key_version, store_enabled" if bridge else ""
    extra_values = ", :catalog_id, :logical, 'legacy-sku-v1', 1" if bridge else ""
    await _many(conn, f"""
        INSERT INTO products (sku, name, provider, category, cost_price, price, stock, unlimited_stock, multi,
            start_cut_off, end_cut_off, product_type, active, brand, provider_type,
            buyer_product_status, seller_product_status{extra_cols})
        VALUES (:sku,:name,:brand,:category,:cost,:price,:stock,:unlimited,:multi,
            :start,:end,'prepaid',1,:brand,:source_type,1,1{extra_values})
    """, inserts)
    mirror = ", store_enabled=1" if bridge else ""
    await _many(conn, f"""
        UPDATE products SET cost_price=:cost, price=:price, active=1, stock=:stock, unlimited_stock=:unlimited,
            multi=:multi, start_cut_off=:start,end_cut_off=:end,buyer_product_status=1,
            seller_product_status=1{mirror} WHERE sku=:sku
    """, updates)
    await _many(conn, """
        INSERT INTO catalog_auto_listings(sku,source_sku,seller,cost,price,valid_until,active)
        VALUES (:sku,:source,:seller,:cost,:price,:expires,1)
        ON CONFLICT(sku) DO UPDATE SET source_sku=excluded.source_sku, seller=excluded.seller,
            cost=excluded.cost,price=excluded.price,valid_until=excluded.valid_until,active=1,updated_at=CURRENT_TIMESTAMP
    """, routes)
    mirror = ", store_enabled=0" if bridge else ""
    await _many(conn, f"UPDATE products SET active=0{mirror} WHERE sku=:sku", removed)
    await _many(conn, "UPDATE catalog_auto_listings SET active=0,updated_at=CURRENT_TIMESTAMP WHERE sku=:sku", removed)
    await _many(conn, """
        INSERT INTO promotion_target_catalog(target_type,target_key,label,active)
        VALUES(:scope,:key,:label,:active)
        ON CONFLICT(target_type,target_key) DO UPDATE SET label=excluded.label,active=excluded.active,
        updated_at=CURRENT_TIMESTAMP
    """, list(targets.values()))
    return len(removed)


def _compute(rows, policy, now, decisions, old, manual, metrics, allowed, pricing=None):
    items, choices, boundary = plan(rows, policy, now.replace(tzinfo=timezone.utc), decisions=decisions,
                                    previous={k: int(v["price"]) for k, v in old.items()},
                                    manual=manual, metrics=metrics, pricing=pricing)
    # Membership follows the storefront SKU, so a supplier switch is not a new product.
    if allowed is not None:
        for sku in set(choices).difference(allowed):
            choices.pop(sku).update(status="pending", reason="Menunggu persetujuan produk baru")
    counts = dict(Counter(i["status"] for i in items))
    counts["total"] = len(items)
    counts["game_sources"] = _game_sources(i["raw"] for i in items)
    game_counts = defaultdict(Counter)
    for item in items:
        if item.get("kind") == "game":
            game_counts[clean(item["brand"])][item["status"]] += 1
    for provider in counts["game_sources"]:
        provider["statuses"] = dict(game_counts[clean(provider["brand"])])
    waiting = Counter((i.get("category") or "Tanpa kategori", i.get("brand") or "Tanpa merek")
                      for i in items if i.get("unsupported"))
    counts["unmapped"] = [dict(category=c, brand=b, count=n) for (c, b), n in waiting.most_common(100)]
    counts["unmapped_total"] = sum(waiting.values())
    counts["exclusions"] = dict(Counter(i["reason"] for i in items if i["status"] == "excluded"))
    counts["switched"] = sum(k in old and old[k]["source_sku"] != v["sku"] for k, v in choices.items())
    counts["repriced"] = sum(k in old and old[k]["price"] != v["price"] for k, v in choices.items())
    offer_rows = []
    for idx, item in enumerate(items):
        item["decision"] = decisions.get(item["key"], {}).get("action", "")
        offer_rows.append(dict(pos=idx, key=item["key"], status=item["status"], detail=canonical_json(item),
                               term=clean(" ".join(str(item.get(k) or "") for k in
                                                    ("sku", "seller", "name", "brand", "category", "product")))))
    return offer_rows, choices, counts, boundary


async def _apply(conn, state, actor, action, rows=None):
    now, policy = now_utc(), _policy(state)
    old = {r["sku"]: r for r in (await conn.execute(text("""
        SELECT a.*,p.name FROM catalog_auto_listings a JOIN products p ON p.sku=a.sku
    """))).mappings()}
    manual = set()
    for sku, name, brand in await conn.execute(text("SELECT sku,name,provider FROM products")):
        if sku not in old:
            manual.update(manual_keys(sku, name, brand))
    if conn.dialect.name == "postgresql":
        bridge = await conn.scalar(text("""SELECT 1 FROM information_schema.columns
          WHERE table_schema=current_schema() AND table_name='products' AND column_name='store_enabled'"""))
    else:
        bridge = await conn.scalar(text("SELECT 1 FROM pragma_table_info('products') WHERE name='store_enabled'"))
    if bridge:
        # Respect operator-managed candidates from the earlier manual workflow.
        for sku, in await conn.execute(text("""
            SELECT provider_sku FROM provider_products WHERE provider_code='digiflazz'
            AND catalog_scope='prepaid' AND mapping_state='APPROVED'
        """)):
            manual.add(clean(sku))
    if rows is None:
        cached = (await conn.execute(text("SELECT detail FROM catalog_auto_offers ORDER BY position"))).scalars().all()
        rows = await asyncio.to_thread(lambda: [json.loads(value)["raw"] for value in cached])
    decisions = {r["decision_key"]: dict(r) for r in (await conn.execute(text("SELECT * FROM catalog_auto_decisions"))).mappings()}
    metrics = await _measure(conn, now)
    allowed = None
    if not state["publish_new"]:
        approved = await conn.execute(text("SELECT sku FROM catalog_auto_approvals"))
        allowed = set(old).union(approved.scalars())
    from app.services import finance
    revision, pricing = await finance.catalog_pricing(conn, refresh=action == "refresh")
    offers, choices, counts, boundary = await asyncio.to_thread(
        _compute, rows, policy, now, decisions, old, manual, metrics, allowed, pricing)
    source = stamp(state["source_at"])
    expiry = _expires(source, policy) if source else now
    if source and expiry <= now and state["enabled"]:
        if action in ("activate", "sales_on"):
            raise HTTPException(409, "Daftar harga kedaluwarsa. Ambil data baru terlebih dahulu.")
        choices = {}
        counts["expired"] = True
    if action in ("activate", "sales_on") and (not choices or not source):
        raise HTTPException(409, "Belum ada produk layak jual. Periksa aturan dan penawaran.")
    next_plan = now + timedelta(seconds=boundary) if boundary else None
    if state["enabled"] and expiry > now:
        next_plan = min(next_plan or expiry, expiry)
    if not state["enabled"] or expiry <= now:
        next_plan = None
    # Expiry is also enforced at checkout if the scheduler is stopped.
    if state["enabled"] or any(r["active"] for r in old.values()):
        counts["hidden"] = await _publish(conn, choices if state["enabled"] else {}, old, expiry, bool(bridge))
        if state["enabled"]:
            history = [dict(sku=k,old=old[k]["price"] if k in old else None,price=v["price"],
                            cost=v["cost"],rev=revision,actor=actor)
                       for k,v in choices.items() if k not in old or old[k]["price"]!=v["price"]]
            if history:
                await _many(conn, """INSERT INTO finance_prices(sku,old_price,price,cost,revision,actor)
                    VALUES(:sku,:old,:price,:cost,:rev,:actor)""", history)
        # An approval is consumed on publication. Future increases need a new decision.
        await conn.execute(text("UPDATE catalog_auto_decisions SET approved_price=0 WHERE approved_price>0"))
    await conn.execute(text("DELETE FROM catalog_auto_offers"))
    await _many(conn, """
        INSERT INTO catalog_auto_offers(position,decision_key,status,search_text,detail)
        VALUES (:pos,:key,:status,:term,:detail)
    """, offers)
    return await _save_state(conn, state, actor, action, counts, policy, source, next_plan)


async def _save_state(conn, state, actor, action, counts, policy, source, next_plan):
    await conn.execute(text("""
        UPDATE catalog_auto_controls SET sync_enabled=:sync, publish_new=:publish WHERE id=1
    """), {"sync": state["sync_enabled"], "publish": state["publish_new"]})
    rev = state["revision"] + 1
    await conn.execute(text("""
        UPDATE catalog_auto_state SET policy=:policy, enabled=:enabled, summary=:summary, source_at=:source,
        revision=:rev,next_plan=:next_plan,next_fetch=:next_fetch,updated_at=CURRENT_TIMESTAMP WHERE id=1
    """), dict(policy=policy.model_dump_json(), enabled=state["enabled"], summary=canonical_json(counts),
               source=source, rev=rev, next_plan=next_plan, next_fetch=stamp(state["next_fetch"])))
    await conn.execute(text("""
        INSERT INTO audit_logs(actor,action,entity_type,entity_id,after_json)
        VALUES(:actor,:action,'catalog_automation',:rev,:detail)
    """), dict(actor=actor, action="catalog.auto." + action, rev=str(rev), detail=canonical_json({
        "summary": counts, **_controls(state), "policy": policy.model_dump(),
        "decision": state.get("decision"),
    })))
    return {"revision": rev, "summary": counts, **_controls(state)}


async def change(action, actor, revision, *, policy=None, key=None, keys=None):
    async with db_transaction() as conn:
        state = await _state(conn, True)
        if state["revision"] != revision:
            raise HTTPException(409, "Katalog berubah. Muat ulang sebelum menyimpan.")
        if keys is not None:
            if key or policy or action not in {"separate", *TARGET_ACTIONS}:
                raise HTTPException(422, "Pilih satu format tujuan untuk kelompok ini.")
            await _confirm_targets(conn, state, actor, action, keys)
        elif action == "policy":
            if policy is None:
                raise HTTPException(422, "Lengkapi aturan kategori dan harga.")
            state["policy"] = policy.model_dump_json()
            if state["source_at"]:
                state["next_fetch"] = max(stamp(state["source_at"]) + timedelta(minutes=policy.interval_minutes),
                                          now_utc() + timedelta(seconds=5))
        elif action in ("sync_on", "sync_off", "publish_on", "publish_off",
                        "sales_on", "sales_off", "activate", "pause", "approve_new"):
            if action in ("activate", "sales_on", "publish_on", "approve_new") and state["fetch_id"] and stamp(state["lease_until"]) > now_utc():
                raise HTTPException(409, "Tunggu pengambilan harga selesai lalu periksa hasilnya.")
            if action in ("activate", "sync_on", "sales_on", "publish_on", "approve_new") and not available():
                raise HTTPException(409, "Izin baca katalog belum aktif di server")
            if action in ("activate", "pause"):  # Compatibility with the previous dashboard.
                value = int(action == "activate")
                state.update(enabled=value, sync_enabled=value, publish_new=value)
            elif action == "approve_new":
                source = stamp(state["source_at"])
                if not source or _expires(source, _policy(state)) <= now_utc():
                    raise HTTPException(409, "Ambil harga terbaru sebelum menyetujui produk.")
                detail = await conn.scalar(text("""
                    SELECT detail FROM catalog_auto_offers WHERE decision_key=:key AND status='pending'
                """), {"key": key})
                if not detail or state["publish_new"]:
                    raise HTTPException(409, "Produk tidak lagi menunggu persetujuan.")
                sku = json.loads(detail)["product"]
                await conn.execute(text("""
                    INSERT INTO catalog_auto_approvals(sku, actor) VALUES(:sku, :actor)
                    ON CONFLICT(sku) DO NOTHING
                """), {"sku": sku, "actor": actor})
                state["decision"] = {"sku": sku, "key": key}
            else:
                control, value = action.split("_")
                field = {"sync": "sync_enabled", "publish": "publish_new", "sales": "enabled"}[control]
                state[field] = int(value == "on")
        elif action in {"separate", *TARGET_ACTIONS, "block", "reset", "approve_price"}:
            detail = await conn.scalar(text("SELECT detail FROM catalog_auto_offers WHERE decision_key=:key"),
                                       {"key": key})
            if not detail:
                raise HTTPException(404, "Penawaran tidak ditemukan")
            item = json.loads(detail)
            if (action in TARGET_ACTIONS or (action == "separate" and item.get("target_options"))) and (
                    not item.get("separate") or action not in item.get("target_options", {})):
                raise HTTPException(409, "Format tujuan tidak tersedia untuk penawaran ini.")
            if action == "separate" and not item.get("separate"):
                raise HTTPException(409, "Penawaran ini tidak dapat dipisah")
            if action == "approve_price" and not item.get("previous"):
                raise HTTPException(409, "Tidak ada perubahan harga yang menunggu persetujuan")
            decision = item["decision"] if action == "approve_price" else action
            price = item["price"] if action == "approve_price" else 0
            state["decision"] = {"key": key, "price": price, "sku": item["sku"]}
            await _save_decisions(conn, [dict(key=key, action="" if action == "reset" else decision,
                                                price=price, actor=actor)])
        else:
            raise HTTPException(400, "Tindakan katalog tidak dikenali")
        if action in ("sync_on", "sync_off") or (action == "publish_off" and state["enabled"]):
            # Scheduling and future admission settings never re-run supplier selection.
            return await _save_state(conn, state, actor, action, json.loads(state["summary"] or "{}"),
                                     _policy(state), stamp(state["source_at"]), stamp(state["next_plan"]))
        return await _apply(conn, state, actor, action)


async def refresh(actor, *, scheduled=False, client=None):
    if not available():
        raise HTTPException(409, "Izin baca harga Digiflazz belum diaktifkan")
    now, token = now_utc(), str(uuid4())
    async with db_transaction() as conn:
        state = await _state(conn, True)
        if scheduled and not state["sync_enabled"]:
            return
        if state["fetch_id"] and stamp(state["lease_until"]) > now:
            raise HTTPException(409, "Pengambilan harga masih berjalan")
        if state["next_fetch"] and stamp(state["next_fetch"]) > now:
            raise HTTPException(429, "Tunggu jadwal pengambilan berikutnya")
        await conn.execute(text("""UPDATE catalog_auto_state SET fetch_id=:token,lease_until=:lease,
            next_fetch=:next WHERE id=1"""), dict(token=token, lease=now + timedelta(minutes=3),
                                                   next=now + timedelta(minutes=5)))
    try:
        feed = await (client or DigiflazzCatalogClient()).fetch_prepaid_price_list()
        if not feed.rows or not any(
            all(row.get(k) for k in ("buyer_sku_code", "product_name", "price", "seller_name", "category", "brand"))
            and "buyer_product_status" in row and "seller_product_status" in row for row in feed.rows
        ):
            raise DigiflazzCatalogClientError("empty", "Daftar kosong atau tidak dikenali. Data terakhir dipertahankan.")
        async with db_transaction() as conn:
            state = await _state(conn, True)
            if state["fetch_id"] != token or stamp(state["lease_until"]) <= now_utc():
                raise HTTPException(409, "Hasil pengambilan sudah kedaluwarsa")
            state.update(source_at=now, next_fetch=now + timedelta(minutes=_policy(state).interval_minutes))
            result = await _apply(conn, state, actor, "refresh", feed.rows)
            await conn.execute(text("""
                UPDATE catalog_auto_state SET fetch_id=NULL,lease_until=NULL,last_error=NULL WHERE id=1
            """))
            return result
    except Exception as exc:
        message = exc.safe_message if isinstance(exc, DigiflazzCatalogClientError) else "Pembaruan katalog gagal"
        async with db_transaction() as conn:
            await conn.execute(text("""UPDATE catalog_auto_state SET fetch_id=NULL,lease_until=NULL,last_error=:msg
                WHERE id=1 AND fetch_id=:token"""), dict(token=token, msg=message))
        if isinstance(exc, DigiflazzCatalogClientError):
            raise HTTPException(502, message) from None
        raise


async def tick():
    async with db_transaction() as conn:
        state = await _state(conn)
    if not (state["enabled"] or state["sync_enabled"]):
        return
    now = now_utc()
    if state["next_plan"] and stamp(state["next_plan"]) <= now:
        async with db_transaction() as conn:
            state = await _state(conn, True)
            if state["enabled"] and state["next_plan"] and stamp(state["next_plan"]) <= now:
                await _apply(conn, state, "scheduler", "reassess")
    if state["sync_enabled"] and available() and (not state["next_fetch"] or stamp(state["next_fetch"]) <= now):
        await refresh("scheduler", scheduled=True)


async def scheduler():
    # A slow price list must never delay the payment or fulfillment worker.
    while True:
        try:
            await tick()
        except HTTPException as exc:
            log.warning("Catalog refresh deferred status=%s", exc.status_code)
        except Exception as exc:
            log.error("Catalog scheduler error_type=%s", type(exc).__name__)
        await asyncio.sleep(30)
