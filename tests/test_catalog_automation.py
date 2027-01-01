"""Commercial and safety invariants for selection, pricing and fulfillment."""
from datetime import datetime, timezone
from itertools import permutations

import pytest
from pydantic import ValidationError

from auto_catalog_scenario import row, run_isolated
from app.services.catalog_rules import Policy, Rule, cutoff, manual_keys, plan


NOW = datetime(2026, 12, 20, 16, 50, tzinfo=timezone.utc)  # 23.50 WIB


def test_auto_catalog_on_sqlite(tmp_path):
    run_isolated(f"sqlite+aiosqlite:///{tmp_path / 'auto_test.sqlite'}")


def test_group_price_and_deterministic_supplier():
    rows = [row("A", 20100), row("B", "19500", product_name="86 DM"), row("C", 19200, stock=0)]
    identities = set()
    for order in permutations(rows):
        items, choices, _ = plan(order, Policy(), NOW)
        assert len(choices) == 1
        chosen = next(iter(choices.values()))
        identities.add(chosen["product"])
        assert chosen["sku"] == "B" and chosen["price"] == 21000 and chosen["alternatives"] == 1
        assert sorted(item["status"] for item in items) == ["excluded", "reserve", "selected"]
    assert len(identities) == 1
    assert Rule(category="Games").selling_price(50001) == 52600


def test_filter_exact_brands_and_pulsa_units():
    pulsa = dict(brand="Telkomsel", category="Pulsa", desc="Pulsa Telkomsel Rp 5.000")
    rules = [Rule(category="Pulsa", brands=["telkomsel"], minimum=300, round_to=50)]
    rows = [row("S1", 5012, product_name="Telkomsel 5.000", **pulsa),
            row("S2", 5044, product_name="Pulsa 5rb", **pulsa),
            row("X", 4900, category="Pulsa", brand="XL", product_name="XL 5k"),
            row("M", 1), row("Z", 100, brand="Other", category="Pulsa")]
    items, choices, _ = plan(rows, Policy(rules=rules), NOW)
    assert len(choices) == 1 and items[0]["price"] == 5350
    assert items[1]["status"] == "reserve"
    assert all(i["status"] == "excluded" for i in items[2:])


@pytest.mark.parametrize("attrs", [
    {"product_name":"Mobile Legends 10K"}, {"product_name":"Mobile Legends 86 DM MY"},
    {"product_name":"86 + 15 Diamonds"}, {"product_name":"86 Diamonds Weekly Pass"},
    {"desc":"Hanya untuk pengguna baru"}, {"type":"Promo"}, {"desc":"Mobile Legends 99 Diamond"},
])
def test_reviews_do_not_mix_variants_or_follow_changed_identity(attrs):
    candidate = row("A", 10000, **attrs)
    items, choices, _ = plan([candidate], Policy(), NOW)
    assert not choices and items[0]["separate"]
    decisions = {items[0]["key"]: {"action":"separate"}}
    items, choices, _ = plan([candidate, row("B", 10100)], Policy(), NOW, decisions=decisions)
    assert len(choices) == 2
    _, choices, _ = plan([{**candidate, "seller_name":"Different"}], Policy(), NOW, decisions=decisions)
    assert not choices


@pytest.mark.parametrize("attrs", [
    {"buyer_product_status":False}, {"seller_product_status":False}, {"stock":0},
    {"stock":"100a", "unlimited_stock":True}, {"stock":None}, {"start_cut_off":"24:00"},
    {"product_name":"<b>86 Diamonds</b>"}, {"seller_name":""}, {"buyer_sku_code":"lx-auto-internal"},
    {"price":"19,500"}, {"price": True}, {"price":0}, {"price":"1e100"}, {"price":1.2},
    {"desc":"x"*501},
])
def test_invalid_rows_never_escape_on_cached_recalculation(attrs):
    items, choices, _ = plan([{**row("A", 10000), **attrs}], Policy(), NOW)
    assert not choices and items[0]["status"] == "excluded"
    assert not plan([items[0]["raw"]], Policy(), NOW)[1]


