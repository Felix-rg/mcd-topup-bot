"""Deterministic prepaid catalog decisions. No I/O and no transaction submission."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.catalog_normalizer import normalize_digiflazz_prepaid_row, RejectedCandidate, sha256_json

WIB = timezone(timedelta(hours=7))
PREFIX = "lx-auto-"
CATEGORY = {"game": "Games", "games": "Games", "pulsa": "Pulsa", "data": "Data", "paket data": "Data"}
# Only known top-up units may be grouped. A matching price is never a mapping key.
MAGIC_CHESS = "Magic Chess: Go Go"
MAGIC_ALIASES = (
    "magic chess", "magic chess: go go", "magic chess go go", "magic chess gogo",
    "magic chess: gogo", "magic chess:go go", "magic chess:gogo", "magicchess",
    "magicchess go go", "magicchess gogo", "magicchessgogo", "mcgg",
)
BRANDS = {
    **{key: ("Games", MAGIC_CHESS, "Diamond") for key in MAGIC_ALIASES},
    "mobile legends": ("Games", "Mobile Legends", "Diamond"),
    "mobile legends bang bang": ("Games", "Mobile Legends", "Diamond"),
    "free fire": ("Games", "Free Fire", "Diamond"),
    "pubg mobile": ("Games", "PUBG Mobile", "UC"),
    "valorant": ("Games", "Valorant", "VP"),
    **{b.casefold(): ("Pulsa", b, "Rp") for b in
       ("Telkomsel", "Indosat", "XL", "AXIS", "Tri", "Smartfren", "by.U")},
}


def clean(value):
    return " ".join(str(value or "").casefold().split())


def game_name(value):
    name = " ".join(str(value or "").split())
    if name and len(name) <= 100 and not re.search(r"[<>\x00-\x1f*]", name) and clean(name) not in BRANDS:
        return name
    return None


AOV_BRANDS = {"aov", "arena of valor", "garena aov", "garena arena of valor", "arena of valor (aov)", "aov - arena of valor"}
CODE_HINT = re.compile(r"\b(redeem|gift ?card|kode (?:digital|voucher)|voucher (?:code|pin)|pin|serial number|sn)\b")
# Parse the complete instruction. Symbols in the provider's format are significant.
PREFIX_HINT = re.compile(r"^(?:format )?(?:(?:no\.?|nomor) (?:tujuan|pelanggan)|tujuan|customer no|format)\s*[:=]?\s*")
ACCOUNT = r"(?:user ?id|uid|player ?id|id pemain|character ?id|id)"
SERVER = r"(?:server(?: ?id)?|id server)"
SERVER_PIPE = re.compile(rf"{ACCOUNT}\s*\|\s*{SERVER}")
SERVER_PAIR = re.compile(rf"{ACCOUNT}\s*\+\s*{SERVER}")
SERVER_JOIN = re.compile(rf"(?:gabungan (?:antara )?{ACCOUNT} dan {SERVER}|{ACCOUNT}\s*\+\s*{SERVER}) tanpa (?:spasi|pemisah)")
CREDENTIALS = re.compile(r"\b(password|kata sandi|otp|email|e-mail|login|log in)\b")
SENSITIVE = re.compile(r"\b(fisik|pascabayar|tagihan|postpaid|(?:nomor|no\.?) (?:hp|wa|telepon)|whatsapp)\b")
EXTRA_FIELDS = re.compile(r"\b(?:nickname|username|platform|platformid|realm|shard|world ?id|region|kode area|country|negara|channel|role ?name|karakter dan|nama karakter)\b")
TARGET_ACTIONS = {"target_zone":"zone", "target_openid":"openid", "target_server":"uidserver",
                  "target_join":"serverjoin", "target_numeric":"numeric", "target_riot":"riot"}


def instruction(desc):
    value = PREFIX_HINT.sub("", desc.rstrip(".")).strip()
    return re.sub(r"\[([a-z ]+)\]", r"\1", value).strip()


SWORD_BRANDS = {"sword of justice", "sword of justice mobile"}
ZONE_HINT = re.compile(r"\b(?:server|zone|zona|zoneid|serverid|idserver|idzone|region)\b")
JOINED_IDS = re.compile(
    r"(?:(?:no(?:mor)? pelanggan|customer no|tujuan|format)\s*[:=]\s*)?"
    r"(?:gabungan (?:antara )?(?:user ?id|uid) dan zone ?id|(?:user ?id|uid)\s*\+\s*zone ?id)"
    r"(?: tanpa (?:spasi|pemisah))?\.?"
)
PLAYER_HINT = re.compile(r"\b(?:user ?id|player ?id|uid|id pemain|character ?id|open ?id)\b")


def aov_currency(brand, name):
    return clean(brand) in AOV_BRANDS and bool(re.search(r"\b(?:[0-9][0-9.,]*\s*vouchers?\b|vouchers?\s*[0-9][0-9.,]*\b)", clean(name)))


def game_voucher(raw):
    facts = " ".join(clean(raw.get(k)) for k in ("brand", "product_name", "type", "desc")).replace("_", " ")
    if CODE_HINT.search(facts):
        return True
    # Vouchers are also the in-game currency for Arena of Valor.
    desc = clean(raw.get("desc")).replace("_", " ")
    pattern = instruction(desc)
    if (aov_currency(raw.get("brand"), raw.get("product_name"))
            or PLAYER_HINT.search(desc) or re.fullmatch(ACCOUNT, pattern)
            or SERVER_PIPE.fullmatch(pattern) or SERVER_PAIR.fullmatch(pattern) or SERVER_JOIN.fullmatch(pattern)):
        return False
    return bool(re.search(r"\bvouchers?\b", facts))


def default_game_target(brand):
    name = clean(brand)
    if name in MAGIC_ALIASES or name in {"mobile legends", "mobile legends bang bang", "mobile legends: bang bang"}:
        return "zone"
    if name in AOV_BRANDS or name in {"free fire", "pubg mobile"}:
        return "numeric"
    return "riot" if name == "valorant" else "player"


def game_target_from_offer(raw):
    """Only infer concatenation from an explicit, ordered buyer instruction."""
    mode = default_game_target(raw.get("brand"))
    desc = clean(raw.get("desc")).replace("_", " ")
    title = clean(f'{raw.get("product_name")} {raw.get("type")}').replace("_", " ")
    facts = title + " " + desc
    if CREDENTIALS.search(facts) or SENSITIVE.search(facts) or CODE_HINT.search(facts) or EXTRA_FIELDS.search(facts):
        return None
    pattern = instruction(desc)
    if SERVER_PIPE.fullmatch(pattern) and mode == "player" and not ZONE_HINT.search(title):
        return "uidserver"
    if clean(raw.get("brand")) in SWORD_BRANDS:
        if desc in {"", "-", clean(raw.get("product_name")).replace("_", " ")} and not ZONE_HINT.search(title):
            return "uidserver"
        return None
    if "|" in facts or re.search(r"\b(bukan|jangan|tanpa|kecuali)\b", desc) and not ZONE_HINT.search(desc):
        return None
    if SERVER_JOIN.fullmatch(pattern) and mode == "player" and not ZONE_HINT.search(title):
        return "serverjoin"
    if SERVER_PAIR.fullmatch(pattern) and mode == "player" and not ZONE_HINT.search(title):
        # Both fields are mandatory, but "+" does not specify the wire separator.
        return "server_review"
    if re.fullmatch(r"riot ?id(?:\s*#\s*tag(?:line)?)?", pattern):
        return "riot" if mode in {"player", "riot"} else None
    if re.search(r"\b(?:riot ?id|tagline|tag)\b|#", desc) and mode != "riot":
        return None
    if ZONE_HINT.search(facts):
        if mode in {"zone", "player"} and JOINED_IDS.fullmatch(pattern) and not ZONE_HINT.search(title):
            return "zone"
        return None
    if re.search(r"\bopen ?id\b", desc):
        if len(set(PLAYER_HINT.findall(desc))) > 1 or re.search(r"\b(bukan|jangan|tanpa|kecuali)\b", desc):
            return None
        return "openid" if mode == "player" or clean(raw.get("brand")) in AOV_BRANDS else None
    if mode in {"zone", "riot"} and PLAYER_HINT.search(desc):
        return None
    if len(PLAYER_HINT.findall(desc)) > 1 or (PLAYER_HINT.search(desc) and re.search(r"[+/&]|\bdan\b", desc)):
        return None
    if mode == "player" and re.fullmatch(rf"(?:masukkan |isi )?{ACCOUNT} (?:angka(?: saja)?|numerik)", pattern):
        return "numeric"
    if mode == "player" and re.search(r"[+|#]|\b(?:pin|kode|sandi)\b", desc) and desc != clean(raw.get("product_name")):
        return None
    return mode


def explicit_game_mode(brand, mode):
    # Keep the existing key for default numeric products and old zone approvals.
    return mode in {"zone", "openid", "uidserver", "serverjoin", "riot"} or (
        mode == "numeric" and default_game_target(brand) != "numeric")


def target_review(raw, mode):
    """Options for one exact SKU. Never override an explicit seller contract."""
    desc = clean(raw.get("desc")).replace("_", " ")
    missing = desc in {"", "-", clean(raw.get("product_name")).replace("_", " ")}
    if mode == "server_review":
        return "manual", {"target_server":"uidserver", "target_join":"serverjoin"}
    if missing and mode == "uidserver":
        return "provider", {"target_server": mode}
    if mode == "player" and (missing or not re.fullmatch(
            rf"(?:(?:masukkan|isi|gunakan|input) )?{ACCOUNT}(?: saja)?", instruction(desc))):
        return "manual", {"separate":"player", **TARGET_ACTIONS}
    if missing and clean(raw.get("brand")) in AOV_BRANDS:
        return "provider", {"separate":mode, "target_openid":"openid"}
    return ("provider" if missing else "description"), {"separate":mode}


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    category: Literal["Games", "Pulsa", "Data"]
    brands: list[str] = Field(default_factory=list, max_length=500)
    percent: float = Field(default=5, ge=0, le=500)
    minimum: int = Field(default=1500, ge=1, le=10_000_000)
    round_to: int = Field(default=100, ge=1, le=100_000)

    def selling_price(self, cost: int) -> int:
        extra = int((Decimal(cost) * Decimal(str(self.percent)) / 100).to_integral_value(rounding="ROUND_CEILING"))
        return ((cost + max(extra, self.minimum) + self.round_to - 1) // self.round_to) * self.round_to

    @field_validator("brands")
    @classmethod
    def known_brands(cls, values, info):
        result, seen = [], set()
        for name in values:
            brand = BRANDS.get(clean(name))
            if info.data.get("category") == "Games" and game_name(name):
                if clean(name) not in seen:
                    seen.add(clean(name))
                    result.append(game_name(name))
                continue
            if not brand or brand[0] != ("Pulsa" if info.data.get("category") == "Data" else info.data.get("category")):
                raise ValueError("Merek belum didukung untuk kategori ini")
            if brand[1] not in result:
                result.append(brand[1])
        return result


class Channel(BaseModel):
    """Exact buyer feed pair. Only support prepaid contracts with known destinations."""
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    source: str = Field(min_length=1, max_length=100)
    brand: str = Field(min_length=1, max_length=100)
    category: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 &.-]{0,39}$")
    kind: Literal["voucher", "wallet", "pln"]

    @model_validator(mode="after")
    def compatible(self):
        source = clean(self.source)
        if source not in SOURCES[self.kind] or clean(self.category) in {*CATEGORY, "all", "ppob", "pascabayar"}:
            raise ValueError("Pilih sumber prabayar yang sesuai dan nama kategori baru.")
        return self


SOURCES = {
    "voucher": {"voucher", "voucher game", "voucher games", "voucher streaming", "voucher video", "games", "streaming"},
    "wallet": {"e-money", "e money", "emoney", "e-wallet", "e wallet", "ewallet", "dompet digital"},
    "pln": {"pln", "pln prabayar", "token listrik", "token pln"},
}


class Policy(BaseModel):
    channels: list[Channel] = Field(default_factory=list, max_length=100)
    model_config = ConfigDict(extra="forbid", strict=True)
    rules: list[Rule] = Field(default_factory=lambda: [Rule(category="Games"), Rule(category="Pulsa")],
                              min_length=1, max_length=3)
    blocked: list[str] = Field(default_factory=list, max_length=250)
    preferred: list[str] = Field(default_factory=list, max_length=250)
    interval_minutes: int = Field(default=15, ge=5, le=720)
    max_increase: int = Field(default=10, ge=0, le=500)
    min_success: int = Field(default=90, ge=0, le=100)
    min_samples: int = Field(default=10, ge=1, le=1000)

    @field_validator("blocked", "preferred")
    @classmethod
    def sellers(cls, values):
        if any(not clean(v) or len(v) > 200 for v in values):
            raise ValueError("Nama pemasok tidak valid")
        return list(dict.fromkeys(map(clean, values)))

    @model_validator(mode="after")
    def unique_rules(self):
        if len({r.category for r in self.rules}) != len(self.rules) or set(self.blocked) & set(self.preferred):
            raise ValueError("Aturan kategori atau pemasok bertentangan")
        sources, destinations = set(), {}
        for channel in self.channels:
            pair = clean(channel.source), clean(channel.brand)
            name = clean(channel.category)
            if pair in sources or destinations.setdefault(name, (channel.kind, channel.category)) != (channel.kind, channel.category):
                raise ValueError("Satu sumber hanya boleh dipilih sekali dan kategori harus konsisten.")
            sources.add(pair)
        return self


def cutoff(start: str, end: str, now: datetime):
    """Return eligibility and seconds to the next boundary, including midnight windows."""
    start, end = clean(start), clean(end)
    if not start and not end:
        return True, None
    def seconds(value):
        if not re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5]?[0-9](?::[0-5][0-9])?", value):
            return None
        h, m, *rest = map(int, value.split(":"))
        return h * 3600 + m * 60 + (rest[0] if rest else 0)

    a, b = seconds(start), seconds(end)
    if a is None or b is None:
        return False, None
    if a == b:
        return True, None
    local = now.astimezone(WIB)
    current = local.hour * 3600 + local.minute * 60 + local.second
    closed = a <= current < b if a < b else current >= a or current < b
    return not closed, ((b if closed else a) - current) % 86400


def exact_unit(name: str, brand: str, unit: str) -> int | None:
    """Only one conventional denom, with no unparsed region, bonus, bundle, etc."""
    value = clean(name)
    for label in sorted((key for key, item in BRANDS.items() if item[1] == brand), key=len, reverse=True):
        value = re.sub(r"(?<!\w)" + re.escape(label) + r"(?!\w)", " ", value)
    value = clean(value).strip(" -")
    if unit == "Rp":
        result = re.fullmatch(r"(?:pulsa\s*)?(?:rp\.?\s*)?([1-9]\d{0,2}(?:[.]\d{3})+|[1-9]\d{0,8})\s*(rb|ribu|k)?", value)
        if not result or ("." in result[1] and result[2]):
            return None
        number = int(result[1].replace(".", "")) * (1000 if result[2] else 1)
        return number if 1000 <= number <= 10_000_000 else None
    label = {"Diamond": r"(?:diamonds?|dm)", "UC": "uc", "VP": r"(?:vp|valorant points?)"}[unit]
    match = re.fullmatch(rf"(?:([1-9]\d{{0,6}})\s*{label}|{label}\s*([1-9]\d{{0,6}}))", value)
    return int(match[1] or match[2]) if match else None


def manual_keys(sku, name, provider):
    """Keep existing products with conventional alternate titles under manual control."""
    keys = {clean(sku), (clean(provider), clean(name))}
    known = BRANDS.get(clean(provider))
    if known:
        _, brand, unit = known
        amount = exact_unit(name, brand, unit)
        if amount:
            keys.add((brand, unit, amount))
    return keys


def _price(raw):
    try:
        if isinstance(raw, bool) or not re.fullmatch(r"[0-9]{1,10}(?:[.]0+)?", str(raw).strip()):
            return None
        amount = int(Decimal(str(raw)))
        return amount if 0 < amount <= 1_000_000_000 else None
    except (ValueError, InvalidOperation):
        return None


def _prepare(row):
    # Fail closed on malformed numeric strings, including ambiguous separators.
    valid_price = _price(row.get("price"))
    stock = row.get("stock")
    valid_stock = stock is None or bool(re.fullmatch(r"[0-9]{1,9}", str(stock).strip()))
    normal = normalize_digiflazz_prepaid_row({**row, "price": valid_price, "stock": stock if valid_stock else None})
    safe = normal.safe_raw_attributes
    sku = str(safe.get("buyer_sku_code") or "")
    seller = str(safe.get("seller_name") or "")
    name = str(safe.get("product_name") or "")
    facts = [sku, seller, name, safe.get("category"), safe.get("brand"), safe.get("type"), safe.get("desc")]
    fingerprint = sha256_json(facts)
    item = dict(key=fingerprint, sku=sku, seller=seller, name=name, cost=valid_price,
                category=safe.get("category"), brand=safe.get("brand"), raw=safe,
                status="excluded", reason="", product="", price=None)
    if (isinstance(normal, RejectedCandidate) or not valid_stock or not valid_price or not seller or any(c in name for c in "<>")
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", sku) or clean(sku).startswith(PREFIX)
            or any(len(str(row.get(k) or "")) > size for k, size in
                   (("desc", 500), ("product_name", 255), ("type", 100), ("brand", 200), ("seller_name", 200)))):
        safe["price"] = None  # Invalid rows must stay invalid after a cached re-evaluation.
        item["reason"] = "Data pemasok tidak lengkap atau tidak valid"
    return item


def plan(rows, policy: Policy, now: datetime, *, decisions=None, previous=None, manual=None, metrics=None, pricing=None):
    """Evaluate an entire feed together, independent of provider response order."""
    previous, manual, metrics, decisions = previous or {}, manual or set(), metrics or {}, decisions or {}
    rules = {r.category: r for r in policy.rules}
    channels = {(clean(c.source), clean(c.brand)): c for c in policy.channels}
    games = {clean(b): b for b in rules["Games"].brands if game_name(b)} if "Games" in rules else {}
    items = [_prepare(row) for row in rows]
    duplicate = Counter(clean(i["sku"]) for i in items)
    candidates = defaultdict(list)
    choices, boundaries = {}, []
    for item in items:
        raw = item["raw"]
        sku, seller = clean(item["sku"]), clean(item["seller"])
        category = CATEGORY.get(clean(raw.get("category")))
        brand = BRANDS.get(clean(raw.get("brand")))
        if category == "Games" and brand and brand[1] == MAGIC_CHESS:
            if re.search(r"\b(voucher|redeem|gift card)\b", clean(f'{item["name"]} {raw.get("type")}')):
                item["reason"] = item["reason"] or "Voucher bukan top up langsung Magic Chess"
                continue
        if category == "Data" and brand and brand[0] == "Pulsa":
            brand = ("Data", brand[1], "Paket")
        rule = rules.get(category)
        custom = channels.get((clean(raw.get("category")), clean(raw.get("brand"))))
        direct = category == "Games" and not brand and clean(raw.get("brand")) in games
        is_game = category == "Games"
        is_code = is_game and game_voucher(raw)
        game_mode = game_target_from_offer(raw) if is_game and not is_code else None
        if is_game and not is_code:
            # A saved voucher channel must never capture a direct top-up by brand.
            custom = None
        if direct and not is_code:
            brand = ("Games", games[clean(raw["brand"])], "game")
            identity = [item["key"], "Games", "game"]
            if explicit_game_mode(raw["brand"], game_mode):
                identity.append(game_mode)
            item.update(kind="game", key=sha256_json(identity))
        elif direct and not custom:
            item["unsupported"] = True
            item["reason"] = item["reason"] or "Pilih kategori voucher untuk kode digital"
            continue
        # Never override standard game or airtime mappings.
        if category and brand and category == brand[0]:
            custom = None
        if custom:
            category = custom.category
            brand = (category, custom.brand, custom.kind)
            rule = Rule(category="Pulsa")
            item.update(kind=custom.kind, key=sha256_json([item["key"], category, custom.kind]))
        decision = decisions.get(item["key"], {})
        if item["reason"]:
            continue
        if not category or not brand or category != brand[0]:
            if category == "Games" and game_name(raw.get("brand")) and not is_code:
                item["reason"] = "Centang provider di Games lalu simpan"
            else:
                item.update(reason="Kategori atau merek belum didukung", unsupported=True)
            continue
        if not rule or (rule.brands and brand[1] not in rule.brands):
            item["reason"] = "Kategori atau merek belum dipilih"
            continue
        item.update(category=category, brand=brand[1])
        if sku in manual:
            item["reason"] = "SKU dikelola manual"
            continue
        if duplicate[sku] > 1:
            item.update(status="review", reason="SKU buyer ganda, perbaiki di Digiflazz")
            continue
        if seller in policy.blocked or decision.get("action") == "block":
            item.update(status="blocked", reason="Dikecualikan oleh pemilik")
            continue
        if raw.get("buyer_product_status") != 1 or raw.get("seller_product_status") != 1:
            item["reason"] = ("Produk buyer belum aktif di Digiflazz" if raw.get("buyer_product_status") != 1
                              else "Produk pemasok belum aktif di Digiflazz")
            continue
        if raw.get("unlimited_stock") != 1 and (raw.get("stock") or 0) <= 0:
            item["reason"] = "Stok kosong atau tidak diketahui"
            continue
        allowed, boundary = cutoff(raw.get("start_cut_off"), raw.get("end_cut_off"), now)
        if boundary:
            boundaries.append(boundary)
        if not allowed:
            item["reason"] = "Sedang dalam jam gangguan" if boundary else "Format jadwal tidak dikenali"
            continue
        stats = metrics.get(seller, {})
        item.update(samples=stats.get("samples", 0), success=stats.get("success"), seconds=stats.get("seconds"))
        if item["samples"] >= policy.min_samples and item["success"] < policy.min_success:
            item["reason"] = "Tingkat sukses di bawah batas"
            continue
        if stats.get("interrupted"):
            item["reason"] = "Gangguan berulang dalam 30 menit terakhir"
            continue
        product_type = clean(raw.get("type"))
        # Quota alone never identifies validity, region or package restrictions.
        if category == "Data" and (not item["name"] or re.search(
                r"\b(voucher|kode|fisik|pascabayar)\b",
                clean(f'{item["name"]} {product_type} {raw.get("desc")}')
        )):
            item["reason"] = "Paket ini bukan isi ulang data langsung"
            continue
        if custom:
            facts = clean(f'{item["name"]} {product_type} {raw.get("desc")}')
            if (re.search(r"\b(pascabayar|postpaid|tagihan|fisik|cetak|gesek)\b", facts)
                    or (custom.kind != "voucher" and "voucher" in facts)
                    or (clean(custom.source) in {"games", "streaming"} and "voucher" not in facts)):
                item["reason"] = "Jenis pengiriman tidak sesuai kategori"
                continue
        if is_game:
            if is_code and not custom:
                item["reason"] = "Periksa jenis voucher. Kode digital tidak dapat dikirim sebagai top up game."
                continue
            if custom:
                if not CODE_HINT.search(facts.replace("_", " ")):
                    item["reason"] = "Kata voucher saja belum memastikan pengiriman kode. Periksa deskripsi di Digiflazz."
                    continue
                if PLAYER_HINT.search(facts.replace("_", " ")) or ZONE_HINT.search(facts.replace("_", " ")) or CREDENTIALS.search(facts.replace("_", " ")):
                    item["reason"] = "Kode voucher dan ID game bertentangan. Periksa tujuan di Digiflazz."
                    continue
            else:
                if not game_mode:
                    item["reason"] = "Format tujuan belum didukung atau bertentangan. Periksa deskripsi di Digiflazz."
                    continue
                item["game_target"] = game_mode
        if item.get("kind") == "game":
            # Only an unambiguous COD Mobile denomination can be grouped across sellers.
            n = None
            if clean(brand[1]) in {"call of duty mobile", "codm", "call of duty: mobile"}:
                cp = re.fullmatch(r"(?:(?:call of duty:? mobile|codm)\s*[-:]?\s*)?([1-9]\d{0,6})\s*cp", clean(item["name"]))
                if cp and clean(raw.get("desc")) in {"", clean(item["name"])}:
                    n = int(cp[1])
                    brand = ("Games", brand[1], "CP")
        else:
            n = None if custom or category == "Data" else exact_unit(item["name"], brand[1], brand[2])
        desc = clean(raw.get("desc"))
        # This exact buyer instruction describes the destination, not a different bundle.
        if brand[1] in {"Mobile Legends", MAGIC_CHESS} and desc == "no pelanggan = gabungan antara user_id dan zone_id":
            desc = ""
        if n and desc and desc != clean(item["name"]) and exact_unit(desc, brand[1], brand[2]) != n:
            n = None
        if not n or product_type not in {"umum", "reguler", "regular", "normal", "general", "prepaid"}:
            approved = decision.get("action") == "separate"
            if item.get("game_target"):
                basis, options = target_review(raw, item["game_target"])
                item["target_basis"] = basis
                approved = decision.get("action") in options
                if approved:
                    item["game_target"] = options[decision["action"]]
                else:
                    item["target_options"] = options
            if not approved:
                reason = ("Pastikan isi ulang langsung, kuota, wilayah dan masa aktif"
                          if category == "Data" else "Periksa nominal, varian dan deskripsi")
                if item.get("game_target"):
                    reason = "Cocokkan nominal dan format tujuan dengan petunjuk produk di Digiflazz"
                if custom:
                    reason = {"voucher":"Pastikan kode digital dikirim lewat SN dengan tujuan nomor HP",
                              "wallet":"Pastikan isi saldo langsung ke nomor HP",
                              "pln":"Pastikan token prabayar dikirim lewat SN"}[custom.kind]
                item.update(status="review", reason=reason, separate=True)
                continue
            # Manual confirmation is tied to the full variant and seller, never an equivalent-by-price guess.
            group, title = ["single", item["key"]], item["name"]
        else:
            group = [category, brand[1], brand[2], n, product_type]
            title = f"{brand[1]} {n} {brand[2]}" if category == "Games" else f"{brand[1]} Rp{n:,}".replace(",", ".")
        # A change of target layout must not reuse a quote or route for another layout.
        tag = custom.kind + "-" if custom else ""
        if custom and custom.kind == "voucher" and aov_currency(brand[1], title):
            tag = "voucher-code-"
        if item.get("kind") == "game" and explicit_game_mode(brand[1], item["game_target"]):
            tag = item["game_target"] + "-"
        public_sku = PREFIX + tag + sha256_json(group)[:24]
        price = rule.selling_price(item["cost"])
        if pricing and (not pricing[0].auto_categories or category in pricing[0].auto_categories):
            from app.services.finance import recommend
            policy_finance, overhead = pricing
            rec = recommend(policy_finance, overhead, public_sku, category, item["cost"])
            price = rec["price"]
            old = previous.get(public_sku)
            if not rec["safe"] or (old and abs(price-old)*100 > old*policy_finance.max_change
                                   and price != decision.get("approved_price")):
                item.update(product=public_sku, price=price, title=title, status="review",
                            reason="Di bawah laba minimum" if not rec["safe"] else "Perubahan harga melewati batas",
                            previous=old if rec["safe"] else None)
                continue
        item.update(product=public_sku, price=price, title=title, status="reserve", reason="Alternatif tersedia")
        if (public_sku in manual or (clean(brand[1]), clean(title)) in manual
                or (brand[1], brand[2], n) in manual):
            item.update(status="review", reason="Nama produk atau SKU bertabrakan dengan katalog manual")
            continue
        old = previous.get(public_sku)
        if old and price * 100 > old * (100 + policy.max_increase) and price > decision.get("approved_price", 0):
            item.update(status="review", reason="Kenaikan harga melewati batas", previous=old)
            continue
        candidates[public_sku].append(item)

    def ranking(item):
        seller = clean(item["seller"])
        priority = policy.preferred.index(seller) if seller in policy.preferred else len(policy.preferred)
        return (priority, item["cost"], -(item["success"] or 0),
                item["seconds"] if item["seconds"] is not None else float("inf"), seller, clean(item["sku"]))

    for product, offers in candidates.items():
        best = min(offers, key=ranking)
        best.update(status="selected", reason="Terpilih", alternatives=len(offers)-1)
        choices[product] = best
    return items, choices, min(boundaries, default=None)
