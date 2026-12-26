"""Owner-defined API plans. Only explicitly approved read endpoints can run."""
import json
import os
import re
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

OUTPUTS = {
    "catalog": ("sku", "name", "cost"),
    "balance": ("balance",),
    "fees": ("method", "flat", "percent"),
    "invoice": ("reference", "url"),
    "order": ("reference", "status"),
    "status": ("status",),
}
READ = {"catalog", "balance", "fees"}
SOURCES = {"reference", "amount", "sku", "customer", "method", "callback"}


def require(ok, detail="Periksa pengaturan Visual API Builder."):
    if not ok:
        raise HTTPException(400, detail)


def validate(plans, kind, fields):
    require(isinstance(plans, dict))
    allowed = {"fees", "invoice", "status"} if kind == "payment" else {"balance", "catalog", "order", "status"}
    for op, plan in plans.items():
        require(op in allowed and isinstance(plan, dict))
        require(set(plan) - {"headers"} == {"path", "method", "auth", "key", "params", "mapping"})
        path = plan["path"]
        require(isinstance(path, str) and re.fullmatch(r"/[a-zA-Z0-9_./-]{0,200}", path)
                and "//" not in path and ".." not in path, "Gunakan path seperti /v1/products.")
        require(plan["method"] in ("GET", "POST") and plan["auth"] in ("none", "bearer", "api-key"))
        key = plan["key"]
        require(isinstance(key, str) and (key == "" if plan["auth"] == "none" else key in fields),
                "Pilih kredensial yang masih ada di profil.")
        headers = plan.get("headers", {})
        require(isinstance(headers, dict) and len(headers) <= 6)
        for header, field in headers.items():
            require(re.fullmatch(r"X-(?:Merchant|Client|Partner|Store|Channel|Account|App|Project|Access|Api|Tenant|Device)-(?:ID|Code|Key|Token|Secret)",header,re.I)
                    and header.lower() != "x-api-key" and isinstance(field,str) and field in fields,
                    "Pilih header tambahan dan kredensial yang tersedia.")
        require(len(set(h.lower() for h in headers)) == len(headers), "Header tidak boleh ganda.")
        params = plan["params"]
        require(isinstance(params, dict) and len(params) <= 20)
        for k, v in params.items():
            require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,49}", k) and isinstance(v, str) and v in SOURCES,
                    "Periksa nama dan sumber parameter.")
        mapping = plan["mapping"]
        require(isinstance(mapping, dict) and set(mapping) == set(OUTPUTS[op]))
        for value in mapping.values():
            require(isinstance(value, str) and len(value) <= 160 and
                    re.fullmatch(r"[A-Za-z0-9_-]+(?:[.][A-Za-z0-9_-]+){0,11}", value),
                    "Isi jalur respons seperti data.0.sku.")
    return plans


def extract(body, mapping, secret=""):
    result = {}
    for label, path in mapping.items():
        value = body
        for part in path.split("."):
            if isinstance(value, dict):
                value = value.get(part)
            elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                value = value[int(part)]
            else:
                value = None
                break
        require(type(value) in (str, int, float) and len(str(value)) <= 300 and
                not (secret and secret in str(value)), "Respons tidak cocok dengan pemetaan. Periksa jalur hasil.")
        result[label] = value
    return result


async def read(profile, op):
    require(isinstance(op, str) and op in READ and op in profile.get("plans", {}))
    plan = profile["plans"][op]
    require(plan["method"] == "GET" and not plan["params"], "Tes langsung hanya untuk GET tanpa parameter.")
    url = profile["url"].rstrip("/") + plan["path"]
    approved = os.environ.get("LIXAFA_READ_URLS", "").split()
    if url not in approved or not url.startswith("https://") or urlsplit(url).port not in (None, 443):
        raise HTTPException(403, "URL baca ini belum diizinkan di LIXAFA_READ_URLS pada VPS.")
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    key = ""
    if plan["auth"] != "none":
        key = profile["fields"][plan["key"]]
        require(key.isascii() and key.isprintable() and len(key) <= 2048, "Kunci header tidak valid.")
        if plan["auth"] == "bearer":
            headers["Authorization"] = "Bearer " + key
        else:
            headers["X-API-Key"] = key
    for name, ref in plan.get("headers", {}).items():
        value = profile["fields"][ref]
        require(value.isascii() and value.isprintable() and len(value)<=2048, "Kredensial header tidak valid.")
        headers[name] = value
    try:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=8) as client:
            async with client.stream("GET", url, headers=headers) as response:
                if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                    raise ValueError
                raw = bytearray()
                async for chunk in response.aiter_raw():
                    if len(raw) + len(chunk) > 1048576:
                        raise ValueError
                    raw.extend(chunk)
        body = json.loads(raw)
    except (httpx.HTTPError, ValueError, RecursionError):
        raise HTTPException(502, "API tidak mengembalikan JSON yang sesuai dalam batas 1 MB.") from None
    result = extract(body, plan["mapping"], key)
    for ref in plan.get("headers", {}).values():
        require(not any(profile["fields"][ref] in str(v) for v in result.values()), "Respons memuat kredensial.")
    return result