def test_same_buyer_sku_manual_exclusion_and_cutoff():
    items, choices, seconds = plan([row("A", 900), row("a", 800, seller_name="Other"), row("B", 500),
                                    row("C", 456, start_cut_off="23:45", end_cut_off="00:15")],
                                   Policy(), NOW, manual={"b"})
    assert not choices and not any(i.get("separate") for i in items)
    assert [i["status"] for i in items] == ["review", "review", "excluded", "excluded"]
    assert seconds == 25 * 60
    assert cutoff("23:45", "00:15", NOW.replace(hour=17, minute=15))[0]
    assert cutoff("00:00", "00:00", NOW) == (True, None)
    assert cutoff("23:45:30", "0:15:00", NOW) == (False, 1500)
    assert cutoff("24:23", "0:10", NOW) == (False, None)


def test_supplier_priority_quality_and_price_cap():
    rows = [row("A", 19500), row("B", 19500), row("C", 19300), row("D", 19900)]
    metrics = {"seller a": dict(samples=12, success=99, seconds=10),
               "seller b": dict(samples=12, success=99, seconds=4),
               "seller c": dict(samples=10, success=80)}
    items, choices, _ = plan(rows, Policy(), NOW, metrics=metrics)
    assert items[1]["status"] == "selected" and items[2]["status"] == "excluded"
    policy = Policy(preferred=["SELLER D"], blocked=["Seller C"])
    assert plan(rows, policy, NOW)[0][3]["status"] == "selected"
    metrics["seller d"] = dict(samples=3, success=0, interrupted=True)
    assert plan(rows, policy, NOW, metrics=metrics)[0][1]["status"] == "selected"
    product = next(iter(choices))
    items, choices, _ = plan(rows, policy, NOW, previous={product: 15000})
    assert not choices and items[0]["previous"] == 15000


@pytest.mark.parametrize("options", [
    {"blocked":["ABC"],"preferred":["abc "]}, {"min_samples":0}, {"interval_minutes":1},
    {"rules":[{"category":"Games","brands":["Telkomsel"]}]}, {"rules":[{"category":"Pulsa","percent":-1}]},
    {"rules":[{"category":"Games"},{"category":"Games"}]}, {"max_increase":-1},
])
def test_reject_conflicting_rules(options):
    with pytest.raises(ValidationError):
        Policy(**options)


def test_manual_alternative_title_is_not_duplicated():
    manual = manual_keys("old", "86 DM", "Mobile Legends")
    items, choices, _ = plan([row("new", 19500)], Policy(), NOW, manual=manual)
    assert not choices and items[0]["status"] == "review"


def test_unpadded_digiflazz_cutoff_and_ml_destination_instruction():
    midnight = NOW.replace(hour=17, minute=0)
    assert cutoff("0:0", "0:1", midnight) == (False, 60)
    assert cutoff("0:0", "0:1", midnight.replace(minute=1))[0]
    assert cutoff("23:0", "23:30", NOW.replace(minute=0)) == (False, 1800)
    assert cutoff("23:0", "0:1", NOW) == (False, 660)
    assert cutoff("0:0", "0:0", NOW) == (True, None)
    for bad in ("0:60", "0:000", "24:0", "0:", "0:x"):
        assert cutoff(bad, "0:1", NOW) == (False, None)

    desc = "no pelanggan = gabungan antara user_id dan zone_id"
    offer = row("mlbb12", 3550, product_name="MOBILE LEGENDS 12 Diamond",
                desc=desc, start_cut_off="0:0", end_cut_off="0:1")
    items, choices, _ = plan([offer], Policy(), NOW)
    assert choices and items[0]["status"] == "selected"
    cached = items[0]["raw"]
    assert not plan([cached], Policy(), midnight)[1]
    assert plan([cached], Policy(), midnight.replace(minute=1))[1]
    assert not plan([{**offer, "desc": desc + " khusus akun baru"}], Policy(), NOW)[1]


