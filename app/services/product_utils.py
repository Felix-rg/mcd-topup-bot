import re
from typing import Optional


def normalized_provider_name(provider: Optional[str], product_name: Optional[str], category: Optional[str]) -> str:
    provider_text = re.sub(r"\s+", " ", (provider or "").strip())
    if provider_text and (category or "").strip().casefold() in {"game", "games"}:
        from app.services.catalog_rules import MAGIC_ALIASES, MAGIC_CHESS
        if provider_text.casefold() in MAGIC_ALIASES:
            return MAGIC_CHESS
    provider_text = provider_text.title() if provider_text else ""
    if provider_text and not re.fullmatch(r"[A-Za-z0-9]{1,4}\*+", provider_text):
        return provider_text

    name_text = (product_name or "").strip()
    if name_text:
        tokens = []
        for token in re.split(r"[\s\-_/]+", name_text):
            if not token:
                continue
            if re.search(r"\d", token):
                break
            upper = token.upper()
            if upper in {"DIAMOND", "DIAMONDS", "UC", "POINT", "POINTS", "VOUCHER", "TOKEN", "COIN", "TOPUP", "TOP", "UP"}:
                break
            tokens.append(token)
            if len(tokens) >= 3:
                break
        if tokens:
            return " ".join(tokens)

    category_text = (category or "").strip()
    if category_text:
        return category_text
    return "Lainnya"


def normalized_category_name(category: Optional[str], provider: Optional[str]) -> str:
    label = " ".join((category or "").split())
    key = label.casefold()
    brand = (provider or "").strip().casefold()
    if "voucher" in key:
        if re.search(r"\b(games?|gaming)\b", key):
            return "Voucher Game"
        if re.search(r"\b(video|streaming|film|tv)\b", key) or brand in {"vidio", "viu", "wetv"}:
            return "Voucher Streaming"
        return label.title()
    if key in {"data", "paket data", "internet", "paket internet"}:
        return "Data"
    if key in {"ppob", "pln", "token pln", "pascabayar"}:
        return {"ppob":"PPOB", "pln":"PLN", "token pln":"Token PLN", "pascabayar":"Pascabayar"}[key]
    source = key if key and key not in {"umum", "lainnya", "other"} else brand
    if re.search(r"\b(games?|diamonds?|uc|magic ?chess|mcgg|mobile legends|free fire|pubg|valorant)\b", source):
        return "Games"
    if re.search(r"\b(pulsa|telkomsel|indosat|tri|axis|xl|smartfren)\b", source):
        return "Pulsa"
    if any(key in source for key in ["data", "internet", "paket", "masa aktif"]):
        return "Data"
    if any(key in source for key in ["e-money", "e money", "wallet", "ovo", "dana", "gopay", "shopeepay"]):
        return "E-Money"
    fallback = re.sub(r"\s+", " ", (category or "Lainnya").strip())
    return fallback.title() if fallback else "Lainnya"