def test_data_requires_opt_in_and_approval_for_each_variant():
    offer = row("flash", 10000, brand="Telkomsel", category="Data", type="Flash",
                product_name="Flash 1 GB 30 Hari")
    assert not plan([offer], Policy(), NOW)[1]
    policy = Policy(rules=[Rule(category="Data", brands=["Telkomsel"])])
    items, choices, _ = plan([offer], policy, NOW)
    assert not choices and items[0]["separate"]
    decision = {items[0]["key"]: {"action": "separate"}}
    _, choices, _ = plan([offer], policy, NOW, decisions=decision)
    selected = next(iter(choices.values()))
    assert selected["category"] == "Data" and selected["price"] == 11500
    for change in ({"desc":"Hanya Jawa"}, {"seller_name":"Other"}, {"stock":0},
                   {"category":"Voucher"}, {"brand":"XL"}, {"buyer_product_status":False}):
        assert not plan([{**offer, **change}], policy, NOW, decisions=decision)[1]
    items, _, _ = plan([{**offer, "type":"Voucher"}], policy, NOW)
    assert not items[0].get("separate")


def test_explicit_category_beats_carrier_and_voucher_keywords():
    from app.services.product_utils import normalized_category_name as category
    assert category("Data", "Telkomsel") == "Data"
    assert category("Pulsa", "Telkomsel") == "Pulsa"
    assert category("Voucher Video", "Vidio") == "Voucher Streaming"
    assert category("Voucher Game", "Free Fire") == "Voucher Game"
    assert category("Voucher Belanja", "XL") == "Voucher Belanja"
    assert category("PPOB", "Listrik") == "PPOB"


@pytest.mark.parametrize("source,brand,kind,label", [
    ("PLN", "PLN", "pln", "Token PLN"),
    ("E-Money", "DANA", "wallet", "Dompet Digital"),
    ("Voucher", "Steam", "voucher", "Voucher Game"),
])
def test_channel_approval_is_scoped(source, brand, kind, label):
    mapping = dict(source=source, brand=brand, kind=kind, category=label)
    policy = Policy(channels=[mapping])
    feed = [row("new", 12000, category=source, brand=brand, product_name=brand+" 10.000")]
    items, choices, _ = plan(feed, policy, NOW)
    assert not choices and items[0]["separate"]
    decisions = {items[0]["key"]:{"action":"separate"}}
    _, choices, _ = plan(feed, policy, NOW, decisions=decisions)
    assert next(iter(choices)).startswith("lx-auto-"+kind+"-")
    assert not plan(feed, Policy(channels=[dict(mapping,category="Baru")]), NOW, decisions=decisions)[1]
    assert not plan([dict(feed[0],seller_name="other")], policy, NOW, decisions=decisions)[1]
    with pytest.raises(ValidationError):
        Policy(channels=[dict(mapping,source="Pascabayar")])


@pytest.mark.parametrize("name", ["MAGIC CHESS", "Magic Chess: Go Go", "Magic Chess GoGo", "MCGG"])
def test_magic_chess_is_a_separate_game(name):
    feed = [row("MC", 3000, brand=name, product_name=name+" 12 Diamond"),
            row("ML", 3100, product_name="Mobile Legends 12 Diamond"),
            row("VC", 2000, brand=name, product_name="Voucher 12 Diamond")]
    items, choices, _ = plan(feed, Policy(), NOW)
    assert {c["brand"] for c in choices.values()} == {"Magic Chess: Go Go", "Mobile Legends"}
    assert items[2]["status"] == "excluded"


def test_discovered_games_are_opt_in_and_inherit_games_prices():
    from app.services.catalog_automation import _game_sources
    name = "Call of Duty MOBILE"
    feed = [row("cd", 10000, brand=name, product_name="Call of Duty Mobile 53 CP"),
            row("cd2", 12000, brand=name, product_name="CODM 53 CP"),
            row("off", 5000, brand=name, product_name="CODM 31 CP", buyer_product_status=False)]
    legacy = Policy(channels=[dict(source="Games", brand=name, kind="voucher", category=name)])
    assert not plan(feed, legacy, NOW)[1]
    assert not plan(feed, Policy(), NOW)[1]
    assert _game_sources(feed) == [dict(brand=name, direct=3, voucher=0)]
    policy = Policy(rules=[Rule(category="Games", brands=[name], minimum=2200)])
    items, choices, _ = plan(feed, policy, NOW)
    assert len(choices) == 1
    chosen = next(iter(choices.values()))
    assert (chosen["category"], chosen["price"], chosen["alternatives"]) == ("Games", 12200, 1)
    assert chosen["product"].startswith("lx-auto-") and "voucher" not in chosen["product"]
    assert "buyer" in items[2]["reason"]


def test_direct_games_require_review_and_never_take_vouchers_or_multi_field_orders():
    name = "ARENA OF VALOR"
    policy = Policy(rules=[Rule(category="Games", brands=[name])])
    feed = [row("aov", 4000, brand=name.lower(), product_name="AOV 40 Points")]
    item = plan(feed, policy, NOW)[0][0]
    assert item["status"] == "review" and item["kind"] == "game"
    decisions = {item["key"]: {"action": "separate"}}
    assert plan(feed, policy, NOW, decisions=decisions)[1]
    for desc in ["Kode voucher", "redeem", "user_id + zone_id", "masukkan server", "login"]:
        other = [{**feed[0], "desc": desc}]
        blocked = plan(other, policy, NOW)[0][0]
        assert blocked["status"] == "excluded"
        assert not plan(other, policy, NOW, decisions={blocked["key"]: {"action": "separate"}})[1]


def test_game_results_explain_pending_and_unavailable_offers():
    from app.services.catalog_automation import _compute
    brand = "Call of Duty MOBILE"
    feed = [row("cd1", 5000, brand=brand, product_name="53 CP"),
            row("cd2", 5000, brand=brand, product_name="80 CP", seller_product_status=False),
            row("cd3", 5000, brand=brand, product_name="Special bundle")]
    policy = Policy(rules=[Rule(category="Games", brands=[brand])])
    _, choices, summary, _ = _compute(feed, policy, NOW, {}, {}, set(), {}, set())
    assert not choices
    assert summary["game_sources"][0]["statuses"] == {"pending": 1, "excluded": 1, "review": 1}
    assert plan(feed, Policy(), NOW)[0][0]["reason"] == "Centang provider di Games lalu simpan"


def test_aov_currency_never_reuses_voucher_approval():
    from app.services.catalog_automation import _game_sources
    from app.services.catalog_routing import delivery_kind, game_target, legacy_aov_voucher
    name = "ARENA OF VALOR"
    channel = dict(source="Games", brand=name, category="Voucher Game", kind="voucher")
    direct = row("a130", 24710, brand=name, product_name="AOV 130 Vouchers", desc="Masukkan User ID")
    code = row("a1430", 238925, brand=name, product_name="AOV 1430 Vouchers", desc="Kode voucher lewat SN")
    assert _game_sources([direct, code]) == [dict(brand=name, direct=1, voucher=1)]
    assert legacy_aov_voucher("lx-auto-voucher-123", name, direct["product_name"])
    assert not plan([direct], Policy(channels=[channel]), NOW)[1]
    policy = Policy(rules=[Rule(category="Games", brands=[name])], channels=[channel])
    items, choices, _ = plan([direct, code], policy, NOW)
    assert not choices and items[0]["game_target"] == "numeric" and all(i["separate"] for i in items)
    decisions = {i["key"]: {"action": "separate"} for i in items}
    approved, choices, _ = plan([direct, code], policy, NOW, decisions=decisions)
    assert len(choices) == 2
    assert approved[0]["category"] == "Games" and not delivery_kind(approved[0]["product"])
    assert game_target(approved[0]["product"], name, "Games") == "numeric"
    assert delivery_kind(approved[1]["product"]) == "voucher"
    assert not legacy_aov_voucher(approved[1]["product"], name, code["product_name"])
    for desc in ("Open ID", "Masukkan server", "Kode voucher dan User ID", "Login"):
        assert not plan([{**direct, "desc": desc}], policy, NOW, decisions=decisions)[1]


@pytest.mark.parametrize("desc,mode", [("User ID + Zone ID", "zone"),
                                       ("no pelanggan = gabungan antara user_id dan zone_id", "zone"),
                                       ("Open ID", "openid"), ("Masukkan UID", "player")])
def test_new_game_format_pinned_to_offer(desc, mode):
    from app.services.catalog_routing import game_target
    name = "Sample Game"
    policy = Policy(rules=[Rule(category="Games", brands=[name])])
    feed = [row("x", 5000, brand=name, product_name="100 Credits", desc=desc)]
    item = plan(feed, policy, NOW)[0][0]
    assert item["separate"] and item["game_target"] == mode
    decisions = {item["key"]: {"action": "separate"}}
    chosen, = plan(feed, policy, NOW, decisions=decisions)[1].values()
    assert game_target(chosen["product"], name, "Games") == mode
    assert not plan([{**feed[0], "seller_name": "Other"}], policy, NOW, decisions=decisions)[1]
    for invalid in ("Zone ID + User ID", "User ID | Zone ID", "User ID + Zone ID pakai titik", "ID dan server"):
        bad = plan([{**feed[0], "desc": invalid}], policy, NOW)[0][0]
        assert bad["status"] == "excluded" and not bad.get("separate")


def test_checkout_game_format_validation():
    from fastapi import HTTPException
    from app.services.catalog_routing import validate_game_target
    validate_game_target("zone", "1234007", "1234", "007")
    validate_game_target("numeric", "1234007", None, None)
    validate_game_target("riot", "Pemain#ID1", None, None)
    for args in [("zone", "12347", "1234", "007"), ("numeric", "1234", None, "7"),
                 ("numeric", "A123", None, None), ("riot", "Pemain", None, None),
                 ("player", "123 (45)", None, None)]:
        with pytest.raises(HTTPException):
            validate_game_target(*args)


def test_sword_missing_desc_only_allows_explicit_pipe_confirmation():
    from app.services.catalog_routing import game_target
    name = "Sword of Justice"
    policy = Policy(rules=[Rule(category="Games", brands=[name])])
    feed = [row("jade", 2000, brand=name, product_name="Sword Of Justice 300 Jade")]
    item = plan(feed, policy, NOW)[0][0]
    assert item["target_options"] == {"target_server": "uidserver"}
    key = item["key"]
    for invalid in ("separate", "target_zone", "target_openid"):
        assert not plan(feed, policy, NOW, decisions={key: {"action": invalid}})[1]
    chosen, = plan(feed, policy, NOW, decisions={key: {"action": "target_server"}})[1].values()
    assert game_target(chosen["product"], name, "Games") == "uidserver"
    assert game_target("lx-auto-1234", name, "Games") == "unverified"
    for desc in ("UID", "[Server]|[UID]", "UID+Server", "[UID]|[Server]|[Region]", "UID dan Server"):
        bad = plan([{**feed[0], "desc":desc}], policy, NOW)[0][0]
        assert bad["status"] == "excluded" and not bad.get("separate")


def test_uid_server_is_distinct_from_zone_and_phone_vouchers():
    from app.services.catalog_routing import validate_game_target
    from fastapi import HTTPException
    name = "Sample Game"
    policy = Policy(rules=[Rule(category="Games", brands=[name])],
                    channels=[dict(source="Games", brand=name, category="Voucher Game", kind="voucher")])
    offer = row("demo", 5000, brand=name, product_name="100 Vouchers", desc="Format no tujuan [UID]|[Server]")
    item = plan([offer], policy, NOW)[0][0]
    assert item["game_target"] == "uidserver" and item["kind"] == "game" and item["separate"]
    for desc in ("-", "Kode voucher untuk UID", "UID|Server dan password"):
        assert not plan([{**offer, "desc": desc}], policy, NOW)[0][0].get("separate")
    validate_game_target("uidserver", "123|Asia 01", "123", "Asia 01")
    for uid, server in [("123", ""), ("", "01"), ("123|456", "01"), ("123", "[01]"), ("123", "01|2")]:
        with pytest.raises(HTTPException):
            validate_game_target("uidserver", uid+"|"+server, uid, server)

@pytest.mark.parametrize("desc,mode", [
    ("Format No. Tujuan: [User ID] | [Server ID]", "uidserver"),
    ("format tujuan [UID] + [Server] tanpa spasi", "serverjoin"),
    ("Customer_no: [User_ID]+[Zone_ID]", "zone"),
    ("Format ID pemain angka saja", "numeric"),
    ("Riot ID#Tag", "riot"),
    ("Open_ID", "openid"),
    ("Masukkan Player ID", "player"),
])
def test_inferred_format_survives_review_and_routing(desc, mode):
    from app.services.catalog_routing import game_target
    policy = Policy(rules=[Rule(category="Games", brands=["New Game"])])
    feed = [row("new", 3000, brand="New Game", product_name="50 Gems", desc=desc)]
    item, = plan(feed, policy, NOW)[0]
    assert item["target_basis"] == "description"
    assert item["target_options"] == {"separate": mode}
    approved, = plan(feed, policy, NOW, decisions={item["key"]:{"action":"separate"}})[1].values()
    assert game_target(approved["product"], "New Game", "Games") == mode


def test_distinguish_numeric_server_and_pipe_and_keep_zeroes():
    from app.services.catalog_routing import validate_game_target
    from fastapi import HTTPException
    validate_game_target("serverjoin", "1230007", "123", "0007")
    for target, server in [("1237","0007"), ("123|0007","0007"), ("123EU","EU"), ("123","")]:
        with pytest.raises(HTTPException):
            validate_game_target("serverjoin", target, "123", server)


def test_game_currency_is_not_a_phone_voucher_and_conflicts_stay_closed():
    from app.services.catalog_rules import game_voucher
    item = row("vc", 8800, brand="Arena of Valor (AOV)", product_name="AOV Voucher 130")
    assert not game_voucher(item)
    assert game_voucher({**item, "desc":"Kode voucher via SN"})
    policy = Policy(rules=[Rule(category="Games", brands=[item["brand"]])])
    for desc in ("UID|Server", "ID dan Server", "User ID dan password", "Kode voucher dan UID",
                 "UID & nama karakter", "Email", "ID pemain + region", "UID dan OTP"):
        rejected, = plan([{**item, "desc":desc}], policy, NOW)[0]
        assert not rejected.get("target_options") and not rejected.get("separate")


def test_unqualified_server_pair_requires_owner_choice_and_never_accepts_one_id():
    from app.services.catalog_routing import game_target
    policy = Policy(rules=[Rule(category="Games", brands=["New Game"])])
    feed = [row("pair", 3000, brand="New Game", product_name="50 Vouchers", desc="Format [UID] + [Server]")]
    item, = plan(feed, policy, NOW)[0]
    assert item["target_basis"] == "manual"
    assert item["target_options"] == {"target_server":"uidserver", "target_join":"serverjoin"}
    for action in ("separate", "target_numeric", "target_zone"):
        assert not plan(feed, policy, NOW, decisions={item["key"]:{"action":action}})[1]
    for action, mode in item["target_options"].items():
        chosen, = plan(feed, policy, NOW, decisions={item["key"]:{"action":action}})[1].values()
        assert game_target(chosen["product"], "New Game", "Games") == mode
